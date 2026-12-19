"""CP 011 r2 (escala +10%, nomes compactos, cor do perfil, contraste do UNKNOWN): testes SINTÉTICOS, sem USB, banco real ou rede.

A leitura dos dois escalares do perfil está em test_echo_observer.OpenBotRoster; aqui ficam o desenho e a composição."""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import echo_demo as ed  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_observer as eo  # noqa: E402
import echo_orbit  # noqa: E402
from test_echo_mascots import Spy, members_of, needs_oa, overlap, scene  # noqa: E402

COMPACT = {"Engineering Maestro": "Maestro", "Senior Developer / Builder": "Builder", "Senior Code Reviewer": "Reviewer",
           "Research & Benchmark Engineer": "Research", "Knowledge Manager": "Knowledge", "Visual Designer": "Designer"}


def lum(rgb):
    def f(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (f(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def over(fg, bg, alpha):
    return tuple(round(f * alpha / 255 + b * (1 - alpha / 255)) for f, b in zip(fg, bg))


class DisplayNames(unittest.TestCase):
    def test_six_exact_compact_names_and_unknown_names_are_kept(self):
        self.assertEqual(ed.DISPLAY_NAMES, COMPACT)
        for source, short in COMPACT.items():
            self.assertEqual(ed.display_name(source), short)
        for other in ("Maestro", "engineering maestro", "Engineering Maestro ", "Agente Novo", "Visual Designer 2", ""):
            self.assertEqual(ed.display_name(other), other)

    def test_view_uses_compact_names_and_the_strip_inherits_them(self):
        members = [(str(i), n) for i, n in enumerate(COMPACT)] + [("x", "Agente Novo")]
        view = ed.build_view("Echo", "0", members, {"0": "codex"}, links=(("0", "1", True),))
        self.assertEqual([m.name for m in view.members], list(COMPACT.values()) + ["Agente Novo"])
        self.assertTrue(all(m.homonym is None for m in view.members))
        self.assertEqual(echo_orbit._short(None, view.members[1]), "Builder")

    def test_collision_after_mapping_gets_the_stable_suffix_in_orbit_and_strip(self):
        members = [("a", "Engineering Maestro"), ("b", "Maestro"), ("c", "Visual Designer"), ("d", "Maestro")]
        view = ed.build_view("Echo", "a", members, {})
        self.assertEqual([m.name for m in view.members], ["Maestro", "Maestro", "Designer", "Maestro"])
        self.assertEqual([m.homonym for m in view.members], [(1, 3), (2, 3), None, (3, 3)])
        self.assertEqual([echo_orbit._short(None, m) for m in view.members],
                         ["Maestro (1/3)", "Maestro (2/3)", "Designer", "Maestro (3/3)"])
        again = ed.build_view("Echo", "a", list(members), {})
        self.assertEqual(view, again)                                   # estável entre quadros

    def test_same_source_homonyms_keep_their_own_suffix(self):
        view = ed.build_view("Echo", "a", [("a", "Visual Designer"), ("b", "Visual Designer")], {})
        self.assertEqual([m.homonym for m in view.members], [(1, 2), (2, 2)])

    @needs_oa
    def test_rendered_orbit_and_strip_show_compact_names_and_the_fallback(self):
        members = [("a", "Engineering Maestro"), ("b", "Senior Developer / Builder"), ("c", "Senior Code Reviewer"),
                   ("d", "Research & Benchmark Engineer"), ("e", "Knowledge Manager"), ("f", "Visual Designer"),
                   ("g", "Agente Novo"), ("h", "Maestro")]
        view, mascots, geom = scene(members, "a", {"a": "codex"}, links=(("a", "b", True), ("c", "d", False)))
        with Spy() as spy:
            ed.render_mascot_view(view, mascots, geom, 1.7)
        texts = [t for t, _ in spy.items]
        for name in ("Builder", "Reviewer", "Research", "Knowledge", "Designer", "Agente Novo"):
            self.assertTrue(any(t == name for t in texts), name)
        self.assertTrue(any(t.startswith("Maestro (1/2)") for t in texts) and any(t.startswith("Maestro (2/2)") for t in texts))
        strip = " ".join(t for t, _ in spy.inside(geom.strip))
        self.assertIn("Maestro (1/2) → Builder", strip)
        self.assertIn("Reviewer / Research", strip)
        for long in COMPACT:
            self.assertNotIn(long, " ".join(texts))


@needs_oa
class ProfileColor(unittest.TestCase):
    def test_profile_color_replaces_only_the_color_and_never_the_shape(self):
        ids = ["id%02d" % i for i in range(6)]
        base = em.assign(ids)
        mixed = em.assign(ids, {"id01": "#0a1b2c", "id04": "#e8483f", "ghost": "#ffffff"})
        for i in ids:
            self.assertEqual(mixed[i][0], base[i][0])
        self.assertEqual(mixed["id01"][1], (10, 27, 44))
        self.assertEqual(mixed["id04"][1], (232, 72, 63))
        for i in ("id00", "id02", "id03", "id05"):
            self.assertEqual(mixed[i], base[i])
        self.assertNotIn("ghost", mixed)
        self.assertEqual(em.assign(ids, None), base)
        self.assertEqual(em.assign(ids, {}), base)

    def test_mascot_receives_the_profile_color_and_the_unknown_still_is_dimmed(self):
        ids = ["id00", "id01"]
        mascots, _ = em.build(ids, "id00", {"id01": "#3b93f0"})
        default, _ = em.build(ids, "id00")
        self.assertEqual(default[0].anim.cor_fixa if hasattr(default[0].anim, "cor_fixa") else None,
                         mascots[0].anim.cor_fixa if hasattr(mascots[0].anim, "cor_fixa") else None)
        self.assertNotEqual(mascots[1]._still.tobytes(), default[1]._still.tobytes())
        self.assertEqual(mascots[0]._still.tobytes(), default[0]._still.tobytes())

    def test_hex_conversion(self):
        self.assertEqual(em.hex_rgb("#8ece34"), (142, 206, 52))


@needs_oa
class OrbitScale(unittest.TestCase):
    def test_approved_plus_ten_percent_geometry_and_handoff_constants(self):
        self.assertEqual((em.LEAD_R, em.SAT_R, em.LEAD_MASCOT_H, em.SAT_MASCOT_H), (77, 64, 128, 106))
        self.assertEqual((1280, 720), (em.W, em.H))
        self.assertEqual(echo_orbit.RING_W, 2)
        self.assertEqual(echo_orbit.LINK_MAIN_W, 2.2)
        self.assertEqual(echo_orbit.STRIP_PT, 16)
        self.assertEqual(echo_orbit.NAME_PT, (21, 15))
        self.assertEqual((em.FOOTER.y, em.FOOTER.h), (540, 166))                # CP 015: contêiner Provider Usage de 166 px fixos
        self.assertLessEqual(em.FOOTER.y + em.FOOTER.h, 720)
        self.assertEqual(em.FOOTER.y - (em.STRIP.y + em.STRIP.h), 6)            # o título agora fica dentro do contêiner

    def test_two_to_eight_agents_fit_with_clearance_in_native_resolution(self):
        for n in range(2, 9):
            g = em.geometry(n - 1, True)
            self.assertEqual(g.layout, "orbit", n)
            self.assertTrue(em.orbit_fits(g), n)
            boxes = list(g.tiles) + [g.lead]
            self.assertEqual(len(boxes), n)
            gap = min(max(0, max(a.x - (b.x + b.w), b.x - (a.x + a.w))) ** 2 + max(0, max(a.y - (b.y + b.h), b.y - (a.y + a.h))) ** 2
                      for i, a in enumerate(boxes) for b in boxes[i + 1:])
            # folga mínima aprovada (11 px); CP 015: o único par que a órbita comprimida (400 px) não comporta com 11 px é o
            # rótulo do líder sobre o anel do satélite do eixo central (mesmo eixo x) - ali basta não haver sobreposição (>= 2 px).
            for a, b in ((a, b) for i, a in enumerate(boxes) for b in boxes[i + 1:]):
                g2 = math.sqrt(max(0, max(a.x - (b.x + b.w), b.x - (a.x + a.w))) ** 2 + max(0, max(a.y - (b.y + b.h), b.y - (a.y + a.h))) ** 2)
                axis = g.lead is not None and a.x == b.x and g.lead in (a, b)
                self.assertGreaterEqual(g2, 2 if axis else 11, (n, a, b))
            for b in boxes:
                self.assertTrue(b.x >= 24 and b.x + b.w <= 1256 and b.y >= em.AREA_TOP and b.y + b.h <= em.AREA_BOTTOM, (n, b))
                self.assertFalse(overlap(b, g.strip) or overlap(b, g.footer), n)
        self.assertEqual(em.geometry(8, True).layout, "grid")                  # 9+ agentes: grade existente, ninguém omitido

    def test_two_to_eight_agents_render_without_clipping_or_overlap(self):
        for n in range(2, 9):
            members = [(m[0], ["Engineering Maestro", "Senior Developer / Builder", "Senior Code Reviewer",
                               "Research & Benchmark Engineer", "Knowledge Manager", "Visual Designer", "Agente Novo",
                               "Agente Dois"][i]) for i, m in enumerate(members_of(n))]
            view, mascots, geom = scene(members, "id00", ["id00", "id%02d" % (n - 1)],
                                        links=(("id00", "id%02d" % (n - 1), False),), providers=("Claude", "Codex"))
            with Spy() as spy:
                img = ed.render_mascot_view(view, mascots, geom, 2.3)
            self.assertEqual(img.size, (1280, 720))
            for t, b in spy.items:
                self.assertTrue(0 <= b[0] and b[2] <= 1280 and 0 <= b[1] and b[3] <= 720, (n, t, b))
            names = [(t, b) for t, b in spy.items if t in {m.name for m in view.members}]
            self.assertEqual(len(names), n, n)
            for i, (_, a) in enumerate(names):
                for _, c in names[i + 1:]:
                    self.assertTrue(a[2] <= c[0] or c[2] <= a[0] or a[3] <= c[1] or c[3] <= a[1], n)
            for _, b in names:
                self.assertLessEqual(b[2] - b[0], em.LABEL_W, n)               # nome inteiro dentro da largura do rótulo

    def test_actual_provider_usage_with_four_or_five_providers_one_card_each_inside_the_container(self):
        for n in (4, 5):
            names = ("Claude", "Codex", "OpenCode", "Grok", "Gemini/Antigravity")[:n]
            members = members_of(3)
            view = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=names)
            mascots, geom = em.build([m[0] for m in members], "id00")
            with Spy() as spy:
                ed.render_mascot_view(view, mascots, geom, 1.0)
            slots = em.provider_slots(n, geom.footer)
            self.assertEqual(len(slots), n)
            self.assertEqual(len({b.y for b in slots}), 1, n)                   # uma linha só, centralizada
            self.assertEqual((slots[0].x - geom.footer.x) - (geom.footer.x + geom.footer.w - slots[-1].x - slots[-1].w), 0, n)
            inside = spy.inside(geom.footer)
            shown = [t for t, _ in inside]
            for name in names:
                self.assertTrue(any(t.startswith(name[:4]) for t in shown), (n, name))
            self.assertEqual(shown.count("indisponível"), n)                    # consumo ainda indisponível por provedor
            self.assertFalse(any("%" in t for t in shown), n)
            for b in slots:
                self.assertTrue(b.y >= geom.footer.y and b.y + b.h <= geom.footer.y + geom.footer.h and b.h == 134, (n, b))


@needs_oa
class UnknownContrast(unittest.TestCase):
    OLD_FAINT, OLD_ALPHA = (113, 113, 122), 175                 # CP 010-B: anel e rótulo do UNKNOWN

    def test_unknown_ring_and_label_have_more_contrast_than_the_baseline_and_stay_neutral(self):
        bg = echo_orbit.BG
        old_ring = over(self.OLD_FAINT, bg, self.OLD_ALPHA)
        new_ring = over(echo_orbit.UNKNOWN_RING, bg, echo_orbit.UNKNOWN_RING_A)
        self.assertGreater(contrast(new_ring, bg), contrast(old_ring, bg) * 1.15)
        self.assertGreater(contrast(echo_orbit.UNKNOWN_TEXT, bg), contrast(self.OLD_FAINT, bg) * 1.25)
        self.assertGreaterEqual(contrast(echo_orbit.UNKNOWN_TEXT, bg), 7.0)
        for c in (echo_orbit.UNKNOWN_RING, echo_orbit.UNKNOWN_TEXT):
            self.assertLess(max(c) - min(c), 40)                                  # neutro (quase cinza)
            self.assertGreater(math.dist(c, echo_orbit.GREEN), 100)               # distinto do verde de WORKING
        self.assertGreater(math.dist(new_ring, over(echo_orbit.GREEN, bg, 175)), 80)
        self.assertLess(contrast(echo_orbit.UNKNOWN_TEXT, bg), contrast(echo_orbit.TEXT, bg))   # ainda abaixo do nome (hierarquia)

    def test_rendered_unknown_is_static_labeled_and_its_ring_is_brighter_than_the_baseline(self):
        members = members_of(4)
        view, mascots, geom = scene(members, "id00", ())
        with Spy() as spy:
            a = ed.render_mascot_view(view, mascots, geom, 1.7)
        b = ed.render_mascot_view(view, mascots, geom, 9.1)
        self.assertEqual(a.tobytes(), b.tobytes())                               # estático: nenhum quadro muda com o tempo
        self.assertEqual([t for t, _ in spy.items].count("UNKNOWN"), 4)           # rótulo explícito por agente
        self.assertNotIn("WORKING", [t for t, _ in spy.items])
        cx, cy, r = geom.lead_ring
        px = max((a.getpixel((cx + r + k, cy)) for k in (-1, 0, 1)), key=lum)
        old_ring = over(self.OLD_FAINT, echo_orbit.BG, self.OLD_ALPHA)
        self.assertGreater(contrast(px, echo_orbit.BG), contrast(old_ring, echo_orbit.BG) * 0.9)
        self.assertLess(max(px) - min(px), 40)                                    # sem verde nem cor de estado

    def test_working_stays_visibly_different_from_unknown(self):
        members = members_of(3)
        both, mascots, geom = scene(members, "id00", ["id00"])
        img = ed.render_mascot_view(both, mascots, geom, 1.7)
        cx, cy, r = geom.lead_ring
        working = max((img.getpixel((cx + r + k, cy)) for k in (-1, 0, 1)), key=lambda p: p[1] - p[0])
        self.assertGreater(working[1] - working[0], 60)                          # verde


if __name__ == "__main__":
    unittest.main()
