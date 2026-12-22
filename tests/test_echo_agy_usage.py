"""CP 014-A: franquia do Antigravity. SINTÉTICO: os dados são escritos à mão no formato do contrato
(command.data.groups[].buckets[]) com valores fictícios; a CLI é um script temporário que imita `agy usage --json`.
A CLI real, a conta e qualquer resposta real nunca aparecem aqui."""
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import echo_agy_usage as ea  # noqa: E402
import echo_demo as ed  # noqa: E402
import echo_grok_usage as eg  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_orbit  # noqa: E402
import echo_provider_usage as pu  # noqa: E402
from test_echo_grok_usage import Clock, Cli, FakeStop  # noqa: E402
from test_echo_mascots import Spy, members_of  # noqa: E402
from PIL import Image, ImageChops  # noqa: E402

SECRET = "CONTA-SECRETA-9f3a"
WALL = 1_800_000_000.0
needs_oa = unittest.skipUnless(em.available(), "pacote mascotinhos ausente (venv isolada do Echo)")


def bucket(bid="b1", window="5h", fraction=0.5, reset="2027-01-17T08:00:00Z", name=None, **extra):
    b = {"id": bid, "name": name or bid, "window": window, "remaining_fraction": fraction, "reset_time": reset}
    b.update(extra)
    return {k: v for k, v in b.items() if v is not None}


def group(name, *buckets, **extra):
    return dict({"id": "g-" + name, "name": name, "buckets": list(buckets)}, **extra)


def payload(*groups, **extra):
    return json.dumps({"command": {"name": "usage", "data": {"groups": list(groups), "account": SECRET, **extra}}}).encode()


def parse(*groups, **kw):
    return ea.parse(payload(*groups), kw.get("mono", 5.0), kw.get("wall", WALL))


def simple():
    return payload(group("Pro", bucket("p5", "5h", 0.72), bucket("pw", "weekly", 0.4, "2027-01-20T08:00:00Z")))


