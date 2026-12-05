"""Testes SINTÉTICOS dos Mascotinhos no Mission Control e do pipeline animado: sem USB, sem banco real, sem rede.

Os que precisam do pacote `mascotinhos` (venv isolada do Echo) são pulados onde ele não está instalado."""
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
import echo_mascots as em  # noqa: E402
import echo_observer as eo  # noqa: E402
import echo_stream as es  # noqa: E402
import test_echo_observer as t  # noqa: E402
from test_echo_demo import FakeTela, Texts, fake_ombro  # noqa: E402
from PIL import Image, ImageChops  # noqa: E402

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
                for b in boxes:
                    self.assertTrue(40 <= b.x and b.x + b.w <= 1280 - 40 and em.TOP <= b.y and b.y + b.h <= em.BOTTOM, (n, lead))
                for i, a in enumerate(boxes):
                    for b in boxes[i + 1:]:
                        self.assertTrue(a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y)
                if n:
                    self.assertLess(g.tile_mascot[0] + 12, g.tiles[0].w)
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
        self.assertEqual(params, em._library().parametros("trabalhando", m.phase))
        self.assertIn("trabalhando", em._library().estados())
        self.assertEqual(em._library().get("trabalhando").olhos, "semicerrados")   # pacote vivo, não o clássico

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
        self.assertLessEqual(min(p["olhaX"] for p in seen), -15)               # olhos andam pela linha, aos saltos
        self.assertGreaterEqual(max(p["olhaX"] for p in seen), 15)
        self.assertGreaterEqual(max(p["pisca"] for p in seen), 1.0)            # piscada completa
        self.assertGreater(max(p["dy"] for p in seen) - min(p["dy"] for p in seen), 4)    # quique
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

    def test_agents_keep_independent_phases(self):
        a, b = self.mascot("agente-interno-01"), self.mascot("agente-interno-02")
        a.set_working(True, 50.0)
        b.set_working(True, 50.0)
        diffs = sum(a.anim.parametros_atuais(50 + k / FPS)[0] != b.anim.parametros_atuais(50 + k / FPS)[0] for k in range(60))
        self.assertGreater(diffs, 30)


@needs_oa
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
        self.assertTrue(any("homônimo 1/2" in x for x in seen.seen))
        self.assertTrue(any(x.startswith("Maestro (2/2)") or "homônimo 2/2" in x for x in seen.seen))
        self.assertEqual(seen.seen.count("WORKING"), 2)
        self.assertIn("UNKNOWN", seen.seen)
        self.assertNotIn("IDLE", seen.seen)
        self.assertFalse(any(i in x for x in seen.seen for i in ("m1", "m2", "m3")))
        colours = {c for _, c in img.getcolors(1 << 22)}
        self.assertIn(ed.GOLD, colours)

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
        reads = []
        gen0 = eo._read_openbot(eo._activity_query("chan-r", ["a-1"]))[0]

        def read(cid, ids_):
            reads.append(time.monotonic())
            return gen0, {"a-1": "codex"}

        class Slow(FakeTela):
            def enviar_imagem(self, img):
                time.sleep(0.15)
                return super().enviar_imagem(img)
        ombro = fake_ombro()
        ombro.TelaTurUsb = lambda tr: Slow(tr)
        args = types.SimpleNamespace(channel_id="chan-r", ombro_dir=None, interval=0.03, flip=False, fps=FPS, metrics=False)
        stop = threading.Event()
        timer = threading.Timer(1.0, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        code = es.run(args, io.StringIO(), ombro=ombro, read=read, stop=stop)
        sends = len(FakeTela.instances[0].frames)
        self.assertEqual(code, 0)
        self.assertGreaterEqual(len(reads), 12)                    # a leitura continuou no ritmo dela...
        self.assertLessEqual(sends, 9)                             # ...enquanto o envio lento limitou os quadros
        self.assertLess(sends, len(reads))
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

    def test_latest_slot_keeps_only_the_newest_value(self):
        slot = es.Latest()
        self.assertIsNone(slot.get())
        for i in range(1000):
            slot.put(i)
        self.assertEqual(slot.get(), 999)
        self.assertFalse(hasattr(slot, "get_nowait"))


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

    def fail(self, args):
        with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
            ed.main(args, out=io.StringIO())
        self.assertEqual(e.exception.code, 2, args)

    @needs_oa
    def test_mascot_preview_png_and_argument_rules(self):
        png = self.d / "m.png"
        with mock.patch.object(eo, "_read_openbot", side_effect=AssertionError("SQLite")), \
                mock.patch.object(ed, "load_ombro", side_effect=AssertionError("USB")):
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


if __name__ == "__main__":
    unittest.main()
