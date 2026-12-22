"""Echo CP 014-B: franquia do ChatGPT/Codex, só pelo método oficial `account/rateLimits/read` do `codex app-server`
(experimental; observado na CLI 0.173.0), com a autenticação já existente da CLI. Sem inferência, sem ler credenciais,
sem métodos de reset, renovação ou crédito. Reaproveita do CP 013/014-A o worker (ciclo de 120 s, piso de 10 s, validade
de 240 s, cancelamento) e o cartão; muda só a consulta: um filho de vida curta falando JSON-RPC por linhas em stdio.

Conversa (e nada além dela): `initialize` -> resposta -> notificação `initialized` -> `account/rateLimits/read` -> resposta;
depois fecha o stdin e encerra/recolhe só o filho próprio. Prazo total 5 s; saída limitada a 64 KiB; stderr descartado.
Respostas casam por id; notificações e outros ids são ignorados.

Contrato lido (lista fixa; o resto é ignorado e nunca exibido ou registrado): result.rateLimits.{primary,secondary} com
`usedPercent` (0..100), `windowDurationMins` (300 = "5h", 10080 = "semanal"; outras durações são ignoradas) e `resetsAt`
(epoch Unix; inválido só oculta a contagem). `planType`, `accountId`, créditos etc. nunca são lidos para exibição.
Seleção: no máximo 2 entradas (uma por janela; repetida fica a de menor restante).
"""
import json
import math
import os
import select
import subprocess
import threading
import time
from typing import Optional, Tuple

import echo_usage_base as eb

NAME = "Codex"
WINDOWS = {300: "5h", 10080: "semanal"}
MAX_OUTPUT = 64 * 1024
ARGV = ("app-server", "--stdio")
_CLIENT = {"name": "echo", "title": None, "version": "1"}

NOTE_NO_DATA = "indisponível (sem franquia válida)"


class NoData(Exception):
    """A CLI respondeu, mas sem nenhuma janela reconhecida de 5h ou semanal."""


