"""Echo CP 012: runtime autônomo (um processo, um dono da USB), pensado para rodar sob o LaunchAgent do usuário.

Reaproveita o Mission Control existente (echo_stream.session). Este módulo só decide QUANDO ter a tela:
  tela ausente | presente mas ocupada (Ombro) | presente com erro  ->  espera interrompível de 1 a 5 s (teto 5 s, reinicia
  após sucesso), SEM desenhar, SEM consultar o SQLite e sem repetir linhas de log;
  tela assumida -> lê a composição (mesma fronteira somente leitura) e roda uma sessão; se a USB some (envio falhou ou a
  verificação periódica não a vê, mesmo com quadro estático) a sessão inteira (aquisição, capturas, socket) termina, a tela
  é liberada e tudo recomeça pela enumeração. Fonte que cai e volta ou muda: a composição é relida, sem soltar a tela.
Nunca desaloja o Ombro nem tenta outro modelo. Uma trava por usuário cobre o serviço e o modo físico manual. SIGTERM e Ctrl-C
param tudo com limpeza e saída 0. O launchd só relança saídas inesperadas (KeepAlive, ThrottleInterval 10 s); sem supervisor próprio.
"""
import argparse
import errno
import fcntl
import os
import re
import signal
import stat
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

import echo_capture as ec
import echo_agy_usage as ea
import echo_codex_usage as ecx
import echo_grok_usage as eg
import echo_openbot as odb
import echo_opencode_usage as eoc
import echo_screen as sc
import echo_stream as es
import echo_system_usage as esu
import echo_view as ev

LABEL = "local.echo.runtime"
EX_BUSY, EX_USAGE = 8, 2
BACKOFF_MIN_S, BACKOFF_MAX_S = 1.0, 5.0
LOG_LIMIT = 512 * 1024
LOG_LINE_MAX = 400
CHANNEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
ABSENT, BUSY, ERROR, READY = "ausente", "ocupada", "erro", "pronta"


def home() -> Path:
    return ec.echo_home()


def log_path() -> Path:
    return home() / "logs" / "echo.log"


# ---------------------------------------------------------------- arquivos privados
def private_dir(path: Path) -> None:
    """Cria (0700) o que faltar e exige diretório próprio, sem link simbólico e sem acesso de grupo/outros."""
    path = Path(os.path.abspath(path))
    missing, probe = [], path
    while not os.path.lexists(probe):
        missing.append(probe)
        probe = probe.parent
    for d in reversed(missing):
        os.mkdir(d, 0o700)
        os.chmod(d, 0o700)
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise OSError("diretório sem os controles exigidos")


class InstanceBusy(Exception):
    pass


class InstanceLock:
    """Trava estável por usuário (flock não bloqueante) durante todo o ciclo do processo: serviço instalado e modo físico manual."""

    def __init__(self, directory: Optional[Path] = None):
        self.directory = Path(directory) if directory else home()
        self._fd = None

    def acquire(self) -> None:
        private_dir(self.directory)
        fd = os.open(self.directory / "instance.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise InstanceBusy() from None
        self._fd = fd

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


# ---------------------------------------------------------------- log local limitado
class Log:
    """Arquivo 0600 com rotação (um backup). Só texto já agregado e sem identificadores; o comprimento é limitado."""

    def __init__(self, path: Path, limit: int = LOG_LIMIT, wall: Callable[[], float] = time.time):
        self.path, self.limit, self.wall = Path(path), limit, wall
        self._buf = ""
        self._lock = threading.Lock()
        private_dir(self.path.parent)

    def line(self, text: str) -> None:
        text = "".join(c if c.isprintable() else " " for c in text)[:LOG_LINE_MAX]
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.wall()))
        with self._lock:
            try:
                if self.path.exists() and self.path.stat().st_size >= self.limit:
                    os.replace(self.path, self.path.with_name(self.path.name + ".1"))
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write("%s %s\n" % (stamp, text))
            except OSError:
                pass            # log nunca derruba o serviço

    # interface de arquivo para os `print(..., file=err)` já existentes
    def write(self, data: str) -> int:
        self._buf += data
        while "\n" in self._buf:
            one, self._buf = self._buf.split("\n", 1)
            if one.strip():
                self.line(one)
        return len(data)

    def flush(self) -> None:
        pass


