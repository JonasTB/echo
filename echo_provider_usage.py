"""Echo CP 015: painel Provider Usage (166 px fixos), um cartão por provedor, só desenho.

Não coleta nada: recebe o que `echo_demo.build_view` já entrega (nomes em uso, cartão do Grok, cartões de Antigravity e
Codex por janela) e os junta POR PROVEDOR: anel externo = janela mais curta (5H), anel interno = semanal (7D), um só
anel quando só há uma janela; com três (OpenCode Go), o mensal é o anel mais interno. Cada anel tem a cor da própria franquia restante. Nada é inventado: janela, percentual e
reset aparecem só se vieram da coleta; janela vencida mostra "—" e "desatualizado", nunca o percentual antigo.

O painel inteiro só muda quando os cartões mudam (o reset anda a cada minuto), então é desenhado uma vez e colado por
quadro: a 15 FPS o custo é uma colagem.
"""
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

import echo_demo as ed
import echo_mascots as em

BG, PANEL, PANEL_EDGE, CARD, CARD_EDGE = (9, 11, 18), (15, 16, 24), (34, 38, 52), (22, 26, 35), (32, 37, 50)
WHITE, WINDOW, GROUP, RESET, MUTED = (250, 250, 252), (178, 185, 200), (170, 177, 194), (202, 210, 226), (158, 164, 180)
STALE_TEXT, UNAVAIL_TEXT = (224, 188, 96), (158, 166, 184)
TRACK, STALE_RING, UNAVAIL_RING = (40, 46, 60), (158, 138, 86), (62, 68, 84)
SS = 4
_resample = getattr(Image, "Resampling", Image).LANCZOS

LABELS = {"5h": "5H", "semanal": "7D", "mensal": "MÊS"}           # exatamente as janelas que a coleta informa
MIXED_GROUPS = "grupos distintos"
TITLE = "PROVIDER USAGE · FRANQUIA RESTANTE"


@dataclass(frozen=True)
class Window:
    label: str                       # "5H", "7D" ou "MÊS"
    percent: Optional[int]           # franquia restante; None = vencida (nunca mostra o valor antigo)
    countdown: str = ""              # "1h 22min", "6d"; vazio sem reset informado


@dataclass(frozen=True)
class ProviderCard:
    name: str
    group: str = ""                  # grupo de modelos (só Antigravity); MIXED_GROUPS se as janelas vêm de grupos diferentes
    windows: Tuple[Window, ...] = () # curta primeiro; vazio = sem dado ou tudo vencido
    state: str = "unavailable"       # "ok" (alguma janela vigente), "stale" ou "unavailable"


# ---------------------------------------------------------------- do quadro aos cartões
def _label(window: str) -> str:
    return LABELS.get(window, window.upper()[:4])


def _from_entries(name: str, entries) -> ProviderCard:
    """Cartões por janela do mesmo provedor (Antigravity ou Codex) -> um cartão."""
    if len(entries) == 1 and entries[0].slot == name:            # neutro: sem janelas válidas ou amostra inteira velha
        return ProviderCard(name, state=entries[0].card.state)
    windows, groups = [], set()
    for e in entries:
        window = e.slot[len(name) + 1:]
        prefix = name + " · "
        groups.add(e.title[len(prefix):] if e.title.startswith(prefix) else "")
        ok = e.card.state == "ok"
        windows.append((window, Window(_label(window), e.card.percent if ok else None, e.card.countdown if ok else "")))
    order = {w: i for i, w in enumerate(LABELS)}
    windows.sort(key=lambda t: order.get(t[0], len(order)))
    group = MIXED_GROUPS if len(groups) > 1 else next(iter(groups), "")
    shown = tuple(w for _, w in windows)
    return ProviderCard(name, group, shown, "ok" if any(w.percent is not None for w in shown) else "stale")


def _from_card(name: str, card) -> ProviderCard:
    if card.state != "ok":
        return ProviderCard(name, state=card.state)
    return ProviderCard(name, "", (Window(_label(card.window), card.percent, card.countdown),), "ok")


