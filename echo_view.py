"""Echo: modelo do quadro e os dois desenhos, estático e com Mascotinhos.

O quadro é desenhado em paisagem 1280x720 e girado no computador para 720x1280, como no Ombro.
Não conhece a tela USB nem a linha de comando. IDs nativos nunca são desenhados.
"""
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import echo_openbot as odb
import echo_usage_base as eb
from echo_draw import (AMBER, BG, CARD, DIM, GOLD, GRAY, GREEN, H, RED, W, WHITE, _fit, _font, _label, _Pen, _txt,
                       state_label, waiting_note)

try:
    from PIL import Image, ImageDraw
except ImportError:  # a prévia e a tela precisam do Pillow; o resto do Echo não
    Image = ImageDraw = None


# ---------------------------------------------------------------- modelo do quadro
@dataclass(frozen=True)
class Member:
    name: str
    lead: bool
    state: Optional[str]          # "WAITING", "WORKING", "UNKNOWN" ou None (fonte indisponível: sem estado)
    homonym: Optional[Tuple[int, int]] = None   # (posição, total) entre membros de mesmo nome


@dataclass(frozen=True)
class View:
    channel: str
    members: Tuple[Member, ...]
    banner: Optional[str] = None  # texto de alerta (fonte indisponível, encerrado...)
    providers: Tuple[str, ...] = ()                    # provedores em uso (sem repetição), para o rodapé; só nomes
    links: Tuple[Tuple[int, int, bool], ...] = ()      # (membro origem, membro destino, direção comprovada) com evidência
    tag: Optional[str] = None                          # rótulo de fixture na prévia (nunca em execução operacional)
    links_off: bool = False                            # associações indisponíveis (só a faixa avisa)
    usage: Optional[eb.Card] = None                    # franquia do Grok (só no serviço, com a consulta ligada)
    agy: Tuple[eb.ProviderCard, ...] = ()              # franquia do Antigravity: 1 cartão neutro ou 1 por janela (até 2)
    system: Optional[Tuple[Optional[int], Optional[int]]] = None   # (CPU, RAM) em %; métrica None = indisponível; sem coletor = None


PROVIDER_NAMES = {"claude": "Claude", "codex": "Codex", "opencode": "OpenCode", "grok": "Grok",
                  "gemini/antigravity": "Gemini/Antigravity"}


def provider_labels(values) -> Tuple[str, ...]:
    """Nomes de exibição dos provedores conhecidos, sem repetição e em ordem estável; desconhecidos não geram rótulo."""
    return tuple(sorted({PROVIDER_NAMES[v] for v in values if v in PROVIDER_NAMES}))


# Nomes compactos de apresentação (CP 011): correspondência EXATA com o nome cadastrado; só exibição, sem alias dinâmico.
# Qualquer outro nome segue como está. O mapeamento vem ANTES da detecção de homônimos (colisões ganham o sufixo i/n).
DISPLAY_NAMES = {"Engineering Maestro": "Maestro", "Senior Developer / Builder": "Builder",
                 "Senior Code Reviewer": "Reviewer", "Research & Benchmark Engineer": "Research",
                 "Knowledge Manager": "Knowledge", "Visual Designer": "Designer"}


def display_name(name: str) -> str:
    """Único ponto de resolução do nome exibido (órbita, rótulo e faixa de associações)."""
    return DISPLAY_NAMES.get(name, name)


