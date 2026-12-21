"""Echo: Mascotinhos (pacote `mascotinhos` 0.2.0, MIT AND OFL-1.1) no Mission Control.

Só usa a API pública do pacote instalado em venv isolada; formas e código do pacote não são copiados. A única animação
própria é `anim-echo/trabalhando.json` (variante da do pacote, ver THIRD_PARTY_NOTICES.md), carregada por cima de `vivo`.
Um `Animador` persistente por agente, pacote `vivo`, 1x (sem supersampling), cor fixa por agente e fase própria.
`WORKING` usa a camada nativa do Animador (olhos, piscadas, deformações, extras e a mistura nativa de entrada);
`UNKNOWN` (neutro) é, por padrão, estático: pose NEUTRO, sem extras, cor atenuada; com a fonte válida o serviço o anima de
forma só decorativa (CP 019, Relaxado: respiração, olhares e piscadas, até 2 px, sem extras). O estado só é mudado na
transição, nunca a cada quadro, então retratos iguais não reiniciam a animação. Avatar, cor e fase vêm do ID interno por hash (sem expô-lo).
"""
import colorsys
import hashlib
import json
import math
import os
import re
import stat
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

try:
    import mascotinhos as oa
    from PIL import Image, ImageDraw
except ImportError:  # modo estático (007) segue funcionando sem o pacote
    oa = None

RGB = Tuple[int, int, int]
PACKAGE = "vivo"
OVERLAY = Path(__file__).resolve().parent / "anim-echo"   # CP 017: variante de `trabalhando` só do Echo
W, H = 1280, 720
TOP, BOTTOM, MARGIN, GAP, LEAD_H = 148, 704, 40, 14, 200
ASPECT = 156 / 170            # largura/altura da camada do mascote no palco do pacote
MAX_MASCOT_H = 150
MIN_PHASE_S, PHASE_SPAN_S = 0.5, 4.0   # fase >= duração da mistura nativa: o primeiro WORKING nasce já "acordado"


def available() -> bool:
    return oa is not None


def _digest(tag: str, ident: str) -> bytes:
    return hashlib.sha256(("%s:%s" % (tag, ident)).encode()).digest()


@lru_cache(maxsize=1)
def _shapes():
    return oa.exemplos()          # as 12 formas do pacote, {id: Definicao}


@lru_cache(maxsize=1)
def _library():
    return oa.Biblioteca.carregar(OVERLAY, pacote=PACKAGE)


class _Reflected:
    """A mesma animação com todo olho aberto no desenho `redondos` (o do CP 017-A, com o reflexo branco). Olhos fechados,
    felizes ou semicerrados ficam como estão; o reflexo some nas piscadas pelo próprio desenho do pacote."""

    def __init__(self, base):
        self.base = base

    def olhos_em(self, t: float):
        return tuple("redondos" if style == "pilulas" else style for style in self.base.olhos_em(t))

    def __getattr__(self, name):
        return getattr(self.base, name)


# pose parada: olhos abertos com reflexo, sem extras e sem movimento
_NEUTRAL_EYES = _Reflected(SimpleNamespace(olhos_em=lambda t: ("pilulas", "pilulas"), extras=()))


# CP 018 (Entusiasmado + Curioso 2.0, variante Moderada aprovada): deslocamento composto de até 4 px reais em WORKING.
# Amplitudes em unidades internas do pacote, calibradas por tamanho de camada (líder 117x128 = 0,202 px/un; satélite 97x106 =
# 0,168 px/un). Somam-se ao quique e ao amasso de `trabalhando.json`; a inclinação substitui a da base (mesmo período).
WORK_TX, WORK_TY, WORK_TROT = 3.6, 2.4, 5.2          # períodos (s) de dx, dy e rot
WORK_ROT_DEG = 1.8
# altura da camada -> (ux, uy) em unidades internas; outras alturas (grade de fallback) mantêm os mesmos pixels
_WORK_AMP = {128: (14.5, 13.5), 106: (17.0, 16.5)}
# barra de atividade: (x, y, largura, altura) na camada de referência; ciclo indeterminado de 2,4 s
BAR_CYCLE = 2.4
_BAR = {128: (40, 31, 44, 6), 106: (33, 20, 36, 5)}
_BAR_RGB = (232, 236, 245)


