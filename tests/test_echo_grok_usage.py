"""CP 013: franquia do Grok. SINTÉTICO: a CLI é um script temporário que imita `grok usage --json`; a CLI real, a conta e o
serviço de fundo do Grok nunca são chamados. O formato da resposta vem da evidência do Research, não daqui."""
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
import echo_grok_usage as eg  # noqa: E402

SECRET = "CONTA-SECRETA-9f3a"
WALL = 1_800_000_000.0


def payload(**over):
    data = {"status": "ok", "plan": SECRET, "period": "weekly", "usedPercent": 28, "resetsAt": "2027-01-17T08:00:00Z",
            "payAsYouGo": {"mode": "off", "usedCents": 0}}
    data.update(over)
    return json.dumps({k: v for k, v in data.items() if v is not None}).encode()


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Parse(unittest.TestCase):
    def test_remaining_window_and_reset_from_the_allowed_fields_only(self):
        s = eg.parse(payload(), 5.0, WALL)
        self.assertEqual((s.remaining, s.window, s.mono, s.wall), (72, "semanal", 5.0, WALL))
        self.assertEqual(s.reset, 1800172800.0)                     # 2027-01-17T08:00:00Z
        self.assertNotIn(SECRET, repr(s))
        self.assertEqual(eg.parse(payload(period="monthly"), 0, 0).window, "mensal")
        self.assertEqual(eg.parse(payload(resetsAt="2027-01-17T05:00:00.250-03:00"), 0, 0).reset, 1800172800.0)

    def test_boundaries_never_round_in_favour(self):
        for used, remaining in ((0, 100), (100, 0), (49, 51), (50, 50), (49.6, 50), (80, 20), (79.5, 20), (99.9, 0), (130, 0)):
            self.assertEqual(eg.parse(payload(usedPercent=used), 0, 0).remaining, remaining, used)

    def test_missing_or_invalid_reset_only_hides_the_reset(self):
        for value in (None, "amanhã", "2027-13-40T00:00:00Z", "2027-01-17 08:00:00", 1800172800):
            self.assertIsNone(eg.parse(payload(resetsAt=value), 0, 0).reset, value)

    def test_invalid_answers_are_refused_without_echoing_content(self):
        bad = [b"", b"nao e json " + SECRET.encode(), b"[1]", b"\xff\xfe", b"{}", payload(usedPercent=None),
               payload(usedPercent="28"), payload(usedPercent=True), payload(usedPercent=-1), payload(period="5h"),
               payload(period=None), payload(period=["weekly"]), b'{"status":"ok","period":"weekly","usedPercent":NaN}',
               b'{"status":"ok","period":"weekly","usedPercent":Infinity}', b"[" * 5000]
        for raw in bad:
            with self.assertRaises(eg.Failure, msg=raw[:40]) as ctx:
                eg.parse(raw, 0, 0)
            self.assertEqual(ctx.exception.note, eg.NOTE_INVALID)
            self.assertNotIn(SECRET, str(ctx.exception))

    def test_non_ok_status_means_no_plan_data(self):
        for status in ("apiKey", "managedByTeam", "modelEndpoint", "noBillingData"):
            with self.assertRaises(eg.NoPlan):
                eg.parse(payload(status=status), 0, 0)


class CardRules(unittest.TestCase):
    def sample(self, reset=None):
        return eg.Sample(72, "semanal", reset, 100.0, WALL)

    def test_expires_at_240_s_on_either_clock_or_at_the_reset(self):
        s = self.sample()
        self.assertEqual(eg.card_of(s, 339.9, WALL + 239.9), eg.Card("ok", 72, "semanal", ""))
        self.assertEqual(eg.card_of(s, 340.0, WALL), eg.STALE)                       # 240 s no monotônico
        self.assertEqual(eg.card_of(s, 101.0, WALL + 240), eg.STALE)                 # 240 s de parede (repouso do Mac)
        r = self.sample(reset=WALL + 60)
        self.assertEqual(eg.card_of(r, 100.0, WALL + 59).state, "ok")
        self.assertEqual(eg.card_of(r, 100.0, WALL + 60), eg.STALE)
        self.assertIsNone(eg.card_of(r, 100.0, WALL + 60).percent)                   # nunca o percentual anterior
        self.assertEqual(eg.card_of(None, 0, 0), eg.UNAVAILABLE)

    def test_countdown_text(self):
        for seconds, text in ((2 * 86400 + 4 * 3600 + 59, "2d 4h"), (86400, "1d 0h"), (3 * 3600 + 12 * 60, "3h 12min"),
                              (3600, "1h 0min"), (12 * 60 + 59, "12min"), (60, "1min"), (59.9, "<1min")):
            self.assertEqual(eg.countdown(seconds), text)


