"""`echoctl logs` (CP 020): echo.log e launchd.err, limitados, em todos os cenários. Só stdlib; não precisa do Ombro."""
import importlib.machinery
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
loader = importlib.machinery.SourceFileLoader("echoctl_under_test", str(ROOT / "echoctl"))
spec = importlib.util.spec_from_loader("echoctl_under_test", loader)
ctl = importlib.util.module_from_spec(spec)
loader.exec_module(ctl)


class LogsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.logs = Path(tmp.name) / "logs"
        self.logs.mkdir()

    def show(self, lines=50, now=None):
        out, err = io.StringIO(), io.StringIO()
        rc = ctl.show_logs(self.logs, out, err, lines, now)
        return rc, out.getvalue(), err.getvalue()

    def put(self, name, text, age_s=0):
        path = self.logs / name
        path.write_text(text)
        if age_s:
            old = time.time() - age_s
            os.utime(path, (old, old))
        return path

    def test_only_echo_log_is_unchanged_plain_tail(self):
        self.put("echo.log", "".join("linha %d\n" % i for i in range(2000)))
        self.assertEqual(self.show(3), (0, "linha 1997\nlinha 1998\nlinha 1999\n", ""))

    def test_only_launchd_err_is_shown_with_a_title(self):
        self.put("launchd.err", "Traceback\nModuleNotFoundError: x\n")
        rc, out, err = self.show()
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("launchd.err", out.splitlines()[0])
        self.assertTrue(out.endswith("Traceback\nModuleNotFoundError: x\n"))

    def test_both_available_show_both_blocks_in_order_with_ages(self):
        self.put("echo.log", "a\nb\n", age_s=3 * 86400)
        self.put("launchd.err", "e1\ne2\ne3\n", age_s=120)
        rc, out, _ = self.show(2)
        self.assertEqual(rc, 0)
        self.assertEqual(out.splitlines()[1:3], ["a", "b"])
        self.assertIn("há 3 d", out)
        self.assertIn("há 2 min", out)
        self.assertLess(out.index("log do serviço"), out.index("launchd.err"))
        self.assertEqual(out.splitlines()[-2:], ["e2", "e3"])                     # --lines vale por arquivo

    def test_none_available_or_empty_says_no_log_yet_with_status_one(self):
        self.assertEqual(self.show(), (1, "", "echoctl: sem log ainda.\n"))
        self.put("launchd.err", "")
        self.put("echo.log", "")
        self.assertEqual(self.show(), (1, "", "echoctl: sem log ainda.\n"))

    def test_empty_launchd_err_is_ignored_when_echo_log_has_content(self):
        self.put("echo.log", "x\n")
        self.put("launchd.err", "")
        self.assertEqual(self.show(), (0, "x\n", ""))

    def test_old_echo_log_does_not_hide_a_fresh_launchd_err(self):
        self.put("echo.log", "velho\n", age_s=40 * 86400)
        self.put("launchd.err", "novo erro\n")
        rc, out, _ = self.show()
        self.assertEqual(rc, 0)
        self.assertIn("há 40 d", out)
        self.assertIn("novo erro", out)
        self.assertIn("velho", out)

    def test_inaccessible_files_are_reported_and_never_followed(self):
        target = Path(self.logs.parent) / "segredo.txt"
        target.write_text("SEGREDO\n")
        (self.logs / "echo.log").symlink_to(target)
        rc, out, err = self.show()
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("echo.log inacessível", err)
        self.assertNotIn("SEGREDO", out + err)
        self.put("launchd.err", "ok\n")
        rc, out, err = self.show()
        self.assertEqual(rc, 0)
        self.assertIn("ok", out)
        self.assertNotIn("SEGREDO", out)
        self.assertIn("echo.log inacessível", err)

    def test_unreadable_permission_and_directories_are_inaccessible_not_crashes(self):
        path = self.put("launchd.err", "x\n")
        os.chmod(path, 0)
        try:
            if os.access(path, os.R_OK):
                self.skipTest("executando como root")
            rc, out, err = self.show()
            self.assertEqual((rc, out), (1, ""))
            self.assertIn("launchd.err inacessível", err)
        finally:
            os.chmod(path, 0o600)
        path.unlink()
        (self.logs / "echo.log").mkdir()
        rc, out, err = self.show()
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("echo.log inacessível", err)

    def test_reads_are_bounded_in_bytes_and_lines_and_terminal_controls_are_neutralised(self):
        self.put("launchd.err", ("L%07d\n" % 0) * 1 + "".join("L%07d\n" % i for i in range(1, 40000)))
        size = (self.logs / "launchd.err").stat().st_size
        self.assertGreater(size, 4 * ctl.LOG_TAIL_BYTES)
        rc, out, _ = self.show(10 ** 9)
        self.assertEqual(rc, 0)
        shown = [ln for ln in out.splitlines() if ln.startswith("L")]
        self.assertEqual(len(shown), ctl.LOG_TAIL_MAX_LINES)
        self.assertEqual(shown[-1], "L0039999")
        self.put("launchd.err", "azul \x1b[31mvermelho\x1b]0;titulo\x07 fim\x00\n")
        out = self.show()[1]
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\x07", out)
        self.assertNotIn("\x00", out)
        self.assertIn("vermelho", out)
        self.put("launchd.err", "x" * (ctl.LOG_TAIL_BYTES * 3))                    # uma linha gigante: no máximo o limite
        self.assertLessEqual(len(self.show()[1]), ctl.LOG_TAIL_BYTES + 200)

    def test_lines_argument_is_clamped(self):
        self.put("echo.log", "".join("n%d\n" % i for i in range(10)))
        self.assertEqual(self.show(0)[1], "n9\n")
        self.assertEqual(self.show(-5)[1], "n9\n")

    def test_the_command_runs_without_installation_and_keeps_exit_codes(self):
        home = self.logs.parent
        env = dict(os.environ, ECHO_HOME=str(home))
        run = lambda: subprocess.run([sys.executable, "-B", str(ROOT / "echoctl"), "logs", "--lines", "2"],  # noqa: E731
                                     env=env, capture_output=True, text=True, timeout=60)
        r = run()
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", "echoctl: sem log ainda.\n"))
        self.put("launchd.err", "boom\n")
        r = run()
        self.assertEqual(r.returncode, 0)
        self.assertIn("boom", r.stdout)


if __name__ == "__main__":
    unittest.main()
