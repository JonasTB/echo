"""Echo CP 013: franquia do plano Grok, obtida só pelo comando oficial `grok usage --json` (sem inferência, sem ler
credenciais). Um único worker, ligado apenas enquanto o Echo tem a tela: consulta ao assumir e depois a cada 120 s, com
prazo de 5 s. A saída é lida com limite, só em memória, e nunca é gravada, impressa ou registrada; sobra uma amostra
(percentual restante, janela, reset). Só o processo da própria consulta é encerrado; o serviço compartilhado do Grok, não.
Só biblioteca padrão; o relógio e o intervalo são injetáveis para os testes.
"""
import json
import math
import os
import re
import select
import stat
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

INTERVAL_S = 120.0          # entre inícios de consulta
TIMEOUT_S = 5.0             # prazo total de uma consulta
TTL_S = 240.0               # idade em que a amostra deixa de ser apresentada
MIN_GAP_S = 10.0            # piso entre inícios quando a tela reconecta em sequência
MAX_OUTPUT = 16 * 1024      # a resposta esperada tem poucas centenas de bytes
TERM_WAIT_S, KILL_WAIT_S = 0.5, 2.0
PERIODS = {"weekly": "semanal", "monthly": "mensal"}
_ISO = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.\d{1,9})?(Z|[+-]\d\d:\d\d)$")

# únicas frases que este módulo registra (nunca conteúdo da CLI)
NOTE_OK = "disponível"
NOTE_MISSING = "indisponível (executável ausente ou recusado)"
NOTE_FAILED = "indisponível (falha na consulta)"
NOTE_TIMEOUT = "indisponível (tempo esgotado)"
NOTE_INVALID = "indisponível (resposta inválida)"
NOTE_NO_PLAN = "indisponível (sem dados de plano)"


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


class Failure(Exception):
    def __init__(self, note: str):
        super().__init__(note)
        self.note = note


class Cancelled(Exception):
    pass


class NoPlan(Exception):
    """A CLI respondeu, mas sem franquia para mostrar (chave de API, equipe, sem cobrança...)."""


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


def parse(raw: bytes, mono: float, wall: float) -> Sample:
    """Só os campos da lista: status, usedPercent, period, resetsAt. Qualquer outra coisa é ignorada."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Failure(NOTE_INVALID) from None
    if not isinstance(data, dict) or not isinstance(data.get("status"), str):
        raise Failure(NOTE_INVALID)
    if data["status"] != "ok":
        raise NoPlan()
    used, period = data.get("usedPercent"), data.get("period")
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used < float("inf"):
        raise Failure(NOTE_INVALID)
    if not isinstance(period, str) or period not in PERIODS:
        raise Failure(NOTE_INVALID)
    remaining = 0 if used >= 100 else int(math.floor(100 - used + 1e-9))     # nunca arredonda a favor
    return Sample(remaining, PERIODS[period], _reset_epoch(data.get("resetsAt")), mono, wall)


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


class GrokUsage:
    """`start` quando o Echo assume a tela; `stop` quando a perde ou encerra. A amostra fica no objeto (só memória)."""
    THREAD = "echo-grok"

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

    def card(self) -> Card:
        return card_of(self._sample, self.clock(), self.wall())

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

    def poll(self, stop: threading.Event) -> None:
        """Uma consulta. Falha passageira mantém a amostra anterior até ela vencer; "sem plano" a descarta."""
        try:
            self._sample = parse(fetch(self.path, stop, self.timeout), self.clock(), self.wall())
            note = NOTE_OK
        except Cancelled:
            return
        except NoPlan:
            self._sample, note = None, NOTE_NO_PLAN
        except Failure as e:
            note = e.note
        except Exception:  # noqa: BLE001 - nada de traceback (pode citar conteúdo) no stderr do launchd
            note = NOTE_FAILED
        if note != self._note:                        # uma linha por mudança
            self._note = note
            if self.log:
                self.log("consumo Grok: " + note)
