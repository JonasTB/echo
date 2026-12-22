"""Echo CP 027: o que os coletores de consumo (Grok, Antigravity, Codex e OpenCode Go) têm em comum: prazos e limites, tipos
da amostra e do cartão, consulta `usage --json` limitada, encerramento só do filho próprio e ciclo do worker.
Não conhece nenhum provedor nem importa outro módulo do Echo; contrato, seleção e política de falhas ficam em cada coletor.
Nada é gravado, impresso ou registrado além das frases fixas abaixo. Só biblioteca padrão.
"""
import os
import re
import select
import stat
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional, Tuple

INTERVAL_S = 120.0          # entre inícios de consulta
TIMEOUT_S = 5.0             # prazo total de uma consulta
TTL_S = 240.0               # idade em que a amostra deixa de ser apresentada
MIN_GAP_S = 10.0            # piso entre inícios quando a tela reconecta em sequência
MAX_OUTPUT = 16 * 1024      # a resposta esperada tem poucas centenas de bytes
TERM_WAIT_S, KILL_WAIT_S = 0.5, 2.0
_ISO = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.\d{1,9})?(Z|[+-]\d\d:\d\d)$")

# frases que os coletores registram (nunca conteúdo da CLI)
NOTE_OK = "disponível"
NOTE_MISSING = "indisponível (executável ausente ou recusado)"
NOTE_FAILED = "indisponível (falha na consulta)"
NOTE_TIMEOUT = "indisponível (tempo esgotado)"
NOTE_INVALID = "indisponível (resposta inválida)"


@dataclass(frozen=True)
class Sample:
    remaining: int                  # % inteiro da franquia ainda disponível
    window: str                     # "semanal" ou "mensal"
    reset: Optional[float]          # epoch do reset, quando informado
    mono: float
    wall: float


@dataclass(frozen=True)
class Card:
    """O que o rodapé mostra. Comparável: mudou o cartão, o quadro estático é reenviado."""
    state: str                      # "ok", "stale" ou "unavailable"
    percent: Optional[int] = None
    window: str = ""
    countdown: str = ""             # "2d 4h", "3h 12min", "12min", "<1min"; vazio sem reset


UNAVAILABLE = Card("unavailable")
STALE = Card("stale")


@dataclass(frozen=True)
class Entry:
    label: str                      # grupo de modelos de origem (sempre exibido; nunca "total")
    sample: Sample                  # percentual restante, janela ("5h"/"semanal"), reset, relógios


@dataclass(frozen=True)
class ProviderCard:
    slot: str                       # nome do provedor no rodapé (um por entrada; único)
    title: str                      # "Antigravity · <grupo>"
    card: Card


@dataclass(frozen=True)
class UsageSet:
    """O que o serviço entrega ao quadro quando o Antigravity está ligado. Comparável (reenvio só se mudar)."""
    grok: Optional[Card]
    agy: Tuple[ProviderCard, ...]
    codex: Tuple[ProviderCard, ...] = ()            # CP 014-B: cartões do Codex (mesmo formato; vazio = desligado)
    opencode: Tuple[ProviderCard, ...] = ()         # CP 014-C: cartões do OpenCode Go (vazio = desligado ou sem chave)


class Failure(Exception):
    def __init__(self, note: str):
        super().__init__(note)
        self.note = note


class Cancelled(Exception):
    pass


def _reset_epoch(value) -> Optional[float]:
    m = _ISO.match(value) if isinstance(value, str) else None
    if not m:
        return None
    zone = m.group(7)
    try:
        offset = timedelta(0) if zone == "Z" else timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6]))
        tz = timezone(-offset if zone[0] == "-" else offset)
        return datetime(*(int(x) for x in m.groups()[:6]), tzinfo=tz).timestamp()
    except (ValueError, OverflowError):
        return None