# CP 019 (Neutro animado, variante Relaxado aprovada): pose tranquila decorativa do UNKNOWN, <= 2 px reais, sem extras.
# Mesma calibração por tamanho do WORKING 2.0 (unidades internas; líder 128 e satélite 106) e mais lenta e suave que ele.
NEUTRAL_AMP = {128: (6.0, 4.4), 106: (7.2, 5.4)}
NEUTRAL_SY, NEUTRAL_SX, NEUTRAL_ROT_DEG = 0.022, 0.014, 0.85
NEUTRAL_T_BREATH, NEUTRAL_T_X, NEUTRAL_T_ROT = 4.8, 6.6, 8.0           # períodos (s) da respiração, de dx e de rot
NEUTRAL_LOOK_CYCLE, NEUTRAL_LOOK_AMP = 13.4, 13.0                      # olhares laterais: ciclo (s) e amplitude
NEUTRAL_BLINK_CYCLES = (5.4, 8.3)
NEUTRAL_KL = 1.02
NEUTRAL_BLEND_S = 0.35                                                 # entrada suave vinda de WORKING, espera ou cochilo
_NEUTRAL_ANIM_EYES = SimpleNamespace(olhos_em=lambda t: ("redondos", "redondos"), extras=())


def _reference(h: int) -> int:
    """Altura de referência calibrada (líder 128 ou satélite 106) mais próxima de `h`."""
    return 128 if abs(h - 128) < abs(h - 106) else 106


def work_amplitude(h: int) -> Tuple[float, float]:
    """(ux, uy) em unidades internas para uma camada de altura `h`: os pixels reais aprovados, em qualquer tamanho."""
    ref = _reference(h)
    ux, uy = _WORK_AMP[ref]
    return ux * ref / h, uy * ref / h


def _smoothstep(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3.0 - 2.0 * x)


def neutral_amplitude(h: int) -> Tuple[float, float]:
    """(ux, uy) do neutro animado para uma camada de altura `h`: os mesmos pixels reais em qualquer tamanho."""
    ref = _reference(h)
    ux, uy = NEUTRAL_AMP[ref]
    return ux * ref / h, uy * ref / h


def neutral_params(t_agent: float, h: int) -> dict:
    """Campos do neutro animado no relógio próprio do agente (`t_agent` = agora + fase). Função pura, só decorativa."""
    ux, uy = neutral_amplitude(h)
    sbr = math.sin(2.0 * math.pi * t_agent / NEUTRAL_T_BREATH)
    amp, u = NEUTRAL_LOOK_AMP, t_agent % NEUTRAL_LOOK_CYCLE
    look = 0.0                      # esquerda em [2,8; 5,8) e direita em [9,2; 12,2): sai (0,9 s), segura (1,1 s), volta (1,0 s)
    if 2.8 <= u < 3.7:
        look = -amp * _smoothstep((u - 2.8) / 0.9)
    elif 3.7 <= u < 4.8:
        look = -amp
    elif 4.8 <= u < 5.8:
        look = -amp * (1.0 - _smoothstep((u - 4.8) / 1.0))
    elif 9.2 <= u < 10.1:
        look = amp * _smoothstep((u - 9.2) / 0.9)
    elif 10.1 <= u < 11.2:
        look = amp
    elif 11.2 <= u < 12.2:
        look = amp * (1.0 - _smoothstep((u - 11.2) / 1.0))
    c1, c2 = NEUTRAL_BLINK_CYCLES   # duas piscadas de 0,17 s, em ciclos não harmônicos
    b1, b2 = t_agent % c1, t_agent % c2
    blink = 1.0 if (c1 - 0.55) <= b1 < (c1 - 0.38) or 2.4 <= b2 < 2.57 else 0.0
    p = dict(oa.NEUTRO)
    p.update(kL=NEUTRAL_KL, kW=1.0, olhaY=1.0, olhaX=look, pisca=blink,
             dx=ux * math.sin(2.0 * math.pi * t_agent / NEUTRAL_T_X), dy=-uy * sbr,
             sy=1.0 + NEUTRAL_SY * sbr, sx=1.0 - NEUTRAL_SX * sbr,
             rot=NEUTRAL_ROT_DEG * math.sin(2.0 * math.pi * t_agent / NEUTRAL_T_ROT))
    return p