def cards_for(view) -> Tuple[ProviderCard, ...]:
    """Um cartão por provedor, na ordem de `view.providers`; provedor sem coleta: indisponível (sem número algum)."""
    by_name: Dict[str, list] = {}
    for e in view.agy:
        by_name.setdefault(e.title.split(" · ")[0], []).append(e)
    owner = {e.slot: name for name, es in by_name.items() for e in es}
    out, seen = [], set()
    for slot in view.providers:
        name = owner.get(slot, slot)
        if name in seen:
            continue
        seen.add(name)
        if name in by_name:
            out.append(_from_entries(name, by_name[name]))
        elif name == "Grok" and view.usage is not None:
            out.append(_from_card(name, view.usage))
        else:
            out.append(ProviderCard(name))
    return tuple(out)


# ---------------------------------------------------------------- anéis
def _arc(d, cx: float, cy: float, radius: float, stroke: float, percent: Optional[int], color, track, dashed: bool = False):
    """Trilha + arco da franquia restante (a partir do topo, sentido horário) com pontas arredondadas; ou tracejado neutro."""
    box = (cx - radius, cy - radius, cx + radius, cy + radius)
    width = int(round(stroke))
    if dashed:
        for deg in range(0, 360, 22):
            d.arc(box, start=deg, end=deg + 11, fill=track, width=width)
        return
    d.ellipse(box, outline=track, width=width)
    pct = max(0.0, min(100.0, float(percent or 0)))
    if pct <= 0.0:
        return
    if pct >= 99.9:
        d.ellipse(box, outline=color, width=width)
        return
    start, end = -90.0, -90.0 + 360.0 * pct / 100.0
    d.arc(box, start=start, end=end, fill=color, width=width)
    mid, cap = radius - stroke / 2.0, stroke / 2.0
    for ang in (start, end):
        px, py = cx + mid * math.cos(math.radians(ang)), cy + mid * math.sin(math.radians(ang))
        d.ellipse((px - cap, py - cap, px + cap, py + cap), fill=color)


def _tint(color) -> tuple:
    return tuple(int(CARD[i] * 0.88 + color[i] * 0.12) for i in range(3))


@lru_cache(maxsize=64)
def _rings(size: int, percents: Tuple[Optional[int], ...], state: str):
    """Indicador circular (RGBA): 0 janelas = tracejado neutro/âmbar; 1 = anel único; 2 ou 3 = do externo (mais curta) ao interno."""
    S = size * SS
    tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    c = S / 2.0
    if not percents:
        ring = STALE_RING if state == "stale" else UNAVAIL_RING
        r = S * 0.44
        stroke = max(5.0, S * 0.088)
        d.ellipse((c - (r - stroke * 1.45),) * 2 + (c + (r - stroke * 1.45),) * 2, fill=(26, 30, 42, 255))
        _arc(d, c, c, r, stroke, 0, ring, ring, dashed=True)
        return tile.resize((size, size), _resample)
    if len(percents) == 1:
        r, stroke = S * 0.39, max(5.5, S * 0.095)
        radii = [r]
        disc = r - stroke * 1.45
    elif len(percents) == 3:                                   # CP 014-C: 5H, 7D e MÊS (mesma regra, traço mais fino)
        r, stroke = S * 0.46, max(4.0, S * 0.068)
        radii = [r - i * stroke * 1.45 for i in range(3)]
        disc = max(4.0, radii[2] - stroke * 1.32)
    else:
        r, stroke = S * 0.46, max(5.0, S * 0.088)
        radii = [r, r - stroke - stroke * 0.62]
        disc = max(4.0, radii[1] - stroke * 1.32)
    live = [p for p in percents if p is not None]
    tint = ed.usage_color(live[-1]) if live else STALE_RING
    d.ellipse((c - disc, c - disc, c + disc, c + disc), fill=_tint(tint) + (255,))
    for radius, percent in zip(radii, percents):
        if percent is None:                                    # vencida: sem valor antigo, só o tracejado âmbar
            _arc(d, c, c, radius, stroke, 0, STALE_RING, STALE_RING, dashed=True)
        else:
            _arc(d, c, c, radius, stroke, percent, ed.usage_color(percent), TRACK)
    return tile.resize((size, size), _resample)


