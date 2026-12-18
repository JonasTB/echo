"""Echo: demonstração terminal do Mission Control (prévia PNG e tela USB TURZX 5,2").

Dois modos, exclusivos:
  --preview ARQ.png   desenha um quadro de FIXTURE sintética (sem USB, sem SQLite) e grava o PNG.
  --usb               composição lida uma vez do OpenBot e atividade periódica de um canal, enviada à tela.

A tela USB usa o driver do Ombro (MIT, ver THIRD_PARTY_NOTICES.md) carregado por caminho explícito, sem copiar nem alterar
o repositório dele: os três arquivos usados (tur_usb, usb_direto, logging_config) têm SHA-256 pinado, são lidos uma vez,
conferidos e executados a partir desses mesmos bytes. Só se usa procurar, problema_nos_descritores, TransporteUsb e
TelaTurUsb; nada de GerenteDeTelas, tela legada, brilho, reinício ou firmware.

O quadro é desenhado em paisagem 1280x720 e girado no computador para 720x1280, como no Ombro. Quadro só quando muda.
Indisponibilidade nunca vira IDLE nem deixa o quadro antigo parecer atual. IDs nativos nunca são impressos nem desenhados.
"""
import argparse
import hashlib
import math
import sys
import time
import types
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import echo_agy_usage as ea
import echo_grok_usage as eg
import echo_mascots as em
import echo_observer as eo

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # a prévia e a tela precisam do Pillow; o resto do Echo não
    Image = ImageDraw = ImageFont = None

W, H = 1280, 720
OMBRO_COMMIT = "f48d6a44bbb059930d7a136ab64c4a6363cdff53"
OMBRO_PINS = {   # SHA-256 dos arquivos do Ombro nessa referência
    "logging_config.py": "3c04b58a88b6abfc5d830636db276176284eea5e32e94d18baaa3d3317080638",
    "usb_direto.py": "0b8f43fa6969e2d1e51be2bc7409dad362af26894ea4393379060ccd74fd16ee",
    "tur_usb.py": "3638a709b49e2f8a8c402e5396f0fcad04aa3bdd3712ecf5240d8729bd099567",
}
DEFAULT_INTERVAL_S = 1.0      # cadência inicial PROPOSTA (precisa de aprovação para uso real)
MIN_INTERVAL_S = 0.5
BACKOFF_MAX_S = 5.0

BG, CARD, GOLD = (14, 17, 22), (28, 33, 41), (255, 196, 0)
GREEN, GRAY, RED, WHITE, DIM = (46, 204, 113), (140, 148, 158), (200, 50, 50), (235, 238, 242), (96, 104, 114)


# ---------------------------------------------------------------- modelo do quadro
@dataclass(frozen=True)
class Member:
    name: str
    lead: bool
    state: Optional[str]          # "WORKING", "UNKNOWN" ou None (fonte indisponível: sem estado)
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
    usage: Optional[eg.Card] = None                    # franquia do Grok (só no serviço, com a consulta ligada)
    agy: Tuple[ea.AgyCard, ...] = ()                   # franquia do Antigravity: 1 cartão neutro ou 1 por janela (até 2)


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
               tag: Optional[str] = None, links_off: bool = False, usage=None) -> View:
    """members: (agent_id, nome, ...) da composição; working: agent_id -> provedor efetivo (None = sem atividade válida).
    links: (id origem, id destino, direcional) com evidência real; providers: já normalizados (senão vêm de `working`)."""
    names = [display_name(m[1]) for m in members]
    seen: Dict[str, int] = {}
    out = []
    for m in members:
        shown = names[len(out)]
        seen[shown] = seen.get(shown, 0) + 1
        dup = (seen[shown], names.count(shown)) if names.count(shown) > 1 else None
        state = None if working is None or banner else (eo.WORKING if m[0] in working else eo.UNKNOWN)
        out.append(Member(shown, m[0] == lead_id, state, dup))
    if banner or working is None:
        providers = ()
    elif providers is None:
        providers = provider_labels(working.values())
    agy: Tuple[ea.AgyCard, ...] = ()
    swap = set()                       # rótulos genéricos substituídos pelos cartões dedicados (um slot por entrada)
    if isinstance(usage, ea.UsageSet):                # Grok, Antigravity e/ou Codex ligados
        if usage.agy:
            swap.add(PROVIDER_NAMES["gemini/antigravity"])
        if usage.codex:
            swap.add(PROVIDER_NAMES["codex"])
        usage, agy = usage.grok, usage.agy + usage.codex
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