def bar_state(t_agent: float) -> Tuple[float, float]:
    """(fração preenchida, opacidade) da barra indeterminada: enche (smoothstep), esmaece cheia e descansa; sem percentual."""
    u = (t_agent % BAR_CYCLE) / BAR_CYCLE
    if u < 0.76:
        return _smoothstep(u / 0.76), 1.0
    if u < 0.94:
        return 1.0, 1.0 - _smoothstep((u - 0.76) / 0.18)
    return 0.0, 0.0


def draw_activity_bar(layer, t_agent: float, opacity: float = 1.0) -> None:
    """Barra horizontal à esquerda da engrenagem, na fase própria do agente. Só o WORKING a chama."""
    w, h = layer.size
    ref = _reference(h)
    k = h / ref
    x, y, bw, bh = (round(v * k) for v in _BAR[ref])
    frac, alpha_k = bar_state(t_agent)
    alpha_k *= max(0.0, min(1.0, opacity))
    ov = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    rad = bh // 2
    d.rounded_rectangle((x, y, x + bw, y + bh), radius=rad, fill=_BAR_RGB + (round(42 * opacity),),
                        outline=_BAR_RGB + (round(82 * opacity),), width=1)
    fw = int(round(bw * frac))
    if fw >= 2 and alpha_k > 0.02:
        d.rounded_rectangle((x, y, x + fw, y + bh), radius=rad, fill=_BAR_RGB + (round(235 * alpha_k),))
    layer.alpha_composite(ov)


class _Phased:
    """A mesma biblioteca para todos; só desloca o relógio de um agente (`offset` em WORKING, `rest` no cochilo).
    Em WORKING soma o deslocamento calibrado do 2.0 (`amp` = ux, uy do tamanho do agente) aos campos da animação."""

    def __init__(self, base, rest: float = 0.0, amp: Tuple[float, float] = (0.0, 0.0)):
        self.base, self.offset, self.rest, self.amp = base, 0.0, rest, amp

    def parametros(self, state: str, t: float):
        shift = self.offset if state == "trabalhando" else self.rest if state in ("ocioso", "esperando") else 0.0
        t += shift
        params = self.base.parametros(state, t)
        if state == "trabalhando":
            params = dict(params)
            params["dx"] = params.get("dx", 0.0) + self.amp[0] * math.sin(2.0 * math.pi * t / WORK_TX)
            params["dy"] = params.get("dy", 0.0) + self.amp[1] * math.sin(2.0 * math.pi * t / WORK_TY)
            params["rot"] = WORK_ROT_DEG * math.sin(2.0 * math.pi * t / WORK_TROT)
        return params

    def get(self, state: str):
        found = self.base.get(state)
        return found and _Reflected(found)

    def __getattr__(self, name):
        return getattr(self.base, name)


def shape_ids() -> Tuple[str, ...]:
    return tuple(sorted(_shapes()))


def _color(shape: str, cycle: int) -> RGB:
    base = oa.cor_hex(oa.cor_sugerida(shape))
    if cycle == 0:
        return tuple(base)
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in base))
    r, g, b = colorsys.hls_to_rgb((h + 0.11 * cycle) % 1.0, l, s)    # reuso acima de 12: mesma forma, outro matiz
    return int(r * 255), int(g * 255), int(b * 255)


def hex_rgb(value: str) -> RGB:
    """'#rrggbb' (já validado pelo observador) -> (r, g, b)."""
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


# Identidade fixa por ID estável (CP 020): vem de uma configuração LOCAL opcional, nunca do código distribuído.
# Arquivo: $ECHO_HOME/identities.json (padrão ~/Library/Application Support/Echo/identities.json), modo 0600, lido uma vez
# na partida. Formato (ver identities.example.json, IDs fictícios):
#   {"agents": {"<id>": {"shape": "orbita", "color": "#rrggbb", "fallback_color": "#rrggbb"}}}
# `shape` é obrigatório; `color` (sempre vale, sobre o perfil) e `fallback_color` (só sem cor no perfil) são opcionais.
# Ausente, ilegível, grande demais ou inválido: nenhum agente é fixo e vale a regra geral (forma pelo hash do ID), sem erro.
# Entrada inválida é descartada sozinha. O ID nunca é impresso nem registrado.
IDENTITIES_NAME = "identities.json"
IDENTITIES_MAX_BYTES = 64 * 1024
IDENTITIES_MAX_AGENTS = 64
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def identities_path() -> Path:
    return Path(os.environ.get("ECHO_HOME") or Path.home() / "Library" / "Application Support" / "Echo") / IDENTITIES_NAME


