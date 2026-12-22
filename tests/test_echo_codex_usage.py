"""CP 014-B: franquia do ChatGPT/Codex. SINTÉTICO: o `codex app-server` é um script temporário que fala JSON-RPC por linhas
com valores fictícios. A CLI real, a conta e qualquer resposta real nunca aparecem aqui."""
import ast
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import echo_agy_usage as ea  # noqa: E402
import echo_codex_usage as ec  # noqa: E402
import echo_demo as ed  # noqa: E402
import echo_grok_usage as eg  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_orbit  # noqa: E402
import echo_provider_usage as pu  # noqa: E402
from test_echo_grok_usage import Clock, FakeStop  # noqa: E402
from test_echo_mascots import Spy, members_of  # noqa: E402
from PIL import Image, ImageChops  # noqa: E402

SECRET = "CONTA-SECRETA-7c1d"
WALL = 1_800_000_000.0
needs_oa = unittest.skipUnless(em.available(), "pacote mascotinhos ausente (venv isolada do Echo)")


def window(used=28, minutes=300, reset=WALL + 3 * 3600 + 720):
    w = {"usedPercent": used, "windowDurationMins": minutes, "resetsAt": reset}
    return {k: v for k, v in w.items() if v is not None}


def result(primary=None, secondary=None, **extra):
    snap = {"limitId": "codex", "planType": SECRET, "credits": {"balance": SECRET}}
    if primary is not None:
        snap["primary"] = primary
    if secondary is not None:
        snap["secondary"] = secondary
    snap.update(extra)
    return {"rateLimits": snap, "accountId": SECRET, "ordinaryUsageAllowed": True}


def simple():
    return result(window(28, 300), window(60, 10080, WALL + 2 * 86400 + 4 * 3600))


def parse(res, mono=5.0, wall=WALL):
    return ec.parse(res, mono, wall)


class Parse(unittest.TestCase):
    def test_windows_map_300_to_5h_and_10080_to_semanal_with_floor_remaining(self):
        entries = parse(simple())
        self.assertEqual([(e.label, e.sample.window, e.sample.remaining) for e in entries],
                         [("Codex", "5h", 72), ("Codex", "semanal", 40)])
        self.assertEqual((entries[0].sample.reset, entries[0].sample.mono, entries[0].sample.wall), (WALL + 3 * 3600 + 720, 5.0, WALL))
        self.assertNotIn(SECRET, repr(entries))

    def test_order_is_5h_then_semanal_whatever_primary_or_secondary_says(self):
        entries = parse(result(window(60, 10080), window(28, 300)))
        self.assertEqual([e.sample.window for e in entries], ["5h", "semanal"])

    def test_used_percent_boundaries_floor_and_never_round_in_favour(self):
        for used, left in ((0, 100), (100, 0), (28, 72), (28.4, 71), (28.5, 71), (99.9, 0), (99, 1), (0.1, 99), (50.0, 50), (33.3, 66)):
            self.assertEqual(parse(result(window(used)))[0].sample.remaining, left, used)

    def test_invalid_used_percent_is_dropped(self):
        for bad in (-1, -0.01, 100.01, 101, True, False, None, "28", [28], {"x": 1}, float("nan"), float("inf"), float("-inf")):
            w = {"usedPercent": bad, "windowDurationMins": 300, "resetsAt": WALL}
            with self.assertRaises(ec.NoData, msg=repr(bad)):
                parse(result(w))
        raw = '{"rateLimits":{"primary":{"usedPercent":NaN,"windowDurationMins":300}}}'
        with self.assertRaises(ec.NoData):
            parse(json.loads(raw))

    def test_other_durations_are_ignored(self):
        for minutes in (60, 299, 301, 43200, 0, -1, None, "300", True, 300.5, [300]):
            with self.assertRaises(ec.NoData, msg=repr(minutes)):
                parse(result(window(10, minutes)))
        entries = parse(result(window(10, 60), window(20, 10080)))
        self.assertEqual([(e.sample.window, e.sample.remaining) for e in entries], [("semanal", 80)])

    def test_one_window_is_one_entry_and_repeated_windows_keep_the_lowest_remaining(self):
        self.assertEqual(len(parse(result(window(10, 300)))), 1)
        self.assertEqual(len(parse(result(None, window(10, 10080)))), 1)
        entries = parse(result(window(10, 300), window(70, 300)))
        self.assertEqual([(e.sample.window, e.sample.remaining) for e in entries], [("5h", 30)])

    def test_reset_is_a_numeric_epoch_and_invalid_only_hides_the_countdown(self):
        for bad in (None, "2027-01-17T08:00:00Z", "1800000000", True, [], {}, float("nan"), float("inf"), 0, -5, 12345, 1e12, 1e11):
            e = parse(result(window(39, 300, bad)))[0]
            self.assertEqual((e.sample.remaining, e.sample.reset), (61, None), repr(bad))
            card = eg.card_of(e.sample, 5.0, WALL)
            self.assertEqual((card.state, card.percent, card.countdown), ("ok", 61, ""), repr(bad))
        w = window(39, 300)
        del w["resetsAt"]
        self.assertIsNone(parse(result(w))[0].sample.reset)
        self.assertEqual(parse(result(window(39, 300, 1800000000.5)))[0].sample.reset, 1800000000.5)

    def test_structure_errors_are_invalid_and_no_window_is_no_data(self):
        for bad in (None, [], "x", 1, {}, {"rateLimits": None}, {"rateLimits": []}, {"rateLimits": "x"}, {"rateLimits": 3}):
            with self.assertRaises(eg.Failure, msg=repr(bad)) as ctx:
                parse(bad)
            self.assertEqual(ctx.exception.note, eg.NOTE_INVALID)
        for res in ({"rateLimits": {}}, result(), result("x", 3), {"rateLimits": {"primary": None, "secondary": []}}):
            with self.assertRaises(ec.NoData):
                parse(res)

    def test_plan_account_and_credit_fields_are_never_carried(self):
        text = repr(parse(simple()))
        self.assertNotIn(SECRET, text)
        self.assertNotIn("planType", text)
        self.assertNotIn("accountId", text)


