"""Echo CP 013: franquia do plano Grok, obtida só pelo comando oficial `grok usage --json` (sem inferência, sem ler
credenciais). Um único worker, ligado apenas enquanto o Echo tem a tela: consulta ao assumir e depois a cada 120 s, com
prazo de 5 s. A saída é lida com limite, só em memória, e nunca é gravada, impressa ou registrada; sobra uma amostra
(percentual restante, janela, reset). Só o processo da própria consulta é encerrado; o serviço compartilhado do Grok, não.
A consulta limitada, os tipos e o ciclo do worker vêm de echo_usage_base.
Só biblioteca padrão; o relógio e o intervalo são injetáveis para os testes.
"""
import json
import math
import threading

from echo_usage_base import (  # noqa: F401 - os nomes comuns seguem acessíveis por este módulo
    INTERVAL_S, KILL_WAIT_S, MAX_OUTPUT, MIN_GAP_S, NOTE_FAILED, NOTE_INVALID, NOTE_MISSING, NOTE_OK, NOTE_TIMEOUT, STALE,
    TERM_WAIT_S, TIMEOUT_S, TTL_S, UNAVAILABLE, Cancelled, Card, Failure, Sample, UsageWorker, _reap, _reset_epoch, card_of,
    countdown, executable_ok, fetch)

PERIODS = {"weekly": "semanal", "monthly": "mensal"}
NOTE_NO_PLAN = "indisponível (sem dados de plano)"


class NoPlan(Exception):
    """A CLI respondeu, mas sem franquia para mostrar (chave de API, equipe, sem cobrança...)."""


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


class GrokUsage(UsageWorker):
    """Franquia do Grok: ciclo de vida em UsageWorker; aqui só a consulta e o cartão."""
    THREAD = "echo-grok"

    def card(self) -> Card:
        return card_of(self._sample, self.clock(), self.wall())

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
