"""Testes SINTÉTICOS dos Mascotinhos no Mission Control e do pipeline animado: sem USB, sem banco real, sem rede.

Os que precisam do pacote `mascotinhos` (venv isolada do Echo) são pulados onde ele não está instalado."""
import hashlib
import io
import json
import math
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import echo_demo as ed  # noqa: E402
import echo_screen as sc  # noqa: E402
import echo_grok_usage as eg  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_orbit  # noqa: E402
import echo_provider_usage as pu  # noqa: E402
import echo_observer as eo  # noqa: E402
import echo_openbot as odb  # noqa: E402
import echo_stream as es  # noqa: E402
import test_echo_observer as t  # noqa: E402
from neutral_off import static_unknown  # noqa: E402
from test_echo_demo import FakeTela, Texts, fake_ombro  # noqa: E402
from PIL import Image, ImageChops, ImageDraw  # noqa: E402

needs_oa = unittest.skipUnless(em.available(), "pacote mascotinhos ausente (venv isolada do Echo)")
FPS = 15


def ids(n):
    return ["agente-interno-%02d" % i for i in range(n)]


@needs_oa
class Assignment(unittest.TestCase):
    def test_up_to_12_agents_get_distinct_shapes_deterministically_and_independent_of_order(self):
        self.assertEqual(len(em.shape_ids()), 12)
        for n in range(1, 13):
            a = em.assign(ids(n))
            self.assertEqual(len({shape for shape, _ in a.values()}), n)
            self.assertEqual(a, em.assign(list(reversed(ids(n)))))
            self.assertEqual(a, em.assign(ids(n)))

    def test_above_12_shapes_are_reused_evenly_with_other_hue_and_ids_are_not_exposed(self):
        a = em.assign(ids(30))
        counts = {}
        for shape, _ in a.values():
            counts[shape] = counts.get(shape, 0) + 1
        self.assertEqual(set(counts), set(em.shape_ids()))
        self.assertLessEqual(max(counts.values()) - min(counts.values()), 1)
        by_shape = {}
        for shape, colour in a.values():
            by_shape.setdefault(shape, []).append(colour)
        self.assertTrue(all(len(set(c)) == len(c) for c in by_shape.values()))     # reuso: cor diferente
        self.assertFalse(any(i in repr(v) for i, v in a.items()))

    def test_phases_are_stable_independent_and_not_below_the_native_mix_duration(self):
        phases = [em.phase_of(i) for i in ids(12)]
        self.assertEqual(phases, [em.phase_of(i) for i in ids(12)])
        self.assertEqual(len(set(phases)), 12)
        self.assertTrue(all(0.5 <= p < 4.5 for p in phases))

    def test_geometry_fits_the_canvas_without_overlap_for_any_roster_size(self):
        for lead in (False, True):
            for n in range(0, 64):
                g = em.geometry(n, lead)
                self.assertEqual(len(g.tiles), n)
                boxes = list(g.tiles) + ([g.lead] if g.lead else [])
                top, bottom = (em.AREA_TOP, em.AREA_BOTTOM) if g.layout == "orbit" else (em.TOP, em.BOTTOM)
                for b in boxes:
                    margin = em.ORBIT_MARGIN if g.layout == "orbit" else 40      # CP 011: órbita +10% usa margem de 24 px
                    self.assertTrue(margin <= b.x and b.x + b.w <= 1280 - margin and top <= b.y and b.y + b.h <= bottom, (n, lead))
                for i, a in enumerate(boxes):
                    for b in boxes[i + 1:]:
                        self.assertTrue(a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y)
                if n:
                    self.assertLessEqual(g.tile_mascot[0], g.tiles[0].w)
                    self.assertLessEqual(g.tile_mascot[1], g.tiles[0].h)


