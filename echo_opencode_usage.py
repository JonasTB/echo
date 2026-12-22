"""Echo CP 014-C: franquia do OpenCode Go, só pelo endpoint documentado do provedor (GET .../inference/go/v1/usage,
https://opencode.ai/docs/go). Somente leitura, sem inferência. Reaproveita do CP 013 o worker (ciclo de 120 s, piso de
10 s, validade de 240 s, cancelamento) e o cartão.

Credencial: um item do Porta-chaves (Keychain) criado pelo próprio usuário só para o Echo. O Echo não lê arquivos do
OpenCode. A chave não vai para argumentos, ambiente, log ou disco: é lida a cada consulta e entregue ao `curl` do
sistema pela entrada padrão. Sem item no Porta-chaves a integração fica inerte (nenhum cartão novo, nenhuma rede).

Contrato lido (o resto é ignorado): usage.{rolling,weekly,monthly} com `status` ("ok" ou "rate-limited"), `percent`
(percentual USADO, 0..100) e `resetsAt` (ISO 8601).
"""
import json
import math
import re
import subprocess
import threading
import time
from typing import Optional, Tuple

import echo_usage_base as eb

NAME = "OpenCode"
GROUP = "Go"                        # escopo: assinatura Go (não cobre modelos gratuitos nem saldo do workspace)
WINDOWS = (("rolling", "5h"), ("weekly", "semanal"), ("monthly", "mensal"))
URL = "https://opencode.ai/inference/go/v1/usage"
SERVICE = "echo-opencode-go"        # nome do item no Porta-chaves
SECURITY, CURL = "/usr/bin/security", "/usr/bin/curl"
_KEY_OK = re.compile(r"\A[A-Za-z0-9._~+/=-]{8,512}\Z")     # também impede injeção na configuração do curl

NOTE_NO_KEY = "desligado (sem chave no Porta-chaves)"
NOTE_DENIED = "indisponível (chave recusada)"
NOTE_NO_PLAN = "indisponível (chave sem assinatura Go)"


class NoKey(Exception):
    pass


class Refused(Exception):
    def __init__(self, note: str):
        super().__init__(note)
        self.note = note


def _run(argv, data: bytes, stop: threading.Event, deadline: float) -> Tuple[int, bytes]:
    """Filho de vida curta, sem shell, stderr descartado, cancelável; só ele é encerrado."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd="/", close_fds=True, start_new_session=True)
    except (OSError, ValueError):
        raise eb.Failure(eb.NOTE_FAILED) from None
    try:
        pending: Optional[bytes] = data          # a entrada só pode ser passada na primeira chamada de communicate
        while True:
            if stop.is_set():
                raise eb.Cancelled()
            left = deadline - time.monotonic()
            if left <= 0:
                raise eb.Failure(eb.NOTE_TIMEOUT)
            try:
                out, _ = proc.communicate(pending, timeout=min(left, 0.05))
                return proc.returncode, out
            except subprocess.TimeoutExpired:
                pending = None
    finally:
        eb._reap(proc)
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


def fetch(stop: threading.Event, timeout: float = eb.TIMEOUT_S, security: str = SECURITY, curl: str = CURL) -> bytes:
    """Chave do Porta-chaves -> um GET, sem seguir redirecionamento. Devolve o corpo de uma resposta 200."""
    deadline = time.monotonic() + timeout
    code, out = _run([security, "find-generic-password", "-s", SERVICE, "-w"], b"", stop, deadline)
    key = out.decode("ascii", "replace").strip()
    if code != 0 or not _KEY_OK.match(key):
        raise NoKey()
    config = 'header = "Authorization: Bearer %s"\nurl = "%s"\n' % (key, URL)
    # -q primeiro: ignora ~/.curlrc
    code, out = _run([curl, "-q", "--silent", "--proto", "=https", "--max-time", "%.1f" % timeout,
                      "--max-filesize", str(eb.MAX_OUTPUT), "--write-out", "\n%{http_code}", "--config", "-"],
                     config.encode("ascii"), stop, deadline)
    if code != 0 or len(out) > eb.MAX_OUTPUT:
        raise eb.Failure(eb.NOTE_FAILED)
    body, _, status = out.rpartition(b"\n")
    if status == b"401":
        raise Refused(NOTE_DENIED)
    if status == b"403":
        raise Refused(NOTE_NO_PLAN)
    if status != b"200":
        raise eb.Failure(eb.NOTE_FAILED)
    return body


def parse(raw: bytes, mono: float, wall: float) -> Tuple[eb.Entry, ...]:
    try:
        usage = json.loads(raw.decode("utf-8"))["usage"]
        if not isinstance(usage, dict):
            raise ValueError
    except (UnicodeDecodeError, ValueError, RecursionError, KeyError, TypeError):
        raise eb.Failure(eb.NOTE_INVALID) from None
    chosen = []
    for key, window in WINDOWS:
        w = usage.get(key)
        if not isinstance(w, dict) or w.get("status") not in ("ok", "rate-limited"):
            continue
        used = w.get("percent")
        if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used) or not 0 <= used <= 100:
            continue
        remaining = 0 if w["status"] == "rate-limited" else int(math.floor(100 - used + 1e-9))   # nunca a favor
        chosen.append(eb.Entry(GROUP, eb.Sample(remaining, window, eb._reset_epoch(w.get("resetsAt")), mono, wall)))
    if not chosen:
        raise eb.Failure(eb.NOTE_INVALID)
    return tuple(chosen)


def cards_of(entries: Optional[Tuple[eb.Entry, ...]], mono: float, wall: float) -> Tuple[eb.ProviderCard, ...]:
    """Um cartão por janela. Sem dado ou amostra inteira velha: um cartão neutro, nunca percentual vencido."""
    if not entries:
        return (eb.ProviderCard(NAME, NAME, eb.UNAVAILABLE),)
    if any(mono - e.sample.mono >= eb.TTL_S or wall - e.sample.wall >= eb.TTL_S for e in entries):
        return (eb.ProviderCard(NAME, NAME, eb.STALE),)
    return tuple(eb.ProviderCard("%s %s" % (NAME, e.sample.window), "%s · %s" % (NAME, e.label),
                                 eb.card_of(e.sample, mono, wall)) for e in entries)


class OpenCodeUsage(eb.UsageWorker):
    """Mesmo ciclo e mesmas salvaguardas do Grok, com estado próprio (independente)."""
    THREAD = "echo-opencode"
    LABEL = "consumo OpenCode Go: "

    def __init__(self, log=None, security: str = SECURITY, curl: str = CURL, **kw):
        super().__init__("", log=log, **kw)
        self.security, self.curl = security, curl
        self._configured = False    # vira True quando há chave: antes disso o rodapé fica como sem a integração

    def card(self) -> Tuple[eb.ProviderCard, ...]:
        return cards_of(self._sample, self.clock(), self.wall()) if self._configured else ()

    def poll(self, stop: threading.Event) -> None:
        try:
            self._sample = parse(fetch(stop, self.timeout, self.security, self.curl), self.clock(), self.wall())
            note = eb.NOTE_OK
        except eb.Cancelled:
            return
        except NoKey:
            self._configured, self._sample, note = False, None, NOTE_NO_KEY
        except Refused as e:
            self._sample, note = None, e.note
        except eb.Failure as e:
            note = e.note
        except Exception:  # noqa: BLE001 - nada de traceback (pode citar conteúdo) no stderr do launchd
            note = eb.NOTE_FAILED
        self._configured = note != NOTE_NO_KEY
        if note != self._note:
            self._note = note
            if self.log:
                self.log(self.LABEL + note)
