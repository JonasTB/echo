"""CP 029: CPU e RAM do Mac na barra do canal. Coletor, desenho, laço de quadros e serviço."""
import argparse
import ast
import io
import subprocess
import sys
import threading
import time
import types
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import echo_draw as dr  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_openbot as odb  # noqa: E402
import echo_runtime as rt  # noqa: E402
import echo_stream as es  # noqa: E402
import echo_system_usage as esu  # noqa: E402
import echo_view as ev  # noqa: E402

needs_oa = unittest.skipUnless(em.available(), "pacote mascotinhos ausente (venv isolada do Echo)")
DOWN = "FONTE INDISPONÍVEL: dados anteriores ocultados"
MIB = 2 ** 20


class Collector(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.ticks, self.ram = [(0, 0, 0, 0)], 50.0

    def cpu(self):
        value = self.ticks.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    def memory(self):
        if isinstance(self.ram, Exception):
            raise self.ram
        return self.ram

    def usage(self):
        return esu.SystemUsage(self.cpu, self.memory, clock=lambda: self.now)

    def test_cpu_is_the_busy_share_of_all_ticks_between_two_readings(self):
        self.assertEqual(esu.cpu_percent((10, 10, 10, 10), (30, 20, 70, 20)), 40.0)       # nice conta como ocupado
        self.assertEqual(esu.cpu_percent((0, 0, 0, 0), (0, 0, 800, 0)), 0.0)
        self.assertEqual(esu.cpu_percent((0, 0, 0, 0), (600, 400, 0, 0)), 100.0)          # nunca passa de 100, com N núcleos
        self.assertIsNone(esu.cpu_percent((5, 5, 5, 5), (5, 5, 5, 5)))                    # sem ticks não há medida

    def test_cpu_counters_that_wrap_around_32_bits_still_give_the_right_share(self):
        self.assertEqual(esu.cpu_percent((2 ** 32 - 10, 0, 2 ** 32 - 50, 0), (15, 0, 25, 0)), 25.0)

    def test_ram_counts_apps_system_and_compressed_once_and_ignores_the_file_cache(self):
        page, total = 16384, 16 * 1024 * MIB
        pages = total // page
        value = esu.ram_percent(internal=pages // 4, purgeable=pages // 16, wired=pages // 8, compressor=pages // 8,
                                page=page, total=total)
        self.assertAlmostEqual(value, 25 - 6.25 + 12.5 + 12.5)
        seen = {}

        class Lib:
            @staticmethod
            def host_statistics64(host, flavor, ref, count):
                vm = ref._obj
                vm.internal, vm.purgeable, vm.wire, vm.compressor = 400, 100, 200, 100
                vm.external, vm.free, vm.speculative, vm.active, vm.inactive = 300, 50, 20, 350, 350
                vm.uncompressed_in_compressor = 900              # tamanho original do que foi comprimido: não é memória física
                seen["flavor"] = flavor
                return 0
        mac = types.SimpleNamespace(lib=Lib, host=1, page=16384, total=1000 * 16384)
        self.assertAlmostEqual(esu._Mac.ram(mac), 60.0)
        self.assertEqual(seen["flavor"], 4)

    def test_first_cpu_reading_is_neutral_and_the_second_has_a_value(self):
        self.ticks = [(0, 0, 0, 0), (28, 0, 72, 0)]
        u = self.usage()
        self.assertEqual(u.current(), (None, None))
        u.step()
        self.assertEqual(u.current(), (None, 50))
        u.step()
        self.assertEqual(u.current(), (28, 50))

    def test_zero_is_a_value_and_not_the_same_as_unavailable(self):
        self.ticks, self.ram = [(0, 0, 0, 0), (0, 0, 100, 0)], OSError("x")
        u = self.usage()
        u.step()
        u.step()
        self.assertEqual(u.current(), (0, None))
        self.assertIsNotNone(u.current()[0])

    def test_each_metric_fails_and_recovers_on_its_own(self):
        self.ticks = [(0, 0, 0, 0), (10, 0, 90, 0), OSError("cpu"), (30, 0, 270, 0), (80, 0, 320, 0)]
        u = self.usage()
        u.step()
        u.step()
        self.assertEqual(u.current(), (10, 50))
        u.step()
        self.assertEqual(u.current(), (None, 50))             # CPU falhou; a RAM segue
        self.ram = OSError("ram")
        u.step()                                              # volta a ter base, ainda sem comparação
        self.assertEqual(u.current(), (None, None))
        u.step()
        self.assertEqual(u.current(), (50, None))             # RAM falhou; a CPU segue

    def test_a_reading_that_stops_arriving_expires_per_metric(self):
        self.ticks = [(0, 0, 0, 0), (10, 0, 90, 0)]
        u = self.usage()
        u.step()
        u.step()
        self.now += esu.STALE_S
        self.assertEqual(u.current(), (10, 50))
        u._ram = (51, self.now)                               # só a RAM continuou chegando
        self.now += 0.5
        self.assertEqual(u.current(), (None, 51))

    def test_out_of_range_values_are_limited(self):
        self.ram = 131.0
        u = self.usage()
        u.step()
        self.assertEqual(u.current()[1], 100)

    def test_a_stuck_reading_never_blocks_who_draws_nor_publishes_after_stop(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def stuck():
            entered.set()
            release.wait(30)
            return 77.0
        u = esu.SystemUsage(lambda: (0, 0, 0, 0), stuck)
        u.start()
        worker = u._thread
        self.assertTrue(entered.wait(10))
        self.assertEqual(u.current(), (None, None))           # volta na hora, com a leitura ainda presa
        self.assertTrue(worker.is_alive())
        u.stop()
        release.set()
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(u.current(), (None, None))

    def test_start_and_stop_own_one_thread_and_can_be_repeated(self):
        before = set(threading.enumerate())
        got = threading.Event()
        u = esu.SystemUsage(lambda: (0, 0, 0, 0), lambda: got.set() or 40.0, interval=0.01)
        for _ in range(2):
            got.clear()
            u.start()
            u.start()
            self.assertEqual(len([t for t in threading.enumerate() if t not in before]), 1)
            self.assertTrue(got.wait(10))
            u.stop()
            u.stop()
            self.assertEqual([t for t in threading.enumerate() if t not in before], [])
            self.assertEqual(u.current(), (None, None))

    def test_interval_is_one_second(self):
        waits = []

        class Stop:
            def is_set(self):
                return len(waits) >= 3

            def wait(self, s):
                waits.append(s)
        esu.SystemUsage(lambda: (0, 0, 0, 0), lambda: 1.0)._run(Stop())
        self.assertEqual(waits, [1.0, 1.0, 1.0])

    def test_real_system_readings_are_plausible_and_match_vm_stat(self):
        mac = esu._Mac()
        ticks = mac.cpu_ticks()
        self.assertEqual(len(ticks), 4)
        self.assertGreater(sum(ticks), 0)
        self.assertEqual(mac.total, int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                                       timeout=30).stdout))
        text = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=30).stdout
        rows = dict(line.split(":", 1) for line in text.splitlines()[1:])
        pages = {k: int(v.strip().rstrip(".")) for k, v in rows.items()}
        expected = esu.ram_percent(pages["Anonymous pages"], pages["Pages purgeable"], pages["Pages wired down"],
                                   pages["Pages occupied by compressor"], mac.page, mac.total)
        self.assertAlmostEqual(mac.ram(), expected, delta=5)     # instantes diferentes; a definição é a mesma

    def test_module_is_stdlib_only_and_starts_no_process(self):
        tree = ast.parse((ROOT / "echo_system_usage.py").read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(names, {"ctypes", "threading", "time", "typing"})
        shipped = [ln.split() for ln in (ROOT / "install.sh").read_text(encoding="utf-8").splitlines() if ln.startswith("for f in echo_")]
        self.assertIn("echo_system_usage.py", shipped[0])


def scene(n=6, system=None, banner=None, waiting=(), channel="Echo"):
    members = [("m%d" % i, "Agente %d" % i) for i in range(n)]
    ids = [m[0] for m in members]
    view = ev.build_view(channel, "m0", members, None if banner else {"m1": "codex"}, banner, waiting=waiting)
    mascots, geom = em.build(ids, "m0")
    for m in mascots:
        m.set_working(False, 0.0)
    return replace(view, system=system), mascots, geom


@needs_oa
class Drawing(unittest.TestCase):
    CPU_X, RAM_X = 378, 659                                   # início de cada indicador, da especificação aprovada

    def frame(self, **k):
        view, mascots, geom = scene(**k)
        texts = []
        real = dr._Pen.text

        def spy(pen, xy, s, *a, **kw):
            texts.append((s, xy[0], xy[0] + pen.textlength(s, font=kw["font"])))
            return real(pen, xy, s, *a, **kw)
        with mock.patch.object(dr._Pen, "text", spy):
            return ev.render_mascot_view(view, mascots, geom, 1.0), texts

    def bar(self, img, x):
        """Largura preenchida e cor do indicador que começa em `x`, na linha central do trilho."""
        row = [img.getpixel((x + i, 82)) for i in range(245)]
        colour = row[5]
        return (0, None) if colour == (44, 48, 64) else (sum(1 for p in row if p == colour), colour)

    def test_colour_limits(self):
        green, yellow, red = dr.USAGE_GREEN, dr.USAGE_GOLD, dr.USAGE_RED
        self.assertEqual([dr.load_color(p) for p in (0, 59, 60, 84, 85, 100)], [green, green, yellow, yellow, red, red])

    def test_bars_follow_each_value_with_its_own_colour_in_orbit_and_grid(self):
        for n, layout in ((6, "orbit"), (9, "grid")):
            self.assertEqual(scene(n)[2].layout, layout)
            img, texts = self.frame(n=n, system=(50, 85))
            (cpu, cpu_c), (ram, ram_c) = self.bar(img, self.CPU_X), self.bar(img, self.RAM_X)
            self.assertEqual((cpu_c, ram_c), (dr.USAGE_GREEN, dr.USAGE_RED), layout)
            self.assertAlmostEqual(cpu, 122, delta=2)
            self.assertAlmostEqual(ram, 207, delta=2)
            self.assertLessEqual({"CPU", "RAM", "50%", "85%"}, {t for t, _, _ in texts})

    def test_zero_shows_a_number_and_unavailable_shows_a_dash_without_touching_the_other(self):
        img, texts = self.frame(system=(0, None))
        top = [t for t, _, _ in texts[:40]]
        self.assertIn("0%", top)
        self.assertEqual(top.count("—"), 1)
        self.assertEqual((self.bar(img, self.CPU_X)[0], self.bar(img, self.RAM_X)[0]), (0, 0))
        other, texts = self.frame(system=(None, 64))
        self.assertIn("64%", [t for t, _, _ in texts])
        self.assertEqual(self.bar(other, self.RAM_X)[1], dr.USAGE_GOLD)
        self.assertNotEqual(img.crop((370, 45, 630, 94)).tobytes(), other.crop((370, 45, 630, 94)).tobytes())   # 0% não é "—"

    def test_only_the_metrics_block_changes_with_the_values(self):
        from PIL import ImageChops
        for n in (6, 9):
            a, b = self.frame(n=n, system=(3, 7))[0], self.frame(n=n, system=(100, 100))[0]
            box = ImageChops.difference(a, b).getbbox()
            self.assertGreaterEqual((box[0], box[1]), (self.CPU_X, 43))
            self.assertLessEqual(box[2], self.RAM_X + 245)
            self.assertLessEqual(box[3], 87)

    def test_long_channel_name_and_waiting_summary_never_reach_the_metrics(self):
        for n in (8, 64):
            ids = {"m%d" % i for i in range(n)}
            _, texts = self.frame(n=n, system=(100, 100), waiting=ids, channel="Canal com um nome realmente muito comprido")
            name = next(t for t in texts if t[0].startswith("Canal"))
            note = next(t for t in texts if t[0].startswith("%d ESPERANDO VOCÊ" % n))
            self.assertLess(name[2], self.CPU_X)
            self.assertGreater(note[1], self.RAM_X + 245)
            self.assertIn("WORKING / %d" % n, note[0])

    def test_static_view_keeps_the_old_header_without_a_collector_and_shows_metrics_with_one(self):
        plain = ev.build_view("Echo", None, [], None, DOWN)
        self.assertEqual(ev.render_view(plain).getpixel((500, 90)), dr.BG)
        img = ev.render_view(replace(plain, system=(30, 90)))
        self.assertEqual((self.bar(img, self.CPU_X)[1], self.bar(img, self.RAM_X)[1]), (dr.USAGE_GREEN, dr.USAGE_RED))
        self.assertEqual(img.getpixel((20, 120)), dr.RED)


class Screen:
    aberta = True

    def __init__(self):
        self.frames = []

    def enviar_imagem(self, img):
        self.frames.append(img.copy())


@needs_oa
class Loop(unittest.TestCase):
    """Laço de quadros com relógio falso. `loads[i]` = (CPU, RAM) a partir do quadro i."""

    def run_session(self, snap, loads, ticks, system=True):
        now, stop, screen, calls, sent = [0.0], threading.Event(), Screen(), [], []

        def put(acquirer):
            acquirer.slot.put(snap)

        def tick():
            return int(round(now[0] * 15))

        def pace(_):
            sent.append(len(screen.frames))
            now[0] += 1 / 15
            if tick() >= ticks:
                stop.set()

        def current():
            return loads[max(i for i in loads if i <= tick())]
        real = em.build

        def build(*a, **k):
            mascots, geom = real(*a, **k)
            for m in mascots:
                keep = m.set_working
                m.set_working = lambda *a, _keep=keep, **k: (calls.append(tick()), _keep(*a, **k))[1]
            return mascots, geom
        args = argparse.Namespace(fps=15, interval=1.0, flip=False, metrics=False, capture=False)
        comp = ("canal", "m1", [("m1", "A"), ("m2", "B")], ["m1", "m2"], "g", "cid")
        err = io.StringIO()
        with mock.patch.object(es.Acquirer, "run", put), mock.patch.object(em, "build", build):
            es.session(args, err, screen, comp, stop, clock=lambda: now[0], pace=pace, system=current if system else None)
        return screen, sent, calls, err.getvalue()

    def test_cpu_or_ram_alone_redraws_a_static_scene_once_per_change(self):
        down = es.Snapshot(frozenset(), DOWN)                 # aviso da fonte: Mascotinhos parados
        loads = {0: (10, 20), 10: (11, 20), 20: (11, 21), 30: (None, 21)}
        screen, sent, calls, err = self.run_session(down, loads, 40)
        self.assertEqual([sent[i] for i in (0, 9, 10, 19, 20, 29, 30, 39)], [1, 1, 2, 2, 3, 3, 4, 4])
        self.assertEqual(len({f.tobytes() for f in screen.frames[:4]}), 4)
        self.assertEqual({c for c in calls if c < 40}, {0})     # a métrica não reaplica estado nem reinicia animação
        self.assertIn('"state_changes": 0', err)

    def test_same_values_and_no_collector_keep_a_static_scene_silent(self):
        down = es.Snapshot(frozenset(), DOWN)
        self.assertEqual(self.run_session(down, {0: (10, 20)}, 40)[1][-1], 1)
        self.assertEqual(self.run_session(down, {}, 40, system=False)[1][-1], 1)

    def test_animated_scene_keeps_one_frame_per_period_and_its_phase(self):
        snap = es.Snapshot(frozenset({"m1"}))
        steady, sent, _, _ = self.run_session(snap, {0: (10, 20)}, 30)
        moving, sent2, calls, _ = self.run_session(snap, {i: (i, 90 - i) for i in range(30)}, 30)
        self.assertEqual((sent, sent2), (list(range(1, 31)),) * 2)
        self.assertEqual({c for c in calls if c < 30}, {0})
        below = [f.transpose(2).crop((0, 95, 1280, 720)).tobytes() for f in steady.frames[:30]]   # ROTATE_90 desfaz
        other = [f.transpose(2).crop((0, 95, 1280, 720)).tobytes() for f in moving.frames[:30]]
        self.assertEqual(below, other)                          # os Mascotinhos seguem no mesmo quadro

    def test_manual_mode_owns_the_collector_only_while_it_holds_the_panel(self):
        system, tela = FakeSystem(), Screen()
        tela.fechar = lambda: system.events.append("fechar")
        args = argparse.Namespace(system=system)
        started = (tela, "cid", "canal", None, [], [], "g")
        for effect in ((0, es.OUT_STOP), RuntimeError("falha")):
            system.events.clear()
            with mock.patch.object(es.sc, "start", return_value=(0, started)), \
                    mock.patch.object(es, "session", side_effect=[effect]) as session:
                try:
                    es.run(args, io.StringIO())
                except RuntimeError:
                    pass
            self.assertEqual(session.call_args.kwargs["system"](), (10, 20))
            self.assertEqual(system.events, ["start", "fechar", "stop"])

    def test_goodbye_frame_never_shows_the_last_reading_as_current(self):
        down = es.Snapshot(frozenset(), DOWN)
        a = self.run_session(down, {0: (10, 20)}, 3)[0].frames[-1]
        b = self.run_session(down, {0: (90, 95)}, 3)[0].frames[-1]
        self.assertEqual(a.tobytes(), b.tobytes())


class FakeSystem:
    def __init__(self):
        self.value, self.events = (10, 20), []

    def start(self):
        self.events.append("start")

    def stop(self):
        self.events.append("stop")

    def current(self):
        return self.value


@needs_oa
class Service(unittest.TestCase):
    def service(self, roster, system, stop, waits):
        class Tela(Screen):
            def fechar(self):
                system.events.append("fechar")

        class Stop:
            def is_set(self):
                return stop.is_set()

            def wait(self, s):
                waits.append(s)
                return stop.is_set()
        self.tela = Tela()
        args = types.SimpleNamespace(channel_id="canal-x", flip=False, capture=False, fps=15, interval=1.0, metrics=False)
        return rt.Service(args, types.SimpleNamespace(line=lambda t: None), Stop(), types.SimpleNamespace(procurar=lambda: ["d"]),
                          roster=roster, system=system)

    def test_openbot_down_at_start_still_refreshes_cpu_and_ram_within_the_same_wait(self):
        system, stop, waits, tries = FakeSystem(), threading.Event(), [], []

        def roster(cid):
            tries.append(sum(waits))
            system.value = (len(tries), 20)
            if len(tries) == 5:
                stop.set()
            raise odb.SourceUnavailable("simulada")
        service = self.service(roster, system, stop, waits)
        with mock.patch.object(rt, "classify", lambda ombro: (rt.READY, self.tela, "ok")):
            self.assertEqual(service.run(), 0)
        self.assertEqual(tries, [0, 1, 3, 7, 12])               # as esperas da fonte seguem 1, 2, 4 e 5 s
        self.assertEqual(len(self.tela.frames), 5)              # um aviso por número novo, nenhum repetido
        self.assertEqual(system.events, ["start", "fechar", "stop"])

    def test_session_receives_the_collector_and_it_lives_only_while_the_panel_is_held(self):
        system, stop, seen = FakeSystem(), threading.Event(), []

        def session(*a, system=None, **k):
            seen.append(system())
            stop.set()
            return 0, es.OUT_STOP
        service = self.service(lambda cid: ("g", ("Echo", None, [])), system, stop, [])
        with mock.patch.object(rt, "classify", lambda ombro: (rt.READY, self.tela, "ok")), \
                mock.patch.object(es, "session", session):
            service.run()
        self.assertEqual(seen, [(10, 20)])
        self.assertEqual(system.events, ["start", "fechar", "stop"])


if __name__ == "__main__":
    unittest.main()
