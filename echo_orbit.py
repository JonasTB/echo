"""Echo: composição orbital do Mission Control (referência visual aprovada no CP009 r2).

Mascotinhos livres sobre o fundo, sem cartões: o líder no eixo central, os demais em órbita, anel individual por agente
(verde em WORKING, cinza em UNKNOWN), nome e estado abaixo. As órbitas são decorativas e fixas. Por cima fica uma camada
DINÂMICA de ligações entre agentes: só existe quando `view.links` traz evidência real (a fonte atual de leitura não traz
nenhuma; o desenho está pronto e fica vazio até haver evidência). Rodapé de provedores adaptável, sem consumo fictício.

Desenho em 1x e `mascot.layer(now)` nativo; só anéis, órbitas e ligações usam supersampling local (não são avatares).
"""
import math
from functools import lru_cache
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw

import echo_demo as ed
import echo_mascots as em

W, H = ed.W, ed.H
BG, PANEL = (9, 11, 18), (23, 26, 37)
DASH, SOLID = (54, 55, 75), (38, 41, 56)
TEXT, MUTED, FAINT = (244, 244, 245), (161, 161, 170), (113, 113, 122)
GREEN, VIOLET, VIOLET_LIGHT, MAGENTA = (52, 211, 153), (167, 139, 250), (196, 181, 253), (232, 121, 249)
GOLD_RING, ALERT, DIM_RING = (245, 183, 49), (190, 45, 45), (78, 80, 92)
# UNKNOWN neutro (CP 011): mais contraste que o FAINT do CP 010-B (113,113,122) contra o fundo, sem cor de WORKING
UNKNOWN_RING, UNKNOWN_TEXT, UNKNOWN_RING_A = (148, 150, 164), (170, 172, 184), 200
SS = 4
MAX_LINKS = 4                       # conexões simultâneas desenhadas (legibilidade)
ORBIT_CY = 312                      # centro e semieixos da órbita (escala +10%)
ORBIT_OUTER, ORBIT_INNER = (560, 122), (344, 76)
BAR = (24, 54, 40)                  # faixa do canal: x, y, altura
RING_W, LINK_MAIN_W, LINK_GLOW_W = 2, 2.2, 7.0
NAME_PT = (21, 15)                  # nome do agente: maior e menor corpo
STATE_PT, STRIP_PT = 15, 16
_resample = getattr(Image, "Resampling", Image).LANCZOS


def _spaced(d, x: int, y: int, text: str, font, fill, spacing: int = 3) -> int:
    for ch in text:
        d.text((x, y), ch, font=font, fill=fill)
        x += int(d.textlength(ch, font=font)) + spacing
    return x


