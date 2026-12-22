"""Echo CP 014-A: franquia do Antigravity, só pelo comando oficial `agy usage --json` (sessão já autenticada da CLI; sem
inferência, sem ler credenciais). Reaproveita do CP 013 a consulta limitada (prazo de 5 s, 16 KiB, sem shell, stderr
descartado, só o filho próprio é encerrado), o ciclo de 120 s, o piso de 10 s, a validade de 240 s e o cartão.

Contrato lido (lista fixa; todo o resto é ignorado): command.data.groups[].buckets[] com `id`, `name`, `window`
("5h" ou "weekly"), `remaining_fraction` (0..1) e, às vezes, `reset_time` (ISO 8601 com fuso). O grupo pode trazer
`name`/`id`. A amostra existe só em memória; a resposta nunca é gravada, impressa ou registrada.

Seleção (determinística, no máximo 2 entradas): descarta bucket inválido; une por (id do bucket, janela) — o mesmo id em
mais de um grupo é franquia COMPARTILHADA, contada uma vez; por janela fica a menor franquia restante válida (empate: id
menor). Nunca soma limites, e cada entrada leva o rótulo do grupo: a menor franquia de um grupo não é a do provedor.
"""
import json
import math
import re
import threading
from typing import Dict, Optional, Tuple

import echo_usage_base as eb
from echo_usage_base import Entry, ProviderCard as AgyCard, UsageSet

WINDOWS = (("5h", "5h"), ("weekly", "semanal"))        # ordem de exibição: curta primeiro
MAX_GROUPS = MAX_BUCKETS = 64
MAX_LABEL = 40
NAME = "Antigravity"
_NAMES = dict(WINDOWS)
_LABEL_OK = re.compile(r"[^\x20-\x7E\u00A0-\uFFFF]")      # sem controle (inclui quebras de linha)

NOTE_NO_DATA = "indisponível (sem franquia válida)"


def _percent(fraction) -> Optional[int]:
    """Piso do percentual restante; nunca arredonda a favor. None se não for número finito em 0..1."""
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)):
        return None
    if not math.isfinite(fraction) or not 0 <= fraction <= 1:
        return None
    return min(100, int(math.floor(fraction * 100 + 1e-9)))


def _text(value) -> str:
    if not isinstance(value, str):
        return ""
    return _LABEL_OK.sub("", value).strip()[:MAX_LABEL]


def parse(raw: bytes, mono: float, wall: float) -> Tuple[Entry, ...]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise eb.Failure(eb.NOTE_INVALID) from None
    try:
        groups = data["command"]["data"]["groups"]
    except (KeyError, TypeError):
        raise eb.Failure(eb.NOTE_INVALID) from None
    if not isinstance(groups, list):
        raise eb.Failure(eb.NOTE_INVALID)
    # (rótulo do grupo, id do bucket, janela) -> (restante, reset). Grupos distintos nunca se fundem, mesmo com ids iguais.
    found: Dict[Tuple[str, str, str], Tuple[int, Optional[float]]] = {}
    for group in groups[:MAX_GROUPS]:
        buckets = group.get("buckets") if isinstance(group, dict) else None
        if not isinstance(buckets, list):
            continue
        gname = _text(group.get("name")) or _text(group.get("id"))
        for b in buckets[:MAX_BUCKETS]:
            if not isinstance(b, dict) or b.get("window") not in _NAMES:
                continue
            percent = _percent(b.get("remaining_fraction"))
            bid = _text(b.get("id")) or _text(b.get("name"))
            if percent is None or not bid:
                continue
            reset = eb._reset_epoch(b.get("reset_time"))
            key = (gname or _text(b.get("name")) or NAME, bid, b["window"])
            if key not in found or percent < found[key][0]:
                found[key] = (percent, reset)
    chosen = []
    for window, shown in WINDOWS:
        # menor restante; empate pelo menor id do bucket e, persistindo, pelo rótulo do grupo (independe da ordem de entrada)
        options = sorted(((v[0], k[1], k[0], v[1]) for k, v in found.items() if k[2] == window), key=lambda t: t[:3])
        if options:
            percent, _bid, label, reset = options[0]
            chosen.append(Entry(label, eb.Sample(percent, shown, reset, mono, wall)))
    if not chosen:
        raise NoData()
    return tuple(chosen)


class NoData(Exception):
    """A CLI respondeu, mas sem nenhuma franquia válida de 5h ou semanal."""


def cards_of(entries: Optional[Tuple[Entry, ...]], mono: float, wall: float) -> Tuple[AgyCard, ...]:
    """Entradas -> cartões do rodapé (1 ou 2). Sem dado válido: um cartão neutro, nunca percentual vencido."""
    if not entries:
        return (AgyCard(NAME, NAME, eb.UNAVAILABLE),)
    cards = [(e, eb.card_of(e.sample, mono, wall)) for e in entries]
    if all(c.state != "ok" for _e, c in cards) and any(
            mono - e.sample.mono >= eb.TTL_S or wall - e.sample.wall >= eb.TTL_S for e, _c in cards):
        return (AgyCard(NAME, NAME, eb.STALE),)           # amostra inteira velha: um só cartão neutro
    return tuple(AgyCard("%s %s" % (NAME, e.sample.window), "%s · %s" % (NAME, e.label), c) for e, c in cards)


class AgyUsage(eb.UsageWorker):
    """Mesmo ciclo e mesmas salvaguardas do Grok, com estado próprio (independente)."""
    THREAD = "echo-agy"
    LABEL = "consumo Antigravity: "

    def card(self) -> Tuple[AgyCard, ...]:
        return cards_of(self._sample, self.clock(), self.wall())

    def poll(self, stop: threading.Event) -> None:
        try:
            self._sample = parse(eb.fetch(self.path, stop, self.timeout), self.clock(), self.wall())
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


STAGGER_S = 5.0     # defasagem entre as primeiras consultas dos provedores (sem scheduler: só um atraso inicial)


class Usages:
    """Grok, Antigravity e Codex (todos opcionais), cada um com seu worker e seu estado. `card` devolve o que o quadro usa:
    só o cartão do Grok quando nem o Antigravity nem o Codex estão ligados (comportamento do CP 013), senão um UsageSet.
    As primeiras consultas saem defasadas em STAGGER_S, na ordem Grok, Antigravity, Codex; depois cada uma segue a 120 s."""

    def __init__(self, grok: Optional[eb.UsageWorker], agy: Optional["AgyUsage"], codex=None, opencode=None):
        self.grok, self.agy, self.codex, self.opencode = grok, agy, codex, opencode

    def _workers(self):
        return [w for w in (self.grok, self.agy, self.codex, self.opencode) if w]

    def start(self) -> None:
        for i, w in enumerate(self._workers()):
            w.delay = i * STAGGER_S
            w.start()

    def stop(self) -> None:
        for w in self._workers():
            w.stop()

    def card(self):
        if self.agy is None and self.codex is None and self.opencode is None:
            return self.grok.card() if self.grok else None
        return UsageSet(self.grok.card() if self.grok else None, self.agy.card() if self.agy else (),
                        self.codex.card() if self.codex else (),
                        self.opencode.card() if self.opencode else ())