def build_view(channel: str, lead_id: Optional[str], members: List[tuple], working: Optional[Dict[str, str]],
               banner: Optional[str] = None, links: tuple = (), providers: Optional[Tuple[str, ...]] = None,
               tag: Optional[str] = None, links_off: bool = False, usage=None, waiting=()) -> View:
    """members: (agent_id, nome, ...) da composição; working: agent_id -> provedor efetivo (None = sem atividade válida).
    links: (id origem, id destino, direcional) com evidência real; providers: já normalizados (senão vêm de `working`)."""
    names = [display_name(m[1]) for m in members]
    seen: Dict[str, int] = {}
    out = []
    for m in members:
        shown = names[len(out)]
        seen[shown] = seen.get(shown, 0) + 1
        dup = (seen[shown], names.count(shown)) if names.count(shown) > 1 else None
        state = None if working is None or banner else (
            odb.WAITING if m[0] in waiting else odb.WORKING if m[0] in working else odb.UNKNOWN)
        out.append(Member(shown, m[0] == lead_id, state, dup))
    if banner or working is None:
        providers = ()
    elif providers is None:
        providers = provider_labels(working.values())
    agy: Tuple[eb.ProviderCard, ...] = ()
    swap = set()                       # rótulos genéricos substituídos pelos cartões dedicados (um slot por entrada)
    if isinstance(usage, eb.UsageSet):                # Grok, Antigravity e/ou Codex ligados
        if usage.agy:
            swap.add(PROVIDER_NAMES["gemini/antigravity"])
        if usage.codex:
            swap.add(PROVIDER_NAMES["codex"])
        if usage.opencode:
            swap.add(PROVIDER_NAMES["opencode"])
        usage, agy = usage.grok, usage.agy + usage.codex + usage.opencode
    if banner or working is None:
        usage, agy = None, ()
    else:
        if usage is not None:          # com a consulta ligada o cartão Grok existe mesmo sem agente Grok trabalhando
            providers = tuple(sorted(set(providers) | {PROVIDER_NAMES["grok"]}))
        if agy:                        # os cartões dedicados substituem o rótulo genérico do provedor
            providers = tuple(sorted((set(providers) - swap) | {c.slot for c in agy}))
    index = {m[0]: i for i, m in enumerate(members)}
    seen_links = []
    for src, dst, directed in links:                  # só vínculos entre membros distintos e conhecidos, sem repetição
        if banner or src == dst or src not in index or dst not in index:
            continue
        a, b = (index[src], index[dst]) if directed else sorted((index[src], index[dst]))
        if (a, b, bool(directed)) not in seen_links:
            seen_links.append((a, b, bool(directed)))
    return View(channel, tuple(out), banner, tuple(providers or ()), tuple(seen_links), tag, links_off and not banner,
                usage, agy)


# ---------------------------------------------------------------- desenho
GRID_PANEL = (26, 31, 40)              # barra do canal sobre o fundo da grade


def _state(draw, x_right: int, y: int, size: int, state: Optional[str]) -> None:
    font = _font(size)
    label = _txt(state_label(state))
    colour = AMBER if state == odb.WAITING else GREEN if state == odb.WORKING else GRAY if state else DIM
    width = int(draw.textlength(label, font=font))
    draw.text((x_right - width, y), label, font=font, fill=colour)
    r = size // 3
    cx, cy = x_right - width - 2 * r, y + size // 2
    if state:
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=colour)
    else:
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=DIM, width=2)


def _canvas(view: View, unified: bool):
    """Fundo e cabeçalho; devolve (imagem, caneta). `unified` = o topo com CPU e RAM, o mesmo da órbita (CP 029)."""
    img = Image.new("RGB", (W, H), BG)
    d = _Pen(ImageDraw.Draw(img))
    if unified:
        import echo_orbit
        echo_orbit.paint_top(d, view, 40, GRID_PANEL)
        return img, d
    working = sum(1 for m in view.members if m.state == odb.WORKING)
    d.text((40, 22), _fit(d, view.channel, _font(52), 760), font=_font(52), fill=WHITE)
    d.text((W - 40 - int(d.textlength("Echo · Mission Control", font=_font(22))), 24), "Echo · Mission Control",
           font=_font(22), fill=GRAY)
    summary = "%d membros" % len(view.members) + ("" if view.banner else " · %d WORKING" % working)
    if waiting_note(view.members):
        summary = waiting_note(view.members) + " · " + summary
    d.text((W - 40 - int(d.textlength(summary, font=_font(26))), 58), summary, font=_font(26), fill=GRAY)
    return img, d