@lru_cache(maxsize=2)
def _background(banner: bool):
    """Fundo estático (sem texto): órbitas, faixa do canal, faixa de comunicação. Desenhado uma vez, copiado por quadro."""
    img = Image.new("RGB", (W, H), BG)
    top, bottom, s = em.AREA_TOP, em.AREA_BOTTOM, 3
    layer = Image.new("RGB", (W * s, (bottom - top) * s), BG)
    pen = ImageDraw.Draw(layer)
    cx, cy = em.ORBIT_CX * s, (ORBIT_CY - top) * s
    rx, ry, drawn, dash = ORBIT_OUTER[0] * s, ORBIT_OUTER[1] * s, 0.0, 14 * s       # órbita externa tracejada
    last, on = (cx + rx, cy), True
    steps = 720
    for i in range(1, steps + 1):
        a = 2 * math.pi * i / steps
        p = (cx + rx * math.cos(a), cy + ry * math.sin(a))
        drawn += math.dist(last, p)
        if on:
            pen.line([last, p], fill=DASH, width=s)
        if drawn >= dash:
            drawn, on = 0.0, not on
        last = p
    ix, iy = ORBIT_INNER[0] * s, ORBIT_INNER[1] * s
    pen.ellipse((cx - ix, cy - iy, cx + ix, cy + iy), outline=SOLID, width=s)   # órbita interna
    img.paste(layer.resize((W, bottom - top), _resample), (0, top))
    d = ImageDraw.Draw(img)
    bx, by, bh = BAR
    d.rounded_rectangle((bx, by, W - bx, by + bh), radius=9, fill=PANEL)
    d.ellipse((bx + 12, by + (bh - 12) // 2, bx + 24, by + (bh - 12) // 2 + 12), fill=MAGENTA)
    s_ = em.STRIP
    d.rounded_rectangle((s_.x, s_.y, s_.x + s_.w, s_.y + s_.h), radius=9, fill=ALERT if banner else PANEL)
    return img


@lru_cache(maxsize=64)
def _ring_tile(r: int, stroke: tuple, stroke_a: int, fill: tuple, fill_a: int, width: int):
    """Anel (aro + preenchimento translúcido) com suavização; o cor do contorno também nas bordas transparentes."""
    size = 2 * (r + 4)
    big = Image.new("RGBA", (size * SS, size * SS), tuple(stroke) + (0,))
    c = size * SS / 2
    ImageDraw.Draw(big).ellipse((c - r * SS, c - r * SS, c + r * SS, c + r * SS), fill=tuple(fill) + (fill_a,),
                                outline=tuple(stroke) + (stroke_a,), width=width * SS)
    return big.resize((size, size), _resample)


def _paste_ring(img, cx: int, cy: int, r: int, stroke, stroke_a, fill, fill_a, width: int = RING_W) -> None:
    tile = _ring_tile(r, tuple(stroke), stroke_a, tuple(fill), fill_a, width)
    img.paste(tile, (cx - tile.width // 2, cy - tile.height // 2), tile)


def _centered(d, cx: int, y: int, text: str, font, fill) -> None:
    d.text((cx - int(d.textlength(text, font=font)) // 2, y), text, font=font, fill=fill)


def _name_line(d, member):
    """Nome (com a marca de homônimo) no maior corpo, entre 21 e 15, em que cabe inteiro na largura do rótulo."""
    for size in range(NAME_PT[0], NAME_PT[1] - 1, -1):
        font = ed._font_bold(size)
        text = ed._label(member, d, font, em.LABEL_W)
        if text.startswith(member.name) and "..." not in text:
            break
    return text, font


def _short(d, member) -> str:
    return member.name if not member.homonym else "%s (%d/%d)" % (member.name, *member.homonym)


# ---------------------------------------------------------------- ligações (camada dinâmica; só com evidência)
LINK_CLEAR = 12        # folga entre o traço (halo + pulso) e anéis/textos de terceiros
LINK_Y = (100, 536)    # faixa vertical livre para o traço (abaixo da faixa do canal, acima da faixa de comunicação)
_BEND = (0.0, 0.4, -0.4, 0.8, -0.8, 1.2, -1.2, 1.7, -1.7, 2.2, -2.2)   # saídas do anel, em rad, a partir da direção direta


def _gap(r: int) -> int:
    return r + (9 if r == em.LEAD_R else 5)               # raio onde a ligação toca o agente (fora do anel dourado)


def _bezier(p0, p1, p2, p3, n: int = 36):
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


def _blocked(pts, centers, halves, ends) -> bool:
    """True se algum ponto do traço invade anel (+folga) ou texto de agente (próprio ou de terceiros), o selo LÍDER ou sai da área."""
    for x, y in pts:
        if not (24 <= x <= W - 24 and LINK_Y[0] <= y <= LINK_Y[1]):
            return True
        for i, (cx, cy, r) in enumerate(centers):
            lead = r == em.LEAD_R
            ring = _gap(r) - 3 if i in ends else r + (6 if lead else 0) + LINK_CLEAR   # próprio: só não volta a entrar
            if math.hypot(x - cx, y - cy) < ring:
                return True
            m = LINK_CLEAR - 4
            if (cx - halves[i] - m <= x <= cx + halves[i] + m and
                    cy + r + em.LABEL_GAP - 1 - m <= y <= cy + r + em.LABEL_GAP + em.NAME_H + em.STATE_H + m):
                return True
            if lead and abs(x - cx) < 44 + m and cy - r - 23 - m <= y <= cy - r + m:      # selo LÍDER
                return True
    return False


@lru_cache(maxsize=16)
def _route(a: int, b: int, centers, halves):
    """Menor curva de `a` a `b` que não toca nada de terceiros (nem o texto dos próprios extremos); None se não houver."""
    (x1, y1, r1), (x2, y2, r2) = centers[a], centers[b]
    dist = math.dist((x1, y1), (x2, y2))
    base = math.atan2(y2 - y1, x2 - x1)
    best = None
    for da in _BEND:
        for db in _BEND:
            for k in (0.3, 0.6):
                aa, ab = base + da, base + math.pi + db
                p0 = (x1 + math.cos(aa) * _gap(r1), y1 + math.sin(aa) * _gap(r1))
                p3 = (x2 + math.cos(ab) * _gap(r2), y2 + math.sin(ab) * _gap(r2))
                pts = _bezier(p0, (p0[0] + math.cos(aa) * k * dist, p0[1] + math.sin(aa) * k * dist),
                              (p3[0] + math.cos(ab) * k * dist, p3[1] + math.sin(ab) * k * dist), p3)
                length = sum(math.dist(u, v) for u, v in zip(pts, pts[1:]))
                score = length + 30 * (abs(da) + abs(db))
                if (best is None or score < best[0]) and not _blocked(pts, centers, halves, (a, b)):
                    best = (score, tuple(pts))
    return best[1] if best else None


def routes(links, centers, halves):
    """Rotas válidas (a, b, direcional, pontos), no máximo MAX_LINKS. A faixa e o desenho usam ESTA lista: sem rota segura, não há ligação."""
    out = []
    for a, b, directed in links:
        pts = _route(a, b, tuple(centers), tuple(halves))
        if pts:
            out.append((a, b, directed, pts))
        if len(out) == MAX_LINKS:
            break
    return out


def _draw_link(img, pts, directed: bool, now: float, k: int) -> None:
    s, pad = 3, 16
    x0, y0 = max(0, int(min(p[0] for p in pts)) - pad), max(0, int(min(p[1] for p in pts)) - pad)
    x1, y1 = min(W, int(max(p[0] for p in pts)) + pad), min(H, int(max(p[1] for p in pts)) + pad)
    w, h = x1 - x0, y1 - y0
    layer = Image.new("RGBA", (w * s, h * s), VIOLET + (0,))
    pen = ImageDraw.Draw(layer)
    line = [((x - x0) * s, (y - y0) * s) for x, y in pts]
    pen.line(line, fill=VIOLET + (54,), width=round(LINK_GLOW_W * s), joint="curve")      # brilho suave
    pen.line(line, fill=VIOLET + (188,), width=round(LINK_MAIN_W * s), joint="curve")   # linha fina
    cum = [0.0]
    for u, v in zip(line, line[1:]):
        cum.append(cum[-1] + math.dist(u, v))

    def dot(t: float) -> None:
        target, i = t * cum[-1], 1
        while i < len(cum) - 1 and cum[i] < target:
            i += 1
        f = (target - cum[i - 1]) / max(1e-9, cum[i] - cum[i - 1])
        x, y = line[i - 1][0] + (line[i][0] - line[i - 1][0]) * f, line[i - 1][1] + (line[i][1] - line[i - 1][1]) * f
        pen.ellipse((x - 6.6 * s, y - 6.6 * s, x + 6.6 * s, y + 6.6 * s), fill=VIOLET_LIGHT + (65,))
        pen.ellipse((x - 3.0 * s, y - 3.0 * s, x + 3.0 * s, y + 3.0 * s), fill=VIOLET_LIGHT + (255,))
    t = (now * 0.5 + k * 0.27) % 1.0                                    # pulso de fluxo
    dot(t)
    if directed:                                                         # sentido comprovado: A -> B, com ponta em B
        tip = line[-1]
        ang = math.atan2(tip[1] - line[-3][1], tip[0] - line[-3][0])
        size = 9 * s
        head = [tip, (tip[0] - size * math.cos(ang - 0.45), tip[1] - size * math.sin(ang - 0.45)),
                (tip[0] - size * math.cos(ang + 0.45), tip[1] - size * math.sin(ang + 0.45))]
        pen.polygon(head, fill=VIOLET + (215,))
    else:                                                                # sem sentido comprovado: neutro, vai e vem
        dot(1.0 - (t + 0.5) % 1.0)
    small = layer.resize((w, h), _resample)
    img.paste(small, (x0, y0), small)


# ---------------------------------------------------------------- rodapé de provedores
def _footer(d, view, geom) -> None:
    box = geom.footer
    _spaced(d, box.x, box.y - 20, "PROVIDER USAGE", ed._font_bold(12), FAINT)
    if view.banner:
        d.text((box.x + 4, box.y + 8), "Provedores indisponíveis: fonte indisponível", font=ed._font(14), fill=FAINT)
        return
    slots = em.provider_slots(len(view.providers), box)
    if not slots:
        d.text((box.x + 4, box.y + 8), "Nenhum provedor em uso no momento", font=ed._font(14), fill=FAINT)
        return
    for name, (b, mode) in zip(view.providers, slots):
        d.rounded_rectangle((b.x, b.y, b.x + b.w - 1, b.y + b.h - 1), radius=8, fill=PANEL)
        if mode == "wide":
            d.text((b.x + 14, b.y + 11), ed._fit(d, name, ed._font_bold(18), b.w - 28), font=ed._font_bold(18), fill=TEXT)
            d.ellipse((b.x + 14, b.y + 44, b.x + 22, b.y + 52), outline=FAINT, width=1)
            d.text((b.x + 30, b.y + 39), "consumo indisponível", font=ed._font(14), fill=FAINT)
        else:
            size = 15 if b.h >= 40 else 13
            mark = int(d.textlength("—", font=ed._font(size)))
            d.text((b.x + 12, b.y + (b.h - size) // 2 - 1), ed._fit(d, name, ed._font_bold(size), b.w - 36 - mark),
                   font=ed._font_bold(size), fill=TEXT)
            d.text((b.x + b.w - 12 - mark, b.y + (b.h - size) // 2 - 1), "—", font=ed._font(size), fill=FAINT)


# ---------------------------------------------------------------- quadro
def render(view, mascots: List, geom, now: float):
    """Quadro 1280x720 da composição orbital (mesma ordem de `view.members`)."""
    banner = bool(view.banner)
    img = _background(banner).copy()
    d = ed._Pen(ImageDraw.Draw(img))
    # cabeçalho e faixa do canal
    bx, by, bh = BAR
    d.text((bx, 8), "echo.", font=ed._font_bold(34), fill=TEXT)
    _spaced(d, bx + int(d.textlength("echo.", font=ed._font_bold(34))) + 14, 26, "MISSION CONTROL", ed._font_bold(13), FAINT, 4)
    if view.tag or banner:
        label, dot = ("SEM FONTE" if banner else view.tag), (ALERT if banner else GREEN)
        font = ed._font_bold(14)
        x = W - bx - int(d.textlength(label, font=font))
        d.text((x, 23), label, font=font, fill=dot)
        d.ellipse((x - 18, 28, x - 10, 36), fill=dot)
    working = sum(1 for m in view.members if m.state == "WORKING")
    summary = "%d agente%s" % (len(view.members), "" if len(view.members) == 1 else "s") if banner else \
        "%d WORKING / %d agente%s" % (working, len(view.members), "" if len(view.members) == 1 else "s")
    sfont = ed._font(16)
    d.text((W - bx - 16 - int(d.textlength(summary, font=sfont)), by + (bh - 18) // 2), summary, font=sfont, fill=MUTED)
    d.text((bx + 34, by + (bh - 24) // 2), ed._fit(d, view.channel, ed._font_bold(21), 760), font=ed._font_bold(21), fill=TEXT)
    # centros (cx, cy, raio) na ordem dos membros
    rest = iter(geom.rings)
    centers = [geom.lead_ring if m.lead else next(rest) for m in view.members]
    nfont = ed._font(STATE_PT)
    lines = [_name_line(d, m) for m in view.members]
    halves = [max(int(d.textlength(t, font=f)), int(d.textlength(m.state or "—", font=nfont))) // 2 + 4
              for m, (t, f) in zip(view.members, lines)]
    shown = routes(view.links, centers, halves) if view.links and not banner else []   # mesma lista: faixa e desenho
    for k, (_, _, directed, pts) in enumerate(shown):
        _draw_link(img, pts, directed, now, k)
    for i, (member, mascot, (cx, cy, r)) in enumerate(zip(view.members, mascots, centers)):
        working_now = member.state == "WORKING" and not banner
        if banner:
            stroke, sa, fa = DIM_RING, 150, 0
        else:
            stroke, sa, fa = (GREEN, 175, 22) if working_now else (UNKNOWN_RING, UNKNOWN_RING_A, 14)
        _paste_ring(img, cx, cy, r, stroke, sa, stroke, fa)
        if member.lead:
            _paste_ring(img, cx, cy, r + 6, DIM_RING if banner else GOLD_RING, 150 if banner else 230, GOLD_RING, 0)
            pill = ed._font_bold(13)
            pw = int(d.textlength("LÍDER", font=pill)) + 20
            d.rounded_rectangle((cx - pw // 2, cy - r - 20, cx + pw // 2, cy - r - 3), radius=8, fill=BG,
                                outline=DIM_RING if banner else GOLD_RING, width=1)
            _centered(d, cx, cy - r - 18, "LÍDER", pill, DIM_RING if banner else GOLD_RING)
        layer = mascot.layer(now)
        img.paste(layer, (cx - layer.width // 2, cy - layer.height // 2), layer)
        text, font = lines[i]
        label = member.state or "—"
        half = halves[i]
        d.rectangle((cx - half, cy + r + em.LABEL_GAP - 1, cx + half, cy + r + em.LABEL_GAP + em.NAME_H + em.STATE_H), fill=BG)
        _centered(d, cx, cy + r + em.LABEL_GAP, text, font, MUTED if banner else TEXT)   # sobre fundo liso: ligação não cobre texto
        colour = GREEN if working_now else UNKNOWN_TEXT if member.state or banner else (60, 62, 72)
        _centered(d, cx, cy + r + em.LABEL_GAP + em.NAME_H, label, nfont, colour)
    # faixa de associação operacional
    strip = geom.strip
    if banner:
        d.text((strip.x + 16, strip.y + 11), ed._fit(d, view.banner, ed._font_bold(17), strip.w - 32), font=ed._font_bold(17),
               fill=TEXT)
    else:
        names = [_short(d, m) for m in view.members]
        font, room = ed._font(STRIP_PT), strip.w - 60
        if shown:
            def line(label):
                return "Associação operacional · " + "   ·   ".join(
                    "%s %s %s" % (label(names[a]), "→" if directed else "/", label(names[b]))
                    for a, b, directed, _ in shown)
            text = line(str)
            if d.textlength(text, font=font) > room:       # encurta os nomes, nunca esconde um par desenhado
                each = int((room - d.textlength(line(lambda n: "..."), font=font)) / (2 * len(shown)))
                text = line(lambda n: ed._fit(d, n, font, each))
            dot, colour = VIOLET, TEXT
        else:
            note = "indisponível nesta leitura" if view.links_off else "sem evidência exibível nesta fonte"
            text, dot, colour = "Associação operacional · " + note, FAINT, FAINT
        d.ellipse((strip.x + 14, strip.y + (strip.h - 8) // 2, strip.x + 22, strip.y + (strip.h + 8) // 2), fill=dot)
        d.text((strip.x + 34, strip.y + (strip.h - STRIP_PT) // 2 - 1), ed._fit(d, text, font, room), font=font, fill=colour)
    _footer(d, view, geom)
    return img