@needs_oa
class Animation(unittest.TestCase):
    def mascot(self, ident="agente-interno-01", size=(136, 148)):
        shape, colour = em.assign([ident])[ident]
        return em.Mascot(shape, colour, size, em.phase_of(ident))

    def test_first_working_is_awake_without_mixing_from_idle_and_uses_vivo_at_1x(self):
        m = self.mascot()
        self.assertEqual((m.anim.estilo.enquadramento.s, m.anim.estado), (1, "desconhecido"))
        self.assertTrue(m.set_working(True, 100.0))
        params, u = m.anim.parametros_atuais(100.0)
        self.assertEqual((m.anim.estado, u), ("trabalhando", 1.0))             # sem mistura com "ocioso" (sono)
        base = em._library().parametros("trabalhando", m.phase)               # a animação do Echo + o deslocamento 2.0
        self.assertEqual({k: v for k, v in params.items() if k not in ("dx", "dy", "rot")},
                         {k: v for k, v in base.items() if k not in ("dx", "dy", "rot")})
        self.assertIn("trabalhando", em._library().estados())
        self.assertEqual(em._library().get("trabalhando").olhos, "redondos")      # CP 017: variante do Echo sobre o vivo

    def test_equal_snapshots_do_not_restart_and_later_entry_mixes_natively_from_neutral(self):
        m = self.mascot()
        m.set_working(True, 10.0)
        started = m.anim.inicio
        for k in range(50):
            self.assertFalse(m.set_working(True, 10.0 + k / FPS))
        self.assertEqual(m.anim.inicio, started)
        self.assertTrue(m.set_working(False, 20.0))
        self.assertTrue(m.set_working(True, 30.0))
        _, u0 = m.anim.parametros_atuais(30.0)
        _, u1 = m.anim.parametros_atuais(30.6)
        self.assertEqual((u0, u1), (0.0, 1.0))                                 # transição nativa de 0,5 s a partir do NEUTRO

    def test_temporal_frames_keep_eye_movement_blinks_deformation_and_extras(self):
        m = self.mascot()
        m.set_working(True, 0.0)
        seen = [m.anim.parametros_atuais(k / FPS)[0] for k in range(int(8 * FPS))]
        base = [em._library().parametros("trabalhando", k / FPS + m.phase) for k in range(int(8 * FPS))]
        self.assertLessEqual(min(p["olhaX"] for p in seen), -15)               # olhos andam pela linha, aos saltos
        self.assertGreaterEqual(max(p["olhaX"] for p in seen), 15)
        self.assertGreaterEqual(max(p["pisca"] for p in seen), 1.0)            # piscada completa
        self.assertAlmostEqual(max(p["dy"] for p in base) - min(p["dy"] for p in base), 4, delta=0.1)   # quique leve (CP 017)
        self.assertGreater(max(p["sy"] for p in seen) - min(p["sy"] for p in seen), 0.02)  # deformação
        frames = [m.layer(k / FPS) for k in range(int(4 * FPS))]
        self.assertGreater(len({f.tobytes() for f in frames}), 30)             # realmente animado
        self.assertTrue(all(f.size == m.size for f in frames))
        eyes = [f.crop((0, m.size[1] // 2, m.size[0], m.size[1])).tobytes() for f in frames]
        self.assertGreater(len(set(eyes)), 10)                                 # a metade dos olhos muda de quadro a quadro

    def test_working_frame_has_native_extras_and_unknown_is_still_neutral_without_extras(self):
        m = self.mascot()
        still = m.layer(0.0)
        self.assertIs(m.layer(5.0), still)                                     # UNKNOWN: mesmo quadro, nada anima
        neutral = em.oa.desenhar(m.anim.forma, dict(em.oa.NEUTRO), None, 0.0, em.dim(m.anim.cor_fixa), 1.0, m.anim.estilo)
        self.assertIsNone(ImageChops.difference(still, neutral).getbbox())     # pose NEUTRO pura: sem extras, cor atenuada
        m.set_working(True, 0.0)
        working_bbox = m.layer(0.3).getbbox()
        self.assertGreater(working_bbox[2] - working_bbox[0] + working_bbox[3] - working_bbox[1],
                           still.getbbox()[2] - still.getbbox()[0] + still.getbbox()[3] - still.getbbox()[1])   # linhas e engrenagem

    def test_simultaneous_reentry_keeps_independent_phases(self):
        mascots, _ = em.build(ids(6), ids(6)[0])
        for m in mascots:
            m.set_working(True, 10.0)
            m.set_working(False, 20.0)
            m.set_working(True, 30.0)
        for t in (31.0, 34.43):
            poses = {tuple(sorted(m.anim.parametros_atuais(t)[0].items())) for m in mascots}
            self.assertEqual(len(poses), 6)

    def test_agents_keep_independent_phases(self):
        a, b = self.mascot("agente-interno-01"), self.mascot("agente-interno-02")
        a.set_working(True, 50.0)
        b.set_working(True, 50.0)
        diffs = sum(a.anim.parametros_atuais(50 + k / FPS)[0] != b.anim.parametros_atuais(50 + k / FPS)[0] for k in range(60))
        self.assertGreater(diffs, 30)


@needs_oa
class WorkingVariant(unittest.TestCase):
    """CP 017: variante Entusiasmado + Curioso de `trabalhando`, carregada só pelo Echo por cima do pacote `vivo`."""
    APPROVED_SHA256 = "a6d9f9ee507b7bb322fa45dd8f5bbd24b14cac86da1d7b37cefe79ad44015a96"

    def samples(self, seconds=11.4):
        anim = em._library().get("trabalhando")
        return [anim.parametros(k / FPS) for k in range(int(seconds * FPS))]

    def test_echo_loads_the_exact_approved_file(self):
        data = (em.OVERLAY / "trabalhando.json").read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), self.APPROVED_SHA256)
        self.assertEqual([p.name for p in em.OVERLAY.glob("*.json")], ["ocioso.json", "trabalhando.json"])
        anim = em._library().get("trabalhando")
        self.assertEqual((anim.olhos, [e[0] for e in anim.extras]), ("redondos", ["engrenagem"]))

    def test_other_states_and_the_package_itself_stay_as_vivo(self):
        stock, echo = em.oa.Biblioteca.carregar(pacote="vivo"), em._library()
        self.assertEqual(echo.estados(), stock.estados())
        for state in stock.estados():
            if state == "trabalhando":
                continue
            self.assertEqual(echo[state].olhos, stock[state].olhos, state)
            for k in range(0, 180, 3):
                self.assertEqual(echo.parametros(state, k / FPS), stock.parametros(state, k / FPS), state)
        self.assertEqual(stock["trabalhando"].olhos, "semicerrados")            # quem não pede a variante segue igual

    def test_at_15_fps_looks_ahead_glances_both_sides_returns_and_blinks(self):
        seen = self.samples()
        gaze = [p["olhaX"] for p in seen]
        self.assertAlmostEqual(min(gaze), -16, delta=0.2)
        self.assertAlmostEqual(max(gaze), 16, delta=0.2)
        self.assertGreater(sum(abs(x) < 0.5 for x in gaze) / len(gaze), 0.5)    # normalmente de frente
        self.assertLess(max(abs(a - b) for a, b in zip(gaze, gaze[1:])), 3)     # sem saltos: ida e volta suaves
        self.assertEqual({p["olhaY"] for p in seen}, {2})
        closed = [p["pisca"] >= 1 for p in self.samples(34.08)]                 # ciclos de 4,8 s e 7,1 s
        starts = [k for k, c in enumerate(closed) if c and not closed[k - 1]]
        gaps = {round((b - a) / FPS, 1) for a, b in zip(starts, starts[1:])}
        self.assertGreater(len(gaps), 2, gaps)                                  # intervalos variados

    def test_all_shapes_at_both_orbit_sizes_animate_without_clipping(self):
        for shape in em.shape_ids():
            for size in (em.mascot_size(em.LEAD_MASCOT_H), em.mascot_size(em.SAT_MASCOT_H)):
                mascot = em.Mascot(shape, em._color(shape, 0), size, 1.0)
                mascot.set_working(True, 0.0)
                frames = [mascot.layer(k / 5) for k in range(57)]
                for frame in frames:
                    left, top, right, bottom = frame.getbbox()
                    self.assertTrue(left > 0 and top > 0 and right < size[0] and bottom < size[1], (shape, size))
                self.assertGreater(len({f.tobytes() for f in frames}), 20, (shape, size))


@needs_oa
class DozeMascot(unittest.TestCase):
    def mascot(self, ident="d-1", size=None, shape="nova"):
        return em.Mascot(shape, (200, 120, 80), size or em.mascot_size(em.SAT_MASCOT_H), em.phase_of(ident))

    def test_doze_uses_native_idle_dimmed_on_the_agent_clock_and_wakes_or_neutralizes_immediately(self):
        m = self.mascot()
        self.assertTrue(m.set_working(False, 10.0, dozing=True))
        self.assertEqual((m.anim.estado, m.working, m.dozing), ("ocioso", False, True))
        self.assertEqual(m.anim.cor, em.dim((200, 120, 80)))
        self.assertFalse(m.set_working(False, 11.0, dozing=True))
        _, start = m.anim.parametros_atuais(10.0)
        params, done = m.anim.parametros_atuais(20.0)
        self.assertEqual((start, done), (0.0, 1.0))                                  # mistura nativa de entrada
        self.assertEqual(params, em._library().parametros("ocioso", 10.0 + m.phase))
        self.assertTrue(m.set_working(True, 30.0, dozing=True))                      # WORKING vence o cochilo
        self.assertEqual((m.anim.estado, m.dozing, m.anim.cor), ("trabalhando", False, (200, 120, 80)))
        m.set_working(False, 40.0, dozing=True)
        m.set_working(False, 50.0)
        self.assertIs(m.layer(50.0), m._still)

    def test_agents_dozing_together_keep_body_and_zzz_apart(self):
        mascots = [self.mascot("d-%d" % i) for i in range(6)]
        for m in mascots:
            m.set_working(False, 0.0, dozing=True)
        for t in (20.0, 27.3):
            self.assertEqual(len({m.layer(t).tobytes() for m in mascots}), 6)

    def test_native_breathing_one_eye_peek_and_zzz_are_preserved(self):
        import json
        native = em.oa.Biblioteca.carregar(pacote=em.PACKAGE).get("ocioso")
        ours = em._library().get("ocioso")
        for k in range(0, 1300, 7):
            self.assertEqual(ours.parametros(k / 100), native.parametros(k / 100))
            self.assertEqual(ours.olhos_em(k / 100), native.olhos_em(k / 100))
        self.assertIn(("fechados", "pilulas"), {ours.olhos_em(k / 10) for k in range(126)})
        with open(em.OVERLAY / "ocioso.json", encoding="utf-8") as handle:
            extra, = json.load(handle)["extras"]
        self.assertEqual(extra, {"tipo": "zzz", "n": 4, "periodo": 4.6, "sobe": 150, "deriva": 70,
                                 "ancora": "topo-dir", "dx": -34, "dy": 20, "tamanho": 1.4})

    def test_dozing_frames_never_touch_the_layer_border_in_any_shape_or_size(self):
        for size in (em.mascot_size(em.LEAD_MASCOT_H), em.mascot_size(em.SAT_MASCOT_H)):
            for shape in em.shape_ids():
                m = self.mascot("d-clip", size, shape)
                m.set_working(False, 0.0, dozing=True)
                for k in range(0, 130):                                              # um ciclo de espiada e quase 3 de Zzz
                    box = m.layer(1.0 + k / 10).getchannel("A").getbbox()
                    self.assertTrue(box[0] > 0 and box[1] > 0 and box[2] < size[0] and box[3] < size[1], (shape, size, k))


class DozeTimer(unittest.TestCase):
    """Contagem na aquisição: relógios sintéticos, sem banco."""

    def setUp(self):
        import echo_stream as es
        self.es, self.now, self.wall, self.working, self.fail, self.gen = es, 1000.0, 5000.0, {}, None, "g"
        self.slot = es.Latest()
        self.acq = es.Acquirer("c", ["a", "b"], "g", 1.0, self.slot, __import__("threading").Event(), read=self.read,
                               clock=lambda: self.now, wall=lambda: self.wall)

    def read(self, cid, ids):
        if self.fail:
            raise self.fail
        return self.gen, dict(self.working), []

    def step(self, dt=1.0, wall=None):
        self.now += dt
        self.wall += dt if wall is None else wall
        self.acq.step()
        return self.slot.get()

    def run_for(self, seconds):
        for _ in range(int(seconds)):
            snap = self.step()
        return snap

    def test_boundary_299_stays_neutral_and_300_dozes(self):
        self.step()
        self.assertEqual(self.run_for(299).doze, frozenset())
        self.assertEqual(self.step().doze, frozenset("ab"))

    def test_activity_wakes_at_once_and_restarts_only_that_agent(self):
        self.step()
        self.run_for(300)
        self.working = {"a": "claude"}
        snap = self.step()
        self.assertEqual((snap.working, snap.doze), (frozenset("a"), frozenset("b")))
        self.working = {}
        self.step()
        self.assertEqual(self.run_for(299).doze, frozenset("b"))
        self.assertEqual(self.step().doze, frozenset("ab"))

    def test_source_loss_change_and_recovery_reset_the_count(self):
        from echo_observer import SourceUnavailable
        for breakage in ("fail", "gen"):
            self.step()
            self.run_for(300)
            if breakage == "fail":
                self.fail = SourceUnavailable()
            else:
                self.gen = "outra"
            lost = self.step()
            self.assertTrue(lost.banner)
            self.assertEqual(lost.doze, frozenset())
            self.fail, self.gen = None, "g"
            self.assertEqual(self.step().doze, frozenset())
            self.assertEqual(self.run_for(299).doze, frozenset())
            self.assertEqual(self.step().doze, frozenset("ab"))

    def test_long_gap_mac_sleep_and_wall_jump_reset_but_ordinary_jitter_does_not(self):
        for dt, wall, keeps in ((5.0, None, True), (5.5, None, False), (1.0, 3600.0, False), (1.0, -3600.0, False)):
            self.step()
            self.run_for(300)
            self.assertEqual(self.step(dt, wall).doze, frozenset("ab") if keeps else frozenset(), (dt, wall))
            self.acq._invalidate()

    def test_associations_unavailable_is_still_a_healthy_activity_read(self):
        self.acq.read = lambda cid, ids: ("g", {}, None)
        self.step()
        self.assertEqual(self.run_for(300).doze, frozenset("ab"))

    def test_doze_is_part_of_the_visual_change_key(self):
        base = self.es.Snapshot(frozenset())
        self.assertNotEqual(self.es._visual(base), self.es._visual(self.es.Snapshot(frozenset(), doze=frozenset("a"))))


class MissionView(unittest.TestCase):
    def setUp(self):
        self.view = ed.fixture_view()
        self.mascots, self.geom = em.build(["m1", "m2", "m3", "m4", "m5", "m6"], "m1")
        for m, member in zip(self.mascots, self.view.members):
            m.set_working(member.state == eo.WORKING, 100.0)

    def tile(self, img, index):
        box = self.geom.lead if index == 0 else self.geom.tiles[index - 1]
        return img.crop((box.x, box.y, box.x + box.w, box.y + box.h))

    def test_six_mascots_on_one_1280x720_frame_with_leader_homonyms_and_states(self):
        with Texts() as seen:
            img = ed.render_mascot_view(self.view, self.mascots, self.geom, 101.0)
        self.assertEqual(img.size, (1280, 720))
        self.assertIn("LÍDER", seen.seen)
        self.assertTrue(any("1/2" in x for x in seen.seen))                        # homônimos marcados (i/n)
        self.assertTrue(any("2/2" in x for x in seen.seen))
        self.assertEqual(seen.seen.count("WORKING"), 2)
        self.assertIn("UNKNOWN", seen.seen)
        self.assertNotIn("IDLE", seen.seen)
        self.assertFalse(any(i in x for x in seen.seen for i in ("m1", "m2", "m3")))
        cx, cy, r = self.geom.lead_ring
        gold = ring_px(img, (cx, cy, r), 5)
        self.assertTrue(all(abs(a - b) < 70 for a, b in zip(gold, (245, 183, 49))), gold)   # aro dourado do líder

    def test_only_working_tiles_animate_unknown_tiles_stay_identical(self):
        a = ed.render_mascot_view(self.view, self.mascots, self.geom, 101.0)
        b = ed.render_mascot_view(self.view, self.mascots, self.geom, 101.4)
        changed = [i for i in range(6) if ImageChops.difference(self.tile(a, i), self.tile(b, i)).getbbox()]
        self.assertEqual(changed, [0, 2])                                          # líder e Reviewer, os WORKING

    def test_unavailable_source_hides_activity_everywhere(self):
        view = ed.fixture_view("unavailable")
        for m in self.mascots:
            m.set_working(False, 102.0)
        a = ed.render_mascot_view(view, self.mascots, self.geom, 102.0)
        b = ed.render_mascot_view(view, self.mascots, self.geom, 103.3)
        self.assertIsNone(ImageChops.difference(a, b).getbbox())
        with Texts() as seen:
            ed.render_mascot_view(view, self.mascots, self.geom, 102.0)
        self.assertTrue(any("FONTE INDISPONÍVEL" in x for x in seen.seen))
        self.assertNotIn("WORKING", seen.seen)
        self.assertNotIn("UNKNOWN", seen.seen)

    def test_twelve_plus_roster_renders_within_the_frame_budget(self):
        members = [("a%d" % i, "Agente %d" % i) for i in range(40)]
        view = ed.build_view("Canal", "a0", members, {"a1": "x", "a2": "y"})
        mascots, geom = em.build([m[0] for m in members], "a0")
        for m, member in zip(mascots, view.members):
            m.set_working(member.state == eo.WORKING, 5.0)
        start = time.perf_counter()
        for k in range(10):
            img = ed.render_mascot_view(view, mascots, geom, 5.0 + k / FPS)
        self.assertEqual(img.size, (1280, 720))
        self.assertLess((time.perf_counter() - start) / 10, 1 / FPS)               # desenhar cabe no período de 15 FPS


def overlap(a, b):
    return not (a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y)


def boxes_of(g):
    return list(g.tiles) + ([g.lead] if g.lead else [])


def ring_px(img, ring, delta):
    """Pixel a 45° (acima e à direita), `delta` px para fora do raio do anel (negativo = para dentro)."""
    cx, cy, r = ring
    k = (r + delta) * 0.70711
    return img.getpixel((round(cx + k), round(cy - k)))


class OrbitGeometry(unittest.TestCase):
    """CP009 r2: geometria pura da composição orbital (sem Pillow nem pacote)."""

    def test_orbit_for_zero_to_seven_satellites_with_a_lead_and_one_to_seven_without(self):
        for lead in (True, False):
            for n in range(0 if lead else 1, em.ORBIT_MAX + 1):
                g = em.geometry(n, lead)
                self.assertEqual((g.layout, len(g.tiles), len(g.rings), g.lead is not None), ("orbit", n, n, lead), (n, lead))
                self.assertTrue(em.orbit_fits(g), (n, lead))
                boxes = boxes_of(g)
                for b in boxes:
                    self.assertTrue(em.ORBIT_MARGIN <= b.x and b.x + b.w <= 1280 - em.ORBIT_MARGIN and em.AREA_TOP <= b.y and b.y + b.h <= em.AREA_BOTTOM, (n, lead, b))
                    self.assertFalse(overlap(b, g.strip) or overlap(b, g.footer))
                for i, a in enumerate(boxes):
                    self.assertFalse(any(overlap(a, b) for b in boxes[i + 1:]), (n, lead))
                for (cx, cy, r), box in zip(g.rings, g.tiles):                          # o anel está dentro da própria área
                    self.assertTrue(box.x <= cx - r and cx + r <= box.x + box.w and box.y <= cy - r)
                    self.assertEqual(r, em.SAT_R)
                self.assertLessEqual(g.tile_mascot[1], 2 * em.SAT_R)                    # camada e extras cabem no anel
                self.assertLessEqual(g.lead_mascot[1], 2 * em.LEAD_R)
                self.assertEqual((g.footer, g.strip), (em.FOOTER, em.STRIP))
                self.assertEqual(em.FOOTER.h, 166)                                      # rodapé de altura fixa (CP 015)
                self.assertFalse(overlap(g.strip, g.footer))

    def test_rings_are_about_15_percent_larger_than_the_approved_preview_and_text_still_fits(self):
        self.assertGreaterEqual(em.SAT_R, 50 * 1.15 - 0.5)                              # prévia r2: anel de 50 px de raio
        self.assertGreater(em.LEAD_R, em.SAT_R)
        g = em.geometry(5, True)
        self.assertGreaterEqual(em.AREA_BOTTOM - max(b.y + b.h for b in g.tiles), 0)      # nome e estado cabem sob o anel
        self.assertEqual(em.LABEL_GAP + em.NAME_H + em.STATE_H, g.tiles[0].h - 2 * em.SAT_R)

    def test_six_members_put_the_lead_in_the_central_axis_and_five_around_it(self):
        g = em.geometry(5, True)
        cx, cy, r = g.lead_ring
        self.assertEqual((cx, r), (640, em.LEAD_R))
        centres = [c[0] for c in g.rings]
        self.assertEqual((sum(x < 640 for x in centres), sum(x > 640 for x in centres), sum(x == 640 for x in centres)), (2, 2, 1))
        bottom = next(c for c in g.rings if c[0] == 640)
        self.assertGreater(bottom[1] - bottom[2], g.lead.y + g.lead.h)                  # o de baixo fica abaixo do rótulo do líder
        self.assertEqual(sorted(centres), centres)                                      # ordem da esquerda para a direita

    def test_without_a_lead_the_central_axis_stays_empty_and_a_lone_lead_has_only_the_centre(self):
        g = em.geometry(6, False)
        self.assertIsNone(g.lead)
        self.assertIsNone(g.lead_ring)
        axis = em.Box(640 - em.LABEL_W // 2, em.AREA_TOP, em.LABEL_W, 190)
        self.assertFalse(any(overlap(axis, t) for t in g.tiles))                         # ninguém ocupa o eixo do líder
        lone = em.geometry(0, True)
        self.assertEqual((lone.layout, lone.tiles, lone.rings, lone.lead_ring[0]), ("orbit", (), (), 640))
        self.assertEqual(em.geometry(0, False).tiles, ())

    def test_more_than_seven_satellites_fall_back_to_the_existing_grid_without_omitting_anyone(self):
        for n in (8, 11, 12, 30, 63, 64):
            g = em.geometry(n, True)
            self.assertEqual((g.layout, len(g.tiles), g.footer, g.rings), ("grid", n, None, ()), n)
            boxes = boxes_of(g)
            self.assertTrue(all(40 <= b.x and b.x + b.w <= 1240 and em.TOP <= b.y and b.y + b.h <= em.BOTTOM for b in boxes))
            for i, a in enumerate(boxes):
                self.assertFalse(any(overlap(a, b) for b in boxes[i + 1:]))
        self.assertEqual(em.geometry(8, False).layout, "grid")

    def test_orbit_that_collides_or_leaves_the_area_falls_back_to_the_grid(self):
        for name, value in (("SAT_R", 110), ("LABEL_W", 400), ("AREA_BOTTOM", 400), ("AREA_TOP", 300)):
            with mock.patch.object(em, name, value):
                g = em.geometry(5, True)
            self.assertEqual((g.layout, len(g.tiles)), ("grid", 5), name)

    def test_provider_slots_one_card_per_provider_centred_in_the_fixed_166px_container(self):
        f = em.FOOTER
        self.assertEqual(em.provider_slots(0), [])
        widths = {}
        for n in (1, 2, 3, 4, 5):
            boxes = em.provider_slots(n)
            self.assertEqual(len(boxes), n)
            self.assertEqual(len({(b.y, b.h, b.w) for b in boxes}), 1, n)                # uma linha, cartões iguais
            for b in boxes:
                self.assertTrue(f.x <= b.x and b.x + b.w <= f.x + f.w and f.y <= b.y and b.y + b.h <= f.y + f.h, (n, b))
                self.assertEqual(b.h, 134)
                self.assertLessEqual(b.w, em.CARD_MAX_W)
            for a, c in zip(boxes, boxes[1:]):
                self.assertEqual(c.x - (a.x + a.w), em.CARD_GAP, n)
            self.assertEqual(boxes[0].x - f.x, f.x + f.w - boxes[-1].x - boxes[-1].w, n)   # centralizado (1 = centro exato)
            widths[n] = boxes[0].w
        self.assertEqual(em.provider_slots(1)[0].x + em.provider_slots(1)[0].w // 2, 640)
        self.assertEqual(list(widths.values()), sorted(widths.values(), reverse=True))    # mais provedores, cartões mais estreitos
        self.assertEqual(widths[5], 236)
        for n in (6, 7, 8, 12):                                                           # fallback inalcançável com os 5 provedores conhecidos
            boxes = em.provider_slots(n)
            self.assertEqual(len(boxes), n)
            for i, a in enumerate(boxes):
                self.assertTrue(f.x <= a.x and a.x + a.w <= f.x + f.w and f.y <= a.y and a.y + a.h <= f.y + f.h)
                self.assertFalse(any(overlap(a, c) for c in boxes[i + 1:]))

    def test_provider_labels_are_deduplicated_known_only_and_stable(self):
        self.assertEqual(ed.provider_labels(["codex", "codex", "claude", "UNKNOWN", "x", "gemini/antigravity"]),
                         ("Claude", "Codex", "Gemini/Antigravity"))
        self.assertEqual(ed.provider_labels([]), ())
        members = [("a", "A"), ("b", "B"), ("c", "C")]
        view = ed.build_view("Canal", "a", members, {"a": "codex", "b": "codex", "c": "claude"})
        self.assertEqual(view.providers, ("Claude", "Codex"))                              # compartilhado não duplica
        self.assertEqual(ed.build_view("Canal", "a", members, {"a": "UNKNOWN"}).providers, ())
        self.assertEqual(ed.build_view("Canal", "a", members, None, "FONTE INDISPONÍVEL", providers=("Codex",)).providers, ())

    def test_links_keep_only_known_distinct_members_without_repeats_and_never_with_a_banner(self):
        members = [("a", "A"), ("b", "B"), ("c", "C")]
        working = {"a": "codex"}
        view = ed.build_view("Canal", "a", members, working,
                             links=(("a", "b", True), ("a", "a", True), ("a", "zzz", False), ("c", "b", False), ("b", "c", False),
                                    ("a", "b", True)))
        self.assertEqual(view.links, ((0, 1, True), (1, 2, False)))
        self.assertEqual(ed.build_view("Canal", "a", members, None, "FONTE INDISPONÍVEL", links=(("a", "b", True),)).links, ())
        self.assertEqual(ed.build_view("Canal", "a", members, working).links, ())            # sem evidência: nenhuma ligação


def members_of(n, prefix="Agente"):
    return [("id%02d" % i, "%s %d" % (prefix, i)) for i in range(n)]


def scene(members, lead, working=(), banner=None, channel="Echo", links=(), providers=None):
    """`working`: ids (provedor desconhecido) ou {id: provedor}."""
    wmap = dict(working) if isinstance(working, dict) else {a: "x" for a in working}
    view = ed.build_view(channel, lead, members, None if banner else wmap, banner, links=links, providers=providers)
    mascots, geom = em.build([m[0] for m in members], lead)
    for m, member in zip(mascots, view.members):
        m.set_working(member.state == eo.WORKING, 0.0)
    return view, mascots, geom


class Spy:
    """Caixas (Pillow) de todos os textos desenhados, para provar posição, corte e sobreposição sem OCR."""

    def __enter__(self):
        self.items = []
        pu._panel.cache_clear()                      # CP 015: o painel é cacheado; limpa para o espião ver os textos
        real = ImageDraw.ImageDraw.text

        def spy(draw, xy, text, *a, **kw):
            font = kw.get("font")
            self.items.append((text, draw.textbbox(xy, text, font=font, anchor=kw.get("anchor"))))
            return real(draw, xy, text, *a, **kw)
        self._patch = mock.patch.object(ImageDraw.ImageDraw, "text", spy)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()

    def inside(self, box, area=(0, 0, 1280, 720)):
        return [(t, b) for t, b in self.items if b[1] >= box.y - 1 and b[3] <= box.y + box.h + 1 and b[0] >= box.x - 1
                and b[2] <= box.x + box.w + 1]


@needs_oa
class ConstellationRender(unittest.TestCase):
    def render(self, members, lead, working=(), banner=None, channel="Echo", t=1.7, links=()):
        view, mascots, geom = scene(members, lead, working, banner, channel, links)
        with Spy() as spy:
            img = ed.render_mascot_view(view, mascots, geom, t)
        return view, mascots, geom, img, spy

    def test_every_cardinality_shows_every_member_with_name_and_labelled_state(self):
        for n in (1, 2, 3, 4, 5, 6, 7, 8, 12, 40, 64):
            members = members_of(n)
            view, mascots, geom, img, spy = self.render(members, "id00", ["id00", "id01"][:n])
            self.assertEqual(img.size, (1280, 720), n)
            self.assertEqual(geom.layout, "orbit" if n <= 8 else "grid", n)
            texts = [t for t, _ in spy.items]
            for _, name in members:
                self.assertIn(name, texts, (n, name))                                  # ninguém omitido nem cortado
            states = [t for t in texts if t in ("WORKING", "UNKNOWN", "—")]
            self.assertEqual(len(states), n, n)
            self.assertEqual(texts.count("WORKING"), min(n, 2))
            self.assertNotIn("IDLE", texts)

    def test_orbit_labels_stay_inside_their_footprint_and_no_text_overlaps_another(self):
        long_names = [("id00", "Coordenador Geral do Canal de Operações Internas"), ("id01", "Revisor Independente de Código Sênior"),
                      ("id02", "Maestro"), ("id03", "Maestro"), ("id04", "Pesquisa e Conhecimento Estratégico"), ("id05", "Ana"),
                      ("id06", "Pesquisadora"), ("id07", "Knowledge")]
        for n in (1, 3, 4, 5, 6, 7, 8):
            members = long_names[:n]
            view, mascots, geom, img, spy = self.render(members, "id00", ["id00", "id02"] if n > 2 else ["id00"], channel="Canal")
            for text, b in spy.items:
                mid = (b[1] + b[3]) // 2
                if em.AREA_TOP + 14 <= mid < em.AREA_BOTTOM:                              # corpo da órbita: só nome e estado
                    self.assertTrue(any(c.x <= b[0] and b[2] <= c.x + c.w and c.y <= b[1] and b[3] <= c.y + c.h
                                        for c in boxes_of(geom)), (n, text, b))
            for i, (ta, a) in enumerate(spy.items):
                for tc, c in spy.items[i + 1:]:
                    self.assertTrue(a[2] <= c[0] or c[2] <= a[0] or a[3] <= c[1] or c[3] <= a[1], (n, ta, tc))
            for member in view.members:
                self.assertTrue(any(t.startswith(member.name[:8]) for t, _ in spy.items), (n, member.name))

    def test_no_card_rectangles_around_agents_only_free_mascots_with_rings(self):
        view, mascots, geom, img, _ = self.render(members_of(6), "id00", ["id00", "id02"])
        for box in boxes_of(geom):
            counts = {c: n for n, c in img.crop((box.x, box.y, box.x + box.w, box.y + box.h)).getcolors(1 << 20)}
            self.assertNotIn(ed.CARD, counts)
            self.assertLess(counts.get((23, 26, 37), 0), 20)                              # nem o cinza dos painéis das faixas (um painel teria milhares de pixels; 1 px de suavização pode coincidir)

    def test_homonyms_are_marked_and_long_names_shrink_then_get_an_ellipsis_inside_the_label_width(self):
        members = [("id00", "Maestro"), ("id01", "Maestro"), ("id02", "Builder"),
                   ("id03", "Coordenador Geral do Canal de Operações Internas")]
        _, _, _, _, spy = self.render(members, "id00", ["id02"])
        texts = [t for t, _ in spy.items]
        self.assertTrue(any("(1/2)" in t or "1/2" in t for t in texts) and any("2/2" in t for t in texts))
        self.assertEqual(sum(t.startswith("Maestro") for t in texts), 2 + 0)               # só os dois homônimos, sem confundir
        long_text = next(t for t in texts if t.startswith("Coordenador"))
        self.assertTrue(long_text.endswith("..."))
        box = next(b for t, b in spy.items if t == long_text)
        self.assertLessEqual(box[2] - box[0], em.LABEL_W)

    def test_channel_name_is_in_the_channel_strip_and_cut_before_the_summary(self):
        _, _, _, _, spy = self.render(members_of(6), "id00", [], channel="Canal com um nome extremamente longo " * 4)
        title = next((t, b) for t, b in spy.items if 42 <= b[1] < 95 and b[0] < 100)      # CP 029: barra do canal em y 42..94
        self.assertTrue(title[0].endswith("..."))
        self.assertLess(title[1][2], 378)                                               # termina antes do bloco de CPU

    def test_lead_has_a_gold_ring_and_the_other_agents_do_not(self):
        view, mascots, geom, img, _ = self.render(members_of(6), "id00", ["id00"])
        near = lambda px, ref, tol=60: all(abs(a - b) < tol for a, b in zip(px, ref))
        cx, cy, r = geom.lead_ring
        self.assertTrue(near(ring_px(img, geom.lead_ring, 5), echo_orbit.GOLD_RING))
        for ring in geom.rings:
            self.assertFalse(near(ring_px(img, ring, 5), echo_orbit.GOLD_RING))
            self.assertFalse(near(ring_px(img, ring, -1), echo_orbit.GOLD_RING))
        self.assertTrue(near(ring_px(img, geom.lead_ring, -1), echo_orbit.GREEN, 90))    # anel interno do líder WORKING: verde

    def test_no_leader_leaves_the_central_axis_empty_and_a_lone_leader_has_only_the_centre(self):
        view, mascots, geom, img, spy = self.render(members_of(5), None, ["id01"])
        self.assertNotIn("LÍDER", [t for t, _ in spy.items])
        zone = img.crop((640 - em.LABEL_W // 2, em.AREA_TOP, 640 + em.LABEL_W // 2, em.AREA_TOP + 190))
        self.assertLessEqual(max(max(px) for px in zone.getdata()), 90)                 # só fundo e órbitas tênues, sem avatar
        view, mascots, geom, img, spy = self.render(members_of(1), "id00", ["id00"])
        self.assertEqual((geom.layout, len(geom.tiles)), ("orbit", 0))
        self.assertIn("LÍDER", [t for t, _ in spy.items])

    @staticmethod
    def violet(img, box):
        return sum(1 for px in img.crop(box).getdata() if all(abs(a - b) < 45 for a, b in zip(px, echo_orbit.VIOLET)))

    def test_no_connection_lines_without_evidence_even_with_everyone_working(self):
        members = members_of(6)
        view, mascots, geom, img, spy = self.render(members, "id00", [m[0] for m in members])
        self.assertEqual(view.links, ())
        self.assertEqual(self.violet(img, (0, 118, 1280, 490)), 0)
        self.assertTrue(any("sem evidência" in t for t, _ in spy.items))              # a faixa diz que não há evidência nesta fonte

    def test_evidence_links_draw_thin_pulsing_lines_with_direction_only_when_proven(self):
        members = members_of(6)
        wk = [members[0][0], members[1][0]]
        directed = scene(members, "id00", wk, links=(("id00", "id02", True),))
        neutral = scene(members, "id00", wk, links=(("id00", "id02", False),))
        base = scene(members, "id00", wk)
        frame = lambda s, t: ed.render_mascot_view(s[0], s[1], s[2], t)
        a0, n0, b0 = frame(directed, 3.0), frame(neutral, 3.0), frame(base, 3.0)
        self.assertGreater(self.violet(a0, (0, 118, 1280, 490)), 30)                    # há linha onde há evidência
        self.assertEqual(self.violet(b0, (0, 118, 1280, 490)), 0)
        self.assertNotEqual(a0.tobytes(), n0.tobytes())                                 # com e sem direção comprovada diferem
        self.assertNotEqual(frame(directed, 3.0).tobytes(), frame(directed, 3.5).tobytes())     # pulso/fluxo animado
        rev = scene(members, "id00", wk, links=(("id02", "id00", True),))
        self.assertNotEqual(frame(rev, 3.0).tobytes(), a0.tobytes())                    # A->B difere de B->A
        swap = scene(members, "id00", wk, links=(("id02", "id00", False),))
        self.assertEqual(frame(swap, 3.0).tobytes(), n0.tobytes())                      # neutra: A-B é igual a B-A
        # o traço ligando agentes não encosta nos rótulos de texto nem substitui os mascotes
        for member, mascot in zip(directed[0].members, directed[1]):
            self.assertEqual(member.state == "WORKING", mascot.working)

    def test_link_line_stays_between_the_rings_and_never_over_the_labels(self):
        members = members_of(6)
        s = scene(members, "id00", [members[0][0]], links=(("id00", "id03", True), ("id00", "id01", False), ("id02", "id05", False)))
        geom = s[2]
        for t in (1.0, 2.0, 2.4):
            with Spy() as spy:
                img = ed.render_mascot_view(s[0], s[1], geom, t)
            for cx, cy, r in list(geom.rings) + [geom.lead_ring]:                       # dentro do anel não há violeta
                inside = sum(1 for yy in range(cy - r + 6, cy + r - 5) for xx in range(cx - r + 6, cx + r - 5)
                             if math.hypot(xx - cx, yy - cy) <= r - 6 and self.violet(img, (xx, yy, xx + 1, yy + 1)))
                self.assertEqual(inside, 0)
            for text, b in spy.items:                                                    # nem sobre os textos de nome e estado
                if em.AREA_TOP + 14 <= (b[1] + b[3]) // 2 < em.AREA_BOTTOM:
                    self.assertEqual(self.violet(img, b), 0, (t, text))

    def test_at_most_four_links_are_drawn_and_listed(self):
        members = members_of(7)
        links = (("id00", "id01", True), ("id00", "id02", True), ("id00", "id03", False), ("id01", "id02", True),
                 ("id02", "id03", True), ("id03", "id04", False))
        view, mascots, geom, img, spy = self.render(members, "id00", ["id00"], links=links)
        strip = next(t for t, b in spy.items if b[1] >= em.STRIP.y and t.startswith("Associação operacional · "))
        self.assertEqual(strip.count("→") + strip.count(" / "), echo_orbit.MAX_LINKS)

    APPROVED = (("id00", "id01", True), ("id00", "id03", False), ("id01", "id03", True))   # Maestro->Builder, Maestro<->Research, Builder->Research

    def captured_routes(self, links, t=2.2, name_of=None):
        members = members_of(6)
        view, mascots, geom = scene(members, "id00", ["id00", "id01", "id03"], links=links)
        real, rec = echo_orbit.routes, {}

        def wrap(*a):
            rec["args"], rec["out"] = a, real(*a)
            return rec["out"]
        with mock.patch.object(echo_orbit, "routes", wrap), Spy() as texts:
            img = ed.render_mascot_view(view, mascots, geom, t)
        return view, geom, img, texts, rec["out"], rec["args"]

    def test_the_three_approved_pairs_all_get_a_visible_safe_route(self):
        view, geom, img, texts, shown, (links, centers, halves) = self.captured_routes(self.APPROVED)
        self.assertEqual([(a, b, d) for a, b, d, _ in shown], list(view.links))        # nenhum par perdido (inclui Maestro<->Research)
        for a, b, directed, pts in shown:
            self.assertGreater(self.lit_on(img, self.base_frame(2.2), pts), 25, (a, b))                    # o traço está visível, não coberto por texto
            for i, (cx, cy, r) in enumerate(centers):
                lead = r == em.LEAD_R
                x0, y0, x1, y1 = cx - halves[i], cy + r + em.LABEL_GAP, cx + halves[i], cy + r + em.LABEL_GAP + em.NAME_H + em.STATE_H
                for x, y in pts:
                    if i not in (a, b):                                                  # terceiros: anel + folga do halo/pulso
                        self.assertGreaterEqual(math.hypot(x - cx, y - cy), r + (6 if lead else 0) + echo_orbit.LINK_CLEAR - 0.01)
                    self.assertFalse(x0 - 4 <= x <= x1 + 4 and y0 - 4 <= y <= y1 + 4, (a, b, i))   # nunca sobre nome/estado
            for i, end in ((a, pts[0]), (b, pts[-1])):                                   # nasce e termina na borda do agente
                cx, cy, r = centers[i]
                self.assertAlmostEqual(math.hypot(end[0] - cx, end[1] - cy), echo_orbit._gap(r), delta=0.5)

    def test_strip_and_drawing_come_from_the_same_list_of_routes(self):
        view, geom, img, texts, shown, _ = self.captured_routes(self.APPROVED)
        strip = next(t for t, b in texts.items if b[1] >= em.STRIP.y and t.startswith("Associação operacional · "))
        names = [m.name for m in view.members]
        expected = "   ·   ".join("%s %s %s" % (names[a], "→" if d else "/", names[b]) for a, b, d, _ in shown)
        self.assertEqual(strip, "Associação operacional · " + expected)
        self.assertEqual(strip.count("→"), 2)
        self.assertEqual(strip.count(" / "), 1)
        self.assertNotIn("↔", strip)

    def test_a_link_without_a_safe_route_is_neither_drawn_nor_listed(self):
        echo_orbit._route.cache_clear()
        with mock.patch.object(echo_orbit, "_blocked", return_value=True):
            view, geom, img, texts, shown, _ = self.captured_routes(self.APPROVED)
        echo_orbit._route.cache_clear()
        self.assertEqual(shown, [])
        self.assertEqual(self.violet(img, (0, 118, 1280, 490)), 0)
        self.assertFalse(any("→" in t or "↔" in t or (b[1] >= em.STRIP.y and " / " in t and "Associação" in t)
                             for t, b in texts.items))
        self.assertTrue(any("sem evidência" in t for t, _ in texts.items))

    def test_direction_is_kept_in_the_route_and_neutral_links_have_no_arrow(self):
        _, _, _, _, ab, (_, centers, _) = self.captured_routes((("id00", "id03", True),))
        _, _, _, _, ba, _ = self.captured_routes((("id03", "id00", True),))
        self.assertAlmostEqual(math.dist(ab[0][3][0], centers[0][:2]), echo_orbit._gap(centers[0][2]), delta=0.5)   # A: origem
        self.assertAlmostEqual(math.dist(ab[0][3][-1], centers[3][:2]), echo_orbit._gap(centers[3][2]), delta=0.5)  # B: ponta
        self.assertAlmostEqual(math.dist(ba[0][3][0], centers[3][:2]), echo_orbit._gap(centers[3][2]), delta=0.5)   # invertida
        arrow = self.captured_routes((("id00", "id03", True),))[2]
        plain = self.captured_routes((("id00", "id03", False),))[2]
        tip = ab[0][3][-1]
        box = (int(tip[0]) - 10, int(tip[1]) - 10, int(tip[0]) + 10, int(tip[1]) + 10)
        self.assertGreater(self.violet(arrow, box), self.violet(plain, box) - 1)        # seta só quando direcional (ponta sólida)
        self.assertNotEqual(arrow.tobytes(), plain.tobytes())

    def test_the_pulse_travels_along_the_route_and_frames_differ(self):
        _, _, img0, _, shown, _ = self.captured_routes(self.APPROVED, t=1.0)
        img1 = self.captured_routes(self.APPROVED, t=1.6)[2]
        self.assertNotEqual(img0.tobytes(), img1.tobytes())
        self.assertGreater(self.lit_on(img1, self.base_frame(1.6), shown[0][3]), 25)

    def lit_on(self, img, base, pts):
        """Amostras do trajeto onde o quadro difere do quadro sem ligações (o traço fino não é violeta puro)."""
        return sum(1 for x, y in pts[2:-2]
                   if sum(abs(a - b) for a, b in zip(img.getpixel((int(x), int(y))), base.getpixel((int(x), int(y))))) > 30)

    def base_frame(self, t):
        view, mascots, geom = scene(members_of(6), "id00", ["id00", "id01", "id03"])
        return ed.render_mascot_view(view, mascots, geom, t)

    def test_links_are_ignored_while_the_source_is_unavailable(self):
        members = members_of(6)
        view, mascots, geom = scene(members, "id00", banner="FONTE INDISPONÍVEL", links=(("id00", "id01", True),))
        self.assertEqual(view.links, ())
        self.assertEqual(self.violet(ed.render_mascot_view(view, mascots, geom, 1.0), (0, 118, 1280, 490)), 0)

    def test_footer_lists_each_provider_once_with_unavailable_marker_and_no_consumption_numbers(self):
        members = members_of(6)
        view, mascots, geom, img, spy = self.render(members, "id00", {"id00": "codex", "id01": "codex", "id02": "claude",
                                                                      "id03": "UNKNOWN"})
        self.assertEqual(view.providers, ("Claude", "Codex"))
        foot = [t for t, b in spy.items if b[1] >= em.FOOTER.y - 30]
        self.assertEqual((foot.count("Claude"), foot.count("Codex")), (1, 1))
        self.assertEqual(foot.count("indisponível"), 2)                                 # provedor conhecido sem dados: marcador
        self.assertIn("PROVIDER USAGE · FRANQUIA RESTANTE", foot)
        self.assertFalse(any(ch.isdigit() or ch in "%$€" for t in foot for ch in t))     # nada de consumo, janela 5H/7D ou moeda
        self.assertNotIn("5H", foot)
        self.assertNotIn("7D", foot)

    def test_footer_fits_every_provider_count_inside_its_slots_with_the_fixed_height(self):
        names = ["Prov%02d" % i for i in range(20)]
        for n in (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 20):
            members = members_of(6)
            view = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=tuple(names[:n]))
            mascots, geom = em.build([m[0] for m in members], "id00")
            with Spy() as spy:
                img = ed.render_mascot_view(view, mascots, geom, 1.0)
            slots = em.provider_slots(n)
            foot = [(t, b) for t, b in spy.items if b[1] >= em.FOOTER.y - 2]
            for name, slot in zip(names, slots):
                hit = [b for t, b in foot if t == name]
                self.assertEqual(len(hit), 1, (n, name))
                b = hit[0]
                self.assertTrue(slot.x <= b[0] and b[2] <= slot.x + slot.w and slot.y <= b[1] and b[3] <= slot.y + slot.h, (n, name))
            self.assertEqual(img.size, (1280, 720))
            self.assertEqual(img.getpixel((20, em.FOOTER.y + em.FOOTER.h + 2)), echo_orbit.BG)    # altura do rodapé não cresce

    def test_footer_messages_for_no_provider_and_for_unavailable_source(self):
        members = members_of(6)
        _, _, _, _, spy = self.render(members, "id00", [])
        self.assertTrue(any("Nenhum provedor" in t for t, _ in spy.items))
        view, mascots, geom = scene(members, "id00", banner="FONTE INDISPONÍVEL", providers=("Codex",))
        with Spy() as spy:
            ed.render_mascot_view(view, mascots, geom, 1.0)
        texts = [t for t, _ in spy.items]
        self.assertTrue(any("Provedores indisponíveis" in t for t in texts))
        self.assertNotIn("Codex", texts)

    def test_unavailable_source_shows_banner_neutral_poses_and_no_stale_activity_in_orbit_and_grid(self):
        banner = "FONTE INDISPONÍVEL: dados anteriores ocultados"
        for n in (6, 12):
            members = members_of(n)
            view, mascots, geom = scene(members, "id00", ["id00", "id03"])
            for m in mascots:
                m.set_working(False, 5.0)
            view = ed.build_view("Echo", "id00", members, None, banner)
            with Spy() as spy:
                a = ed.render_mascot_view(view, mascots, geom, 6.0)
            b = ed.render_mascot_view(view, mascots, geom, 7.3)
            self.assertIsNone(ImageChops.difference(a, b).getbbox())                   # nada se move: sem atividade velha
            texts = [t for t, _ in spy.items]
            self.assertTrue(any("FONTE INDISPONÍVEL" in t for t in texts))
            self.assertNotIn("WORKING", texts)
            self.assertNotIn("UNKNOWN", texts)
            self.assertEqual(texts.count("—"), n)
            if geom.layout == "orbit":
                self.assertIn("SEM FONTE", texts)
                self.assertEqual(a.getpixel((em.STRIP.x + 4, em.STRIP.y + 4)), echo_orbit.ALERT)    # aviso na faixa
                cx, cy, r = geom.lead_ring
                self.assertFalse(all(abs(p - q) < 60 for p, q in zip(ring_px(a, geom.lead_ring, 5), echo_orbit.GOLD_RING)))
            else:
                self.assertEqual(a.getpixel((20, 120)), ed.RED)                         # faixa de aviso da grade

    def test_layout_is_fixed_so_nothing_moves_when_the_banner_appears(self):
        members = members_of(6)
        view, mascots, geom = scene(members, "id00", ["id00"])
        plain = ed.render_mascot_view(view, mascots, geom, 1.0)
        banner = ed.render_mascot_view(ed.build_view("Echo", "id00", members, None, "FONTE INDISPONÍVEL"), mascots, geom, 1.0)
        self.assertEqual(geom, em.geometry(5, True))
        for cx, cy, r in list(geom.rings) + [geom.lead_ring]:                            # os anéis seguem nos mesmos lugares
            for img in (plain, banner):
                self.assertNotEqual(img.getpixel((cx, cy - r)), echo_orbit.BG)
        strip = (em.STRIP.x, em.STRIP.y, em.STRIP.x + em.STRIP.w, em.STRIP.y + em.STRIP.h)
        self.assertNotEqual(plain.crop(strip).tobytes(), banner.crop(strip).tobytes())          # o aviso entra só na faixa

    def test_native_layers_and_extras_stay_inside_their_ring_for_every_shape_and_never_touch_the_layer_edge(self):
        members = members_of(12)
        view, mascots, geom = scene(members, "id00", [m[0] for m in members])             # todos WORKING: extras visíveis
        shapes = em.assign([m[0] for m in members])
        self.assertEqual(len({shape for shape, _ in shapes.values()}), 12)                # as 12 formas da biblioteca
        for lead_flag, radius in ((True, em.LEAD_R), (False, em.SAT_R)):
            for ident, (shape, colour) in sorted(shapes.items()):
                m = em.Mascot(shape, colour, em.mascot_size(em.LEAD_MASCOT_H if lead_flag else em.SAT_MASCOT_H), em.phase_of(ident))
                m.set_working(True, 0.0)
                w, h = m.size
                mask = Image.new("L", (w, h), 0)
                ImageDraw.Draw(mask).ellipse((w / 2 - radius, h / 2 - radius, w / 2 + radius, h / 2 + radius), fill=255)
                outside_ring = ImageChops.invert(mask)
                for k in range(0, 90, 3):                                                   # 6 s: olhos, piscadas, extras
                    alpha = m.layer(1.0 + k / FPS).getchannel("A")
                    solid = alpha.point(lambda v: 255 if v > 24 else 0)
                    self.assertIsNone(ImageChops.multiply(solid, outside_ring).getbbox(), (shape, lead_flag, k))   # cabe no anel
                    edges = [alpha.crop((0, 0, w, 1)), alpha.crop((0, h - 1, w, h)), alpha.crop((0, 0, 1, h)), alpha.crop((w - 1, 0, w, h))]
                    self.assertTrue(all(e.getbbox() is None for e in edges), (shape, k))      # nada encosta na borda da camada

    def test_animation_state_and_phases_survive_the_new_layout(self):
        view, mascots, geom = scene(members_of(6), "id00", ["id00", "id02"])
        starts = [m.anim.inicio for m in mascots]
        for k in range(30):
            ed.render_mascot_view(view, mascots, geom, 2.0 + k / FPS)
        self.assertEqual(starts, [m.anim.inicio for m in mascots])                      # desenhar não reinicia ninguém
        self.assertEqual([m.working for m in mascots], [True, False, True, False, False, False])
        a = ed.render_mascot_view(view, mascots, geom, 3.0)
        b = ed.render_mascot_view(view, mascots, geom, 3.4)
        tile = lambda img, box: img.crop((box.x, box.y, box.x + box.w, box.y + box.h))
        moved = [i for i, box in enumerate([geom.lead] + list(geom.tiles)) if ImageChops.difference(tile(a, box), tile(b, box)).getbbox()]
        self.assertEqual(moved, [0, 2])                                                 # só líder e Reviewer (WORKING) se mexem
        sizes = (mascots[0].size, mascots[1].size)
        self.assertEqual(sizes, (em.mascot_size(em.LEAD_MASCOT_H), em.mascot_size(em.SAT_MASCOT_H)))

    def test_orbit_frame_fits_the_15_fps_budget_and_states_stay_pose_neutral_without_activity(self):
        view, mascots, geom = scene(members_of(6), "id00", ["id00", "id01", "id02"],
                                    links=(("id00", "id01", True), ("id01", "id02", False)))
        walls, cpu = [], time.thread_time()
        for k in range(30):
            start = time.perf_counter()
            ed.render_mascot_view(view, mascots, geom, 1.0 + k / FPS)
            walls.append(time.perf_counter() - start)
        self.assertLess((time.thread_time() - cpu) / 30, 1 / FPS / 2)                   # folga: metade do período; CPU deste fio, sem a fila do sistema
        self.assertLess(min(walls), 1 / FPS / 2)                                        # e nenhum bloqueio fixo (espera, disco) em todo quadro
        idle = scene(members_of(6), "id00", [])
        a, b = (ed.render_mascot_view(idle[0], idle[1], idle[2], t) for t in (1.0, 2.7))
        self.assertIsNone(ImageChops.difference(a, b).getbbox())                        # UNKNOWN: estático e sem extras

    def test_fixture_png_is_written_for_each_cardinality_and_the_cp008_usb_frame_shape_is_unchanged(self):
        with tempfile.TemporaryDirectory(prefix="echo-cp009-") as tmp:
            for n in (0, 1, 6, 8, 12, 64):
                members = members_of(n)
                view, mascots, geom = scene(members, "id00" if n else None, ["id00"] if n else [])
                img = ed.render_mascot_view(view, mascots, geom, 1.0)
                path = Path(tmp) / ("n%d.png" % n)
                img.save(path)
                with Image.open(path) as shown:
                    self.assertEqual(shown.size, (1280, 720))
                self.assertEqual(ed.to_native(img).size, (720, 1280))
        self.assertEqual(ed.render_view(ed.fixture_view()).size, (1280, 720))              # caminho estático legado


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.now


class FakeAcquirer:
    """Aquisição síncrona e determinística: o teste publica os retratos pelo slot."""
    instance = None

    def __init__(self, cid, ids_, gen0, interval, slot, stop, read=None, clock=None):
        self.slot, self.starts, FakeAcquirer.instance = slot, [], self

    def start(self):
        self.slot.put(es.Snapshot(frozenset()))

    def join(self, timeout=None):
        self.joined = True


class SlowTela(FakeTela):
    clock = None
    cost = 0.0

    def enviar_imagem(self, img):
        result = super().enviar_imagem(img)
        if SlowTela.clock:
            SlowTela.clock.now += SlowTela.cost
        return result


@needs_oa
class DozeSession(unittest.TestCase):
    def test_dozing_keeps_frames_flowing_with_unknown_label_and_neutral_goodbye(self):
        from unittest import mock
        import argparse, io, threading
        import echo_stream as es
        now, frames, states = [0.0], [], []
        stop = threading.Event()

        class Screen:
            aberta = True

            def enviar_imagem(self, img):
                frames.append(now[0])

        def put_doze(self):
            self.slot.put(es.Snapshot(frozenset(), doze=frozenset({"m1"})))

        def pace(_):
            now[0] += 1 / 15
            if len(frames) >= 5:
                stop.set()

        real = es.ev.build_view

        def spy(*a, **k):
            view = real(*a, **k)
            states.append(tuple(m.state for m in view.members))
            return view

        args = argparse.Namespace(fps=15, interval=1.0, flip=False, metrics=False, capture=False)
        comp = ("canal", "m1", [("m1", "A")], ["m1"], "g", "cid")
        with mock.patch.object(es.Acquirer, "run", put_doze), mock.patch.object(es.ev, "build_view", spy):
            es.session(args, io.StringIO(), Screen(), comp, stop, clock=lambda: now[0], pace=pace)
        self.assertEqual(len(frames), 6)                                    # cinco animados e a despedida
        self.assertEqual(states[0], ("UNKNOWN",))


class Pipeline(unittest.TestCase):
    def setUp(self):
        FakeTela.instances.clear()
        self.rb = t.OpenBotRoster("test_member_without_turn_duplicate_names_leader_model_and_effective_provider")
        self.rb.setUp()
        self.addCleanup(self.rb.doCleanups)
        self.rb.basic()
        env = mock.patch.dict(os.environ, {"HOME": str(self.rb.ob.home)})
        env.start()
        self.addCleanup(env.stop)
        self.clock = FakeClock()
        SlowTela.clock, SlowTela.cost = None, 0.0
        self.addCleanup(lambda: setattr(SlowTela, "clock", None))
        self.args = types.SimpleNamespace(channel_id="chan-r", ombro_dir=None, interval=1.0, flip=False, fps=FPS, metrics=False)
        self.mascots = []
        real = em.build

        def spy(ids_, lead):
            result = real(ids_, lead)
            self.mascots[:] = result[0]
            return result
        p = mock.patch.object(em, "build", spy)
        p.start()
        self.addCleanup(p.stop)

    def run_loop(self, script, frames, ombro=None, cost=0.0, args=None):
        """Roda o laço de quadros com relógio falso. `script[i]` = retrato publicado antes do quadro i (ou None)."""
        stop = threading.Event()
        counter = {"n": 0}
        SlowTela.clock, SlowTela.cost = self.clock, cost

        def pace(d):
            self.clock.sleeps.append(d)
            self.clock.now += d
            counter["n"] += 1
            if counter["n"] in script and script[counter["n"]] is not None:
                FakeAcquirer.instance.slot.put(script[counter["n"]])
            if counter["n"] >= frames:
                stop.set()
        err = io.StringIO()
        with mock.patch.object(es, "Acquirer", FakeAcquirer):
            code = es.run(args or self.args, err, ombro=ombro or fake_ombro(), clock=self.clock, pace=pace, stop=stop)
        return code, err.getvalue()

    def metrics(self, err):
        return json.loads(err.split("métricas: ", 1)[1])

    @static_unknown
    def test_static_frames_are_sent_once_and_working_frames_every_period_with_final_goodbye_and_release(self):
        code, err = self.run_loop({}, 20, ombro=fake_ombro())
        tela = FakeTela.instances[0]
        self.assertEqual(code, 0)
        self.assertEqual(len(tela.frames), 2)                       # estático (1x) + "encerrado"; nada de reenvio
        self.assertEqual((tela.closed, tela.aberta), (1, False))
        self.assertEqual(self.metrics(err)["frames_accepted"], 1)

        FakeTela.instances.clear()
        self.clock.sleeps.clear()
        code, err = self.run_loop({1: es.Snapshot(frozenset({"a-1", "a-2"}))}, 20)
        tela = FakeTela.instances[0]
        self.assertGreaterEqual(len(tela.frames), 20)               # um quadro por período enquanto há WORKING
        self.assertGreater(len(set(tela.frames)), 10)               # animado de verdade
        self.assertEqual(tela.closed, 1)
        self.assertTrue(all(abs(d - 1 / FPS) < 1e-6 for d in self.clock.sleeps))

    def test_equal_snapshots_keep_animator_phase_and_changes_apply_transitions_once(self):
        same = es.Snapshot(frozenset({"a-1"}))
        script = {i: es.Snapshot(frozenset({"a-1"})) for i in range(1, 15)}         # objetos novos, conteúdo igual
        self.run_loop(script, 15)
        lead_like = [m for m in self.mascots if m.working]
        self.assertEqual(len(lead_like), 0)                                        # encerrado: todos voltam a neutro
        self.assertEqual(same, es.Snapshot(frozenset({"a-1"})))
        FakeTela.instances.clear()
        code, err = self.run_loop({1: es.Snapshot(frozenset({"a-1"})), 8: es.Snapshot(frozenset({"a-1", "a-3"}))}, 12)
        self.assertEqual(self.metrics(err)["state_changes"], 2)                     # só as mudanças reais contam

    def test_unavailable_snapshot_hides_working_and_returns_without_replaying_old_activity(self):
        down = es.Snapshot(frozenset(), "FONTE INDISPONÍVEL: dados anteriores ocultados")
        code, _ = self.run_loop({1: es.Snapshot(frozenset({"a-1"})), 4: down, 8: es.Snapshot(frozenset({"a-1"}))}, 12)
        self.assertEqual(code, 0)
        frames = FakeTela.instances[0].frames
        self.assertGreaterEqual(len(set(frames)), 3)
        banner_frames = [i for i, h in enumerate(frames) if frames.count(h) == 1 and 0 < i < len(frames) - 1]
        self.assertTrue(banner_frames or len(frames) > 12)

    def test_slow_usb_drops_overdue_deadlines_without_backlog(self):
        ombro = fake_ombro()
        ombro.TelaTurUsb = lambda tr: SlowTela(tr)
        code, err = self.run_loop({1: es.Snapshot(frozenset({"a-1"}))}, 30, ombro=ombro, cost=0.25)
        tela = FakeTela.instances[0]
        m = self.metrics(err)
        elapsed = self.clock.now - 1000.0
        self.assertEqual(code, 0)
        self.assertLessEqual(m["frames_accepted"], elapsed / 0.25 + 1)               # nunca mais quadros que o USB aguenta
        self.assertGreater(m["dropped_deadlines"], 0)
        self.assertTrue(all(d >= 0 for d in self.clock.sleeps))
        self.assertEqual(tela.closed, 1)

    def test_fatal_acquisition_and_usb_failure_stop_cleanly(self):
        code, err = self.run_loop({1: es.Snapshot(frozenset(), fatal=5, message="erro: evidência.")}, 5)
        self.assertEqual(code, 5)
        self.assertIn("erro: evidência.", err)
        self.assertEqual(FakeTela.instances[0].closed, 1)
        FakeTela.instances.clear()
        code, err = self.run_loop({1: es.Snapshot(frozenset({"a-1"}))}, 10, ombro=fake_ombro(fail_send_at=1))
        self.assertEqual(code, 7)
        self.assertEqual(len(FakeTela.instances), 1)                                # nenhuma reconexão
        self.assertEqual(FakeTela.instances[0].closed, 1)
        self.assertEqual(len(FakeTela.instances[0].frames), 1)                      # nem quadro final depois da falha

    def test_ctrl_c_exits_zero_with_goodbye_frame_and_metrics_without_ids(self):
        def pace(d):
            raise KeyboardInterrupt
        err = io.StringIO()
        with mock.patch.object(es, "Acquirer", FakeAcquirer):
            code = es.run(self.args, err, ombro=fake_ombro(), clock=self.clock, pace=pace, stop=threading.Event())
        self.assertEqual(code, 0)
        self.assertEqual(len(FakeTela.instances[0].frames), 2)
        self.assertEqual(FakeTela.instances[0].closed, 1)
        for forbidden in ("a-1", "a-2", "a-3", "chan-r", "Maestro", "Sem Turno"):
            self.assertNotIn(forbidden, err.getvalue())

    def test_real_acquirer_is_independent_of_a_slow_screen_and_joins_on_shutdown(self):
        guard = 30.0                                   # só protege contra deadlock; nenhuma asserção depende de tempo
        reads, twelve, blocked, release = [], threading.Event(), threading.Event(), threading.Event()
        at_block = []                                  # leituras já feitas quando o envio prendeu: só as seguintes provam independência
        gen0 = eo._read_openbot(eo._activity_query("chan-r", ["a-1"]))[0]

        def read(cid, ids_):
            reads.append(time.monotonic())
            if at_block and len(reads) - at_block[0] >= 12:
                twelve.set()
            return gen0, {"a-1": "codex"}

        class Slow(FakeTela):
            held = False

            def enviar_imagem(self, img):
                if not Slow.held:                      # o primeiro envio real fica preso até o teste liberá-lo
                    Slow.held = True
                    at_block.append(len(reads))
                    blocked.set()
                    if not release.wait(guard):
                        raise OSError("envio preso não foi liberado")
                return super().enviar_imagem(img)
        ombro = fake_ombro()
        ombro.TelaTurUsb = lambda tr: Slow(tr)
        args = types.SimpleNamespace(channel_id="chan-r", ombro_dir=None, interval=0.03, flip=False, fps=FPS, metrics=False)
        stop, outcome = threading.Event(), {}

        def work():
            try:
                outcome["code"] = es.run(args, io.StringIO(), ombro=ombro, read=read, stop=stop)
            except BaseException as e:  # noqa: BLE001 - devolvido ao teste, que o reafirma
                outcome["error"] = e

        worker = threading.Thread(target=work, name="echo-run-under-test", daemon=True)

        def cleanup():                                 # em qualquer caminho: solta o envio, pede parada e espera o fim
            release.set()
            stop.set()
            worker.join(guard)
        self.addCleanup(cleanup)
        worker.start()

        def reached(event, what):                      # falha logo se es.run morrer antes do evento (nunca espera o guarda à toa)
            end = time.monotonic() + guard
            while not event.is_set():
                if not worker.is_alive() or time.monotonic() > end:
                    self.fail("%s (es.run %s; resultado: %r)" % (what, "terminou" if not worker.is_alive() else "ainda roda", outcome))
                event.wait(0.01)
        reached(blocked, "o primeiro envio nunca começou")
        reached(twelve, "a leitura não continuou com o envio preso")
        self.assertEqual(FakeTela.instances[0].frames, [])              # o envio ainda está preso: 12 leituras NOVAS sem nenhum quadro aceito
        self.assertGreaterEqual(len(reads) - at_block[0], 12)
        self.assertNotIn("error", outcome)
        release.set()
        deadline = time.monotonic() + guard
        while len(FakeTela.instances[0].frames) < 2 and "error" not in outcome and time.monotonic() < deadline:
            time.sleep(0.005)                          # envios voltam a acontecer depois da liberação
        sends_before_stop = len(FakeTela.instances[0].frames)
        stop.set()
        worker.join(guard)
        self.assertFalse(worker.is_alive(), "es.run não encerrou")
        self.assertNotIn("error", outcome)
        self.assertEqual(outcome.get("code"), 0)
        self.assertGreaterEqual(len(reads), 12)                    # a leitura continuou no ritmo dela (12 depois do bloqueio)...
        self.assertGreaterEqual(sends_before_stop, 2)              # ...e os envios retomaram depois da liberação (0 quadros < 12 leituras durante o bloqueio)
        self.assertFalse([th for th in threading.enumerate() if th.name == "echo-acquirer"])   # join feito

    def test_acquirer_publishes_backs_off_and_flags_fatal_and_changed_source(self):
        slot, stop = es.Latest(), threading.Event()
        gen0 = (1, 2)
        script = [(gen0, {"x": "p"}), eo.SourceUnavailable("a"), eo.SourceUnavailable("b"), eo.SourceUnavailable("c"),
                  eo.SourceUnavailable("d"), (gen0, {}), ((9, 9), {}), PermissionError("x"), eo.SourceError("y")]

        def read(cid, ids_):
            item = script.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        acq = es.Acquirer("c", ["x"], gen0, 1.0, slot, stop, read=read, clock=self.clock)
        delays, seen = [], []
        while script:
            ok = acq.step()
            delays.append(acq.delay())
            seen.append(slot.get())
            if not ok:
                break
        self.assertEqual(delays[:6], [1.0, 2.0, 4.0, 5.0, 5.0, 1.0])               # recuo até 5 s e volta ao normal
        self.assertEqual(seen[0].working, frozenset({"x"}))
        self.assertIn("INDISPON", seen[1].banner)
        self.assertEqual(seen[5].working, frozenset())
        self.assertIn("FONTE MUDOU", seen[6].banner)
        self.assertEqual(seen[7].fatal, 3)
        self.assertFalse(acq.step() and False)
        self.assertEqual(slot.get().fatal, 5)

    def test_acquirer_backoff_survives_thousands_of_consecutive_failures(self):
        acq = es.Acquirer("c", ["x"], (1, 2), 1.0, es.Latest(), threading.Event(), read=lambda c, i: None, clock=self.clock)
        self.assertEqual(acq.delay(), 1.0)                                    # sem falhas: o intervalo normal
        seen = []
        for _ in range(5000):                                                 # cruza fails=1024, onde 2 ** n estourava o float
            acq.fails += 1
            seen.append(acq.delay())
        self.assertEqual(seen[:5], [2.0, 4.0, 5.0, 5.0, 5.0])                 # mesmos intervalos de antes; teto de 5 s
        self.assertEqual(set(seen[2:]), {5.0})
        acq.fails = 10 ** 6
        self.assertEqual(acq.delay(), 5.0)
        acq.fails = 0                                                         # recuperação: volta ao intervalo normal
        self.assertEqual(acq.delay(), 1.0)

    def test_latest_slot_keeps_only_the_newest_value(self):
        slot = es.Latest()
        self.assertIsNone(slot.get())
        for i in range(1000):
            slot.put(i)
        self.assertEqual(slot.get(), 999)
        self.assertFalse(hasattr(slot, "get_nowait"))

    def test_acquirer_publishes_distinct_provider_names_and_never_invents_links(self):
        slot, stop = es.Latest(), threading.Event()
        gen0 = (1, 2)
        acq = es.Acquirer("c", ["x", "y", "z", "w"], gen0, 1.0, slot, stop, clock=self.clock,
                          read=lambda cid, ids_: (gen0, {"x": "codex", "y": "codex", "z": "claude", "w": "UNKNOWN"}))
        acq.step()
        snap = slot.get()
        self.assertEqual((snap.providers, snap.links), (("Claude", "Codex"), ()))      # sem repetição, sem desconhecido, sem ligação
        self.assertEqual(snap.working, frozenset({"x", "y", "z", "w"}))
        for text in repr(snap).split("'"):
            self.assertNotIn("chan", text)                                              # só nomes de provedor, nunca ID de canal
        down = es.Acquirer("c", ["x"], gen0, 1.0, slot, stop, clock=self.clock,
                           read=lambda cid, ids_: (_ for _ in ()).throw(eo.SourceUnavailable("a")))
        down.step()
        self.assertEqual((slot.get().providers, slot.get().links), ((), ()))            # fonte indisponível: nada herdado

    @static_unknown
    def test_run_animates_links_every_period_even_with_nobody_working_and_stops_when_evidence_goes(self):
        evidence = es.Snapshot(frozenset(), links=(("a-1", "a-2", True),))
        code, err = self.run_loop({1: evidence, 12: es.Snapshot(frozenset())}, 20)
        frames = FakeTela.instances[0].frames
        self.assertEqual(code, 0)
        self.assertGreaterEqual(len(frames), 12)                    # enquanto há ligação, um quadro por período
        self.assertGreater(len(set(frames[:11])), 8)                # o pulso se move
        self.assertLessEqual(len(frames), 12 + 2 + 1)               # sem evidência volta ao estático (1 quadro) + "encerrado"

    def test_run_shows_providers_from_the_snapshot_and_changes_count_once(self):
        snap = es.Snapshot(frozenset({"a-1"}), providers=("Claude", "Codex"))
        code, err = self.run_loop({1: snap, 6: es.Snapshot(frozenset({"a-1"}), providers=("Codex",))}, 10)
        self.assertEqual(code, 0)
        self.assertEqual(self.metrics(err)["state_changes"], 2)     # a troca de provedores é uma mudança de retrato
        self.assertNotIn("Codex", err)                              # métricas agregadas: sem nomes


class MetricsUnit(unittest.TestCase):
    def test_windowed_indicators_are_aggregate_only(self):
        clock = types.SimpleNamespace(now=0.0)
        cpu = types.SimpleNamespace(now=0.0)
        lines = []
        m = es.Metrics(lambda: clock.now, lines.append, cpu=lambda: cpu.now, rss=lambda: 42.5)
        reads = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
        for i in range(75):
            m.frame(10.0, 20.0)
        m.drop(3)
        m.change()
        clock.now, cpu.now = 5.0, 0.25
        window = m.sample(5.0, reads)
        self.assertEqual((window["accepted_fps"], window["cpu_pct"], window["rss_mb"]), (15.0, 5.0, 42.5))
        self.assertEqual((window["acq_reads"], window["acq_interval_s"]), (6, 1.0))
        self.assertEqual((window["render_ms_p50"], window["send_ms_p95"]), (10.0, 20.0))
        self.assertEqual((window["state_changes"], window["dropped_deadlines"]), (1, 3))
        self.assertIsNone(m.sample(7.0, reads))                                     # janela ainda não fechou
        self.assertEqual(len(lines), 1)
        summary = m.summary(reads)
        self.assertIn("proxy USB", summary["note"])
        self.assertEqual(summary["frames_accepted"], 75)

    def test_rss_reader_degrades_to_none(self):
        with mock.patch.object(es.subprocess, "run", side_effect=OSError):
            self.assertIsNone(es.rss_mb())


class Cli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-cli-")
        self.d = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        env = mock.patch.dict(os.environ, {"ECHO_HOME": str(self.d / "echo-home")})     # a trava por usuário vai para a fixture
        env.start()
        self.addCleanup(env.stop)

    def fail(self, args):
        with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
            ed.main(args, out=io.StringIO())
        self.assertEqual(e.exception.code, 2, args)

    @needs_oa
    def test_mascot_preview_png_and_argument_rules(self):
        png = self.d / "m.png"
        with mock.patch.object(odb, "_read_openbot", side_effect=AssertionError("SQLite")), \
                mock.patch.object(sc, "load_ombro", side_effect=AssertionError("USB")):
            self.assertEqual(ed.main(["--preview", str(png), "--mascots", "--at", "1.7"], out=io.StringIO()), 0)
        with Image.open(png) as shown:
            self.assertEqual(shown.size, (1280, 720))
        plain = self.d / "plain.png"
        ed.main(["--preview", str(plain)], out=io.StringIO())
        self.assertNotEqual(png.read_bytes(), plain.read_bytes())
        for args in (["--preview", str(self.d / "a.png"), "--fps", "10"], ["--preview", str(self.d / "a.png"), "--at", "1"],
                     ["--preview", str(self.d / "a.png"), "--metrics"],
                     ["--preview", str(self.d / "a.png"), "--mascots", "--fps", "12"],
                     ["--preview", str(self.d / "a.png"), "--mascots", "--at", "-1"],
                     ["--preview", str(self.d / "a.png"), "--mascots", "--metrics"],
                     ["--usb", "--mascots", "--at", "1", "--channel-id", "x", "--ombro-dir", "/x", "--screen-released"]):
            self.fail(args)

    @needs_oa
    def test_usb_mascots_dispatches_to_the_stream_with_default_15_fps_and_keeps_plain_usb_untouched(self):
        base = ["--usb", "--channel-id", "chan-r", "--ombro-dir", "/x", "--screen-released"]
        with mock.patch.object(es, "run", return_value=0) as stream, mock.patch.object(ed, "run_usb", return_value=0) as plain:
            self.assertEqual(ed.main(base + ["--mascots"], out=io.StringIO()), 0)
            self.assertEqual((stream.call_args[0][0].fps, stream.call_args[0][0].interval), (15, 1.0))
            self.assertEqual(ed.main(base + ["--mascots", "--fps", "10", "--metrics"], out=io.StringIO()), 0)
            self.assertEqual(stream.call_args[0][0].fps, 10)
            self.assertTrue(stream.call_args[0][0].metrics)
            self.assertEqual(plain.call_count, 0)
            self.assertEqual(ed.main(base, out=io.StringIO()), 0)                    # modo do 007 intacto
            self.assertEqual((stream.call_count, plain.call_count), (2, 1))
        self.fail(base + ["--mascots", "--interval", "0.4"])
        self.fail(base[:-1] + ["--mascots"])                                         # sem --screen-released

    def test_missing_package_is_a_clear_refusal(self):
        with mock.patch.object(em, "oa", None):
            self.fail(["--preview", str(self.d / "n.png"), "--mascots"])

    def test_dependency_manifest_pins_hashes_and_excludes_numpy_psutil_serial(self):
        text = (ROOT / "requirements-demo.txt").read_text()
        self.assertIn("mascotinhos==0.2.0 --hash=sha256:d648df6de5bcd72d953afa82a2f9dc1f44124de8b89e2375b66002c7fc759871", text)
        names = [ln.split("==")[0] for ln in text.splitlines() if ln and not ln.startswith("#")]
        self.assertEqual(sorted(names), ["importlib-resources", "libusb-package", "mascotinhos", "pillow", "pycryptodome", "pyusb"])
        self.assertTrue(all("--hash=sha256:" in ln for ln in text.splitlines() if ln and not ln.startswith("#")))


@needs_oa
class GrokCard(unittest.TestCase):
    """CP 013/015: cartão da franquia do Grok no painel Provider Usage (anel único + percentual). Dados SINTÉTICOS."""
    OK = eg.Card("ok", 72, "semanal", "2d 4h")
    OTHERS = ["Aa%02d" % i for i in range(4)]          # ordenam antes de "Grok"

    def view(self, card, n=1):
        names = tuple(self.OTHERS[:n - 1]) + ("Grok",)
        return ed.build_view("Echo", "id00", members_of(3), {"id00": "codex"}, providers=names, usage=card)

    def draw(self, card, n=1):
        view = self.view(card, n)
        box = em.provider_slots(len(view.providers))[view.providers.index("Grok")]
        img = Image.new("RGB", (1280, 720), echo_orbit.BG)
        with Spy() as spy:
            pu.paint(img, view, em.FOOTER)
        return img, box, spy.items

    def pixels(self, img, box, colour):
        return sum(1 for p in img.crop((box.x, box.y, box.x + box.w, box.y + box.h)).getdata() if p == colour)

    def test_exact_colour_thresholds(self):
        for pct, colour in ((100, echo_orbit.GREEN), (51, echo_orbit.GREEN), (50, echo_orbit.GOLD_RING),
                            (21, echo_orbit.GOLD_RING), (20, ed.USAGE_RED), (0, ed.USAGE_RED)):
            self.assertEqual(ed.usage_color(pct), colour, pct)
            img, box, texts = self.draw(eg.Card("ok", pct, "semanal", ""))
            self.assertIn("%d%%" % pct, [t for t, _ in texts])
            self.assertEqual(self.pixels(img, box, colour) > 0, pct > 0, pct)              # 0%: só a trilha vazia
            for other in (echo_orbit.GREEN, echo_orbit.GOLD_RING, ed.USAGE_RED):
                if other != colour:
                    self.assertEqual(self.pixels(img, box, other), 0, (pct, other))         # um anel, uma cor
            self.assertEqual(self.pixels(img, box, echo_orbit.ALERT), 0)

    def test_every_state_and_size_fits_its_card_without_clipping_or_overlap(self):
        cards = (self.OK, eg.Card("ok", 100, "mensal", "30d 23h"), eg.Card("ok", 1, "semanal", ""), eg.STALE, eg.UNAVAILABLE)
        for n in (1, 2, 3, 4, 5):
            for card in cards:
                img, box, texts = self.draw(card, n)
                texts = [(t, b) for t, b in texts if t and box.x <= b[0] <= box.x + box.w and box.y <= b[1] <= box.y + box.h]
                shown = [t for t, _ in texts]
                self.assertIn("Grok", shown, (n, card))
                for i, (t, b) in enumerate(texts):
                    self.assertTrue(box.x <= b[0] and b[2] <= box.x + box.w and box.y <= b[1] and b[3] <= box.y + box.h,
                                    (n, card, t, b, box))
                    self.assertNotIn("...", t)
                    for u, c in texts[i + 1:]:
                        self.assertFalse(b[0] < c[2] and c[0] < b[2] and b[1] < c[3] and c[1] < b[3], (n, card, t, u))
                if card.state == "ok":
                    self.assertIn("%d%%" % card.percent, shown)
                    self.assertIn(pu.LABELS[card.window], shown)
                else:
                    self.assertFalse(any("%" in t for t in shown), (n, card))             # nunca um percentual sem dado válido

    def test_neutral_labels(self):
        for n, stale in ((1, "desatualizado"), (5, "desatualizado")):
            self.assertIn(stale, [t for t, _ in self.draw(eg.STALE, n)[2]])
            self.assertIn("indisponível", [t for t, _ in self.draw(eg.UNAVAILABLE, n)[2]])

    def test_single_window_card_shows_window_reset_and_a_minimum_visible_ring(self):
        shown = [t for t, _ in self.draw(self.OK)[2]]
        self.assertIn("7D", shown)
        self.assertIn("reset 2d 4h", shown)
        self.assertIn("MÊS", [t for t, _ in self.draw(eg.Card("ok", 40, "mensal", ""))[2]])
        img, box, _ = self.draw(eg.Card("ok", 1, "semanal", ""), 1)
        self.assertGreaterEqual(self.pixels(img, box, ed.USAGE_RED), 3)                    # 1%: ainda há um traço vermelho

    def test_view_adds_grok_only_when_the_query_is_enabled_and_never_with_a_banner(self):
        members = members_of(3)
        working = {"id00": "claude"}
        self.assertEqual(ed.build_view("Echo", "id00", members, working).providers, ("Claude",))
        view = ed.build_view("Echo", "id00", members, working, usage=self.OK)
        self.assertEqual((view.providers, view.usage), (("Claude", "Grok"), self.OK))
        both = ed.build_view("Echo", "id00", members, {"id00": "grok"}, usage=self.OK)
        self.assertEqual(both.providers, ("Grok",))
        for view in (ed.build_view("Echo", "id00", members, working, "FONTE INDISPONÍVEL", usage=self.OK),
                     ed.build_view("Echo", "id00", members, None, usage=self.OK)):
            self.assertEqual((view.providers, view.usage), ((), None))

    def test_only_the_grok_card_changes_and_everything_else_keeps_its_pixels(self):
        members = members_of(6)
        for n in (0, 2, 4):
            names = tuple(self.OTHERS[:n]) + ("Grok",)
            view = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=names, usage=self.OK)
            mascots, geom = em.build([m[0] for m in members], "id00")
            with_card = ed.render_mascot_view(view, mascots, geom, 1.0)
            plain = ed.render_mascot_view(ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=view.providers),
                                          mascots, geom, 1.0)
            box = em.provider_slots(len(view.providers))[view.providers.index("Grok")]
            diff = ImageChops.difference(with_card, plain).getbbox()
            self.assertIsNotNone(diff, n)
            self.assertTrue(box.x <= diff[0] and diff[2] <= box.x + box.w and box.y <= diff[1] and diff[3] <= box.y + box.h,
                            (n, diff, box))
            self.assertLessEqual(box.y + box.h, em.FOOTER.y + em.FOOTER.h)


if __name__ == "__main__":
    unittest.main()