def fixture_view(kind: str = "normal") -> View:
    """Quadro SINTÉTICO: homônimos, líder, WORKING e UNKNOWN. `links` mostra ligações ILUSTRATIVAS (não são dados)."""
    members = [("m1", "Maestro"), ("m2", "Builder"), ("m3", "Reviewer"), ("m4", "Research"), ("m5", "Maestro"), ("m6", "Knowledge")]
    working = {"m1": "codex", "m3": "claude"}
    if kind == "unavailable":
        return build_view("Echo", "m1", members, None, "FONTE INDISPONÍVEL: dados anteriores ocultados", tag="FIXTURE")
    if kind == "links":
        return build_view("Echo", "m1", members, working, links=(("m1", "m3", True), ("m1", "m2", False)),
                          tag="FIXTURE · LIGAÇÕES ILUSTRATIVAS")
    return build_view("Echo", "m1", members, working, tag="FIXTURE")


def view_key(view: View):
    return (view.channel, view.banner, view.providers, view.links, view.links_off,
            tuple((m.name, m.lead, m.state, m.homonym) for m in view.members))


# ---------------------------------------------------------------- desenho
_SYSTEM_FONTS = ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc",
                 "/Library/Fonts/Arial.ttf")      # com acentos; a fonte embutida do Pillow não tem Í, ô nem —
_font_path: Optional[str] = None
for _candidate in _SYSTEM_FONTS:
    if Image is not None and Path(_candidate).is_file():
        try:
            ImageFont.truetype(_candidate, 12)
            _font_path = _candidate
            break
        except OSError:
            pass


@lru_cache(maxsize=64)
def _font(size: int):          # em cache: a 15 FPS, recarregar o arquivo da fonte a cada texto custaria ~2 ms por quadro
    if _font_path:
        return ImageFont.truetype(_font_path, size)
    try:
        return ImageFont.load_default(size)
    except TypeError:  # Pillow antigo: só a fonte bitmap
        return ImageFont.load_default()


_BOLD_FONTS = ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf")


@lru_cache(maxsize=64)
def _font_bold(size: int):
    """Negrito do sistema quando existe; senão a fonte comum (nada de caixas de glifo ausente)."""
    for candidate in _BOLD_FONTS:
        if Image is not None and Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                pass
    return _font(size)


def _txt(text: str) -> str:
    """Sem fonte do sistema, a embutida não desenha acentos: cai para ASCII (nunca caixas de glifo ausente)."""
    if _font_path:
        return text
    plain = unicodedata.normalize("NFKD", text.replace("—", "-").replace("·", "-").replace("↔", "<->").replace("→", "->"))
    return "".join(c for c in plain if not unicodedata.combining(c)).encode("ascii", "replace").decode()


def _fit(draw, text: str, font, width: int) -> str:
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "...", font=font) > width:
        text = text[:-1]
    return text + "..."


def _state(draw, x_right: int, y: int, size: int, state: Optional[str]) -> None:
    font = _font(size)
    label = state or "—"
    colour = GREEN if state == eo.WORKING else GRAY if state else DIM
    width = int(draw.textlength(label, font=font))
    draw.text((x_right - width, y), label, font=font, fill=colour)
    r = size // 3
    cx, cy = x_right - width - 2 * r, y + size // 2
    if state:
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=colour)
    else:
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=DIM, width=2)