class Cards(unittest.TestCase):
    def test_slots_and_titles(self):
        cards = ec.cards_of(parse(simple()), 5.0, WALL)
        self.assertEqual([(c.slot, c.title, c.card.percent, c.card.window) for c in cards],
                         [("Codex 5h", "Codex", 72, "5h"), ("Codex semanal", "Codex", 40, "semanal")])
        self.assertEqual(cards[0].card.countdown, "3h 12min")
        one = ec.cards_of(parse(result(window(10, 10080))), 5.0, WALL)
        self.assertEqual([c.slot for c in one], ["Codex semanal"])

    def test_no_data_is_one_neutral_card(self):
        self.assertEqual(ec.cards_of(None, 0, WALL), (ea.AgyCard("Codex", "Codex", eg.UNAVAILABLE),))
        self.assertEqual(ec.cards_of((), 0, WALL), (ea.AgyCard("Codex", "Codex", eg.UNAVAILABLE),))

    def test_old_sample_becomes_one_neutral_stale_card(self):
        entries = parse(simple())
        self.assertEqual(ec.cards_of(entries, 5.0 + eg.TTL_S, WALL + eg.TTL_S), (ea.AgyCard("Codex", "Codex", eg.STALE),))
        self.assertEqual(ec.cards_of(entries, 5.0 + eg.TTL_S - 1, WALL + eg.TTL_S - 1)[0].card.state, "ok")