class Parse(unittest.TestCase):
    def test_contract_fields_only_and_floor_percentage(self):
        entries = parse(group("Pro", bucket("p5", "5h", 0.72), bucket("pw", "weekly", 0.405, "2027-01-17T05:00:00.250-03:00")))
        self.assertEqual([(e.label, e.sample.window, e.sample.remaining) for e in entries],
                         [("Pro", "5h", 72), ("Pro", "semanal", 40)])
        self.assertEqual(entries[1].sample.reset, 1800172800.0)
        self.assertEqual((entries[0].sample.mono, entries[0].sample.wall), (5.0, WALL))
        self.assertNotIn(SECRET, repr(entries))

    def test_fraction_boundaries_floor_and_never_round_in_favour(self):
        for fraction, percent in ((0, 0), (1, 100), (0.0, 0), (1.0, 100), (0.29, 29), (0.505, 50), (0.999, 99), (0.0099, 0),
                                  (0.51, 51), (0.2, 20), (0.07, 7), (0.5, 50)):
            self.assertEqual(parse(group("G", bucket(fraction=fraction)))[0].sample.remaining, percent, fraction)

    def test_invalid_buckets_are_dropped_silently(self):
        junk = [bucket("a", fraction=v) for v in (-0.01, 1.01, 2, "0.5", True, False, None, [0.5], {"x": 1}, float("nan"),
                                                  float("inf"), float("-inf"))]
        junk += [bucket("b", window=w) for w in ("monthly", "1h", None, 5, "WEEKLY", "5H")]
        junk += [bucket(bid=v, name=v) for v in (None, "", 5, "\n")] + ["texto", 7, None, {"window": "5h"}]
        raw = payload(group("G", *junk, bucket("ok", "weekly", 0.3)))
        self.assertEqual([(e.sample.window, e.sample.remaining) for e in ea.parse(raw.replace(b"NaN", b"NaN"), 0, 0)],
                         [("semanal", 30)])
        nonfinite = (b'{"command":{"data":{"groups":[{"name":"G","buckets":[{"id":"x","window":"5h",'
                     b'"remaining_fraction":NaN},{"id":"y","window":"5h","remaining_fraction":Infinity}]}]}}}')
        with self.assertRaises(ea.NoData):
            ea.parse(nonfinite, 0, 0)

    def test_missing_or_invalid_reset_keeps_the_percentage_without_a_countdown(self):
        for value in (None, "amanhã", "2027-13-40T00:00:00Z", "2027-01-17 08:00:00", "2027-01-17T08:00:00", 1800172800, [], ""):
            e = parse(group("G", bucket(fraction=0.61, reset=value)))[0]
            self.assertEqual((e.sample.remaining, e.sample.reset), (61, None), value)
            card = eg.card_of(e.sample, 5.0, WALL)
            self.assertEqual((card.state, card.percent, card.countdown), ("ok", 61, ""), value)

    def test_structure_errors_are_refused_without_echoing_content(self):
        bad = [b"", b"nao e json " + SECRET.encode(), b"[1]", b"\xff\xfe", b"{}", b'{"command":1}', b'{"command":{"data":[]}}',
               b'{"command":{"data":{"groups":"x"}}}', b'{"command":{"data":{"groups":null}}}', b"[" * 5000]
        for raw in bad:
            with self.assertRaises(eg.Failure, msg=raw[:30]) as ctx:
                ea.parse(raw, 0, 0)
            self.assertEqual(ctx.exception.note, eg.NOTE_INVALID)
            self.assertNotIn(SECRET, str(ctx.exception))

    def test_no_valid_bucket_means_no_data(self):
        for groups in ((), (group("G"),), (group("G", bucket(window="monthly")),), ("x", 1, None, {"buckets": 3})):
            with self.assertRaises(ea.NoData):
                parse(*groups)

    def test_picks_the_lowest_valid_remaining_per_window_with_the_group_label(self):
        entries = parse(group("Alto", bucket("a5", "5h", 0.9), bucket("aw", "weekly", 0.8)),
                        group("Baixo", bucket("b5", "5h", 0.12), bucket("bw", "weekly", 0.95)),
                        group("Meio", bucket("c5", "5h", 0.5), bucket("cw", "weekly", 0.33)))
        self.assertEqual([(e.label, e.sample.window, e.sample.remaining) for e in entries],
                         [("Baixo", "5h", 12), ("Meio", "semanal", 33)])       # nunca soma nem mistura grupos

    def test_ties_are_broken_by_the_smallest_bucket_id_independent_of_order(self):
        a, b = group("Z", bucket("zz", "5h", 0.4)), group("A", bucket("aa", "5h", 0.4))
        for order in ((a, b), (b, a)):
            self.assertEqual([e.label for e in parse(*order)], ["A"])

    def test_same_bucket_id_in_several_groups_is_not_merged_nor_labelled_shared(self):
        entries = parse(group("A", bucket("sh", "weekly", 0.6)), group("B", bucket("sh", "weekly", 0.5)),
                        group("C", bucket("sh", "weekly", 0.7), bucket("own", "5h", 0.7)))
        self.assertEqual([(e.label, e.sample.window, e.sample.remaining) for e in entries],
                         [("C", "5h", 70), ("B", "semanal", 50)])              # o grupo de origem do menor valor, sem fusão
        self.assertFalse(any("compartilhado" in e.label.lower() for e in entries))

    def test_cross_group_same_id_and_same_value_ties_are_deterministic(self):
        a, b = group("Zeta", bucket("sh", "5h", 0.4)), group("Alfa", bucket("sh", "5h", 0.4))
        for order in ((a, b), (b, a)):
            self.assertEqual([(e.label, e.sample.remaining) for e in parse(*order)], [("Alfa", 40)])
        c = group("Zeta", bucket("sh", "5h", 0.4, reset="2099-01-01T00:00:00Z"))
        d = group("Zeta", bucket("sh", "5h", 0.3))
        self.assertEqual(parse(c, d)[0].sample.remaining, 30)                  # mesmo grupo e id repetido: o menor

    def test_same_id_in_different_windows_is_not_a_duplicate(self):
        entries = parse(group("G", bucket("x", "5h", 0.5), bucket("x", "weekly", 0.5)))
        self.assertEqual([e.sample.window for e in entries], ["5h", "semanal"])

    def test_never_more_than_two_entries_and_bounded_input(self):
        many = [group("G%d" % i, bucket("i%d" % i, "5h", 0.9 - i / 1000), bucket("w%d" % i, "weekly", 0.8 - i / 1000))
                for i in range(100)]
        self.assertEqual(len(parse(*many)), 2)

    def test_labels_are_clean_and_bounded(self):
        e = parse(group("A\x1b[31m\nB" + "x" * 100, bucket("b", fraction=0.5)))[0]
        self.assertNotIn("\n", e.label)
        self.assertNotIn("\x1b", e.label)
        self.assertLessEqual(len(e.label), ea.MAX_LABEL)
        nameless = parse({"buckets": [bucket("b", name="Fallback")]})[0]
        self.assertEqual(nameless.label, "Fallback")

    def test_only_one_window_present_gives_one_entry(self):
        self.assertEqual([e.sample.window for e in parse(group("G", bucket("x", "weekly", 0.5)))], ["semanal"])