def _label(m: Member, draw=None, font=None, width: int = 0) -> str:
    """Nome com a marca de homônimo; se não couber, o nome encolhe e a marca curta (i/n) fica sempre visível."""
    if not m.homonym:
        return _fit(draw, m.name, font, width) if draw else m.name
    full = "%s · homônimo %d/%d" % (m.name, *m.homonym)
    if draw is None or draw.textlength(full, font=font) <= width:
        return full
    tail = " (%d/%d)" % m.homonym
    return _fit(draw, m.name, font, width - int(draw.textlength(tail, font=font))) + tail


class _Pen:
    """Caneta que passa todo texto por _txt (acentos só com fonte que os tenha); sem ciclo de referência, para o quadro
    ser liberado na hora (a 15 FPS um ciclo acumularia centenas de MB até o coletor rodar)."""

    def __init__(self, draw):
        self._d = draw

    def text(self, xy, s, *a, **k):
        return self._d.text(xy, _txt(s), *a, **k)

    def textlength(self, s, *a, **k):
        return self._d.textlength(_txt(s), *a, **k)

    def __getattr__(self, name):
        return getattr(self._d, name)


def _canvas(view: View):
    """Fundo e cabeçalho comuns ao quadro estático e ao dos Mascotinhos; devolve (imagem, caneta)."""
    img = Image.new("RGB", (W, H), BG)
    d = _Pen(ImageDraw.Draw(img))
    working = sum(1 for m in view.members if m.state == eo.WORKING)
    d.text((40, 22), _fit(d, view.channel, _font(52), 760), font=_font(52), fill=WHITE)
    d.text((W - 40 - int(d.textlength("Echo · Mission Control", font=_font(22))), 24), "Echo · Mission Control",
           font=_font(22), fill=GRAY)
    summary = "%d membros" % len(view.members) + ("" if view.banner else " · %d WORKING" % working)
    d.text((W - 40 - int(d.textlength(summary, font=_font(26))), 58), summary, font=_font(26), fill=GRAY)
    return img, d


