"""Echo: Mascotinhos (pacote `mascotinhos` 0.2.0, MIT AND OFL-1.1) no Mission Control.

Só usa a API pública do pacote instalado em venv isolada; nada de formas, animações ou código do pacote é copiado.
Um `Animador` persistente por agente, pacote `vivo`, 1x (sem supersampling), cor fixa por agente e fase própria.
`WORKING` usa a camada nativa do Animador (olhos, piscadas, deformações, extras e a mistura nativa de entrada);
`UNKNOWN` é estático: pose NEUTRO, sem extras, cor atenuada. O estado só é mudado na transição, nunca a cada quadro,
então retratos iguais não reiniciam a animação. Avatar, cor e fase vêm do ID interno por hash (sem expô-lo).
"""
import colorsys
import hashlib
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

try:
    import mascotinhos as oa
except ImportError:  # modo estático (007) segue funcionando sem o pacote
    oa = None

RGB = Tuple[int, int, int]
PACKAGE = "vivo"
W = 1280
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
    return oa.Biblioteca.carregar(pacote=PACKAGE)


def shape_ids() -> Tuple[str, ...]:
    return tuple(sorted(_shapes()))


def _color(shape: str, cycle: int) -> RGB:
    base = oa.cor_hex(oa.cor_sugerida(shape))
    if cycle == 0:
        return tuple(base)
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in base))
    r, g, b = colorsys.hls_to_rgb((h + 0.11 * cycle) % 1.0, l, s)    # reuso acima de 12: mesma forma, outro matiz
    return int(r * 255), int(g * 255), int(b * 255)


def assign(ids: List[str]) -> Dict[str, Tuple[str, RGB]]:
    """ID interno -> (forma, cor), determinístico e independente da ordem de entrada.

    Ordena os IDs por hash e distribui as 12 formas em sequência: até 12 agentes, formas todas distintas; acima disso,
    reuso controlado (o mesmo número de repetições para cada forma, +-1) com outro matiz. O ID nunca sai daqui."""
    shapes = shape_ids()
    out = {}
    for rank, ident in enumerate(sorted(ids, key=lambda i: _digest("echo-avatar", i))):
        shape = shapes[rank % len(shapes)]
        out[ident] = (shape, _color(shape, rank // len(shapes)))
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


def mascot_size(h: int) -> Tuple[int, int]:
    h = max(24, int(h))
    return max(16, round(h * ASPECT)), h


def geometry(n_rest: int, has_lead: bool) -> Geometry:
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
    """Um Animador persistente. `set_working` só age na transição; `layer(now)` devolve a camada RGBA do instante."""

    def __init__(self, shape: str, color: RGB, size: Tuple[int, int], phase: float):
        w, h = size
        estilo = oa.Estilo(enquadramento=oa.Enquadramento(w, h, round(h * 168 / 170), 1), fonte=oa.fonte_jetbrains_mono(1))
        forma = oa.forma_de(_shapes()[shape])
        # estado inicial "desconhecido" não existe na biblioteca: a pose é NEUTRO e a primeira entrada mistura dele
        self.anim = oa.Animador(cor_fixa=color, estado="desconhecido", inicio=0.0, forma=forma, cor_base=color,
                                biblioteca=_library(), estilo=estilo)
        self.size, self.phase, self.working, self._entered = size, phase, False, False
        self._still = oa.desenhar(forma, dict(oa.NEUTRO), None, 0.0, dim(color), 1.0, estilo)

    def set_working(self, working: bool, now: float) -> bool:
        """True se houve transição. Mesmo estado: não faz nada (a fase continua)."""
        if working == self.working:
            return False
        self.working = working
        if working:
            # primeira vez: já na fase própria, sem mistura com ocioso (nada de aparência de sono);
            # depois: mistura nativa a partir do NEUTRO (o estado desconhecido da biblioteca fica parado)
            self.anim.ir_para("trabalhando", now if self._entered else now - self.phase)
            self._entered = True
        else:
            self.anim.ir_para("desconhecido", now)
        return True

    def layer(self, now: float):
        return self.anim.camada(now) if self.working else self._still


def build(ids: List[str], lead_id: Optional[str]) -> Tuple[List[Mascot], Geometry]:
    """Um Mascot por membro (na ordem de `ids`) e a geometria do quadro; criados uma vez, vivem até o fim da execução."""
    assigned = assign(ids)
    geom = geometry(len([i for i in ids if i != lead_id]), lead_id in ids)
    mascots = [Mascot(*assigned[i], geom.lead_mascot if i == lead_id else geom.tile_mascot, phase_of(i)) for i in ids]
    return mascots, geom
