"""Echo: vocabulário de desenho em texto, comum ao quadro estático, à órbita e ao rodapé.

Tamanho do quadro, paleta, fontes, caneta e rótulos. Não conhece o modelo do quadro, a tela USB nem a linha de comando.
"""
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

import echo_openbot as odb

try:
    from PIL import Image, ImageFont
except ImportError:  # a prévia e a tela precisam do Pillow; o resto do Echo não
    Image = ImageFont = None

W, H = 1280, 720
BG, CARD, GOLD = (14, 17, 22), (28, 33, 41), (255, 196, 0)
GREEN, GRAY, RED, WHITE, DIM = (46, 204, 113), (140, 148, 158), (200, 50, 50), (235, 238, 242), (96, 104, 114)
AMBER = (251, 146, 60)                 # aguardando o humano; laranja para não confundir com o dourado do líder
# Franquia (rodapé e órbita). USAGE_GREEN é o verde da órbita, diferente do GREEN acima, do quadro estático.
USAGE_GREEN, USAGE_GOLD = (52, 211, 153), (245, 183, 49)
USAGE_RED = (248, 113, 113)       # franquia baixa: vermelho legível sobre o cartão, distinto do ALERT das falhas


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


def state_label(state: Optional[str]) -> str:
    """Texto exibido do estado de um membro."""
    return "ESPERANDO VOCÊ" if state == odb.WAITING else state or "—"


def waiting_note(members) -> str:
    """Prefixo do resumo do cabeçalho; vazio quando ninguém espera."""
    n = sum(1 for m in members if m.state == odb.WAITING)
    return "%d ESPERANDO VOCÊ" % n if n else ""


def _label(m: "Member", draw=None, font=None, width: int = 0) -> str:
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

    def textbbox(self, xy, s, *a, **k):
        return self._d.textbbox(xy, _txt(s), *a, **k)

    def __getattr__(self, name):
        return getattr(self._d, name)


def usage_color(percent: int):
    """Verde acima de 50, amarelo acima de 20 até 50, vermelho até 20."""
    return USAGE_GREEN if percent > 50 else USAGE_GOLD if percent > 20 else USAGE_RED


def load_color(percent: int):
    """CPU e RAM (consumo, o inverso da franquia): verde abaixo de 60, amarelo de 60 a 84, vermelho a partir de 85."""
    return USAGE_RED if percent >= 85 else USAGE_GOLD if percent >= 60 else USAGE_GREEN