class Cli(unittest.TestCase):
    """Subprocesso real contra uma CLI falsa."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-grok-")
        self.addCleanup(self._tmp.cleanup)
        self.d = Path(os.path.realpath(self._tmp.name))
        self.pids = self.d / "pids"
        self.addCleanup(self.kill_leftovers)

    def kill_leftovers(self):
        for pid in self.read_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def read_pids(self):
        return [int(x) for x in self.pids.read_text().split()] if self.pids.exists() else []

    def cli(self, body, name="grok", mode=0o755):
        path = self.d / name
        path.write_text("#!/bin/sh\nP='%s'\necho $$ >> \"$P\"\necho \"$@\" >> '%s'\n%s\n" % (self.pids, self.d / "argv", body))
        path.chmod(mode)
        return str(path)

    def answer(self, data=None, **over):
        path = self.d / ("answer%d.json" % len(list(self.d.glob("answer*.json"))))     # uma resposta por script
        path.write_bytes(data if data is not None else payload(**over))
        return "cat '%s'" % path

    def fetch(self, body, timeout=5.0, stop=None):
        return eg.fetch(self.cli(body), stop or threading.Event(), timeout)

    def fails(self, note, body, timeout=5.0):
        with self.assertRaises(eg.Failure) as ctx:
            self.fetch(body, timeout)
        self.assertEqual(ctx.exception.note, note)

    def test_success_passes_only_the_usage_query_arguments(self):
        self.assertEqual(eg.parse(self.fetch(self.answer()), 0, 0).remaining, 72)
        self.assertEqual((self.d / "argv").read_text().split(), ["usage", "--json"])      # sem prompt nem sessão: sem inferência

    def test_symlinked_entry_point_is_executed_by_its_own_name(self):
        target = self.cli('[ "${0##*/}" = grok ] || exit 9\n' + self.answer(), name="agent-host")
        os.symlink(target, self.d / "grok")
        self.assertTrue(eg.fetch(str(self.d / "grok"), threading.Event()))

    def test_nonzero_exit_and_oversized_output(self):
        self.fails(eg.NOTE_FAILED, "echo %s; echo %s >&2; exit 1" % (SECRET, SECRET))
        self.fails(eg.NOTE_INVALID, "exec yes %s" % SECRET)
        self.assertFalse(any(alive(p) for p in self.read_pids()))

    def test_timeout_terminates_and_reaps_even_a_child_that_ignores_sigterm(self):
        procs, real = [], subprocess.Popen

        def spy(*a, **k):                   # o pid vem do Popen: o prazo pode vencer antes de o script se registrar
            procs.append(real(*a, **k))
            return procs[-1]
        for body in ("exec sleep 30", "trap '' TERM\nexec sleep 30"):
            t0 = time.monotonic()
            with mock.patch.object(eg.subprocess, "Popen", spy):
                self.fails(eg.NOTE_TIMEOUT, body, timeout=0.3)
            self.assertLess(time.monotonic() - t0, 3.0)
            pid = procs[-1].pid
            self.assertFalse(alive(pid), "filho não recolhido")
            with self.assertRaises(ChildProcessError):
                os.waitpid(pid, os.WNOHANG)

    def test_a_background_grandchild_holding_the_pipe_is_neither_waited_for_nor_killed(self):
        body = "sleep 30 &\necho $! >> \"$P\"\n" + self.answer()
        t0 = time.monotonic()
        out = self.fetch(body)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(eg.parse(out, 0, 0).remaining, 72)
        self.assertTrue(alive(self.read_pids()[-1]), "o serviço de fundo não pode ser encerrado")

    def test_stop_cancels_the_query_in_progress_and_reaps(self):
        stop, cancelled_at = threading.Event(), []

        def cancel():                       # só cancela com a consulta já rodando (a partida do script pode demorar)
            end = time.monotonic() + 4
            while not (self.pids.exists() and self.pids.read_text().endswith("\n")) and time.monotonic() < end:
                time.sleep(0.02)
            cancelled_at.append(time.monotonic())
            stop.set()

        canceller = threading.Thread(target=cancel)
        canceller.start()
        self.addCleanup(canceller.join)
        with self.assertRaises(eg.Cancelled):
            self.fetch("exec sleep 30", stop=stop)
        self.assertLess(time.monotonic() - cancelled_at[0], 2.0)
        self.assertFalse(alive(self.read_pids()[-1]))

    def test_executable_must_be_absolute_present_executable_and_not_writable_by_others(self):
        good = self.cli("exit 0")
        self.assertTrue(eg.executable_ok(good))
        self.assertFalse(eg.executable_ok("grok"))
        self.assertFalse(eg.executable_ok(str(self.d / "nao-existe")))
        self.assertFalse(eg.executable_ok(str(self.d)))
        self.assertFalse(eg.executable_ok(self.cli("exit 0", name="w", mode=0o777)))
        self.assertFalse(eg.executable_ok(self.cli("exit 0", name="n", mode=0o644)))
        with self.assertRaises(eg.Failure) as ctx:
            eg.fetch("grok", threading.Event())
        self.assertEqual(ctx.exception.note, eg.NOTE_MISSING)

    def test_nothing_from_the_cli_reaches_logs_stdout_or_stderr_in_any_path(self):
        bodies = ["echo %s; echo %s >&2; exit 1" % (SECRET, SECRET), "echo %s; echo %s >&2" % (SECRET, SECRET),
                  self.answer(), self.answer(status="apiKey"), "echo %s >&2; exec yes %s" % (SECRET, SECRET)]
        paths = [self.cli(body, name="grok%d" % i) for i, body in enumerate(bodies)]
        code = ("import sys, threading; sys.path.insert(0, %r); import echo_grok_usage as eg\n"
                "for p in sys.argv[1:]:\n"
                "    eg.GrokUsage(p, log=print).poll(threading.Event())\n") % str(ROOT)
        done = subprocess.run([sys.executable, "-B", "-c", code] + paths, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        self.assertNotIn(SECRET, done.stdout)
        self.assertEqual(done.stdout.splitlines(), ["consumo Grok: " + eg.NOTE_FAILED, "consumo Grok: " + eg.NOTE_INVALID,
                                                    "consumo Grok: " + eg.NOTE_OK, "consumo Grok: " + eg.NOTE_NO_PLAN,
                                                    "consumo Grok: " + eg.NOTE_INVALID])


class Clock:
    def __init__(self):
        self.mono, self.wall = 100.0, WALL

    def step(self, s):
        self.mono += s
        self.wall += s


class FakeStop:
    """Evento cujo `wait` só registra o intervalo e avança o relógio falso; para após `limit` esperas."""

    def __init__(self, clock, limit):
        self.clock, self.limit, self.waits = clock, limit, []

    def wait(self, seconds):
        self.waits.append(seconds)
        self.clock.step(seconds)
        return len(self.waits) >= self.limit

    def is_set(self):
        return len(self.waits) >= self.limit


class Worker(Cli):
    def usage(self, body, **kw):
        self.log = []
        kw.setdefault("min_gap", 0)
        u = eg.GrokUsage(self.cli(body), log=self.log.append, **kw)
        self.addCleanup(u.stop)
        return u

    def wait_for(self, cond, limit=10.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.01)
        return False

    def test_first_query_is_immediate_and_the_next_starts_120_s_after_the_previous(self):
        clock = Clock()
        u = self.usage(self.answer(), clock=lambda: clock.mono, wall=lambda: clock.wall)
        starts = []
        real = u.poll

        def poll(stop):
            starts.append(clock.mono)
            clock.step(3)                       # a consulta demora 3 s: o intervalo conta do início
            real(stop)
        u.poll = poll
        stop = FakeStop(clock, 3)
        u._run(stop)
        self.assertEqual(starts, [100.0, 220.0, 340.0])
        self.assertEqual(stop.waits, [117.0, 117.0, 117.0])
        self.assertEqual(eg.INTERVAL_S, 120.0)
        self.assertEqual(eg.TIMEOUT_S, 5.0)

    def test_queries_never_overlap_and_start_twice_keeps_one_worker(self):
        lock = self.d / "lock"
        u = self.usage("mkdir '%s' 2>/dev/null || echo x >> '%s'\nsleep 0.1\nrmdir '%s' 2>/dev/null\n%s"
                       % (lock, self.d / "overlap", lock, self.answer()), interval=0.0)
        u.start()
        first = u._thread
        u.start()
        self.assertIs(u._thread, first)
        self.assertTrue(self.wait_for(lambda: len(self.read_pids()) >= 4))
        u.stop()
        self.assertFalse(first.is_alive())
        self.assertFalse((self.d / "overlap").exists())

    def test_reconnecting_queries_at_once_with_a_floor_between_starts(self):
        u = self.usage(self.answer(), min_gap=0.6)
        u.start()
        self.assertTrue(self.wait_for(lambda: u.card().state == "ok"))
        u.stop()
        self.assertEqual(u.card().percent, 72)                      # a amostra sobrevive em memória à reconexão
        first = u._last_start
        u.start()
        self.assertTrue(self.wait_for(lambda: len(self.read_pids()) == 2))
        self.assertGreaterEqual(u._last_start - first, 0.59)       # piso entre inícios; a duração da 1ª consulta não conta (rajadas com USB instável)
        u.stop()
        time.sleep(0.7)
        t0 = time.monotonic()
        u.start()
        self.assertTrue(self.wait_for(lambda: len(self.read_pids()) == 3))
        self.assertLess(u._last_start - t0, 0.5)                    # piso vencido: decide consultar já (sem medir a partida do processo)

    def test_stop_during_a_query_cancels_it_and_leaves_no_child(self):
        u = self.usage("exec sleep 30")
        u.start()
        self.assertTrue(self.wait_for(lambda: self.read_pids()))
        t0 = time.monotonic()
        u.stop()
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertFalse(u._thread.is_alive())
        self.assertFalse(alive(self.read_pids()[0]))
        self.assertEqual(self.log, [])

    def test_transient_failure_keeps_the_sample_until_it_expires_and_recovers(self):
        clock = Clock()
        u = self.usage(self.answer(), clock=lambda: clock.mono, wall=lambda: clock.wall)
        stop = threading.Event()
        u.poll(stop)
        self.cli("exit 1")
        clock.step(120)
        u.poll(stop)
        self.assertEqual((u.card().state, u.card().percent), ("ok", 72))
        clock.step(120)
        self.assertEqual(u.card(), eg.STALE)
        self.cli(self.answer(usedPercent=85))
        u.poll(stop)
        self.assertEqual((u.card().state, u.card().percent), ("ok", 15))
        self.assertEqual(self.log, ["consumo Grok: " + n for n in (eg.NOTE_OK, eg.NOTE_FAILED, eg.NOTE_OK)])

    def test_plan_data_gone_or_binary_gone_is_neutral(self):
        u = self.usage(self.answer())
        stop = threading.Event()
        u.poll(stop)
        self.cli(self.answer(status="apiKey"))
        u.poll(stop)
        self.assertEqual(u.card(), eg.UNAVAILABLE)
        missing = eg.GrokUsage(str(self.d / "sumiu"), log=self.log.append)
        missing.poll(stop)
        self.assertEqual(missing.card(), eg.UNAVAILABLE)
        self.assertEqual(self.log[-1], "consumo Grok: " + eg.NOTE_MISSING)


# `Worker` reaproveita os auxiliares de `Cli` sem repetir os testes dela
for _name in [n for n in vars(Cli) if n.startswith("test_")]:
    setattr(Worker, _name, None)


if __name__ == "__main__":
    unittest.main()