# ---------------------------------------------------------------- tela
class Backoff:
    """1, 2, 4, 5, 5... s (teto 5 s); `reset` após sucesso."""

    def __init__(self):
        self.n = 0

    def next(self) -> float:
        d = min(BACKOFF_MAX_S, BACKOFF_MIN_S * 2 ** min(self.n, 32))   # expoente limitado: 2 ** 1024 estourava o float (~85 min sem tela)
        self.n += 1
        return d

    def reset(self) -> None:
        self.n = 0


def classify(ombro):
    """(ABSENT | BUSY | ERROR | READY, tela ou None, detalhe fixo). Só READY assume a interface; nunca desaloja ninguém."""
    try:
        if ombro.problema():
            return ERROR, None, "dependências USB ausentes"
        found = ombro.procurar()
        if not found:
            return ABSENT, None, "nenhuma TURZX 1cbe:0050 no USB"
        valid = [d for d in found if ombro.problema_nos_descritores(d) is None]
        if not valid:
            return ERROR, None, "dispositivo com descritores inesperados"
        if len(valid) > 1:
            return ERROR, None, "mais de uma TURZX válida"
        tela = ombro.TelaTurUsb(ombro.TransporteUsb(valid[0]))
    except Exception:  # noqa: BLE001 - enumeração falhou: erro, sem detalhes do driver no log
        return ERROR, None, "falha ao enumerar o USB"
    try:
        tela.abrir()                      # em falha, o driver já libera o que abriu
    except Exception as e:  # noqa: BLE001
        if getattr(e, "errno", None) in (errno.EBUSY, errno.EACCES):
            return BUSY, None, "tela em uso por outro processo (Ombro?)"
        return ERROR, None, "tela sem resposta"
    return READY, tela, "tela assumida"


SOURCE_BANNERS = {
    odb.SourceUnavailable: "FONTE INDISPONÍVEL: dados anteriores ocultados",
    PermissionError: "FONTE RECUSADA: controles do caminho do banco",
    odb.SourceError: "FONTE COM ERRO: dados anteriores ocultados",
}