def load_identities(path: Optional[Path] = None) -> Dict[str, Tuple[str, Optional[str], Optional[str]]]:
    """ID -> (forma, cor que sempre vale, cor de reserva). Nunca levanta: qualquer problema vira {} ou descarta a entrada."""
    path = path or identities_path()
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022 or info.st_size > IDENTITIES_MAX_BYTES:
                return {}
            raw = os.read(fd, IDENTITIES_MAX_BYTES + 1)
        finally:
            os.close(fd)
        agents = json.loads(raw.decode("utf-8"))["agents"]
        if not isinstance(agents, dict):
            return {}
    except (OSError, ValueError, KeyError, TypeError, UnicodeDecodeError, RecursionError):
        return {}
    known = set(shape_ids()) if oa is not None else None
    out = {}
    for ident, entry in list(agents.items())[:IDENTITIES_MAX_AGENTS]:
        if not (isinstance(ident, str) and _ID_RE.match(ident) and isinstance(entry, dict)):
            continue
        shape = entry.get("shape")
        colors = [entry.get(k) for k in ("color", "fallback_color")]
        if not isinstance(shape, str) or (known is not None and shape not in known):
            continue
        if any(c is not None and not (isinstance(c, str) and _HEX_RE.match(c)) for c in colors):
            continue
        out[ident] = (shape, *(c.lower() if c else None for c in colors))
    return out


_FIXED = load_identities()