class Cards(unittest.TestCase):
    def entries(self, mono=100.0, wall=WALL, reset=None):
        return (ea.Entry("Pro", eg.Sample(72, "5h", reset, mono, wall)), ea.Entry("Pro", eg.Sample(40, "semanal", None, mono, wall)))

    def test_two_cards_with_scope_title_and_unique_slots(self):
        cards = ea.cards_of(self.entries(reset=WALL + 3 * 3600 + 720), 100.0, WALL)
        self.assertEqual([(c.slot, c.title, c.card) for c in cards],
                         [("Antigravity 5h", "Antigravity · Pro", eg.Card("ok", 72, "5h", "3h 12min")),
                          ("Antigravity semanal", "Antigravity · Pro", eg.Card("ok", 40, "semanal", ""))])

    def test_unavailable_and_whole_sample_stale_are_one_neutral_card(self):
        self.assertEqual(ea.cards_of(None, 0, 0), (ea.AgyCard("Antigravity", "Antigravity", eg.UNAVAILABLE),))
        self.assertEqual(ea.cards_of((), 0, 0)[0].card, eg.UNAVAILABLE)
        old = ea.cards_of(self.entries(), 100.0 + 240.0, WALL)
        self.assertEqual(old, (ea.AgyCard("Antigravity", "Antigravity", eg.STALE),))
        wall = ea.cards_of(self.entries(), 100.0, WALL + 240.0)                    # repouso do macOS: só o relógio de parede avança
        self.assertEqual(wall[0].card, eg.STALE)
        self.assertEqual(ea.cards_of(self.entries(), 339.9, WALL + 239.9)[0].card.state, "ok")

    def test_one_window_past_its_reset_goes_stale_alone_without_percentage(self):
        cards = ea.cards_of(self.entries(reset=WALL + 10), 100.0, WALL + 10)
        self.assertEqual([c.card.state for c in cards], ["stale", "ok"])
        self.assertIsNone(cards[0].card.percent)
        self.assertEqual(cards[0].title, "Antigravity · Pro")


