"""Echo CP 015: painel Provider Usage (um cartão por provedor, 166 px fixos). Dados SINTÉTICOS; sem USB, rede ou coleta."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image, ImageChops, ImageDraw  # noqa: E402

import echo_agy_usage as ea  # noqa: E402
import echo_demo as ed  # noqa: E402
import echo_grok_usage as eg  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_orbit  # noqa: E402
import echo_provider_usage as pu  # noqa: E402
from test_echo_mascots import Spy, members_of, needs_oa  # noqa: E402

BG = echo_orbit.BG


def ok(pct, window, cd=""):
    return eg.Card("ok", pct, window, cd)


def pair(name, group, a, b):
    """Cartões por janela, como a coleta os entrega."""
    out = []
    for window, card in (("5h", a), ("semanal", b)):
        if card is not None:
            out.append(ea.AgyCard("%s %s" % (name, window), "%s · %s" % (name, group) if group else name, card))
    return tuple(out)


def view(names, usage=None, banner=None):
    members = members_of(6)
    base = ed.build_view("Echo", "id00", members, {"id00": "codex"}, banner, usage=usage)
    return ed.View(base.channel, base.members, base.banner, tuple(names), base.links, base.tag, base.links_off, base.usage, base.agy)


AGY = pair("Antigravity", "Gemini Models", ok(95, "5h", "1h 22min"), ok(98, "semanal", "6d 2h"))
CODEX = pair("Codex", "", ok(34, "5h", "1h 10min"), ok(88, "semanal", "4d 3h"))
FULL_USAGE = ea.UsageSet(ok(93, "semanal", "6d 15h"), AGY, CODEX)
SLOTS5 = ["Antigravity 5h", "Antigravity semanal", "Codex 5h", "Codex semanal", "Grok", "Claude", "OpenCode"]


def cards(names=SLOTS5, usage=FULL_USAGE):
    return pu.cards_for(view(names, usage))


class FontSpy:
    """Registra (texto, tamanho da fonte, caixa) de tudo o que é desenhado, sem OCR."""

    def __enter__(self):
        self.items = []
        pu._panel.cache_clear()
        real = ImageDraw.ImageDraw.text

        def spy(draw, xy, text, *a, **kw):
            font = kw.get("font")
            self.items.append((text, getattr(font, "size", None), draw.textbbox(xy, text, font=font, anchor=kw.get("anchor"))))
            return real(draw, xy, text, *a, **kw)
        self._patch = mock.patch.object(ImageDraw.ImageDraw, "text", spy)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()


def paint(v):
    img = Image.new("RGB", (em.W, em.H), BG)
    pu._panel.cache_clear()
    pu.paint(img, v, em.FOOTER)
    return img


class Merge(unittest.TestCase):
    def test_one_card_per_provider_in_alphabetical_order_with_windows_short_first(self):
        got = cards()
        self.assertEqual([c.name for c in got], ["Antigravity", "Codex", "Grok", "Claude", "OpenCode"])   # ordem de view.providers
        antigravity = next(c for c in got if c.name == "Antigravity")
        self.assertEqual([(w.label, w.percent) for w in antigravity.windows], [("5H", 95), ("7D", 98)])
        self.assertEqual(antigravity.group, "Gemini Models")
        codex = next(c for c in got if c.name == "Codex")
        self.assertEqual([(w.label, w.percent) for w in codex.windows], [("5H", 34), ("7D", 88)])
        self.assertEqual(codex.group, "")
        grok = next(c for c in got if c.name == "Grok")
        self.assertEqual([(w.label, w.percent) for w in grok.windows], [("7D", 93)])
        for name in ("Claude", "OpenCode"):
            card = next(c for c in got if c.name == name)
            self.assertEqual((card.state, card.windows), ("unavailable", ()))

    def test_windows_are_independent_per_provider_single_and_monthly(self):
        mensal = pu.cards_for(view(["Grok"], ea.UsageSet(ok(40, "mensal", "20d 1h"), (), ())))[0]
        self.assertEqual([(w.label, w.percent, w.countdown) for w in mensal.windows], [("MÊS", 40, "20d 1h")])
        only_short = pu.cards_for(view(["Codex 5h"], ea.UsageSet(None, (), pair("Codex", "", ok(12, "5h", "2h"), None))))[0]
        self.assertEqual([(w.label, w.percent) for w in only_short.windows], [("5H", 12)])

    def test_mixed_groups_are_never_collapsed_into_one_group(self):
        a = ea.AgyCard("Antigravity 5h", "Antigravity · Pro", ok(72, "5h", "3h"))
        b = ea.AgyCard("Antigravity semanal", "Antigravity · Flash", ok(18, "semanal", "2d"))
        card = pu.cards_for(view(["Antigravity 5h", "Antigravity semanal"], ea.UsageSet(None, (a, b), ())))[0]
        self.assertEqual(card.group, pu.MIXED_GROUPS)

    def test_expired_window_keeps_no_old_percent_and_mixed_states(self):
        stale5 = pair("Antigravity", "Gemini Models", eg.STALE, ok(98, "semanal", "6d 2h"))
        card = pu.cards_for(view(["Antigravity 5h", "Antigravity semanal"], ea.UsageSet(None, stale5, ())))[0]
        self.assertEqual([(w.label, w.percent, w.countdown) for w in card.windows], [("5H", None, ""), ("7D", 98, "6d 2h")])
        self.assertEqual(card.state, "ok")                                      # a semanal ainda vale
        both = pair("Antigravity", "Gemini Models", eg.STALE, eg.STALE)
        card = pu.cards_for(view(["Antigravity 5h", "Antigravity semanal"], ea.UsageSet(None, both, ())))[0]
        self.assertEqual((card.state, [w.percent for w in card.windows]), ("stale", [None, None]))

    def test_neutral_slots_and_grok_states(self):
        neutral = pu.cards_for(view(["Antigravity"], ea.UsageSet(None, (ea.AgyCard("Antigravity", "Antigravity", eg.STALE),), ())))[0]
        self.assertEqual((neutral.state, neutral.windows), ("stale", ()))
        for state in (eg.STALE, eg.UNAVAILABLE):
            grok = pu.cards_for(view(["Grok"], ea.UsageSet(state, (), ())))[0]
            self.assertEqual((grok.state, grok.windows), (state.state, ()))
        self.assertEqual(pu.cards_for(view([], None)), ())

    def test_short_countdown(self):
        for raw, want in (("3h 12min", "3h12m"), ("12min", "12m"), ("2d 4h", "2d 4h"), ("<1min", "<1m"), ("", "")):
            self.assertEqual(pu.short_countdown(raw), want, raw)


@needs_oa
class Colours(unittest.TestCase):
    def column(self, size, percents):
        tile = pu._rings(size, percents, "ok")
        mid = size // 2
        return [tile.getpixel((mid, y)) for y in range(size // 2) if tile.getpixel((mid, y))[3] > 200]

    @staticmethod
    def near(px, rgb, tol=40):
        return all(abs(px[i] - rgb[i]) <= tol for i in range(3))

    def test_outer_ring_is_the_short_window_and_inner_the_weekly_each_with_its_own_colour(self):
        for outer, inner in ((34, 88), (95, 98), (10, 60), (88, 12), (50, 51)):
            col = self.column(76, (outer, inner))
            self.assertTrue(self.near(col[0], ed.usage_color(outer)), (outer, inner, col[0]))     # mais externo
            inner_px = [p for p in col if self.near(p, ed.usage_color(inner))]
            self.assertTrue(inner_px, (outer, inner))
            self.assertTrue(self.near(col[-1], ed.usage_color(inner)) or inner_px, (outer, inner))

    def test_colour_thresholds_use_the_existing_scale(self):
        for pct, want in ((51, echo_orbit.GREEN), (50, echo_orbit.GOLD_RING), (21, echo_orbit.GOLD_RING), (20, ed.USAGE_RED)):
            self.assertEqual(ed.usage_color(pct), want, pct)

    def test_stale_window_ring_is_dashed_amber_not_the_old_value_colour(self):
        tile = pu._rings(76, (None, 98), "ok")
        self.assertEqual(sum(1 for p in tile.getdata() if p[3] > 200 and self.near(p, pu.STALE_RING, 8)) > 0, True)
        tile = pu._rings(76, (None, None), "stale")
        self.assertFalse(any(p[3] > 200 and self.near(p, echo_orbit.GREEN, 8) for p in tile.getdata()))


@needs_oa
class Text(unittest.TestCase):
    def test_sizes_pct_31_at_five_resets_16_everywhere_and_36_up_to_four(self):
        self.assertEqual((pu.SIZES["small"]["pct"], pu.SIZES["large"]["pct"], pu.RESET_PT), (31, 36, 16))
        for names, want in ((SLOTS5, 31), (["Antigravity 5h", "Antigravity semanal", "Grok"], 36), (["Grok"], 36)):
            with FontSpy() as spy:
                paint(view(names, FULL_USAGE))
            sizes = {size for t, size, _ in spy.items if t.endswith("%") and "/" not in t}
            self.assertEqual(sizes, {want}, names)
            reset = [size for t, size, _ in spy.items if t.startswith(("5H ", "reset "))]
            self.assertTrue(reset and set(reset) == {16}, (names, reset))

    def test_window_labels_group_and_reset_line_are_explicit(self):
        with Spy() as spy:
            paint(view(SLOTS5, FULL_USAGE))
        shown = [t for t, _ in spy.items]
        self.assertEqual(shown.count("5H"), 2)
        self.assertEqual(shown.count("7D"), 3)
        for t in ("Antigravity", "Codex", "Grok", "Claude", "OpenCode", "Gemini Models", "95%", "98%", "34%", "88%", "93%",
                  "5H 1h22m · 7D 6d 2h", "5H 1h10m · 7D 4d 3h", "reset 6d 15h", "indisponível"):
            self.assertIn(t, shown)
        self.assertEqual(shown.count("indisponível"), 2)

    def test_stale_and_expired_values_are_never_presented_as_current(self):
        stale = pair("Antigravity", "Gemini Models", eg.STALE, ok(98, "semanal", "6d 2h"))
        with Spy() as spy:
            paint(view(["Antigravity 5h", "Antigravity semanal", "Codex", "Grok"],
                       ea.UsageSet(eg.STALE, stale, (ea.AgyCard("Codex", "Codex", eg.UNAVAILABLE),))))
        shown = [t for t, _ in spy.items]
        self.assertEqual([t for t in shown if t.endswith("%")], ["98%"])           # só o que está vigente
        self.assertIn("5H desatualizado · 7D 6d 2h", shown)
        self.assertIn("desatualizado", shown)                                       # Grok vencido
        self.assertIn("indisponível", shown)                                        # Codex sem coleta
        self.assertEqual(shown.count("—"), 3)                                       # 5H vencida, Grok e Codex

    def test_group_label_sits_beside_the_title_without_overlapping_it(self):
        with Spy() as spy:
            paint(view(SLOTS5, FULL_USAGE))
        group = next(b for t, b in spy.items if t == "Gemini Models")
        title = next(b for t, b in spy.items if t == "Antigravity")
        self.assertLessEqual(title[2], group[0])                                    # nome e grupo lado a lado, sem sobrepor

    def test_every_count_fits_without_clipping_or_overlap_inside_the_card(self):
        pools = (["Grok"], ["Antigravity 5h", "Antigravity semanal", "Codex"],
                 ["Antigravity 5h", "Antigravity semanal", "Codex", "Grok"], SLOTS5)
        for usage in (FULL_USAGE, ea.UsageSet(eg.STALE, pair("Antigravity", "Pro", eg.STALE, eg.STALE), ()),
                      ea.UsageSet(ok(100, "semanal", "23d 23h"), pair("Antigravity", "Gemini 3 Pro Preview", ok(100, "5h", "4h 59min"),
                                                                       ok(100, "semanal", "6d 23h")), pair("Codex", "", ok(8, "5h", "59min"), ok(0, "semanal", "<1min")))):
            for names in pools:
                v = view(names, usage)
                n = len(pu.cards_for(v))
                slots = em.provider_slots(n)
                with Spy() as spy:
                    paint(v)
                items = [(t, b) for t, b in spy.items if t and not t.startswith("PROVIDER")]
                self.assertTrue(items)
                for i, (t, b) in enumerate(items):
                    self.assertTrue(any(s.x <= b[0] and b[2] <= s.x + s.w and s.y <= b[1] and b[3] <= s.y + s.h for s in slots), (n, t, b))
                    self.assertNotIn("...", t)
                    for u, c in items[i + 1:]:
                        self.assertFalse(b[0] < c[2] and c[0] < b[2] and b[1] < c[3] and c[1] < b[3], (n, t, u))


@needs_oa
class Frame(unittest.TestCase):
    def render(self, v, t=1.0):
        members = members_of(6)
        mascots, geom = em.build([m[0] for m in members], "id00")
        return ed.render_mascot_view(v, mascots, geom, t)

    def test_container_is_166px_fixed_and_nothing_is_drawn_below_it(self):
        for names, usage in (([], None), (["Grok"], FULL_USAGE), (SLOTS5, FULL_USAGE), (SLOTS5 + ["X%d" % i for i in range(6)], FULL_USAGE)):
            img = self.render(view(names, usage))
            self.assertEqual((em.FOOTER.y, em.FOOTER.h), (540, 166))
            below = img.crop((0, em.FOOTER.y + em.FOOTER.h, 1280, 720))
            self.assertEqual(below.getcolors(10), [(below.width * below.height, BG)])
            self.assertEqual(img.getpixel((em.FOOTER.x + 3, em.FOOTER.y + 80)), pu.PANEL)       # fundo do contêiner

    def test_provider_count_changes_only_the_footer_pixels(self):
        one = self.render(view(["Grok"], FULL_USAGE))
        five = self.render(view(SLOTS5, FULL_USAGE))
        box = (0, 0, 1280, em.FOOTER.y)
        self.assertIsNone(ImageChops.difference(one.crop(box), five.crop(box)).getbbox())          # órbita e faixa intactas
        self.assertIsNotNone(ImageChops.difference(one, five).getbbox())

    def test_single_card_is_centred_and_cards_use_the_available_width(self):
        for n in range(1, 6):
            slots = em.provider_slots(n)
            self.assertEqual((slots[0].x - em.FOOTER.x) - (em.FOOTER.x + em.FOOTER.w - slots[-1].x - slots[-1].w), 0)
        single = em.provider_slots(1)[0]
        self.assertEqual(single.x + single.w // 2, 640)

    def test_orbit_keeps_six_mascotinhos_with_unchanged_size_and_all_inside_the_area(self):
        self.assertEqual((em.LEAD_R, em.SAT_R, em.LEAD_MASCOT_H, em.SAT_MASCOT_H), (77, 64, 128, 106))
        for sats in range(1, 8):
            g = em.geometry(sats, True)
            self.assertEqual((g.layout, em.orbit_fits(g)), ("orbit", True), sats)
            self.assertEqual((g.footer, g.strip), (em.FOOTER, em.STRIP))
            for b in list(g.tiles) + [g.lead]:
                self.assertTrue(em.AREA_TOP <= b.y and b.y + b.h <= em.AREA_BOTTOM <= em.STRIP.y, (sats, b))
        self.assertEqual(em.geometry(8, True).layout, "grid")

    def test_association_strip_and_links_stay_between_header_and_container(self):
        members = members_of(6)
        v = ed.build_view("Echo", "id00", members, {"id00": "codex", "id01": "claude"}, links=(("id00", "id01", True),),
                          usage=FULL_USAGE)
        v = ed.View(v.channel, v.members, v.banner, tuple(SLOTS5), v.links, v.tag, v.links_off, v.usage, v.agy)
        mascots, geom = em.build([m[0] for m in members], "id00")
        with Spy() as spy:
            ed.render_mascot_view(v, mascots, geom, 1.0)
        strip = [b for t, b in spy.items if t.startswith("Associação operacional")]
        self.assertEqual(len(strip), 1)
        s = em.STRIP
        self.assertTrue(s.y <= strip[0][1] and strip[0][3] <= s.y + s.h and s.x <= strip[0][0] and strip[0][2] <= s.x + s.w)
        self.assertEqual(echo_orbit.LINK_Y, (100, em.AREA_BOTTOM))
        self.assertLess(em.AREA_BOTTOM, em.STRIP.y)
        self.assertLess(em.STRIP.y + em.STRIP.h, em.FOOTER.y)

    def test_more_than_five_providers_fall_back_to_chips_without_omitting_any(self):
        names = ["P%d" % i for i in range(1, 9)]
        with Spy() as spy:
            paint(view(names, None))
        shown = [t for t, _ in spy.items]
        for name in names:
            self.assertIn(name, shown)

    def test_messages_banner_and_no_provider(self):
        with Spy() as spy:
            paint(view([], None))
        self.assertTrue(any("Nenhum provedor" in t for t, _ in spy.items))
        with Spy() as spy:
            paint(view(["Grok"], FULL_USAGE, banner="FONTE INDISPONÍVEL"))
        shown = [t for t, _ in spy.items]
        self.assertTrue(any("Provedores indisponíveis" in t for t in shown))
        self.assertNotIn("Grok", shown)

    def test_panel_is_cached_by_content_and_changes_with_the_data(self):
        pu._panel.cache_clear()
        img = Image.new("RGB", (em.W, em.H), BG)
        v1 = view(SLOTS5, FULL_USAGE)
        pu.paint(img, v1, em.FOOTER)
        pu.paint(img, v1, em.FOOTER)
        info = pu._panel.cache_info()
        self.assertEqual((info.misses, info.hits), (1, 1))
        other = ea.UsageSet(ok(10, "semanal", "6d 15h"), AGY, CODEX)
        img2 = Image.new("RGB", (em.W, em.H), BG)
        pu.paint(img2, view(SLOTS5, other), em.FOOTER)
        self.assertEqual(pu._panel.cache_info().misses, 2)
        self.assertIsNotNone(ImageChops.difference(img, img2).getbbox())


if __name__ == "__main__":
    unittest.main()