def _used(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and 0 <= value <= 100 else None


def _reset(value) -> Optional[float]:
    """`resetsAt` é epoch Unix em segundos; qualquer outra coisa só oculta a contagem."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value) if 1e9 <= value < 1e11 else None


def parse(result, mono: float, wall: float) -> Tuple[eb.Entry, ...]:
    """`result` da resposta `account/rateLimits/read` (já decodificado) -> até 2 Entry (5h, semanal)."""
    snapshot = result.get("rateLimits") if isinstance(result, dict) else None
    if not isinstance(snapshot, dict):
        raise eb.Failure(eb.NOTE_INVALID)
    best = {}
    for key in ("primary", "secondary"):
        w = snapshot.get(key)
        if not isinstance(w, dict):
            continue
        minutes = w.get("windowDurationMins")
        shown = WINDOWS.get(minutes) if isinstance(minutes, int) and not isinstance(minutes, bool) else None
        used = _used(w.get("usedPercent"))
        if shown is None or used is None:
            continue
        remaining = 0 if used >= 100 else int(math.floor(100 - used + 1e-9))        # nunca arredonda a favor
        if shown not in best or remaining < best[shown][0]:
            best[shown] = (remaining, _reset(w.get("resetsAt")))
    chosen = tuple(eb.Entry(NAME, eb.Sample(best[s][0], s, best[s][1], mono, wall)) for s in ("5h", "semanal") if s in best)
    if not chosen:
        raise NoData()
    return chosen


def cards_of(entries: Optional[Tuple[eb.Entry, ...]], mono: float, wall: float) -> Tuple[eb.ProviderCard, ...]:
    """Entradas -> cartões do rodapé (1 ou 2). Sem dado válido ou amostra inteira velha: um cartão neutro."""
    if not entries:
        return (eb.ProviderCard(NAME, NAME, eb.UNAVAILABLE),)
    cards = [(e, eb.card_of(e.sample, mono, wall)) for e in entries]
    if all(c.state != "ok" for _e, c in cards) and any(
            mono - e.sample.mono >= eb.TTL_S or wall - e.sample.wall >= eb.TTL_S for e, _c in cards):
        return (eb.ProviderCard(NAME, NAME, eb.STALE),)
    return tuple(eb.ProviderCard("%s %s" % (NAME, e.sample.window), NAME, c) for e, c in cards)


def _line(message: dict) -> bytes:
    return (json.dumps(message, separators=(",", ":")) + "\n").encode()


def _child_env(path: str) -> dict:
    """A CLI é um script `node` e o launchd só dá /usr/bin:/bin: o `node` vem da pasta da própria CLI (instalação usual)."""
    env = dict(os.environ)
    env["PATH"] = os.path.dirname(path) + os.pathsep + env.get("PATH", "/usr/bin:/bin")
    return env


def fetch(path: str, stop: threading.Event, timeout: float = eb.TIMEOUT_S) -> dict:
    """Roda a conversa acima e devolve o `result` do `account/rateLimits/read`. Nada da saída é guardado."""
    if not eb.executable_ok(path):
        raise eb.Failure(eb.NOTE_MISSING)
    try:
        proc = subprocess.Popen([path, *ARGV], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd="/", env=_child_env(path), close_fds=True, start_new_session=True)
    except (OSError, ValueError):
        raise eb.Failure(eb.NOTE_FAILED) from None
    answered = False
    try:
        fd, deadline, total, buf = proc.stdout.fileno(), time.monotonic() + timeout, 0, b""

        def send(message: dict) -> None:
            try:
                proc.stdin.write(_line(message))
                proc.stdin.flush()
            except (OSError, ValueError):
                raise eb.Failure(eb.NOTE_FAILED) from None

        def reply(want: int):
            """Próxima resposta com este id (notificações e outros ids são ignorados)."""
            nonlocal buf, total
            while True:
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    if not raw.strip():
                        continue
                    try:
                        msg = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError, RecursionError):
                        raise eb.Failure(eb.NOTE_INVALID) from None
                    if not isinstance(msg, dict) or "method" in msg:
                        continue                                    # notificação ou pedido do servidor
                    if msg.get("id") != want or isinstance(msg.get("id"), bool):
                        continue
                    if "error" in msg:
                        raise eb.Failure(eb.NOTE_FAILED)
                    if not isinstance(msg.get("result"), dict):
                        raise eb.Failure(eb.NOTE_INVALID)
                    return msg["result"]
                if stop.is_set():
                    raise eb.Cancelled()
                left = deadline - time.monotonic()
                if left <= 0:
                    raise eb.Failure(eb.NOTE_TIMEOUT)
                if select.select([fd], [], [], min(left, 0.05))[0]:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        raise eb.Failure(eb.NOTE_FAILED)            # o filho saiu sem responder
                    total += len(chunk)
                    if total > MAX_OUTPUT:
                        raise eb.Failure(eb.NOTE_INVALID)
                    buf += chunk
                elif proc.poll() is not None and not buf:
                    raise eb.Failure(eb.NOTE_FAILED)

        send({"id": 1, "method": "initialize", "params": {"clientInfo": _CLIENT}})
        reply(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "account/rateLimits/read"})
        answer = reply(2)
        answered = True
        return answer
    finally:
        try:
            proc.stdin.close()                                      # EOF: o app-server (e um eventual neto) encerra sozinho
        except (OSError, ValueError):
            pass
        if answered:                                                # só quem respondeu ganha tempo para sair pelo EOF; senão, SIGTERM já
            try:
                proc.wait(eb.TERM_WAIT_S)
            except subprocess.TimeoutExpired:
                pass
        eb._reap(proc)
        proc.stdout.close()


class CodexUsage(eb.UsageWorker):
    """Mesmo ciclo e mesmas salvaguardas do Grok, com estado próprio (independente)."""
    THREAD = "echo-codex"
    LABEL = "consumo Codex: "

    def card(self) -> Tuple[eb.ProviderCard, ...]:
        return cards_of(self._sample, self.clock(), self.wall())

    def poll(self, stop: threading.Event) -> None:
        try:
            self._sample = parse(fetch(self.path, stop, self.timeout), self.clock(), self.wall())
            note = eb.NOTE_OK
        except eb.Cancelled:
            return
        except NoData:
            self._sample, note = None, NOTE_NO_DATA
        except eb.Failure as e:
            note = e.note
        except Exception:  # noqa: BLE001 - nada de traceback (pode citar conteúdo) no stderr do launchd
            note = eb.NOTE_FAILED
        if note != self._note:
            self._note = note
            if self.log:
                self.log(self.LABEL + note)