class Srv(unittest.TestCase):
    """Subprocesso real contra um `codex app-server` falso (script Python atrás de um sh que respeita caminhos com espaço)."""
    PRELUDE = (
        "import json, os, signal, sys, time\n"
        "D = %(d)r\n"
        "open(D + '/pids', 'a').write(str(os.getpid()) + '\\n')\n"
        "open(D + '/argv', 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "def send(o):\n"
        "    sys.stdout.write((o if isinstance(o, str) else json.dumps(o)) + '\\n'); sys.stdout.flush()\n"
        "def recv():\n"
        "    l = sys.stdin.readline()\n"
        "    if not l:\n"
        "        return None\n"
        "    m = json.loads(l); open(D + '/seq', 'a').write(m.get('method', '?') + ':' + str(m.get('id')) + '\\n'); return m\n"
        "RES = %(res)r\n"
    )
    GOOD = (
        "m = recv(); send({'method': 'configWarning', 'params': {'x': 1}}); send({'id': 77, 'method': 'srv/ask', 'params': {}})\n"
        "send({'id': 1, 'result': {'userAgent': 'x'}})\n"
        "m = recv(); m = recv()\n"
        "send({'id': 9, 'result': {'rateLimits': {}}}); send({'method': 'account/rateLimits/updated', 'params': {}})\n"
        "send({'id': m['id'], 'result': RES})\n"
        "recv()\n"
    )

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-codex-")
        self.addCleanup(self._tmp.cleanup)
        self.d = Path(os.path.realpath(self._tmp.name))
        self.pids = self.d / "pids"
        self.addCleanup(self.kill_leftovers)
        self.n = 0

    def kill_leftovers(self):
        for pid in self.read_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def read_pids(self):
        return [int(x) for x in self.pids.read_text().split()] if self.pids.exists() else []

    def alive(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    def server(self, body=None, res=None, name="codex", exec_=True):
        self.n += 1
        py = self.d / ("srv%d.py" % self.n)
        py.write_text((self.PRELUDE % {"d": str(self.d), "res": res if res is not None else simple()}) + (body or self.GOOD))
        path = self.d / name
        path.write_text("#!/bin/sh\n%s'%s' '%s' \"$@\"\n" % ("exec " if exec_ else "", sys.executable, py))
        path.chmod(0o755)
        return str(path)

    def fetch(self, body=None, timeout=5.0, stop=None, **kw):
        return ec.fetch(self.server(body, **kw), stop or threading.Event(), timeout)

    def fails(self, note, body, timeout=5.0, **kw):
        t0 = time.monotonic()
        with self.assertRaises(eg.Failure) as ctx:
            self.fetch(body, timeout, **kw)
        self.assertEqual(ctx.exception.note, note)
        self.assertLess(time.monotonic() - t0, timeout + 3)
        time.sleep(0.1)
        for pid in self.read_pids():
            self.assertFalse(self.alive(pid), "filho vivo: %d" % pid)

    def wait_for(self, cond, limit=10.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.01)
        return False


class Protocol(Srv):
    def test_exact_argv_and_exact_conversation_order(self):
        res = self.fetch()
        self.assertEqual(res, simple())
        self.assertEqual((self.d / "argv").read_text().splitlines(), ["app-server --stdio"])
        self.assertEqual((self.d / "seq").read_text().split(), ["initialize:1", "initialized:None", "account/rateLimits/read:2"])
        self.assertEqual(ec.ARGV, ("app-server", "--stdio"))

    def test_initialize_params_and_read_request_carry_nothing_else(self):
        sent = self.d / "sent"
        body = ("import sys\nfor l in sys.stdin: open(%r, 'a').write(l)\n" % str(sent))
        with self.assertRaises(eg.Failure):
            self.fetch(body)
        lines = [json.loads(l) for l in sent.read_text().splitlines()]
        self.assertEqual(lines[0], {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "echo", "title": None, "version": "1"}}})

    def test_read_is_never_sent_before_initialize_answers(self):
        body = ("m = recv()\n"
                "time.sleep(0.3)\n"
                "open(D + '/early', 'w').write(str(os.fstat(0).st_size))\n"
                "send({'id': 1, 'result': {}})\nm = recv(); m = recv(); send({'id': m['id'], 'result': RES}); recv()\n")
        self.assertEqual(self.fetch(body), simple())
        self.assertEqual((self.d / "seq").read_text().split()[0], "initialize:1")

    def test_notifications_server_requests_and_other_ids_are_ignored(self):
        self.assertEqual(self.fetch(), simple())

    def test_boolean_id_does_not_match(self):
        body = ("recv(); send({'id': True, 'result': {}}); send({'id': 1, 'result': {}})\n"
                "m = recv(); m = recv(); send({'id': True, 'result': {'rateLimits': {}}}); send({'id': 2, 'result': RES}); recv()\n")
        self.assertEqual(self.fetch(body), simple())

    def test_malformed_line_is_invalid_without_echoing_content(self):
        self.fails(eg.NOTE_INVALID, "recv(); send('{ %s nao e json')\nrecv()\n" % SECRET)
        self.fails(eg.NOTE_INVALID, "recv(); send({'id': 1, 'result': {}}); recv(); recv(); send('[[[[ ' + 'x' * 100)\nrecv()\n")

    def test_error_response_and_non_object_result_fail(self):
        self.fails(eg.NOTE_FAILED, "recv(); send({'id': 1, 'error': {'code': -1, 'message': %r}})\nrecv()\n" % SECRET)
        self.fails(eg.NOTE_FAILED, "recv(); send({'id': 1, 'result': {}}); recv(); m = recv(); send({'id': 2, 'error': {'code': 1}})\nrecv()\n")
        self.fails(eg.NOTE_INVALID, "recv(); send({'id': 1, 'result': {}}); recv(); m = recv(); send({'id': 2, 'result': [1]})\nrecv()\n")

    def test_mismatched_ids_never_answer_and_the_deadline_applies(self):
        self.fails(eg.NOTE_TIMEOUT, "recv(); send({'id': 5, 'result': {}}); time.sleep(30)\n", timeout=0.5)

    def test_no_answer_at_all_times_out_and_leaves_no_child(self):
        self.fails(eg.NOTE_TIMEOUT, "time.sleep(30)\n", timeout=0.5)

    def test_output_over_64_kib_is_invalid_even_without_a_newline(self):
        self.assertEqual(ec.MAX_OUTPUT, 64 * 1024)
        self.fails(eg.NOTE_INVALID, "recv()\nsys.stdout.write('x' * 200000); sys.stdout.flush(); time.sleep(30)\n")
        self.fails(eg.NOTE_INVALID, "recv()\nfor i in range(100000): send({'method': 'n', 'params': {'i': i}})\n")

    def test_child_that_exits_early_or_fails_to_start(self):
        self.fails(eg.NOTE_FAILED, "sys.exit(3)\n")
        self.fails(eg.NOTE_FAILED, "recv(); sys.exit(0)\n")
        with self.assertRaises(eg.Failure) as ctx:
            ec.fetch(str(self.d / "ausente"), threading.Event())
        self.assertEqual(ctx.exception.note, eg.NOTE_MISSING)
        loose = self.server()
        os.chmod(loose, 0o777)
        with self.assertRaises(eg.Failure) as ctx:
            ec.fetch(loose, threading.Event())
        self.assertEqual(ctx.exception.note, eg.NOTE_MISSING)

    def test_child_ignoring_sigterm_is_killed(self):
        t0 = time.monotonic()
        self.fails(eg.NOTE_TIMEOUT, "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True: time.sleep(0.05)\n", timeout=0.4)
        self.assertLess(time.monotonic() - t0, 0.4 + eg.TERM_WAIT_S + eg.KILL_WAIT_S + 2)

    TRAP = ("def term(*_):\n    open(D + '/term', 'w').close(); os._exit(7)\n"
            "signal.signal(signal.SIGTERM, term)\n")                # registra o SIGTERM e sai com um código que só ele produz

    def spied(self, body, error=None, **kw):
        """Consulta real; devolve (código de saída real do filho, encerramento pedido ao processo, na ordem)."""
        procs, events = [], []

        class Child(subprocess.Popen):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                procs.append(self)

            def wait(self, timeout=None):
                events.append(("wait", timeout))
                return super().wait(timeout)

            def terminate(self):
                events.append("terminate")
                super().terminate()
        with mock.patch.object(ec.subprocess, "Popen", Child):
            if error:
                with self.assertRaises(error):
                    self.fetch(body, **kw)
            else:
                self.assertEqual(self.fetch(body, **kw), simple())
        self.assertEqual(len(procs), 1)
        return procs[0].returncode, events

    def test_stdin_is_closed_after_the_query_so_the_child_ends_by_itself(self):
        code, events = self.spied(self.TRAP + self.GOOD + "open(D + '/eof', 'w').write('x')\n")
        self.assertEqual((code, events), (0, [("wait", eg.TERM_WAIT_S)]))   # saiu sozinho, dentro da espera, sem ser encerrado
        self.assertTrue((self.d / "eof").exists())
        self.assertFalse((self.d / "term").exists())

    def test_only_a_good_answer_waits_and_a_child_that_ignores_eof_is_still_reaped(self):
        grace, reaped, hang = ("wait", eg.TERM_WAIT_S), ["terminate", ("wait", eg.TERM_WAIT_S)], "time.sleep(10)\n"
        t0 = time.monotonic()
        code, events = self.spied(self.TRAP + self.GOOD + hang)
        elapsed = time.monotonic() - t0
        self.assertEqual((code, events, (self.d / "term").exists()), (7, [grace, *reaped], True))
        self.assertGreaterEqual(elapsed, eg.TERM_WAIT_S)
        self.assertLess(elapsed, 5.0)                                # nem os 10 s do filho nem espera sem limite
        cancelled = threading.Event()
        cancelled.set()
        second = "recv(); send({'id': 1, 'result': {}}); recv(); recv()\n"      # a falha vem só na 2ª resposta: a 1ª não dá direito à espera
        refusal = second + "send({'id': 2, 'error': {'code': -1}})\n"
        for label, body, error, kw in (("erro", refusal + hang, eg.Failure, {}), ("prazo", second + hang, eg.Failure, {"timeout": 0.5}),
                                       ("cancelamento", hang, eg.Cancelled, {"stop": cancelled})):
            with self.subTest(label):
                self.assertEqual(self.spied(body, error, **kw), (-signal.SIGTERM, reaped))
        self.assertFalse(any(self.alive(pid) for pid in self.read_pids()))

    def test_wrapper_without_exec_leaves_no_grandchild(self):
        self.assertEqual(self.fetch(exec_=False), simple())
        self.assertTrue(self.wait_for(lambda: self.read_pids(), 3.0))
        self.assertTrue(self.wait_for(lambda: not any(self.alive(p) for p in self.read_pids()), 3.0))

    def test_stop_during_the_query_cancels_and_leaves_no_child(self):
        stop = threading.Event()
        path = self.server("recv()\ntime.sleep(30)\n")
        out = []

        def run():
            try:
                ec.fetch(path, stop, 5.0)
            except eg.Cancelled:
                out.append("cancelled")
        t = threading.Thread(target=run)
        t.start()
        self.assertTrue(self.wait_for(lambda: self.read_pids()))
        t0 = time.monotonic()
        stop.set()
        t.join(5)
        self.assertEqual(out, ["cancelled"])
        self.assertLess(time.monotonic() - t0, 3.0)
        time.sleep(0.1)
        self.assertFalse(any(self.alive(p) for p in self.read_pids()))

    def test_child_env_gets_the_cli_directory_first_in_path(self):
        env = ec._child_env("/opt/x/bin/codex")
        self.assertTrue(env["PATH"].startswith("/opt/x/bin" + os.pathsep))

    def test_nothing_from_the_cli_reaches_logs_stdout_or_stderr_in_any_path(self):
        leak = ("recv(); sys.stderr.write(%r); send({'id': 1, 'error': {'message': %r}})\nrecv()\n" % (SECRET, SECRET))
        bodies = [leak, "recv(); sys.stderr.write(%r); send('%s')\nrecv()\n" % (SECRET, SECRET), None,
                  "recv(); send({'id': 1, 'result': {}}); recv(); recv(); send({'id': 2, 'result': {'rateLimits': {'primary': %r}}})\nrecv()\n" % SECRET,
                  "recv(); sys.stdout.write(%r * 100000); sys.stdout.flush(); time.sleep(5)\n" % SECRET]
        paths = [self.server(b, name="codex%d" % i) for i, b in enumerate(bodies)]
        code = ("import sys, threading; sys.path.insert(0, %r); import echo_codex_usage as ec\n"
                "for p in sys.argv[1:]:\n"
                "    ec.CodexUsage(p, log=print).poll(threading.Event())\n") % str(ROOT)
        done = subprocess.run([sys.executable, "-B", "-c", code] + paths, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        self.assertNotIn(SECRET, done.stdout)
        self.assertEqual(done.stdout.splitlines(), ["consumo Codex: " + n for n in (
            eg.NOTE_FAILED, eg.NOTE_INVALID, eg.NOTE_OK, ec.NOTE_NO_DATA, eg.NOTE_INVALID)])


class Worker(Srv):
    def usage(self, body=None, res=None, **kw):
        self.log = []
        kw.setdefault("min_gap", 0)
        u = ec.CodexUsage(self.server(body, res=res), log=self.log.append, **kw)
        self.addCleanup(u.stop)
        return u

    def test_cadence_is_120_s_between_starts_and_the_budget_is_5_s(self):
        clock = Clock()
        u = self.usage(clock=lambda: clock.mono, wall=lambda: clock.wall)
        starts, real = [], u.poll

        def poll(stop):
            starts.append(clock.mono)
            clock.step(3)
            real(stop)
        u.poll = poll
        stop = FakeStop(clock, 3)
        u._run(stop)
        self.assertEqual((starts, stop.waits), ([100.0, 220.0, 340.0], [117.0] * 3))
        self.assertEqual((eg.INTERVAL_S, eg.TIMEOUT_S, eg.MIN_GAP_S, eg.TTL_S), (120.0, 5.0, 10.0, 240.0))
        self.assertEqual((u.THREAD, u.LABEL), ("echo-codex", "consumo Codex: "))

    def test_initial_delay_staggers_only_the_first_query_after_taking_the_display(self):
        clock = Clock()
        u = self.usage(clock=lambda: clock.mono, wall=lambda: clock.wall, delay=10.0)
        u.poll = lambda stop: clock.step(1)
        stop = FakeStop(clock, 2)
        u._run(stop)
        self.assertEqual(stop.waits[0], 10.0)
        self.assertEqual(stop.waits[1:], [119.0])
        zero = self.usage(clock=lambda: clock.mono, wall=lambda: clock.wall)
        zero.poll = lambda stop: None
        s2 = FakeStop(clock, 1)
        zero._run(s2)
        self.assertEqual(s2.waits, [120.0])

    def test_stop_while_waiting_for_the_stagger_never_queries(self):
        u = self.usage(delay=30.0)
        u.start()
        time.sleep(0.2)
        t0 = time.monotonic()
        u.stop()
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(self.read_pids(), [])

    def test_no_overlap_one_worker_and_stop_leaves_no_thread(self):
        body = ("recv()\nsend({'id': 1, 'result': {}}); recv(); m = recv()\n"
                "import fcntl\nf = open(D + '/lock', 'w')\n"
                "try:\n    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\nexcept OSError:\n    open(D + '/overlap', 'w').write('x')\n"
                "time.sleep(0.1)\nsend({'id': m['id'], 'result': RES}); recv()\n")
        u = self.usage(body, interval=0.0)
        u.start()
        first = u._thread
        u.start()
        self.assertIs(u._thread, first)
        self.assertTrue(self.wait_for(lambda: len(self.read_pids()) >= 4))
        u.stop()
        self.assertFalse(first.is_alive())
        self.assertFalse((self.d / "overlap").exists())

    def test_reconnect_floor_and_sample_survives_in_memory(self):
        u = self.usage(min_gap=0.6)
        u.start()
        self.assertTrue(self.wait_for(lambda: u.card()[0].card.state == "ok"))
        u.stop()
        self.assertEqual([c.card.percent for c in u.card()], [72, 40])
        first = u._last_start
        u.start()
        self.assertTrue(self.wait_for(lambda: len(self.read_pids()) == 2))
        self.assertGreaterEqual(u._last_start - first, 0.59)       # piso entre inícios; a duração da 1ª consulta não conta
        u.stop()

    def test_stop_during_a_query_cancels_only_its_own_child(self):
        u = self.usage("recv()\ntime.sleep(30)\n")
        u.start()
        self.assertTrue(self.wait_for(lambda: self.read_pids()))
        t0 = time.monotonic()
        u.stop()
        self.assertLess(time.monotonic() - t0, 4.0)
        self.assertFalse(u._thread.is_alive())
        time.sleep(0.1)
        self.assertFalse(any(self.alive(p) for p in self.read_pids()))
        self.assertEqual(u.card(), (ea.AgyCard("Codex", "Codex", eg.UNAVAILABLE),))

    def test_transient_failure_keeps_the_sample_until_it_expires_then_recovers(self):
        clock = Clock()
        flag = self.d / "fail"
        body = "if os.path.exists(D + '/fail'):\n    sys.exit(1)\n" + self.GOOD
        u = self.usage(body, clock=lambda: clock.mono, wall=lambda: clock.wall)
        u.poll(threading.Event())
        self.assertEqual(u.card()[0].card.state, "ok")
        flag.write_text("x")
        clock.step(120)
        u.poll(threading.Event())
        self.assertEqual([c.card.percent for c in u.card()], [72, 40])
        clock.step(120)
        u.poll(threading.Event())
        self.assertEqual(u.card(), (ea.AgyCard("Codex", "Codex", eg.STALE),))
        flag.unlink()
        u.poll(threading.Event())
        self.assertEqual(u.card()[0].card.state, "ok")
        self.assertEqual(self.log, ["consumo Codex: " + n for n in (eg.NOTE_OK, eg.NOTE_FAILED, eg.NOTE_OK)])

    def test_no_data_or_binary_gone_is_neutral_and_logged_once(self):
        u = self.usage(res={"rateLimits": {}})
        u.poll(threading.Event())
        u.poll(threading.Event())
        self.assertEqual(u.card(), (ea.AgyCard("Codex", "Codex", eg.UNAVAILABLE),))
        self.assertEqual(self.log, ["consumo Codex: " + ec.NOTE_NO_DATA])
        gone = ec.CodexUsage(str(self.d / "ausente"), log=self.log.append)
        gone.poll(threading.Event())
        self.assertEqual(gone.card()[0].card, eg.UNAVAILABLE)


class Fake:
    def __init__(self, card):
        self._card, self.started, self.stopped, self.delay = card, 0, 0, 0.0

    def card(self):
        return self._card

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


class Combined(unittest.TestCase):
    CODEX = ec.cards_of(parse(simple()), 5.0, WALL)
    AGY = (ea.AgyCard("Antigravity 5h", "Antigravity · Pro", eg.Card("ok", 72, "5h", "3h")),)

    def test_without_agy_and_codex_the_cp013_card_is_passed_unchanged(self):
        grok = Fake(eg.Card("ok", 72, "semanal", ""))
        self.assertEqual(ea.Usages(grok, None).card(), grok._card)
        self.assertEqual(ea.Usages(grok, None, None).card(), grok._card)
        self.assertIsNone(ea.Usages(None, None, None).card())

    def test_combinations(self):
        grok, agy, codex = Fake(eg.UNAVAILABLE), Fake(self.AGY), Fake(self.CODEX)
        self.assertEqual(ea.Usages(grok, agy, codex).card(), ea.UsageSet(eg.UNAVAILABLE, self.AGY, self.CODEX))
        self.assertEqual(ea.Usages(None, None, codex).card(), ea.UsageSet(None, (), self.CODEX))
        self.assertEqual(ea.Usages(grok, None, codex).card(), ea.UsageSet(eg.UNAVAILABLE, (), self.CODEX))
        self.assertEqual(ea.Usages(None, agy, None).card(), ea.UsageSet(None, self.AGY, ()))

    def test_independent_state_and_stagger_in_order_grok_agy_codex(self):
        grok, agy, codex = Fake(eg.UNAVAILABLE), Fake(self.AGY), Fake(self.CODEX)
        u = ea.Usages(grok, agy, codex)
        u.start()
        self.assertEqual((grok.delay, agy.delay, codex.delay), (0.0, ea.STAGGER_S, 2 * ea.STAGGER_S))
        u.stop()
        self.assertEqual((grok.started, agy.started, codex.started, grok.stopped, agy.stopped, codex.stopped), (1, 1, 1, 1, 1, 1))
        codex._card = (ea.AgyCard("Codex", "Codex", eg.STALE),)             # um provedor falhar não toca os outros
        self.assertEqual((u.card().grok, u.card().agy), (eg.UNAVAILABLE, self.AGY))
        alone = Fake(self.CODEX)
        ea.Usages(None, None, alone).start()
        self.assertEqual(alone.delay, 0.0)
        self.assertEqual(ea.STAGGER_S, 5.0)

    def test_stagger_keeps_the_120_s_cadence_per_provider(self):
        self.assertEqual(eg.INTERVAL_S, 120.0)
        self.assertLess(2 * ea.STAGGER_S, eg.MIN_GAP_S + 1)


class Wiring(unittest.TestCase):
    def test_runtime_and_installer_know_the_flag(self):
        runtime = (ROOT / "echo_runtime.py").read_text()
        self.assertIn("--codex-bin", runtime)
        self.assertIn("CodexUsage", runtime)
        shipped = [l.split() for l in (ROOT / "install.sh").read_text().splitlines() if l.startswith("for f in echo_")]
        self.assertEqual(len(shipped), 1)                       # a lista de distribuição, não um comentário qualquer
        self.assertIn("echo_codex_usage.py", shipped[0])
        self.assertIn("echo_usage_base.py", shipped[0])

    def test_module_is_stdlib_only(self):
        text = (ROOT / "echo_codex_usage.py").read_text()
        imports = {l.split()[1].split(".")[0] for l in text.splitlines() if l.startswith(("import ", "from "))}
        self.assertLessEqual(imports, {"json", "math", "os", "select", "subprocess", "threading", "time", "typing",
                                       "echo_usage_base"})
        # CP 027: a base comum não conhece nenhum coletor (vale também para import dentro de função)
        found = set()
        for node in ast.walk(ast.parse((ROOT / "echo_usage_base.py").read_text())):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add("." * node.level + (node.module or "").split(".")[0])
        self.assertLessEqual(found, {"dataclasses", "datetime", "os", "re", "select", "stat", "subprocess", "threading",
                                     "time", "typing"})
        for banned in ("account/rateLimits/reset", "login", "chatgpt", "thread/start", "turn/start", "credits/"):
            self.assertNotIn(banned, text.replace("sem métodos de reset, renovação ou crédito", ""))


@needs_oa
class Footer(unittest.TestCase):
    GROK = eg.Card("ok", 72, "semanal", "2d 4h")
    AGY = ea.cards_of((ea.Entry("Pro", eg.Sample(72, "5h", WALL + 3 * 3600 + 720, 100.0, WALL)),
                       ea.Entry("Flash", eg.Sample(18, "semanal", WALL + 2 * 86400 + 4 * 3600, 100.0, WALL))), 100.0, WALL)
    CODEX = ec.cards_of(parse(simple(), 100.0, WALL), 100.0, WALL)

    def view(self, usage, providers=("Claude",), working=None):
        members = members_of(4)
        return ed.build_view("Echo", "id00", members, working or {"id00": "claude"}, providers=providers, usage=usage)

    def test_codex_slots_replace_the_generic_label_and_keep_grok_and_antigravity(self):
        v = self.view(ea.UsageSet(self.GROK, self.AGY, self.CODEX), ("Claude", "Codex", "Gemini/Antigravity"))
        self.assertEqual(v.providers, ("Antigravity 5h", "Antigravity semanal", "Claude", "Codex 5h", "Codex semanal", "Grok"))
        self.assertEqual((v.usage, v.agy), (self.GROK, self.AGY + self.CODEX))
        self.assertNotIn("Codex", v.providers)
        only = self.view(ea.UsageSet(None, (), self.CODEX), ("Claude", "Codex"))
        self.assertEqual((only.providers, only.usage), (("Claude", "Codex 5h", "Codex semanal"), None))

    def test_codex_not_detected_in_the_session_still_gets_its_slots_when_queried(self):
        v = self.view(ea.UsageSet(None, (), self.CODEX), ("Claude",))
        self.assertEqual(v.providers, ("Claude", "Codex 5h", "Codex semanal"))

    def test_neutral_codex_is_one_slot_and_no_extra_generic_slot(self):
        v = self.view(ea.UsageSet(self.GROK, (), ec.cards_of(None, 0, 0)), ("Claude", "Codex"))
        self.assertEqual(v.providers, ("Claude", "Codex", "Grok"))

    def test_without_codex_the_view_is_the_cp014a_view(self):
        v = self.view(ea.UsageSet(self.GROK, self.AGY), ("Claude", "Codex", "Gemini/Antigravity"))
        self.assertEqual(v.providers, ("Antigravity 5h", "Antigravity semanal", "Claude", "Codex", "Grok"))
        self.assertEqual(v.agy, self.AGY)
        v = self.view(self.GROK, ("Claude", "Codex"))
        self.assertEqual((v.providers, v.usage, v.agy), (("Claude", "Codex", "Grok"), self.GROK, ()))

    def test_banner_or_no_source_hides_all_cards(self):
        members = members_of(3)
        for args in (("FONTE INDISPONÍVEL", {"id00": "claude"}), (None, None)):
            v = ed.build_view("Echo", "id00", members, args[1], args[0], usage=ea.UsageSet(self.GROK, self.AGY, self.CODEX))
            self.assertEqual((v.providers, v.usage, v.agy), ((), None, ()))

    def render(self, view):
        mascots, geom = em.build(["id%02d" % i for i in range(len(view.members))], "id00")
        return ed.render_mascot_view(view, mascots, geom, 1.0)

    def test_every_footer_size_draws_one_merged_codex_card_inside_its_slot_without_overlap(self):
        for extra in (0, 1):                                                        # 4 e 5 provedores (o máximo conhecido)
            names = tuple("Aa%02d" % i for i in range(extra)) + ("Claude",)
            view = self.view(ea.UsageSet(self.GROK, self.AGY, self.CODEX), names)
            cards = pu.cards_for(view)
            n = len(cards)
            self.assertEqual(n, extra + 4, extra)                                   # Antigravity, Claude, Codex, Grok + extras
            self.assertEqual(sum(1 for c in cards if c.name == "Codex"), 1)         # uma vez, não uma por janela
            slot = em.provider_slots(n)[[c.name for c in cards].index("Codex")]
            with Spy() as spy:
                self.render(view)
            texts = [(t, b) for t, b in spy.items if t and slot.x <= b[0] and b[2] <= slot.x + slot.w and slot.y <= b[1] and b[3] <= slot.y + slot.h]
            shown = [t for t, _ in texts]
            self.assertIn("Codex", shown)
            self.assertIn("72%", shown)
            self.assertIn("40%", shown)
            for i, (t, b) in enumerate(texts):
                self.assertNotIn("...", t)
                for u, c in texts[i + 1:]:
                    self.assertFalse(b[0] < c[2] and c[0] < b[2] and b[1] < c[3] and c[1] < b[3], (n, t, u))

    def test_footer_height_is_fixed_and_only_provider_cards_change(self):
        members = members_of(6)
        mascots, geom = em.build([m[0] for m in members], "id00")
        for names in (("Claude",), ("Claude", "OpenCode")):
            view = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=names,
                                 usage=ea.UsageSet(self.GROK, self.AGY, self.CODEX))
            plain = ed.build_view("Echo", "id00", members, {"id00": "codex"}, providers=view.providers)
            diff = ImageChops.difference(ed.render_mascot_view(view, mascots, geom, 1.0),
                                         ed.render_mascot_view(plain, mascots, geom, 1.0)).getbbox()
            slots = em.provider_slots(len(pu.cards_for(view)))
            lo, hi = min(b.y for b in slots), max(b.y + b.h for b in slots)
            self.assertIsNotNone(diff)
            self.assertTrue(lo <= diff[1] and diff[3] <= hi, (diff, lo, hi))
            self.assertLessEqual(hi, em.FOOTER.y + em.FOOTER.h)

    def crop_of(self, img, view, name):
        names = [c.name for c in pu.cards_for(view)]
        box = em.provider_slots(len(names))[names.index(name)]
        return img.crop((box.x, box.y, box.x + box.w, box.y + box.h))

    def test_other_provider_cards_are_identical_with_and_without_codex_data(self):
        members = members_of(6)
        mascots, geom = em.build([m[0] for m in members], "id00")
        names = ("Claude", "OpenCode", "Codex")
        both = ed.build_view("Echo", "id00", members, {"id00": "claude"}, providers=names, usage=ea.UsageSet(self.GROK, self.AGY, self.CODEX))
        ref = ed.build_view("Echo", "id00", members, {"id00": "claude"}, providers=names,
                            usage=ea.UsageSet(self.GROK, self.AGY, ec.cards_of(None, 0, 0)))
        self.assertEqual([c.name for c in pu.cards_for(both)], [c.name for c in pu.cards_for(ref)])
        a, b = ed.render_mascot_view(both, mascots, geom, 1.0), ed.render_mascot_view(ref, mascots, geom, 1.0)
        for name in ("Grok", "Antigravity", "Claude", "OpenCode"):
            self.assertIsNone(ImageChops.difference(self.crop_of(a, both, name), self.crop_of(b, both, name)).getbbox(), name)
        self.assertIsNotNone(ImageChops.difference(self.crop_of(a, both, "Codex"), self.crop_of(b, both, "Codex")).getbbox())

    def test_codex_scope_is_labelled_and_never_shown_as_a_total(self):
        view = self.view(ea.UsageSet(None, (), self.CODEX), ("Claude", "Codex"))
        with Spy() as spy:
            self.render(view)
        shown = [t for t, _ in spy.items]
        self.assertIn("72%", shown)
        self.assertIn("40%", shown)
        self.assertTrue(any("Codex" in t for t in shown))
        self.assertTrue("5H" in shown and "7D" in shown)
        self.assertFalse(any("total" in t.lower() for t in shown))
        self.assertFalse(any(SECRET in t for t in shown))

    def test_colours_follow_the_thresholds_for_codex_cards(self):
        for used, colour in ((49, echo_orbit.GREEN), (50, echo_orbit.GOLD_RING), (79, echo_orbit.GOLD_RING),
                             (80, ed.USAGE_RED), (100, ed.USAGE_RED)):
            card = ec.cards_of(parse(result(window(used))), 5.0, WALL)[0].card
            self.assertEqual(ed.usage_color(card.percent), colour, used)


if __name__ == "__main__":
    unittest.main()
