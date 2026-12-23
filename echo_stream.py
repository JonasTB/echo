"""Echo: pipeline animado do Mission Control (aquisição a 1 s || desenho e envio a 15/10 FPS).

Duas partes independentes, ligadas só por UM slot com o retrato mais recente (imutável, sem fila):
  - Acquirer (thread): lê a atividade dos membros no SQLite existente (consulta curta, conexão nova a cada leitura,
    nunca compartilhada) e publica um Snapshot. Não depende do envio à tela.
  - laço de quadros (thread principal, o ÚNICO que fala com a tela): pega o retrato mais recente, aplica transições aos
    Animadores só quando o retrato muda, desenha e envia. Quadro estático idêntico não é reenviado. Prazo vencido
    (envio lento) é descartado, nunca acumulado.
Ctrl-C ou falha: para a aquisição (join), envia um quadro "ECHO ENCERRADO" e libera a interface. Métricas só agregadas,
sem IDs, nomes ou conteúdo.
"""
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

import echo_capture as ec
import echo_mascots as em
import echo_openbot as odb
import echo_screen as sc
import echo_view as ev

WINDOW_S = 5.0
PRESENCE_S = 2.0                     # serviço: de quanto em quanto tempo confirma que a tela ainda está no USB (quadro estático)
DOZE_AFTER_S = 300.0                   # sem atividade observada, com a fonte saudável, até o cochilo decorativo
DOZE_GAP_S = 5.0                       # piso do buraco entre leituras que zera a contagem (ou 3 intervalos)
OUT_STOP, OUT_USB, OUT_SOURCE, OUT_FATAL = "stop", "usb", "source", "fatal"   # como uma sessão terminou


@dataclass(frozen=True)
class Snapshot:
    working: FrozenSet[str]          # IDs internos com turno running (nunca impressos)
    banner: Optional[str] = None     # aviso quando a fonte está indisponível/mudou
    fatal: Optional[int] = None      # código de saída quando a aquisição não pode continuar
    message: str = ""
    providers: Tuple[str, ...] = ()  # nomes dos provedores em uso (sem repetição); nunca IDs nem conteúdo
    links: Tuple[Tuple[str, str, bool], ...] = ()   # (id origem, id destino, direcional) COM evidência
    links_off: bool = False          # só a etapa de associações falhou: atividade válida, sem ligações
    rev: int = 0                     # revisão visual para a captura (0 com a captura desligada)
    reload: bool = False             # serviço: a composição precisa ser lida de novo (fonte voltou ou mudou); encerra a sessão
    doze: FrozenSet[str] = frozenset()   # cochilo decorativo (só o desenho; o estado continua UNKNOWN)
    waiting: FrozenSet[str] = frozenset()   # pergunta ou cartão aguardando o humano; vence WORKING e cochilo