def assign(ids: List[str], colors: Optional[Dict[str, str]] = None) -> Dict[str, Tuple[str, RGB]]:
    """ID interno -> (forma, cor), determinístico e independente da ordem de entrada.

    `colors` (ID -> '#rrggbb' do perfil, já resolvido e validado) só troca a COR; a forma segue o hash do ID.
    Ordena os IDs por hash e distribui as 12 formas em sequência: até 12 agentes, formas todas distintas; acima disso,
    reuso controlado (o mesmo número de repetições para cada forma, +-1) com outro matiz. O ID nunca sai daqui.
    Os agentes de `_FIXED` (configuração local, ver acima) têm forma própria, que pode repetir a de outro; a dos demais não muda por causa deles."""
    shapes = shape_ids()
    out = {}
    for rank, ident in enumerate(sorted(ids, key=lambda i: _digest("echo-avatar", i))):
        shape, forced, fallback = _FIXED.get(ident, (shapes[rank % len(shapes)], None, None))
        own = forced or (colors or {}).get(ident) or fallback
        out[ident] = (shape, hex_rgb(own) if own else _color(shape, rank // len(shapes)))
    return out


def phase_of(ident: str) -> float:
    """Fase própria do agente (segundos), estável por ID; evita que todos se movam em uníssono."""
    return MIN_PHASE_S + PHASE_SPAN_S * int.from_bytes(_digest("echo-phase", ident)[:4], "big") / 2 ** 32


def dim(color: RGB, k: float = 0.5) -> RGB:
    """Cor atenuada (mistura com cinza) do UNKNOWN."""
    return tuple(int(c * k + 100 * (1 - k)) for c in color)


# ---------------------------------------------------------------- geometria (pura, sem Pillow)
@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class Geometry:
    lead: Optional[Box]
    lead_mascot: Tuple[int, int]
    tiles: Tuple[Box, ...]
    tile_mascot: Tuple[int, int]
    layout: str = "grid"                       # "orbit" (Mission Control orbital) ou "grid" (fallback legível)
    lead_ring: Optional[Tuple[int, int, int]] = None      # (cx, cy, raio) do anel do líder (só na órbita)
    rings: Tuple[Tuple[int, int, int], ...] = ()          # (cx, cy, raio) de cada satélite, na ordem de `tiles`
    strip: Optional[Box] = None                # faixa de comunicação e delegação (só na órbita)
    footer: Optional[Box] = None               # faixa reservada ao consumo dos provedores (só na órbita)


def mascot_size(h: int) -> Tuple[int, int]:
    h = max(24, int(h))
    return max(16, round(h * ASPECT)), h


# ---------------------------------------------------------------- Mission Control orbital: líder no eixo, demais em órbita
# CP 011: escala +10% aprovada em 1280x720 (margens, anéis, rótulos e faixas; mesma composição orbital).
ORBIT_MARGIN = 24                                 # margem lateral da órbita (a grade de fallback segue em MARGIN)
# CP 015: rodapé Provider Usage de 166 px fixos (prévia aprovada); a órbita sobe, sem mudar o tamanho de nenhum agente.
AREA_TOP, AREA_BOTTOM = 102, 502                  # área orbital (canal e cabeçalho acima; faixa de comunicação abaixo)
STRIP = Box(ORBIT_MARGIN, 504, W - 2 * ORBIT_MARGIN, 30)        # comunicação e delegação
FOOTER = Box(ORBIT_MARGIN, 540, W - 2 * ORBIT_MARGIN, 166)      # contêiner Provider Usage; altura fixa, 14 px de margem inferior
ORBIT_MAX = 7                                     # satélites na órbita; acima disso, a grade existente
LEAD_R, SAT_R = 77, 64                            # raio dos anéis (+10% sobre o CP 010-B)
LEAD_MASCOT_H, SAT_MASCOT_H = 128, 106            # camada do Animador; extras (engrenagem, linhas) ficam dentro do anel
LABEL_W, NAME_H, STATE_H, LABEL_GAP = 166, 25, 19, 6
LEAD_PAD = 16                                     # espaço acima do anel do líder para a etiqueta LÍDER
ORBIT_CX, SLOT_CY, SLOT_RX, SLOT_RY = W // 2, 300, 552, 88
# posições dos satélites: deslocamento horizontal em relação ao eixo e metade da órbita (u = acima, l = abaixo)
_SLOTS = {
    1: ((0, "l"),),
    2: ((-316, "l"), (316, "l")),
    3: ((-400, "l"), (0, "l"), (400, "l")),
    4: ((-472, "u"), (-212, "l"), (212, "l"), (472, "u")),
    5: ((-504, "u"), (-302, "l"), (0, "l"), (302, "l"), (504, "u")),
    6: ((-532, "u"), (-354, "l"), (-177, "l"), (177, "l"), (354, "l"), (532, "u")),   # 177 e 532 (protótipo: 172 e 520): folga >= 11 px
    7: ((-532, "u"), (-354, "l"), (-177, "l"), (0, "l"), (177, "l"), (354, "l"), (532, "u")),
}


def _overlap(a: Box, b: Box) -> bool:
    return not (a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y)


def _footprint(cx: int, cy: int, r: int) -> Box:
    """Área ocupada por um agente: anel, nome e estado abaixo."""
    return Box(cx - LABEL_W // 2, cy - r, LABEL_W, 2 * r + LABEL_GAP + NAME_H + STATE_H)


def orbit_fits(g: Geometry) -> bool:
    """Confere, antes de usar a órbita: tudo dentro da área, sem sobreposição e com mascote e texto de tamanho útil."""
    boxes = list(g.tiles) + ([g.lead] if g.lead else [])
    inside = all(ORBIT_MARGIN <= b.x and b.x + b.w <= W - ORBIT_MARGIN and AREA_TOP <= b.y and b.y + b.h <= AREA_BOTTOM for b in boxes)
    apart = all(not _overlap(a, b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
    useful = all(m[1] <= 2 * r for m, r in [(g.tile_mascot, SAT_R), (g.lead_mascot, LEAD_R)]) and g.tile_mascot[1] >= 48
    strips = g.strip and g.footer and not any(_overlap(b, s) for b in boxes for s in (g.strip, g.footer)) \
        and g.footer.y + g.footer.h <= H
    return bool(inside and apart and useful and strips)


def _orbit(n_rest: int, has_lead: bool) -> Optional[Geometry]:
    """Líder (se houver) no eixo central e até 7 agentes em órbita; sem líder o eixo fica vazio. None se não couber."""
    if n_rest > ORBIT_MAX or not (n_rest or has_lead):
        return None
    lead_ring = (ORBIT_CX, AREA_TOP + LEAD_PAD + LEAD_R, LEAD_R)
    lead = _footprint(*lead_ring) if has_lead else None
    rings = []
    for dx, half in _SLOTS.get(n_rest, ()):
        k = math.sqrt(max(0.0, 1 - (dx / SLOT_RX) ** 2)) * SLOT_RY
        rings.append((ORBIT_CX + dx, round(SLOT_CY + (k if half == "l" else -k)), SAT_R))
    tiles = tuple(_footprint(*r) for r in rings)
    g = Geometry(lead, mascot_size(LEAD_MASCOT_H), tiles, mascot_size(SAT_MASCOT_H), "orbit",
                 lead_ring if has_lead else None, tuple(rings), STRIP, FOOTER)
    return g if orbit_fits(g) else None


CARD_PAD, CARD_GAP, CARD_TOP, CARD_BOTTOM, CARD_MAX_W, MAX_ONE_ROW = 8, 8, 25, 7, 460, 5


def provider_slots(n: int, box: Box = FOOTER) -> List[Box]:
    """Um cartão por provedor dentro do contêiner de altura fixa: 1 a 5 numa linha, centralizados e com no máximo 460 px
    de largura; acima disso (inalcançável com os cinco provedores conhecidos) duas linhas compactas. Nunca omite provedor."""
    if n <= 0:
        return []
    rows = 1 if n <= MAX_ONE_ROW else 2
    per_row = math.ceil(n / rows)
    inner_w, inner_h = box.w - 2 * CARD_PAD, box.h - CARD_TOP - CARD_BOTTOM
    w = min(CARD_MAX_W, (inner_w - CARD_GAP * (per_row - 1)) // per_row)
    h = (inner_h - CARD_GAP * (rows - 1)) // rows
    left = box.x + CARD_PAD + (inner_w - (w * per_row + CARD_GAP * (per_row - 1))) // 2
    return [Box(left + (i % per_row) * (w + CARD_GAP), box.y + CARD_TOP + (i // per_row) * (h + CARD_GAP), w, h)
            for i in range(n)]


def geometry(n_rest: int, has_lead: bool) -> Geometry:
    """Constelação quando couber (líder no centro, até 6 ao redor); senão a grade legível, sem omitir ninguém."""
    return _orbit(n_rest, has_lead) or _grid(n_rest, has_lead)


def _grid(n_rest: int, has_lead: bool) -> Geometry:
    """Cartão do líder (se houver) e a grade de ladrilhos dos demais, na área fixa abaixo do cabeçalho."""
    top = TOP
    lead = None
    if has_lead:
        lead = Box(MARGIN, top, W - 2 * MARGIN, LEAD_H)
        top += LEAD_H + GAP
    lead_mascot = mascot_size(min(MAX_MASCOT_H + 30, LEAD_H - 24))
    if n_rest <= 0:
        return Geometry(lead, lead_mascot, (), mascot_size(MAX_MASCOT_H))
    region_h = BOTTOM - top
    best = None
    for cols in range(1, min(n_rest, 8) + 1):
        rows = math.ceil(n_rest / cols)
        tw, th = (W - 2 * MARGIN - GAP * (cols - 1)) // cols, (region_h - GAP * (rows - 1)) // rows
        mh = min(MAX_MASCOT_H, th - 16, int(tw * 0.42 / ASPECT))
        if best is None or mh > best[0]:
            best = (mh, cols, rows, tw, th)
    mh, cols, rows, tw, th = best
    tiles = tuple(Box(MARGIN + (i % cols) * (tw + GAP), top + (i // cols) * (th + GAP), tw, th) for i in range(n_rest))
    return Geometry(lead, lead_mascot, tiles, mascot_size(mh))


# ---------------------------------------------------------------- o mascote de um agente
class Mascot:
    """Um Animador persistente. `set_working` só age na transição; `layer(now)` devolve a camada RGBA do instante.
    `dozing` é o cochilo decorativo (ocioso nativo, cor atenuada): não muda o estado nem o rótulo exibidos."""

    def __init__(self, shape: str, color: RGB, size: Tuple[int, int], phase: float):
        w, h = size
        estilo = oa.Estilo(enquadramento=oa.Enquadramento(w, h, round(h * 168 / 170), 1), fonte=oa.fonte_jetbrains_mono(1))
        forma = oa.forma_de(_shapes()[shape])
        # estado inicial "desconhecido" não existe na biblioteca: a pose é NEUTRO e a primeira entrada mistura dele
        self.anim = oa.Animador(cor_fixa=color, estado="desconhecido", inicio=0.0, forma=forma, cor_base=color,
                                biblioteca=_Phased(_library(), phase, work_amplitude(h)), estilo=estilo)
        self.size, self.phase, self.color = size, phase, color
        self.working, self.dozing, self.waiting, self._entered = False, False, False, False
        self.neutral = False                # CP 019: UNKNOWN animado (decorativo); False = pose parada `_still`
        self._blend = None                  # (instante, campos, cor) de quem saiu para o neutro; mistura de 0,35 s
        self._t0 = 0.0                      # instante da última entrada em WORKING: o relógio da barra, na fase própria
        self._still = oa.desenhar(forma, dict(oa.NEUTRO), _NEUTRAL_EYES, 0.0, dim(color), 1.0, estilo)

    def set_working(self, working: bool, now: float, dozing: bool = False, waiting: bool = False,
                    neutral: bool = False) -> bool:
        """True se houve transição. Mesmo estado: não faz nada (a fase continua). Esperar o humano vence WORKING, que
        vence o cochilo, que vence o neutro animado (`neutral`: só o serviço com fonte válida o pede; padrão parado)."""
        working = working and not waiting
        dozing = dozing and not working and not waiting
        neutral = neutral and not (working or dozing or waiting)
        if (working, dozing, waiting, neutral) == (self.working, self.dozing, self.waiting, self.neutral):
            return False
        if neutral and (self.working or self.waiting or self.dozing):     # quem sai de WORKING/espera/cochilo mistura até o neutro
            self._blend = (now, dict(self.anim.parametros_atuais(now)[0]), dim(self.color) if self.dozing else self.color)
        self.working, self.dozing, self.waiting, self.neutral = working, dozing, waiting, neutral
        self.anim.cor_fixa = dim(self.color) if dozing else self.color
        if waiting:
            self.anim.ir_para("esperando", now)        # nativa do pacote; cada agente na sua fase
        elif working:
            # primeira vez: já na fase própria, sem mistura com ocioso (nada de aparência de sono);
            # depois: mistura nativa a partir do NEUTRO (o estado desconhecido da biblioteca fica parado)
            # na reentrada o relógio da animação segue na fase própria: quem volta junto não pisca em uníssono
            self.anim.biblioteca.offset = self.phase if self._entered else 0.0
            self.anim.ir_para("trabalhando", now if self._entered else now - self.phase)
            self._t0 = now
            self._entered = True
        else:
            self.anim.ir_para("ocioso" if dozing else "desconhecido", now)
        return True

    def _neutral_layer(self, now: float):
        """Neutro animado: cor atenuada, olhos redondos com reflexo, nenhum extra; entra misturado em 0,35 s se vier de outro estado."""
        a, t_agent = self.anim, now + self.phase
        params, color = neutral_params(t_agent, self.size[1]), dim(self.color)
        if self._blend is not None and 0.0 <= now - self._blend[0] < NEUTRAL_BLEND_S:
            t0, prev, prev_color = self._blend
            k = _smoothstep((now - t0) / NEUTRAL_BLEND_S)
            params = {key: prev.get(key, v) + (v - prev.get(key, v)) * k if isinstance(v, (int, float)) else v
                      for key, v in params.items()}
            color = tuple(int(round(c0 + (c1 - c0) * k)) for c0, c1 in zip(prev_color, color))
        return oa.desenhar(a.forma, params, _NEUTRAL_ANIM_EYES, t_agent, color, alpha_extras=0.0, estilo=a.estilo)

    def layer(self, now: float):
        if self.working:
            im = self.anim.camada(now)
            # a barra só existe em WORKING confirmado, junto da engrenagem: mesma fase e mesma entrada gradual
            draw_activity_bar(im, now - self._t0 + self.phase, self.anim.parametros_atuais(now)[1])
            return im
        if self.waiting:
            return self.anim.camada(now)
        if self.neutral:
            return self._neutral_layer(now)
        if not self.dozing:
            return self._still
        # cochilo: corpo, espiada e Zzz andam na fase própria; a mistura nativa continua no tempo real
        a = self.anim
        params, mix = a.parametros_atuais(now)
        return oa.desenhar(a.forma, params, a.biblioteca.get("ocioso"), now - a.inicio + self.phase, a.cor_atual(now),
                           alpha_extras=mix, estilo=a.estilo)


def build(ids: List[str], lead_id: Optional[str], colors: Optional[Dict[str, str]] = None) -> Tuple[List[Mascot], Geometry]:
    """Um Mascot por membro (na ordem de `ids`) e a geometria do quadro; criados uma vez, vivem até o fim da execução."""
    assigned = assign(ids, colors)
    geom = geometry(len([i for i in ids if i != lead_id]), lead_id in ids)
    mascots = [Mascot(*assigned[i], geom.lead_mascot if i == lead_id else geom.tile_mascot, phase_of(i)) for i in ids]
    return mascots, geom