def countdown(seconds: float) -> str:
    s = int(seconds)
    if s >= 86400:
        return "%dd %dh" % (s // 86400, s % 86400 // 3600)
    if s >= 3600:
        return "%dh %dmin" % (s // 3600, s % 3600 // 60)
    return "%dmin" % (s // 60) if s >= 60 else "<1min"


def card_of(sample: Optional[Sample], mono: float, wall: float) -> Card:
    """Amostra -> cartão. Vence aos 240 s (relógio monotônico OU de parede: o monotônico para no repouso do macOS) ou no
    reset, o que vier primeiro. Vencida não leva percentual."""
    if sample is None:
        return UNAVAILABLE
    if mono - sample.mono >= TTL_S or wall - sample.wall >= TTL_S or (sample.reset is not None and wall >= sample.reset):
        return STALE
    left = countdown(sample.reset - wall) if sample.reset is not None else ""
    return Card("ok", sample.remaining, sample.window, left)


def executable_ok(path: str) -> bool:
    """Caminho absoluto de um arquivo executável, do usuário ou do root, sem escrita de grupo/outros. Segue o link só para
    conferir; a execução usa o próprio caminho (a CLI escolhe o modo pelo nome com que foi chamada)."""
    if not os.path.isabs(path):
        return False
    try:
        info = os.stat(path)
    except OSError:
        return False
    return (stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022
            and os.access(path, os.X_OK))


def _reap(proc: subprocess.Popen) -> None:
    """Encerra e recolhe SÓ o filho desta consulta: nada de grupo de processos nem de busca por nome."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(TERM_WAIT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(KILL_WAIT_S)
            except subprocess.TimeoutExpired:
                pass


def fetch(path: str, stop: threading.Event, timeout: float = TIMEOUT_S) -> bytes:
    """Executa `PATH usage --json` e devolve a saída (limitada). Sem shell; stderr descartado sem ser lido."""
    if not executable_ok(path):
        raise Failure(NOTE_MISSING)
    try:
        # sessão própria: se a CLI subir o serviço de fundo do Grok, encerrar o Echo (launchd) não o leva junto
        proc = subprocess.Popen([path, "usage", "--json"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd="/", close_fds=True, start_new_session=True)
    except (OSError, ValueError):
        raise Failure(NOTE_FAILED) from None
    try:
        out, eof, fd = bytearray(), False, proc.stdout.fileno()
        deadline = time.monotonic() + timeout
        while True:
            if stop.is_set():
                raise Cancelled()
            left = deadline - time.monotonic()
            if left <= 0:
                raise Failure(NOTE_TIMEOUT)
            exited = proc.poll() is not None
            if not eof and select.select([fd], [], [], 0 if exited else min(left, 0.05))[0]:
                chunk = os.read(fd, 4096)
                eof = not chunk
                out += chunk
                if len(out) > MAX_OUTPUT:
                    raise Failure(NOTE_INVALID)
                continue
            if exited:          # saiu e não há mais nada para ler (um neto pode segurar o cano: não esperamos por ele)
                break
            if eof:
                time.sleep(0.02)
        if proc.returncode != 0:
            raise Failure(NOTE_FAILED)
        return bytes(out)
    finally:
        _reap(proc)
        proc.stdout.close()


class UsageWorker:
    """`start` quando o Echo assume a tela; `stop` quando a perde ou encerra. A amostra fica no objeto (só memória).
    Cada coletor define `THREAD`, `poll(stop)` (uma consulta) e `card()`."""
    THREAD = "echo-usage"

    def __init__(self, path: str, log: Optional[Callable[[str], None]] = None, interval: float = INTERVAL_S,
                 timeout: float = TIMEOUT_S, min_gap: float = MIN_GAP_S,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 delay: float = 0.0):
        self.delay = delay          # defasagem da primeira consulta a cada tomada da tela (evita partidas simultâneas)
        self.path, self.log, self.interval, self.timeout, self.min_gap = path, log, interval, timeout, min_gap
        self.clock, self.wall = clock, wall
        self._sample: Optional[Sample] = None
        self._note = None
        self._last_start: Optional[float] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return                                    # nunca dois workers (nem duas consultas ao mesmo tempo)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name=self.THREAD, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Cancela a consulta em curso (encerra e recolhe o filho) e espera o worker terminar."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.timeout + TERM_WAIT_S + KILL_WAIT_S)

    def _run(self, stop: threading.Event) -> None:
        if self.delay > 0 and stop.wait(self.delay):
            return
        if self._last_start is not None:
            gap = self.min_gap - (self.clock() - self._last_start)
            if gap > 0 and stop.wait(gap):
                return
        while not stop.is_set():
            self._last_start = self.clock()
            self.poll(stop)
            if stop.wait(max(0.0, self.interval - (self.clock() - self._last_start))):
                return