def render_view(view: View):
    """Quadro 1280x720 (paisagem, antes da rotação para o painel nativo)."""
    img, d = _canvas(view, view.system is not None)      # sem coletor (prévia, modo direto): cabeçalho de sempre
    top = 112
    if view.banner:
        d.rectangle((0, top, W, top + 52), fill=RED)
        d.text((40, top + 10), _fit(d, view.banner, _font(28), W - 80), font=_font(28), fill=WHITE)
        top += 68
    lead = next((m for m in view.members if m.lead), None)
    if lead:
        d.rounded_rectangle((40, top, W - 40, top + 112), radius=14, fill=CARD, outline=GOLD if not view.banner else DIM, width=4)
        d.text((64, top + 10), "LÍDER", font=_font(20), fill=GOLD if not view.banner else DIM)
        d.text((64, top + 40), _label(lead, d, _font(46), 820), font=_font(46), fill=WHITE if not view.banner else GRAY)
        _state(d, W - 72, top + 36, 40, lead.state)
        top += 132
    rest = [m for m in view.members if not m.lead]
    n = len(rest)
    if n:
        cols = 1 if n <= 6 else 2 if n <= 14 else 3 if n <= 24 else 4
        per_col = math.ceil(n / cols)
        row_h = max(20, min(72, (H - 24 - top) // per_col))
        col_w = (W - 80 - 16 * (cols - 1)) // cols
        for i, m in enumerate(rest):
            col, row = divmod(i, per_col)
            x, y = 40 + col * (col_w + 16), top + row * row_h
            d.rounded_rectangle((x, y, x + col_w, y + row_h - 8), radius=10, fill=CARD)
            name_size, state_size = max(12, int(row_h * 0.42)), max(11, int(row_h * 0.34))
            state_width = int(d.textlength(state_label(m.state), font=_font(state_size))) + 2 * (state_size // 3) + 40
            colour = WHITE if not view.banner else GRAY
            d.text((x + 18, y + (row_h - 8 - name_size) // 2),
                   _label(m, d, _font(name_size), col_w - state_width - 18), font=_font(name_size), fill=colour)
            _state(d, x + col_w - 18, y + (row_h - 8 - state_size) // 2, state_size, m.state)
    return img


def _tile(img, d, box, member: Member, mascot, now: float, banner: bool, lead: bool = False) -> None:
    """Cartão de um membro: o mascote à esquerda (camada nativa em WORKING, estático em UNKNOWN) e nome + estado ao lado."""
    outline = (GOLD if not banner else DIM) if lead else None
    d.rounded_rectangle((box.x, box.y, box.x + box.w, box.y + box.h), radius=14, fill=CARD, outline=outline,
                        width=4 if lead else 0)
    mw, mh = mascot.size
    layer = mascot.layer(now)
    img.paste(layer, (box.x + 12, box.y + (box.h - mh) // 2), layer)
    tx = box.x + 12 + mw + 16
    tw = box.x + box.w - 14 - tx
    name_size = max(12, min(44 if lead else 30, int(box.h * (0.22 if lead else 0.17))))
    state_size = max(11, int(name_size * (0.9 if lead else 0.8)))
    y0 = box.y + box.h // 2 - name_size - (6 if lead else 2)
    if lead:
        d.text((tx, box.y + 12), "LÍDER", font=_font(20), fill=GOLD if not banner else DIM)
    d.text((tx, y0), _label(member, d, _font(name_size), tw), font=_font(name_size), fill=WHITE if not banner else GRAY)
    label_w = int(d.textlength(state_label(member.state), font=_font(state_size)))
    _state(d, tx + label_w + 3 * (state_size // 3), y0 + name_size + 10, state_size, member.state)   # alinhado à esquerda


def render_mascot_view(view: View, mascots: List, geom, now: float):
    """Quadro 1280x720 com um Mascotinho por membro (mesma ordem de `view.members`) em `now` (relógio monotônico).
    Composição orbital (echo_orbit) quando couber; senão a grade legível, sem omitir ninguém."""
    if geom.layout == "orbit":
        import echo_orbit
        return echo_orbit.render(view, mascots, geom, now)
    img, d = _canvas(view, True)
    if view.banner:   # faixa reservada (a geometria já a considera): os mascotes não mudam de lugar
        d.rectangle((0, 100, W, 142), fill=RED)
        d.text((40, 106), _fit(d, view.banner, _font(26), W - 80), font=_font(26), fill=WHITE)
    rest = iter(geom.tiles)
    for member, mascot in zip(view.members, mascots):
        _tile(img, d, geom.lead if member.lead else next(rest), member, mascot, now, bool(view.banner), member.lead)
    return img


def to_native(img, flip: bool = False):
    """Paisagem 1280x720 -> 720x1280 do painel, pela convenção do Ombro (ROTATE_270; ROTATE_90 com --flip)."""
    transpose = getattr(Image, "Transpose", Image)
    return img.transpose(transpose.ROTATE_90 if flip else transpose.ROTATE_270)