class Service:
    def __init__(self, args, log: Log, stop: threading.Event, ombro, clock: Callable[[], float] = time.monotonic,
                 read: Optional[Callable] = None, roster: Optional[Callable] = None, system=None, usage=None):
        self.usage = usage          # consulta da franquia Grok e/ou Antigravity (ou None): só trabalha enquanto o Echo tem a tela
        self.system = system        # coletor de CPU e RAM (ou None): mesma vida, mas segue valendo sem a fonte do OpenBot
        self.args, self.log, self.stop, self.ombro, self.clock, self.read = args, log, stop, ombro, clock, read
        self.roster = roster or (lambda cid: odb._read_openbot(odb._roster_query(("id", cid))))
        self._last = None
        self.counts = {}

    def note(self, key, text: str) -> None:
        """Uma linha por MUDANÇA de situação (nunca por tentativa)."""
        if key != self._last:
            self._last = key
            self.log.line(text)

    def presence(self) -> bool:
        return bool(self.ombro.procurar())

    def banner(self, tela, text: str, load=None) -> bool:
        """Quadro estático de aviso com a tela já assumida. False se o USB falhou."""
        try:
            view = replace(ev.build_view("Echo", None, [], None, text), system=load)
            tela.enviar_imagem(ev.to_native(ev.render_view(view), self.args.flip))
            return True
        except OSError:
            return False

    def hold(self, tela) -> None:
        """Com a tela assumida: composição -> sessão, repetindo até parada ou USB perdido. Não fecha a tela."""
        back, shown = Backoff(), None
        while not self.stop.is_set():
            try:
                gen0, (channel, lead, members) = self.roster(self.args.channel_id)
            except (odb.SourceUnavailable, PermissionError, odb.SourceError) as e:
                kind = next(k for k in SOURCE_BANNERS if isinstance(e, k))
                self.note(("fonte", kind), "fonte do OpenBot indisponível; aviso na tela, nova tentativa em até 5 s")
                left = back.next()
                while left > 0:              # a espera da fonte é a mesma; no meio dela só CPU e RAM podem mudar o aviso
                    load = self.system.current() if self.system else None
                    if shown != (kind, load):
                        if not self.banner(tela, SOURCE_BANNERS[kind], load):
                            return
                        shown = (kind, load)
                    step = min(left, esu.INTERVAL_S) if self.system else left
                    if self.stop.wait(step):
                        return
                    left -= step
                if not self._present():
                    return
                continue
            back.reset()
            shown = None
            self.note("sessao", "composição lida; Mission Control em execução")
            ids = [m[0] for m in members]
            code, outcome = es.session(self.args, self.log, tela, (channel, lead, members, ids, gen0, self.args.channel_id),
                                       self.stop, self.clock, None, self.read, self.presence, reload=True,
                                       usage=self.usage.card if self.usage else None,
                                       system=self.system.current if self.system else None)
            self.counts[outcome] = self.counts.get(outcome, 0) + 1
            if outcome == es.OUT_SOURCE:
                self.note("fonte-voltou", "fonte do OpenBot voltou ou mudou; composição será relida")
                self._last = None
                continue
            if outcome == es.OUT_USB:
                self.log.line("tela USB perdida; sessão encerrada e interface liberada")
                return
            if outcome == es.OUT_FATAL:
                self.log.line("erro da fonte (código %d); nova tentativa em até 5 s" % code)
                if self.stop.wait(back.next()):
                    return
                continue
            return              # parada pedida

    def _present(self) -> bool:
        try:
            return self.presence()
        except Exception:  # noqa: BLE001
            return False

    def run(self) -> int:
        back = Backoff()
        while not self.stop.is_set():
            kind, tela, detail = classify(self.ombro)
            if kind != READY:
                self.note(("tela", kind, detail), "tela %s: %s; aguardando" % (kind, detail))
                self.counts[kind] = self.counts.get(kind, 0) + 1
                self.stop.wait(back.next())
                continue
            back.reset()
            self._last = None
            self.log.line("tela assumida")
            try:
                if self.usage:
                    self.usage.start()                # primeira consulta já, sem esperar o intervalo
                if self.system:
                    self.system.start()
                self.hold(tela)
            finally:
                try:
                    tela.fechar()
                except Exception:  # noqa: BLE001 - liberar é o que importa
                    pass
                if self.usage:
                    self.usage.stop()                 # sem tela, sem consulta: cancela e recolhe a que estiver em curso
                if self.system:
                    self.system.stop()
                self.log.line("interface USB liberada")
            self.stop.wait(BACKOFF_MIN_S)         # nunca reabre em laço apertado
        return 0