# ---------------------------------------------------------------- texto
def short_countdown(text: str) -> str:
    """'3h 12min' -> '3h12m', '12min' -> '12m'; '2d 4h' e '<1min' ficam legíveis do mesmo jeito."""
    return re.sub(r"(h) (\d+m)", r"\1\2", text.replace("min", "m"))


def _reset_options(card: ProviderCard) -> List[str]:
    """Linha de renovação, do texto mais completo ao mais curto; só o que veio da coleta."""
    if card.state == "unavailable":
        return ["indisponível"]
    if card.state == "stale":
        return ["desatualizado", "desat."]
    wins = card.windows
    if len(wins) == 1:
        w = wins[0]
        return ["reset %s" % short_countdown(w.countdown), short_countdown(w.countdown)] if w.countdown else []

    def parts(short: bool):
        out = []
        for w in wins:
            if w.percent is None:
                out.append("%s %s" % (w.label, "desat." if short else "desatualizado"))
            elif w.countdown:
                out.append("%s %s" % (w.label, short_countdown(w.countdown)))
        return " · ".join(out)
    options = [parts(False), parts(True)]
    if len(wins) == 3:                      # cartão estreito: só os tempos, na ordem das linhas (5H, 7D, MÊS)
        options.append(" · ".join(short_countdown(w.countdown).replace(" ", "") or "—" for w in wins))
    return [t for t in options if t]


def _fit_option(d, options: List[str], font, width: int) -> str:
    for t in options:
        if d.textlength(t, font=font) <= width:
            return t
    return ed._fit(d, options[-1], font, width) if options else ""


SIZES = {"large": dict(title=19, group=13, win=17, pct=36, ring=76), "small": dict(title=16, group=12, win=15, pct=31, ring=70)}
RESET_PT = 16
THREE = dict(win=14, pct=26)                         # fontes quando o provedor tem três janelas