class AgyCli(Cli):
    def setUp(self):
        super().setUp()
        self.agy = lambda body, name="agy": self.cli(body, name=name)

    def test_only_the_usage_query_arguments_and_the_parsed_result(self):
        raw = eg.fetch(self.agy(self.answer(simple())), threading.Event(), 5.0)
        self.assertEqual([(e.sample.window, e.sample.remaining) for e in ea.parse(raw, 0, 0)], [("5h", 72), ("semanal", 40)])
        self.assertEqual((self.d / "argv").read_text().split(), ["usage", "--json"])      # sem prompt: sem inferência

    def test_failures_use_the_cp013_safeguards(self):
        for body, note, timeout in (("exit 3", eg.NOTE_FAILED, 5.0), ("exec yes x", eg.NOTE_INVALID, 5.0),
                                    ("exec sleep 30", eg.NOTE_TIMEOUT, 0.3)):
            with self.assertRaises(eg.Failure) as ctx:
                eg.fetch(self.agy(body), threading.Event(), timeout)
            self.assertEqual(ctx.exception.note, note)
        with self.assertRaises(eg.Failure) as ctx:
            eg.fetch("agy", threading.Event())
        self.assertEqual(ctx.exception.note, eg.NOTE_MISSING)
        self.assertFalse(eg.executable_ok(str(self.d / "nope")))
        loose = self.agy("true", name="agy-loose")
        os.chmod(loose, 0o777)
        self.assertFalse(eg.executable_ok(loose))

    def test_timeout_leaves_no_child_alive(self):
        with self.assertRaises(eg.Failure):
            eg.fetch(self.agy("exec sleep 30"), threading.Event(), 0.3)
        time.sleep(0.1)
        for pid in self.read_pids():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            self.fail("filho vivo: %d" % pid)

    def test_nothing_from_the_cli_reaches_logs_stdout_or_stderr_in_any_path(self):
        bodies = ["echo %s; echo %s >&2; exit 1" % (SECRET, SECRET), "echo %s; echo %s >&2" % (SECRET, SECRET),
                  self.answer(simple()), self.answer(payload(group("G", bucket(window="monthly")))),
                  "echo %s >&2; exec yes %s" % (SECRET, SECRET)]
        paths = [self.agy(body, name="agy%d" % i) for i, body in enumerate(bodies)]
        code = ("import sys, threading; sys.path.insert(0, %r); import echo_agy_usage as ea\n"
                "for p in sys.argv[1:]:\n"
                "    ea.AgyUsage(p, log=print).poll(threading.Event())\n") % str(ROOT)
        done = subprocess.run([sys.executable, "-B", "-c", code] + paths, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        self.assertNotIn(SECRET, done.stdout)
        self.assertEqual(done.stdout.splitlines(), ["consumo Antigravity: " + n for n in (
            eg.NOTE_FAILED, eg.NOTE_INVALID, eg.NOTE_OK, ea.NOTE_NO_DATA, eg.NOTE_INVALID)])


class Worker(AgyCli):
    def usage(self, body, **kw):
        self.log = []
        kw.setdefault("min_gap", 0)
        u = ea.AgyUsage(self.agy(body), log=self.log.append, **kw)
        self.addCleanup(u.stop)
        return u

    def wait_for(self, cond, limit=10.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.01)
        return False

    def test_cadence_is_120_s_between_starts_and_the_budget_is_5_s(self):
        clock = Clock()
        u = self.usage(self.answer(simple()), clock=lambda: clock.mono, wall=lambda: clock.wall)
        starts, real = [], u.poll

        def poll(stop):
            starts.append(clock.mono)
            clock.step(3)
            real(stop)
        u.poll = poll
        stop = FakeStop(clock, 3)
        u._run(stop)
        self.assertEqual((starts, stop.waits), ([100.0, 220.0, 340.0], [117.0] * 3))
        self.assertEqual((ea.eg.INTERVAL_S, ea.eg.TIMEOUT_S, ea.eg.MIN_GAP_S, ea.eg.TTL_S), (120.0, 5.0, 10.0, 240.0))
        self.assertEqual(u.THREAD, "echo-agy")

    def test_no_overlap_one_worker_and_stop_leaves_no_thread(self):
        lock = self.d / "lock"
        u = self.usage("mkdir '%s' 2>/dev/null || echo x >> '%s'\nsleep 0.1\nrmdir '%s' 2>/dev/null\n%s"
                       % (lock, self.d / "overlap", lock, self.answer(simple())), interval=0.0)
        u.start()
        first = u._thread
        u.start()
        self.assertIs(u._thread, first)
        self.assertTrue(self.wait_for(lambda: len(self.read_pids()) >= 4))
        u.stop()
        self.assertFalse(first.is_alive())
        self.assertFalse((self.d / "overlap").exists())

    def test_reconnect_floor_and_sample_survives_in_memory(self):
        u = self.usage(self.answer(simple()), min_gap=0.6)
        u.start()
        self.assertTrue(self.wait_for(lambda: u.card()[0].card.state == "ok"))
        u.stop()
        self.assertEqual(u.card()[0].card.percent, 72)
        first = u._last_start
        u.start()
        self.assertTrue(self.wait_for(lambda: len(self.read_pids()) == 2))
        self.assertGreaterEqual(u._last_start - first, 0.59)       # piso entre inícios; a duração da 1ª consulta não conta
        u.stop()

    def test_stop_during_a_query_cancels_only_its_own_child(self):
        u = self.usage("exec sleep 30")
        u.start()
        self.assertTrue(self.wait_for(lambda: self.read_pids()))
        t0 = time.monotonic()
        u.stop()
        self.assertLess(time.monotonic() - t0, 4.0)
        self.assertFalse(u._thread.is_alive())
        time.sleep(0.1)
        for pid in self.read_pids():
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        self.assertEqual(u.card()[0].card, eg.UNAVAILABLE)

    def test_transient_failure_keeps_the_sample_until_it_expires_then_recovers(self):
        clock = Clock()
        flag = self.d / "fail"
        u = self.usage("[ -e '%s' ] && exit 1\n%s" % (flag, self.answer(simple())), clock=lambda: clock.mono, wall=lambda: clock.wall)
        u.poll(threading.Event())
        self.assertEqual(u.card()[0].card.state, "ok")
        flag.write_text("x")
        clock.step(120)
        u.poll(threading.Event())
        self.assertEqual((u.card()[0].card.state, u.card()[0].card.percent), ("ok", 72))
        clock.step(120)
        u.poll(threading.Event())
        self.assertEqual(u.card(), (ea.AgyCard("Antigravity", "Antigravity", eg.STALE),))
        flag.unlink()
        u.poll(threading.Event())
        self.assertEqual(u.card()[0].card.state, "ok")
        self.assertEqual(self.log, ["consumo Antigravity: " + n for n in (eg.NOTE_OK, eg.NOTE_FAILED, eg.NOTE_OK)])

    def test_no_data_or_binary_gone_is_neutral(self):
        u = self.usage(self.answer(payload(group("G", bucket(window="monthly")))))
        u.poll(threading.Event())
        self.assertEqual(u.card()[0].card, eg.UNAVAILABLE)
        self.assertEqual(self.log, ["consumo Antigravity: " + ea.NOTE_NO_DATA])
        gone = ea.AgyUsage(str(self.d / "ausente"), log=self.log.append)
        gone.poll(threading.Event())
        self.assertEqual(gone.card()[0].card, eg.UNAVAILABLE)


class Fake:
    def __init__(self, card):
        self._card, self.started, self.stopped = card, 0, 0

    def card(self):
        return self._card

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


class Combined(unittest.TestCase):
    def test_without_agy_the_cp013_card_is_passed_unchanged(self):
        grok = Fake(eg.Card("ok", 72, "semanal", ""))
        self.assertEqual(ea.Usages(grok, None).card(), grok._card)
        self.assertIsNone(ea.Usages(None, None).card())

    def test_independent_state_start_and_stop(self):
        grok, agy = Fake(eg.UNAVAILABLE), Fake(ea.cards_of(None, 0, 0))
        u = ea.Usages(grok, agy)
        u.start()
        u.stop()
        self.assertEqual((grok.started, agy.started, grok.stopped, agy.stopped), (1, 1, 1, 1))
        self.assertEqual(u.card(), ea.UsageSet(eg.UNAVAILABLE, agy._card))
        agy._card = (ea.AgyCard("Antigravity", "Antigravity", eg.STALE),)           # um provedor falhar não toca o outro
        self.assertEqual(u.card().grok, eg.UNAVAILABLE)
        only = ea.Usages(None, agy)
        self.assertEqual(only.card(), ea.UsageSet(None, agy._card))


class Cli13(unittest.TestCase):
    def test_runtime_wiring_and_installer_flag_exist(self):
        text = (ROOT / "echo_runtime.py").read_text()
        self.assertIn('"--agy-bin"', text)
        self.assertIn("--agy-bin deve ser um caminho absoluto", text)
        import echo_runtime as rt
        err = __import__("io").StringIO()
        with mock.patch("sys.stderr", err), self.assertRaises(SystemExit):
            rt.main(["--channel-id", "x", "--ombro-dir", "/x", "--agy-bin", "agy"])
        self.assertIn("--agy-bin", err.getvalue())


@needs_oa
class Footer(unittest.TestCase):
    """Cartões simultâneos no rodapé fixo; o do Grok não muda."""
    GROK = eg.Card("ok", 72, "semanal", "2d 4h")
    AGY = ea.cards_of((ea.Entry("Pro", eg.Sample(72, "5h", WALL + 3 * 3600 + 720, 100.0, WALL)),
                       ea.Entry("Flash", eg.Sample(18, "semanal", WALL + 2 * 86400 + 4 * 3600, 100.0, WALL))), 100.0, WALL)

    def view(self, usage, providers=("Claude",), working=None):
        members = members_of(4)
        return ed.build_view("Echo", "id00", members, working or {"id00": "claude"}, providers=providers, usage=usage)

    def test_view_slots_replace_the_generic_antigravity_label_and_keep_grok(self):
        v = self.view(ea.UsageSet(self.GROK, self.AGY), ("Claude", "Gemini/Antigravity"))
        self.assertEqual(v.providers, ("Antigravity 5h", "Antigravity semanal", "Claude", "Grok"))
        self.assertEqual((v.usage, v.agy), (self.GROK, self.AGY))
        only = self.view(ea.UsageSet(None, self.AGY))
        self.assertEqual((only.providers, only.usage), (("Antigravity 5h", "Antigravity semanal", "Claude"), None))

    def test_grok_only_view_is_the_cp013_view(self):
        v = self.view(self.GROK)
        self.assertEqual((v.providers, v.usage, v.agy), (("Claude", "Grok"), self.GROK, ()))

    def test_banner_or_no_source_hides_all_cards(self):
        members = members_of(3)
        for args in (("FONTE INDISPONÍVEL", {"id00": "claude"}), (None, None)):
            v = ed.build_view("Echo", "id00", members, args[1], args[0], usage=ea.UsageSet(self.GROK, self.AGY))
            self.assertEqual((v.providers, v.usage, v.agy), ((), None, ()))

    def test_neutral_antigravity_is_one_slot(self):
        v = self.view(ea.UsageSet(self.GROK, ea.cards_of(None, 0, 0)), ("Claude", "Gemini/Antigravity"))
        self.assertEqual(v.providers, ("Antigravity", "Claude", "Grok"))

    def render(self, view):
        mascots, geom = em.build(["id%02d" % i for i in range(len(view.members))], "id00")
        return ed.render_mascot_view(view, mascots, geom, 1.0)

    def test_every_footer_size_draws_one_merged_antigravity_card_inside_its_slot_without_overlap(self):
        for extra in (0, 1, 2):                                                     # 3, 4 e 5 provedores (o máximo conhecido)
            names = tuple("Aa%02d" % i for i in range(extra)) + ("Claude",)
            view = self.view(ea.UsageSet(self.GROK, self.AGY), names)
            cards = pu.cards_for(view)
            n = len(cards)
            self.assertEqual(n, extra + 3, extra)                                   # Antigravity (5h+semanal juntos), Claude, Grok...
            slot = em.provider_slots(n)[[c.name for c in cards].index("Antigravity")]
            with Spy() as spy:
                self.render(view)
            texts = [(t, b) for t, b in spy.items if t and slot.x <= b[0] and b[2] <= slot.x + slot.w and slot.y <= b[1] and b[3] <= slot.y + slot.h]
            shown = [t for t, _ in texts]
            self.assertIn("Antigravity", shown)
            self.assertEqual([t for t in shown if t in ("5H", "7D")], ["5H", "7D"])
            self.assertIn("72%", shown)
            self.assertIn("18%", shown)
            self.assertEqual(sum(1 for c in cards if c.name == "Antigravity"), 1)   # uma única vez, não uma por janela
            for i, (t, b) in enumerate(texts):
                self.assertNotIn("...", t)
                for u, c in texts[i + 1:]:
                    self.assertFalse(b[0] < c[2] and c[0] < b[2] and b[1] < c[3] and c[1] < b[3], (n, t, u))

    def test_only_the_provider_cards_change_and_the_footer_height_is_fixed(self):
        members = members_of(6)
        mascots, geom = em.build([m[0] for m in members], "id00")
        for names in (("Claude",), ("Claude", "Codex", "OpenCode")):
            view = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=names,
                                 usage=ea.UsageSet(self.GROK, self.AGY))
            plain = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=view.providers)
            diff = ImageChops.difference(ed.render_mascot_view(view, mascots, geom, 1.0),
                                         ed.render_mascot_view(plain, mascots, geom, 1.0)).getbbox()
            slots = em.provider_slots(len(pu.cards_for(view)))
            lo, hi = min(b.y for b in slots), max(b.y + b.h for b in slots)
            self.assertIsNotNone(diff)
            self.assertTrue(lo <= diff[1] and diff[3] <= hi, (diff, lo, hi))
            self.assertLessEqual(hi, em.FOOTER.y + em.FOOTER.h)

    def test_grok_card_pixels_are_identical_with_and_without_antigravity(self):
        members = members_of(6)
        mascots, geom = em.build([m[0] for m in members], "id00")
        names = ("Claude", "Codex")
        both = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=names, usage=ea.UsageSet(self.GROK, self.AGY))
        solo = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=names + ("Gemini/Antigravity",),
                             usage=ea.UsageSet(self.GROK, ea.cards_of(None, 0, 0)))
        self.assertEqual([c.name for c in pu.cards_for(both)], [c.name for c in pu.cards_for(solo)])
        a, b = ed.render_mascot_view(both, mascots, geom, 1.0), ed.render_mascot_view(solo, mascots, geom, 1.0)
        names_ = [c.name for c in pu.cards_for(both)]
        box = em.provider_slots(len(names_))[names_.index("Grok")]
        crop = (box.x, box.y, box.x + box.w, box.y + box.h)
        self.assertIsNone(ImageChops.difference(a.crop(crop), b.crop(crop)).getbbox())

    def test_each_scope_is_labelled_and_never_shown_as_the_provider_total(self):
        view = self.view(ea.UsageSet(None, self.AGY))
        with Spy() as spy:
            self.render(view)
        shown = [t for t, _ in spy.items]
        self.assertIn("Antigravity", shown)
        self.assertIn(pu.MIXED_GROUPS, shown)                                       # Pro e Flash: nunca um total único
        self.assertIn("72%", shown)
        self.assertIn("18%", shown)
        self.assertTrue("5H" in shown and "7D" in shown)
        self.assertFalse(any("Total" in t or "total" in t for t in shown))

    def test_colours_follow_the_thresholds_for_antigravity_cards(self):
        for fraction, colour in ((0.51, echo_orbit.GREEN), (0.5, echo_orbit.GOLD_RING), (0.21, echo_orbit.GOLD_RING),
                                 (0.2, ed.USAGE_RED), (0, ed.USAGE_RED)):
            e = parse(group("G", bucket(fraction=fraction)))[0]
            card = ea.cards_of((e,), 5.0, WALL)[0].card
            self.assertEqual(ed.usage_color(card.percent), colour, fraction)


if __name__ == "__main__":
    unittest.main()