# ---------------------------------------------------------------- processo
@contextmanager
def sigterm_as_interrupt():
    """Modo manual: SIGTERM vira Ctrl-C (limpeza normal, saída 0). Só na thread principal."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def handler(signum, frame):
        raise KeyboardInterrupt
    old = signal.signal(signal.SIGTERM, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, old)


def verify_driver_dir(directory: Path) -> bool:
    """Só confere os SHA-256 pinados (sem executar nada): usado pelo instalador antes de copiar."""
    import hashlib
    for name, digest in sc.OMBRO_PINS.items():
        f = Path(directory) / name
        if f.is_symlink() or not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            return False
    return True


def main(argv=None, err=None, ombro=None, clock=time.monotonic, read=None, roster=None, install_signals: bool = True) -> int:
    err = err or sys.stderr
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["verify-driver"] and len(argv) == 2:
        ok = verify_driver_dir(Path(argv[1]))
        print("driver pinado: %s" % ("ok" if ok else "diferente da referência"), file=err)
        return 0 if ok else 6
    p = argparse.ArgumentParser(prog="echo_runtime", description="Echo: serviço do Mission Control (TURZX 5,2\").")
    p.add_argument("--channel-id", required=True, help="ID estável do canal")
    p.add_argument("--ombro-dir", type=Path, required=True, help="pasta com a cópia pinada do driver")
    p.add_argument("--flip", action="store_true")
    p.add_argument("--capture", action="store_true", help="atende o echoctl (Visual Feedback sob demanda)")
    p.add_argument("--fps", type=int, choices=(10, 15), default=15)
    p.add_argument("--interval", type=float, default=sc.DEFAULT_INTERVAL_S)
    p.add_argument("--grok-bin", help="caminho absoluto da CLI do Grok; sem ele o consumo do Grok fica desligado")
    p.add_argument("--codex-bin", help="caminho absoluto da CLI do Codex; sem ele o consumo do Codex fica desligado")
    p.add_argument("--agy-bin", help="caminho absoluto da CLI do Antigravity (agy); sem ele o consumo do Antigravity fica desligado")
    p.add_argument("--opencode-go", action="store_true",
                   help="consumo do OpenCode Go; só consulta se houver a chave '%s' no Porta-chaves" % eoc.SERVICE)
    p.add_argument("--metrics", action="store_true", help="métricas agregadas a cada 5 s no log")
    p.add_argument("--stderr", action="store_true", help="registra no stderr em vez do arquivo (diagnóstico em foreground)")
    args = p.parse_args(argv)
    args.capture_root = ec.default_root()
    if not CHANNEL_ID.match(args.channel_id):
        p.error("--channel-id inválido")
    if not (args.interval >= sc.MIN_INTERVAL_S and args.interval == args.interval and args.interval < float("inf")):
        p.error("--interval deve ser finito e >= %s s" % sc.MIN_INTERVAL_S)
    if args.grok_bin is not None and not os.path.isabs(args.grok_bin):
        p.error("--grok-bin deve ser um caminho absoluto")
    if args.agy_bin is not None and not os.path.isabs(args.agy_bin):
        p.error("--agy-bin deve ser um caminho absoluto")
    if args.codex_bin is not None and not os.path.isabs(args.codex_bin):
        p.error("--codex-bin deve ser um caminho absoluto")
    import echo_mascots
    if not echo_mascots.available():
        print("recusado: falta o pacote mascotinhos==0.2.0 na venv.", file=err)
        return EX_USAGE
    log = Log(log_path()) if not args.stderr else None
    sink = log or SimpleNamespace(line=lambda t: print(t, file=err), write=err.write, flush=err.flush)
    stop = threading.Event()
    previous = {}
    if install_signals and threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, lambda *_: stop.set())
    try:
        return _serve(args, sink, stop, ombro, clock, read, roster)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _serve(args, sink, stop, ombro, clock, read, roster) -> int:
    lock = InstanceLock()
    announced = False
    while True:                      # instância manual com a trava: o serviço espera (sem relançar); sem sinal de parada, para
        try:
            lock.acquire()
            break
        except InstanceBusy:
            if not announced:
                sink.line("outra instância do Echo (modo manual?) usa a tela; aguardando")
                announced = True
            if stop.wait(5.0):
                return 0
        except OSError:
            sink.line("recusado: diretório do Echo sem os controles exigidos")
            return 3
    try:
        try:
            ombro = ombro or sc.load_ombro(args.ombro_dir)
        except sc.Refused as e:
            sink.line("recusado: %s" % e)
            return 6
        sink.line("serviço iniciado")
        grok = eg.GrokUsage(args.grok_bin, log=sink.line) if args.grok_bin else None
        agy = ea.AgyUsage(args.agy_bin, log=sink.line) if args.agy_bin else None
        codex = ecx.CodexUsage(args.codex_bin, log=sink.line) if args.codex_bin else None
        opencode = eoc.OpenCodeUsage(log=sink.line) if args.opencode_go else None
        usage = ea.Usages(grok, agy, codex, opencode) if agy or codex or opencode else grok
        code = Service(args, sink, stop, ombro, clock, read, roster, esu.SystemUsage(), usage).run()
        sink.line("serviço encerrado")
        return code
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