def _draw_card(panel, d, box, card: ProviderCard, n: int) -> None:
    x, y, w, h = box
    d.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=12, fill=CARD, outline=CARD_EDGE, width=1)
    if h < 100:                                      # só no caminho de contingência (mais de 5 provedores)
        return _draw_chip(d, box, card)
    sz = SIZES["large" if n <= 4 else "small"]
    pad, live = 10, card.state == "ok"
    f_title, f_group, f_win, f_pct, f_reset = (ed._font_bold(sz["title"]), ed._font(sz["group"]), ed._font_bold(sz["win"]),
                                                ed._font_bold(sz["pct"]), ed._font(RESET_PT))
    base = y + 8 + round(sz["title"] * 0.86)
    group_w = 0
    if live and card.group:
        title_w = int(d.textlength(card.name, font=f_title))
        text = ed._fit(d, card.group, f_group, max(int(w * 0.3), w - 2 * pad - title_w - 10))
        group_w = int(d.textlength(text, font=f_group))
        d.text((x + w - pad - group_w, base), text, font=f_group, fill=GROUP, anchor="ls")
    d.text((x + pad, base), ed._fit(d, card.name, f_title, w - 2 * pad - (group_w + 8 if group_w else 0)), font=f_title,
           fill=WHITE if live else MUTED, anchor="ls")
    top, bottom = y + 8 + sz["title"] + 4, y + h - 26
    body = bottom - top
    ring_size = min(sz["ring"], body)
    ring = _rings(ring_size, tuple(wi.percent for wi in card.windows), card.state)
    rx = x + pad
    panel.paste(ring, (rx, top + (body - ring_size) // 2), ring)
    left, right = rx + ring_size + 8, x + w - pad
    if not card.windows:                             # sem dado ou tudo vencido: só um traço neutro
        d.text(((left + right) // 2, top + body // 2 + round(sz["pct"] * 0.36)), "—", font=f_pct,
               fill=STALE_TEXT if card.state == "stale" else MUTED, anchor="ms")
    else:
        if len(card.windows) == 3:                   # três linhas no mesmo corpo: percentual menor, sem sobrepor
            f_win, f_pct = ed._font_bold(THREE["win"]), ed._font_bold(THREE["pct"])
            sz = dict(sz, pct=THREE["pct"])
        shown = [wi.label for wi in card.windows]
        texts = ["%d%%" % wi.percent if wi.percent is not None else "—" for wi in card.windows]
        pct_w = max(int(d.textlength(t, font=f_pct)) for t in texts)
        win_w = max(int(d.textlength(t, font=f_win)) for t in shown)
        win_x = max(left, right - pct_w - 9 - win_w)
        row = body / len(card.windows)
        for i, (wi, text) in enumerate(zip(card.windows, texts)):
            baseline = top + int(row * i + row / 2) + round(sz["pct"] * 0.36)
            d.text((win_x, baseline), wi.label, font=f_win, fill=WINDOW if wi.percent is not None else MUTED, anchor="ls")
            d.text((right, baseline), text, font=f_pct, fill=WHITE if wi.percent is not None else STALE_TEXT, anchor="rs")
    line = _fit_option(d, _reset_options(card), f_reset, w - 2 * pad)
    if line:
        colour = STALE_TEXT if card.state == "stale" or any(wi.percent is None for wi in card.windows) \
            else UNAVAIL_TEXT if card.state == "unavailable" else RESET
        d.text((right, y + h - 10), line, font=f_reset, fill=colour, anchor="rs")


def _draw_chip(d, box, card: ProviderCard) -> None:
    """Contingência: nome e situação em uma linha (nunca é o caso com os cinco provedores conhecidos)."""
    x, y, w, h = box
    font = ed._font_bold(15)
    if card.state == "ok":
        value = "/".join("%d%%" % wi.percent if wi.percent is not None else "—" for wi in card.windows)
    else:
        value = "—"
    vw = int(d.textlength(value, font=ed._font(15)))
    d.text((x + 10, y + h // 2), ed._fit(d, card.name, font, w - 28 - vw), font=font, fill=WHITE, anchor="lm")
    d.text((x + w - 10, y + h // 2), value, font=ed._font(15), fill=MUTED if card.state != "ok" else RESET, anchor="rm")


@lru_cache(maxsize=8)
def _panel(cards: Tuple[ProviderCard, ...], message: str):
    """Contêiner completo (fundo, título e cartões) do tamanho de `em.FOOTER`. Desenhado em coordenadas do quadro (para que
    os textos tenham a posição final) e recortado; o recorte é o que fica no cache."""
    box = em.FOOTER
    canvas = Image.new("RGB", (em.W, em.H), BG)
    d = ed._Pen(ImageDraw.Draw(canvas))
    d.rounded_rectangle((box.x, box.y, box.x + box.w - 1, box.y + box.h - 1), radius=14, fill=PANEL, outline=PANEL_EDGE, width=1)
    d.text((box.x + 12, box.y + 7), TITLE, font=ed._font(12), fill=MUTED)
    if message or not cards:
        d.text((box.x + 16, box.y + 52), message or "Nenhum provedor em uso no momento", font=ed._font(16), fill=UNAVAIL_TEXT)
    else:
        for card, b in zip(cards, em.provider_slots(len(cards), box)):
            _draw_card(canvas, d, (b.x, b.y, b.w, b.h), card, len(cards))
    return canvas.crop((box.x, box.y, box.x + box.w, box.y + box.h))


def paint(img, view, box=None) -> None:
    """Cola o painel Provider Usage no quadro (a altura do contêiner nunca muda)."""
    box = box or em.FOOTER
    message = "Provedores indisponíveis: fonte indisponível" if view.banner else ""
    panel = _panel(() if message else cards_for(view), message)
    img.paste(panel, (box.x, box.y))