def render_view(view: View):
    """Quadro 1280x720 (paisagem, antes da rotação para o painel nativo)."""
    img, d = _canvas(view)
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
            state_width = int(d.textlength(m.state or "—", font=_font(state_size))) + 2 * (state_size // 3) + 40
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
    label_w = int(d.textlength(member.state or "—", font=_font(state_size)))
    _state(d, tx + label_w + 3 * (state_size // 3), y0 + name_size + 10, state_size, member.state)   # alinhado à esquerda


USAGE_RED = (248, 113, 113)       # franquia baixa: vermelho legível sobre o cartão, distinto do ALERT das falhas


def usage_color(percent: int):
    """Verde acima de 50, amarelo acima de 20 até 50, vermelho até 20."""
    import echo_orbit as eo_
    return eo_.GREEN if percent > 50 else eo_.GOLD_RING if percent > 20 else USAGE_RED


def _usage_bar(d, x: int, y: int, w: int, h: int, percent: int) -> None:
    import echo_orbit as eo_
    d.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=min(3, h // 2), fill=eo_.SOLID)
    if percent > 0:
        filled = max(4, round(w * percent / 100))
        d.rounded_rectangle((x, y, x + filled - 1, y + h - 1), radius=min(3, h // 2, filled // 2), fill=usage_color(percent))


def _usage_detail(d, card: eg.Card, font, width: int) -> str:
    """Janela e tempo até o reset no texto mais completo que cabe inteiro; vazio se nada couber (nunca corta)."""
    if card.countdown:
        options = ("%s · reset %s" % (card.window, card.countdown), "%s · %s" % (card.window, card.countdown), card.countdown)
    else:
        options = (card.window,)
    return next((t for t in options if d.textlength(t, font=font) <= width), "")


def draw_usage_card(img, box, mode: str, name: str, card: eg.Card) -> None:
    """Redesenha o cartão do provedor no retângulo que o rodapé já reservou (mesmo tamanho e fundo)."""
    import echo_orbit as eo_
    d = _Pen(ImageDraw.Draw(img))
    b = box
    d.rounded_rectangle((b.x, b.y, b.x + b.w - 1, b.y + b.h - 1), radius=8, fill=eo_.PANEL)
    ok = card.state == "ok"
    if mode == "wide":
        bold = _font_bold(18)
        value = "%d%%" % card.percent if ok else ""
        vw = int(d.textlength(value, font=bold))
        d.text((b.x + 14, b.y + 11), _fit(d, name, bold, b.w - 36 - vw), font=bold, fill=eo_.TEXT)
        if ok:
            d.text((b.x + b.w - 14 - vw, b.y + 11), value, font=bold, fill=usage_color(card.percent))
            _usage_bar(d, b.x + 14, b.y + 40, b.w - 28, 6, card.percent)
            d.text((b.x + 14, b.y + 52), _usage_detail(d, card, _font(13), b.w - 28), font=_font(13), fill=eo_.MUTED)
        else:
            label, colour = ("desatualizado", eo_.MUTED) if card.state == "stale" else ("consumo indisponível", eo_.FAINT)
            d.ellipse((b.x + 14, b.y + 44, b.x + 22, b.y + 52), outline=eo_.FAINT, width=1)
            d.text((b.x + 30, b.y + 39), label, font=_font(14), fill=colour)
        return
    size = 15 if b.h >= 39 else 13
    bold = _font_bold(size)
    if ok:
        value, font, colour = "%d%%" % card.percent, bold, usage_color(card.percent)
    else:
        value, font = ("desat.", _font(size)) if card.state == "stale" else ("—", _font(size))
        colour = eo_.MUTED if card.state == "stale" else eo_.FAINT
    vw = int(d.textlength(value, font=font))
    two_lines = ok and b.h >= 39                    # sem barra: nome centrado, como os demais cartões
    y = b.y + (8 if b.h >= 50 else 5) if two_lines else b.y + (b.h - size) // 2 - 1
    d.text((b.x + 12, y), _fit(d, name, bold, b.w - 36 - vw), font=bold, fill=eo_.TEXT)
    d.text((b.x + b.w - 12 - vw, y), value, font=font, fill=colour)
    if not two_lines:
        return
    if b.h >= 50:                                   # uma linha de cartões: barra e detalhe embaixo
        _usage_bar(d, b.x + 12, b.y + 31, b.w - 24, 4, card.percent)
        d.text((b.x + 12, b.y + 39), _usage_detail(d, card, _font(12), b.w - 24), font=_font(12), fill=eo_.MUTED)
    else:                                           # duas linhas de cartões: detalhe curto ao lado da barra
        small = _font(11)
        detail = _usage_detail(d, card, small, b.w - 24 - 8 - 56)
        tw = int(d.textlength(detail, font=small))
        bar_w = b.w - 24 - (tw + 8 if detail else 0)
        _usage_bar(d, b.x + 12, b.y + 29, bar_w, 4, card.percent)
        if detail:
            d.text((b.x + b.w - 12 - tw, b.y + 24), detail, font=small, fill=eo_.MUTED)


def render_mascot_view(view: View, mascots: List, geom, now: float):
    """Quadro 1280x720 com um Mascotinho por membro (mesma ordem de `view.members`) em `now` (relógio monotônico).
    Composição orbital (echo_orbit) quando couber; senão a grade legível, sem omitir ninguém."""
    if geom.layout == "orbit":
        import echo_orbit
        img = echo_orbit.render(view, mascots, geom, now)
        if (view.usage is not None or view.agy) and geom.footer and not view.banner:
            slots = em.provider_slots(len(view.providers), geom.footer)
            name = PROVIDER_NAMES["grok"]
            if view.usage is not None and name in view.providers:
                box, mode = slots[view.providers.index(name)]
                draw_usage_card(img, box, mode, name, view.usage)
            for entry in view.agy:
                if entry.slot in view.providers:
                    box, mode = slots[view.providers.index(entry.slot)]
                    draw_usage_card(img, box, mode, entry.title, entry.card)
        return img
    img, d = _canvas(view)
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


# ---------------------------------------------------------------- driver do Ombro (referência pinada)
class Refused(Exception):
    """Recusa segura: nada foi assumido."""


def load_ombro(directory: Path, pins: Optional[Dict[str, str]] = None) -> types.SimpleNamespace:
    """Lê uma vez os arquivos pinados do Ombro, confere o SHA-256 e executa esses mesmos bytes (sem sys.path, sem pycache)."""
    pins = OMBRO_PINS if pins is None else pins
    directory = Path(directory)
    sources = {}
    for name, digest in pins.items():
        f = directory / name
        if f.is_symlink() or not f.is_file():
            raise Refused("referência do Ombro incompleta")
        data = f.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise Refused("referência do Ombro diferente da pinada")
        sources[name[:-3]] = (str(f), data)
    loaded: List[str] = []
    try:
        for mod_name in ("logging_config", "usb_direto", "tur_usb"):
            if mod_name not in sources:
                continue
            path, data = sources[mod_name]
            module = types.ModuleType(mod_name)
            module.__file__ = path
            sys.modules[mod_name] = module
            loaded.append(mod_name)
            exec(compile(data, path, "exec"), module.__dict__)   # noqa: S102 - bytes já conferidos pelo hash
    except ImportError:
        for mod_name in loaded:
            sys.modules.pop(mod_name, None)
        raise Refused("dependência do driver ausente (Pillow)") from None
    tur = sys.modules["tur_usb"]
    return types.SimpleNamespace(procurar=tur.procurar, problema_nos_descritores=tur.problema_nos_descritores,
                                 TransporteUsb=tur.TransporteUsb, TelaTurUsb=tur.TelaTurUsb, problema=tur.problema)


def acquire_screen(ombro):
    """Exatamente uma TURZX 5,2" válida; zero, várias ou ocupada: recusa. Nunca derruba processo, reinicia ou muda brilho."""
    if ombro.problema():
        raise Refused("dependências USB ausentes (PyUSB, libusb ou PyCryptodome)")
    valid = [dev for dev in ombro.procurar() if ombro.problema_nos_descritores(dev) is None]
    if not valid:
        raise Refused("nenhuma TURZX 1cbe:0050 válida encontrada")
    if len(valid) > 1:
        raise Refused("mais de uma TURZX 1cbe:0050 válida: recusado")
    tela = ombro.TelaTurUsb(ombro.TransporteUsb(valid[0]))
    try:
        tela.abrir()          # em falha, o driver já libera o que abriu
    except Exception:  # noqa: BLE001 - ocupada, sem permissão ou sem resposta: recusa, sem insistir
        raise Refused("tela ocupada ou sem resposta: recusado (libere-a no Ombro e tente de novo)") from None
    return tela


def _send(tela, view: View, flip: bool) -> None:
    tela.enviar_imagem(to_native(render_view(view), flip))


def start(args, err, ombro=None):
    """Passos iniciais comuns (driver pinado, composição lida UMA vez, tela assumida). Devolve (código, None) se recusou,
    ou (None, (tela, cid, canal, líder, membros, ids, geração))."""
    cid = args.channel_id
    try:
        ombro = ombro or load_ombro(args.ombro_dir)
        gen0, (channel, lead, members) = eo._read_openbot(eo._roster_query(("id", cid)))
        ids = [m[0] for m in members]
        tela = acquire_screen(ombro)
    except Refused as e:
        print("recusado: %s." % e, file=err)
        return 6, None
    except PermissionError:
        print("recusado: caminho do banco do OpenBot sem os controles exigidos.", file=err)
        return 3, None
    except eo.SourceUnavailable as e:
        print("INDISPONÍVEL: fonte do OpenBot (%s); nada foi assumido." % e, file=err)
        return 4, None
    except eo.SourceError as e:
        print("erro: %s." % e, file=err)
        return 5, None
    return None, (tela, cid, channel, lead, members, ids, gen0)


def run_usb(args, err, ombro=None, sleep: Callable[[float], None] = time.sleep) -> int:
    """Uma composição, depois atividade periódica de um canal. Ctrl-C ou falha liberam a tela. Sem reconexão automática."""
    code, started = start(args, err, ombro)
    if started is None:
        return code
    tela, cid, channel, lead, members, ids, gen0 = started
    code, last, fails = 0, None, 0
    try:
        while True:
            banner = None
            try:
                gen, working = eo.read_channel_activity(cid, ids)
                if gen != gen0:
                    banner, working = "FONTE MUDOU: composição pode estar defasada; reinicie o Echo", None
                fails = 0
            except eo.SourceUnavailable:
                banner, working = "FONTE INDISPONÍVEL: dados anteriores ocultados", None
                fails += 1
            except PermissionError:
                print("recusado: caminho do banco do OpenBot sem os controles exigidos.", file=err)
                code = 3
                break
            except eo.SourceError as e:
                print("erro: %s." % e, file=err)
                code = 5
                break
            view = build_view(channel, lead, members, working, banner)
            if view_key(view) != last:           # quadro só quando mudou
                if last is not None and banner:
                    print("fonte indisponível ou alterada; quadro de aviso enviado.", file=err)
                _send(tela, view, args.flip)
                last = view_key(view)
            sleep(args.interval if not fails else min(BACKOFF_MAX_S, args.interval * 2 ** fails))
    except KeyboardInterrupt:
        code = 0
    except OSError:
        print("falha na tela USB: desconectada ou recusou o envio; reconecte e reinicie manualmente.", file=err)
        code = 7
    finally:
        try:   # o último quadro não pode parecer atual depois que o Echo sai
            if tela.aberta and code != 7:
                _send(tela, build_view(channel, lead, members, None, "ECHO ENCERRADO: dados não são atuais"), args.flip)
        except BaseException:  # noqa: BLE001 - arrumação; a liberação abaixo é o que importa
            pass
        tela.fechar()
    return code


# ---------------------------------------------------------------- CLI
def main(argv: Optional[List[str]] = None, out=None, err=None, ombro=None, sleep=time.sleep) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    p = argparse.ArgumentParser(prog="echo_demo", description="Demonstração do Mission Control do Echo.")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", type=Path, metavar="ARQ.png", help="grava um quadro de fixture sintética (sem USB nem SQLite)")
    mode.add_argument("--usb", action="store_true", help="envia o Mission Control de um canal à TURZX 5,2\" (posse explícita)")
    p.add_argument("--unavailable", action="store_true", help="(prévia) desenha o quadro de fonte indisponível")
    p.add_argument("--links", action="store_true",
                   help="(prévia com --mascots) mostra ligações ILUSTRATIVAS entre agentes; não são dados reais")
    p.add_argument("--channel-id", help="ID estável do canal (com --usb)")
    p.add_argument("--ombro-dir", type=Path, help="pasta do Ombro na referência pinada (com --usb)")
    p.add_argument("--screen-released", action="store_true",
                   help="confirma que um humano liberou a tela no Ombro (exigido por --usb)")
    p.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S,
                   help="segundos entre leituras de atividade; finito e >= %s (padrão %s, proposto)" % (MIN_INTERVAL_S, DEFAULT_INTERVAL_S))
    p.add_argument("--flip", action="store_true", help="paisagem invertida (ROTATE_90 no lugar de ROTATE_270)")
    p.add_argument("--mascots", action="store_true",
                   help="Mascotinhos animados (precisa do pacote mascotinhos em venv isolada; ver requirements-demo.txt)")
    p.add_argument("--fps", type=int, choices=(10, 15), default=15, help="(com --mascots) quadros por segundo; padrão 15")
    p.add_argument("--at", type=float, default=0.0, help="(prévia com --mascots) instante da animação em segundos")
    p.add_argument("--metrics", action="store_true", help="(com --usb --mascots) imprime métricas agregadas a cada 5 s")
    p.add_argument("--capture", action="store_true",
                   help="(com --usb --mascots) atende o echoctl por socket Unix privado; PNG só sob demanda")
    args = p.parse_args(argv)
    if Image is None:
        p.error("falta o Pillow (pip install pillow)")
    if not args.mascots and (args.fps != 15 or args.at or args.metrics):
        p.error("--fps, --at e --metrics só valem com --mascots")
    if args.capture and not (args.usb and args.mascots):
        p.error("--capture só vale com --usb --mascots")
    if args.mascots:
        import echo_mascots
        if not echo_mascots.available():
            p.error("falta o pacote mascotinhos==0.2.0 (venv isolada: pip install --require-hashes -r requirements-demo.txt)")
        if args.at and (not args.preview or not math.isfinite(args.at) or args.at < 0):
            p.error("--at só vale com --preview e deve ser finito e >= 0")
        if args.metrics and not args.usb:
            p.error("--metrics só vale com --usb")
    if args.preview:
        if args.channel_id or args.ombro_dir or args.screen_released:
            p.error("--preview não aceita --channel-id, --ombro-dir nem --screen-released")
        if args.preview.suffix.lower() != ".png" or args.preview.exists():
            p.error("--preview exige um caminho .png que ainda não exista")
        if args.links and (not args.mascots or args.unavailable):
            p.error("--links só vale com --preview --mascots (sem --unavailable)")
        view = fixture_view("unavailable" if args.unavailable else "links" if args.links else "normal")
        if args.mascots:
            import echo_mascots
            ids = ["m1", "m2", "m3", "m4", "m5", "m6"]       # os IDs sintéticos da fixture
            mascots, geom = echo_mascots.build(ids, "m1")
            for m, member in zip(mascots, view.members):
                m.set_working(member.state == eo.WORKING, args.at)
            img = render_mascot_view(view, mascots, geom, args.at)
        else:
            img = render_view(view)
        img.save(args.preview, "PNG")
        print("prévia sintética gravada (%dx%d, paisagem)" % (W, H), file=out)
        return 0
    if args.unavailable or args.links:
        p.error("--unavailable e --links só valem com --preview")
    if not args.channel_id or not args.ombro_dir:
        p.error("--usb exige --channel-id e --ombro-dir")
    if not args.screen_released:
        p.error("--usb exige --screen-released: um humano precisa liberar a tela no Ombro antes")
    if not math.isfinite(args.interval) or args.interval < MIN_INTERVAL_S:
        p.error("--interval deve ser finito e >= %s s" % MIN_INTERVAL_S)
    import echo_runtime as rt         # import tardio: o runtime importa este módulo
    lock = rt.InstanceLock()          # uma instância por usuário: o serviço instalado e este modo físico se excluem
    try:
        lock.acquire()
    except rt.InstanceBusy:
        print("recusado: outra instância do Echo (serviço instalado ou modo físico) já usa a tela.", file=err)
        return rt.EX_BUSY
    except OSError:
        print("recusado: diretório do Echo sem os controles exigidos.", file=err)
        return 3
    try:
        with rt.sigterm_as_interrupt():      # SIGTERM = Ctrl-C: limpeza normal e saída 0
            if args.mascots:
                import echo_stream
                return echo_stream.run(args, err, ombro=ombro)
            return run_usb(args, err, ombro=ombro, sleep=sleep)
    except KeyboardInterrupt:
        return 0
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