class Latest:
    """Slot único: guarda só o último valor publicado (trocado de uma vez, sob trava)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._value = None

    def put(self, value) -> None:
        with self._lock:
            self._value = value

    def get(self):
        with self._lock:
            return self._value


class Acquirer(threading.Thread):
    """Leituras de atividade a cada `interval` s, com recuo até 5 s quando a fonte falha; independentes do envio."""

    def __init__(self, cid: str, ids: List[str], gen0, interval: float, slot: Latest, stop: threading.Event,
                 read: Optional[Callable] = None, clock: Callable[[], float] = time.monotonic,
                 hub: Optional[ec.Hub] = None, reload: bool = False, wall: Callable[[], float] = time.time):
        super().__init__(name="echo-acquirer", daemon=True)
        self.reload = reload
        self.cid, self.ids, self.gen0, self.interval, self.slot, self.stop_event = cid, ids, gen0, interval, slot, stop
        self.read, self.clock, self.hub = read or odb.read_channel_attention, clock, hub
        self.wall = wall
        self.starts: List[float] = []     # instante (monotônico) em que cada leitura começou
        self.fails = 0
        self._idle: Dict[str, float] = {}     # agente -> primeira leitura saudável sem atividade (só em memória)
        self._last: Optional[Tuple[float, float]] = None      # (monotônico, parede) da leitura saudável anterior

    def _doze(self, working, now: float) -> FrozenSet[str]:
        """Quem completou DOZE_AFTER_S contínuos sem atividade observada. Buraco entre leituras zera tudo; o relógio de
        parede entra porque o monotônico não anda enquanto o Mac dorme."""
        wall, last, limit = self.wall(), self._last, max(DOZE_GAP_S, 3 * self.interval)
        if last and (now - last[0] > limit or abs(wall - last[1]) > limit):
            self._idle.clear()
        self._last = (now, wall)
        for aid in self.ids:
            if aid in working:
                self._idle.pop(aid, None)
            else:
                self._idle.setdefault(aid, now)
        return frozenset(aid for aid, since in self._idle.items() if now - since >= DOZE_AFTER_S)

    def step(self) -> bool:
        """Uma leitura e uma publicação. False se o retrato publicado é o último: erro fatal (ele diz o código) ou pedido de
        releitura ao serviço, que a próxima leitura não pode sobrescrever antes de o laço de quadros o ver."""
        self.starts.append(self.clock())
        try:
            gen, working, *extra = self.read(self.cid, self.ids)
            pairs = extra[0] if extra else ()     # None = associações indisponíveis nesta leitura (sem recuo nem repetição)
            waiting = frozenset(extra[1]) if len(extra) > 1 else frozenset()
            recovered, self.fails = self.fails > 0, 0
            if gen != self.gen0 or (self.reload and recovered):
                self._invalidate()
                self.slot.put(Snapshot(frozenset(), "FONTE MUDOU: composição pode estar defasada; reinicie o Echo",
                                       reload=self.reload))
                return not self.reload
            else:
                snap = Snapshot(frozenset(working), providers=ev.provider_labels(working.values()),
                                links=tuple((a, b, False) for a, b in pairs or ()), links_off=pairs is None,
                                doze=self._doze(waiting.union(working), self.starts[-1]),
                                waiting=waiting)
                if self.hub:
                    snap = replace(snap, rev=self.hub.source_ok(_visual(snap)))
                self.slot.put(snap)
        except odb.SourceUnavailable:
            self._invalidate()
            self.fails += 1
            self.slot.put(Snapshot(frozenset(), "FONTE INDISPONÍVEL: dados anteriores ocultados"))
        except PermissionError:
            self._invalidate()
            self.slot.put(Snapshot(frozenset(), fatal=3, message="recusado: caminho do banco do OpenBot sem os controles exigidos."))
            return False
        except odb.SourceError as e:
            self._invalidate()
            self.slot.put(Snapshot(frozenset(), fatal=5, message="erro: %s." % e))
            return False
        return True

    def _invalidate(self) -> None:
        self._idle.clear()                    # fonte perdida ou mudada: o repouso recomeça do zero
        self._last = None
        if self.hub:
            self.hub.invalidate()

    def delay(self) -> float:
        return self.interval if not self.fails else min(sc.BACKOFF_MAX_S, self.interval * 2 ** min(self.fails, 32))   # expoente limitado: 2 ** 1024 estourava o float

    def run(self) -> None:
        while not self.stop_event.is_set():
            if not self.step():
                return
            self.stop_event.wait(self.delay())


def _visual(snap: Snapshot):
    """O que muda o desenho: mesma comparação no laço de quadros e na validade da captura."""
    return snap.working, snap.banner, snap.providers, snap.links, snap.links_off, snap.doze, snap.waiting


def _start_capture(args, err, clock):
    """Captura opt-in (--capture). Qualquer falha desliga só a captura; a tela segue normalmente."""
    if not getattr(args, "capture", False):
        return None, None
    try:
        hub = ec.Hub(clock, flip=args.flip)
        server = ec.Server(hub, getattr(args, "capture_root", None) or ec.default_root())
        server.start()
    except ec.CaptureError as e:
        print("captura desativada: %s." % e, file=err)
        return None, None
    except Exception:  # noqa: BLE001
        print("captura desativada: não foi possível abrir o serviço local.", file=err)
        return None, None
    return hub, server


def _pct(values: List[float], p: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * p))], 2)


def rss_mb() -> Optional[float]:
    """RSS atual deste processo (ps -o rss, só do próprio PID); None se indisponível."""
    try:
        out = subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True, timeout=2)
        return round(int(out.stdout.strip()) / 1024, 1)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Metrics:
    """Indicadores agregados da demo: sem IDs, nomes ou conteúdo. `accepted` conta quadros aceitos pelo driver (proxy do
    USB; NÃO é a taxa visual percebida na tela)."""

    def __init__(self, clock: Callable[[], float], emit: Optional[Callable[[str], None]] = None,
                 cpu: Callable[[], float] = time.process_time, rss: Callable[[], Optional[float]] = rss_mb):
        self.clock, self.emit, self.cpu, self.rss = clock, emit, cpu, rss
        self.t0 = self.win_t = clock()
        self.cpu0 = self.win_cpu = cpu()
        self.accepted = self.win_accepted = self.dropped = self.win_dropped = self.changes = self.win_changes = 0
        self.render_ms: List[float] = []
        self.send_ms: List[float] = []
        self.win_render: List[float] = []
        self.win_send: List[float] = []
        self.win_reads = 0
        self.windows: List[dict] = []

    def frame(self, render_ms: float, send_ms: float) -> None:
        self.accepted += 1
        self.win_accepted += 1
        self.render_ms.append(render_ms)
        self.send_ms.append(send_ms)
        self.win_render.append(render_ms)
        self.win_send.append(send_ms)

    def drop(self, n: int) -> None:
        self.dropped += n
        self.win_dropped += n

    def change(self) -> None:
        self.changes += 1
        self.win_changes += 1

    def sample(self, now: float, reads: List[float]) -> Optional[dict]:
        dt = now - self.win_t
        if dt < WINDOW_S:
            return None
        cpu = self.cpu()
        seg = reads[max(0, self.win_reads - 1):]
        gaps = [b - a for a, b in zip(seg, seg[1:])]
        window = {
            "t_s": round(now - self.t0, 1), "accepted_fps": round(self.win_accepted / dt, 2),
            "cpu_pct": round(100 * (cpu - self.win_cpu) / dt, 2), "rss_mb": self.rss(),
            "acq_reads": len(reads) - self.win_reads,
            "acq_interval_s": round(sum(gaps) / len(gaps), 2) if gaps else None,
            "render_ms_p50": _pct(self.win_render, .5), "render_ms_p95": _pct(self.win_render, .95),
            "send_ms_p50": _pct(self.win_send, .5), "send_ms_p95": _pct(self.win_send, .95),
            "state_changes": self.win_changes, "dropped_deadlines": self.win_dropped,
        }
        self.windows.append(window)
        self.win_t, self.win_cpu, self.win_accepted, self.win_dropped, self.win_changes = now, cpu, 0, 0, 0
        self.win_render, self.win_send, self.win_reads = [], [], len(reads)
        if self.emit:
            self.emit(json.dumps(window, ensure_ascii=False))
        return window

    def summary(self, reads: List[float]) -> dict:
        dur = max(1e-9, self.clock() - self.t0)
        gaps = [b - a for a, b in zip(reads, reads[1:])]
        rss = [w["rss_mb"] for w in self.windows if w["rss_mb"] is not None]
        return {
            "duration_s": round(dur, 1), "frames_accepted": self.accepted, "accepted_fps_avg": round(self.accepted / dur, 2),
            "cpu_pct_avg": round(100 * (self.cpu() - self.cpu0) / dur, 2), "rss_mb_max": max(rss) if rss else None,
            "acq_reads": len(reads), "acq_interval_s_mean": round(sum(gaps) / len(gaps), 2) if gaps else None,
            "acq_interval_s_max": round(max(gaps), 2) if gaps else None,
            "render_ms_p50": _pct(self.render_ms, .5), "render_ms_p95": _pct(self.render_ms, .95),
            "send_ms_p50": _pct(self.send_ms, .5), "send_ms_p95": _pct(self.send_ms, .95),
            "state_changes": self.changes, "dropped_deadlines": self.dropped,
            "note": "frames_accepted = aceitos pelo driver (proxy USB), não a taxa visual",
        }


def session(args, err, tela, comp, stop: threading.Event, clock: Callable[[], float] = time.monotonic,
            pace: Optional[Callable[[float], None]] = None, read: Optional[Callable] = None,
            presence: Optional[Callable[[], bool]] = None, reload: bool = False,
            usage: Optional[Callable[[], object]] = None, system: Optional[Callable[[], tuple]] = None) -> Tuple[int, str]:
    """Uma sessão do Mission Control numa tela JÁ assumida (quem assumiu é quem fecha). `comp` = (canal, líder, membros,
    ids, geração, id do canal). Devolve (código, como terminou): parada pedida, USB perdido (envio falhou ou `presence`
    disse que a tela sumiu, mesmo com quadro estático), fonte voltou/mudou (só com `reload`: o serviço relê a composição)
    ou erro fatal da fonte. Captura, aquisição e socket são DA SESSÃO: nada disso sobrevive a ela. `usage` devolve o cartão
    de franquia do momento (leitura de memória, sem E/S); a consulta em si não é da sessão. `system` devolve (CPU, RAM) do
    mesmo jeito e vale também com a fonte do OpenBot fora: é do Mac, não do canal."""
    cid, channel, lead, members, ids, gen0 = comp[5], comp[0], comp[1], comp[2], comp[3], comp[4]
    pace = pace or stop.wait
    period = 1.0 / args.fps
    slot = Latest()
    astop = threading.Event()                      # só a aquisição desta sessão; `stop` é o do chamador
    hub = server = acquirer = mascots = geom = None
    started = False
    metrics = Metrics(clock, (lambda line: print(line, file=err)) if getattr(args, "metrics", False) else None)
    code, outcome, applied, sent, sent_rev = 0, OUT_STOP, None, None, 0
    view = card = None
    try:                                           # tudo o que for aberto abaixo fecha mesmo se uma etapa da abertura falhar
        hub, server = _start_capture(args, err, clock)
        acquirer = Acquirer(cid, ids, gen0, args.interval, slot, astop, read=read, clock=clock,
                            **({"hub": hub} if hub else {}), **({"reload": True} if reload else {}))
        colors = {m[0]: m[5] for m in members if len(m) > 5 and m[5]}      # cor do perfil, lida uma vez na composição
        mascots, geom = em.build(ids, lead, colors) if colors else em.build(ids, lead)
        acquirer.start()
        started = True
        deadline = next_presence = clock()
        next_presence += PRESENCE_S
        while not stop.is_set():
            snap = slot.get()
            if snap is None:                       # primeira leitura ainda não chegou
                stop.wait(0.005)
                continue
            if snap.fatal:
                print(snap.message, file=err)
                code, outcome = snap.fatal, OUT_FATAL
                break
            if snap.reload:
                outcome = OUT_SOURCE
                break
            now = clock()
            current = _visual(snap)
            latest = usage() if usage and not snap.banner else None
            if current != applied or latest != card:   # só mudança visível: retrato ou cartão de franquia
                for aid, mascot in zip(ids, mascots):
                    mascot.set_working(aid in snap.working and not snap.banner, now,
                                       dozing=aid in snap.doze and not snap.banner,
                                       waiting=aid in snap.waiting and not snap.banner,
                                       neutral=not snap.banner)        # CP 019: UNKNOWN animado, só decorativo, e só com fonte válida
                view = ev.build_view(channel, lead, members, {a: "" for a in snap.working} if not snap.banner else None,
                                     snap.banner, links=snap.links, providers=snap.providers, links_off=snap.links_off,
                                     usage=latest, waiting=snap.waiting)
                if applied is not None and current != applied:
                    metrics.change()
                applied, card = current, latest
            load = system() if system else None
            if view.system != load:                    # só CPU/RAM: não mexe nos Mascotinhos nem conta como mudança de estado
                view = replace(view, system=load)
            # animado, estático ainda não enviado, ou (com captura) revisão nova após uma interrupção que o laço não viu
            if any(m.working or m.dozing or m.waiting or m.neutral for m in mascots) or view.links or sent != (current, card, load) or sent_rev != snap.rev:
                t0 = time.perf_counter()
                img = ev.to_native(ev.render_mascot_view(view, mascots, geom, now), args.flip)
                copy = img.copy() if hub and not snap.banner else None        # banner nunca é capturável
                rendered = ec.utc_now() if copy is not None else ""
                t1 = time.perf_counter()
                tela.enviar_imagem(img)
                t2 = time.perf_counter()
                metrics.frame((t1 - t0) * 1000, (t2 - t1) * 1000)
                if copy is not None:
                    hub.publish(copy, snap.rev, metrics.accepted, rendered)
                sent, sent_rev = (current, card, load), snap.rev
            deadline += period
            late = clock()
            if deadline <= late:                   # prazo vencido: descarta (nunca acumula quadros atrasados)
                missed = int((late - deadline) / period) + 1
                deadline += missed * period
                metrics.drop(missed)
            if presence is not None and late >= next_presence:      # quadro estático não escreve no USB: confirma a presença
                next_presence = late + PRESENCE_S
                try:
                    here = presence()
                except Exception:  # noqa: BLE001 - enumeração falhou: tratar como perdida, o serviço reenumera
                    here = False
                if not here:
                    code, outcome = 7, OUT_USB
                    break
            metrics.sample(late, acquirer.starts)
            pace(max(0.0, deadline - clock()))
    except KeyboardInterrupt:
        code, outcome = 0, OUT_STOP
    except OSError:
        code, outcome = 7, OUT_USB
    finally:
        if hub:
            hub.close()
        astop.set()
        if started:
            acquirer.join(timeout=3)
        try:   # o último quadro não pode parecer atual depois que o Echo sai (nunca com USB perdido nem se a fonte só voltou)
            if mascots is not None and tela.aberta and outcome in (OUT_STOP, OUT_FATAL):
                for mascot in mascots:
                    mascot.set_working(False, clock())
                banner_view = replace(ev.build_view(channel, lead, members, None, "ECHO ENCERRADO: dados não são atuais"),
                                      system=(None, None) if system else None)
                tela.enviar_imagem(ev.to_native(ev.render_mascot_view(banner_view, mascots, geom, clock()), args.flip))
        except BaseException:  # noqa: BLE001 - arrumação; a liberação é o que importa
            pass
        if server:
            server.close()
        print("métricas: " + json.dumps(metrics.summary(acquirer.starts if acquirer else []), ensure_ascii=False), file=err)
    return code, outcome


def run(args, err, ombro=None, clock: Callable[[], float] = time.monotonic,
        pace: Optional[Callable[[float], None]] = None, read: Optional[Callable] = None,
        stop: Optional[threading.Event] = None) -> int:
    """Demo animada (--usb --mascots), modo manual: uma sessão e fim. `clock`, `pace` e `read` são injetáveis para os testes.
    `args.system`: coletor de CPU e RAM (echo_system_usage), ligado só enquanto a tela é nossa."""
    code, started = sc.start(args, err, ombro)
    if started is None:
        return code
    tela, cid, channel, lead, members, ids, gen0 = started
    stop, system = stop or threading.Event(), getattr(args, "system", None)
    try:
        if system:
            system.start()
        code, outcome = session(args, err, tela, (channel, lead, members, ids, gen0, cid), stop, clock, pace, read,
                                system=system.current if system else None)
        if outcome == OUT_USB:
            print("falha na tela USB: desconectada ou recusou o envio; reconecte e reinicie manualmente.", file=err)
    finally:
        stop.set()
        tela.fechar()
        if system:
            system.stop()
    return code
