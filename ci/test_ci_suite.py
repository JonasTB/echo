"""Negative and positive checks of the CI gate itself. Run: python -m unittest discover -s ci -v
Kept outside tests/ on purpose so the product suite keeps exactly the expected discovery count."""
import hashlib
import importlib.metadata
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_suite as ci  # noqa: E402

EXP = ci.load_expected()
_n = [0]


def synth(tmp: Path, body: str) -> Path:
    """Write a throwaway test module with a unique name and return its directory."""
    _n[0] += 1
    d = tmp / f"s{_n[0]}"
    d.mkdir()
    (d / f"test_synth{_n[0]}.py").write_text("import unittest\n" + body, encoding="utf-8")
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self._mods = set(sys.modules)
        self.addCleanup(self._td.cleanup)
        self.addCleanup(self._forget)

    def _forget(self):
        for m in set(sys.modules) - self._mods:
            if m.startswith("test_synth"):
                del sys.modules[m]
        sys.path[:] = [p for p in sys.path if not p.startswith(str(self.tmp))]

    def run_synth(self, body, total, allowed=(), per_module=None):
        return ci.run_suite(synth(self.tmp, body), total, per_module, list(allowed), stream=io.StringIO())


class Environment(Base):
    def test_wrong_runner_fails(self):
        with self.assertRaises(ci.Gate):
            ci.check_runner(EXP, "Darwin", "x86_64")
        with self.assertRaises(ci.Gate):
            ci.check_runner(EXP, "Linux", "arm64")
        self.assertEqual(ci.check_runner(EXP, "Darwin", "arm64"), "Darwin/arm64")

    def test_wrong_python_fails(self):
        with self.assertRaises(ci.Gate):
            ci.check_python(EXP, "3.14.6")
        self.assertEqual(ci.check_python(EXP, "3.14.7"), "3.14.7")

    def test_missing_or_wrong_dependency_fails(self):
        def lookup(name):
            if name == "pillow":
                raise importlib.metadata.PackageNotFoundError(name)
            return "1.0"
        with self.assertRaisesRegex(ci.Gate, "ausente: pillow"):
            ci.check_requirements({"pillow": "13.0.0"}, lookup)
        with self.assertRaisesRegex(ci.Gate, "instalada 1.0"):
            ci.check_requirements({"pyusb": "1.3.1"}, lookup)
        with self.assertRaises(ci.Gate):
            ci.check_requirements({}, lookup)
        self.assertEqual(ci.check_requirements({"pyusb": "1.0"}, lookup), ["pyusb==1.0"])

    def test_requirements_parser_reads_the_real_file(self):
        pins = ci.parse_requirements((ci.REPO / "requirements-demo.txt").read_text(encoding="utf-8"))
        self.assertEqual(len(pins), 6)
        self.assertEqual(pins["pillow"], "13.0.0")


class Driver(Base):
    def fake_driver(self, tamper=False, drop=None):
        d = self.tmp / "ombro"
        d.mkdir()
        pins = {}
        for name in ci.DRIVER_FILES:
            data = (b"tampered " if tamper else b"") + name.encode()
            pins[name] = hashlib.sha256(name.encode()).hexdigest()
            if name != drop:
                (d / name).write_bytes(data)
        return d, pins

    def test_unset_directory_fails(self):
        with self.assertRaisesRegex(ci.Gate, "ausente"):
            ci.check_ombro(None, {}, "x", git_check=False)
        with self.assertRaisesRegex(ci.Gate, "ausente"):
            ci.check_ombro(str(self.tmp / "nope"), {}, "x", git_check=False)

    def test_missing_file_fails(self):
        d, pins = self.fake_driver(drop="tur_usb.py")
        with self.assertRaisesRegex(ci.Gate, "falta tur_usb.py"):
            ci.check_ombro(str(d), pins, "x", git_check=False)

    def test_wrong_hash_fails(self):
        d, pins = self.fake_driver(tamper=True)
        with self.assertRaisesRegex(ci.Gate, "SHA-256"):
            ci.check_ombro(str(d), pins, "x", git_check=False)

    def test_good_files_pass_without_git_but_fail_closed_with_git_check(self):
        d, pins = self.fake_driver()
        self.assertEqual(ci.check_ombro(str(d), pins, "abc", git_check=False), "abc")
        with self.assertRaisesRegex(ci.Gate, "sem .git"):
            ci.check_ombro(str(d), pins, "abc")

    def test_symlinked_driver_file_fails(self):
        d, pins = self.fake_driver()
        (d / "tur_usb.py").unlink()
        (d / "tur_usb.py").symlink_to(d / "usb_direto.py")
        with self.assertRaises(ci.Gate):
            ci.check_ombro(str(d), pins, "x", git_check=False)

    def test_pins_come_from_the_product_source(self):
        pins = ci.ombro_pins(ci.REPO / "echo_screen.py")
        self.assertEqual(set(pins), set(ci.DRIVER_FILES))


class Suite(Base):
    OK = "class T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n"

    def test_green_suite_passes_and_counts(self):
        r = self.run_synth(self.OK, 2)
        self.assertEqual((r["discovered"], r["ran"], r["passed"], r["problems"]), (2, 2, 2, []))

    def test_wrong_discovery_count_fails_before_running(self):
        with self.assertRaisesRegex(ci.Gate, "descobertos 2 casos; esperado 3"):
            self.run_synth(self.OK, 3)

    def test_per_module_swap_is_detected(self):
        with self.assertRaisesRegex(ci.Gate, "por módulo"):
            self.run_synth(self.OK, 2, per_module={"test_other": 2})

    def test_import_error_in_a_test_module_fails_discovery(self):
        with self.assertRaisesRegex(ci.Gate, "descoberta falhou"):
            self.run_synth("import modulo_que_nao_existe_xyz\n", 0)

    def test_failure_and_error_fail(self):
        body = "class T(unittest.TestCase):\n    def test_f(self): self.fail('x')\n    def test_e(self): 1/0\n    def test_p(self): pass\n"
        r = self.run_synth(body, 3)
        self.assertEqual((r["failures"], r["errors"], r["passed"]), (1, 1, 1))
        self.assertTrue(r["problems"])

    SKIP = "class T(unittest.TestCase):\n    @unittest.skip('motivo X')\n    def test_s(self): pass\n    def test_p(self): pass\n"

    def test_unexpected_skip_fails(self):
        r = self.run_synth(self.SKIP, 2)
        self.assertEqual(r["skipped"], 1)
        self.assertEqual(len(r["unexpected_skips"]), 1)
        self.assertTrue(any("skip" in p for p in r["problems"]))

    def test_skip_is_allowed_only_with_exact_id_and_reason(self):
        d = synth(self.tmp, self.SKIP)
        modname = next(d.glob("test_synth*.py")).stem
        tid = f"{modname}.T.test_s"
        ok = ci.run_suite(d, 2, None, [{"id": tid, "reason": "motivo X"}], stream=io.StringIO())
        self.assertEqual(ok["problems"], [])
        for m in sys.modules.copy():
            if m == modname:
                del sys.modules[m]
        bad = ci.run_suite(d, 2, None, [{"id": tid, "reason": "outro motivo"}], stream=io.StringIO())
        self.assertTrue(bad["problems"])

    def test_missing_driver_style_skips_are_unexpected(self):
        body = ("class T(unittest.TestCase):\n    @unittest.skipUnless(False, 'referência do Ombro ausente')\n"
                "    def test_needs_driver(self): pass\n")
        r = self.run_synth(body, 1)
        self.assertEqual(r["unexpected_skips"][0]["reason"], "referência do Ombro ausente")
        self.assertTrue(r["problems"])

    def test_expected_failure_is_not_silently_accepted(self):
        body = "class T(unittest.TestCase):\n    @unittest.expectedFailure\n    def test_x(self): self.fail('x')\n"
        self.assertTrue(self.run_synth(body, 1)["problems"])


class Static(Base):
    def test_syntax_errors_fail(self):
        (self.tmp / "ok.py").write_text("x = 1\n")
        (self.tmp / "bad.py").write_text("def (:\n")
        self.assertEqual(ci.check_python_syntax(self.tmp, ["ok.py"]), 1)
        with self.assertRaisesRegex(ci.Gate, "bad.py"):
            ci.check_python_syntax(self.tmp, ["ok.py", "bad.py"])

    def test_extensionless_python_script_is_checked(self):
        (self.tmp / "tool").write_text("#!/usr/bin/env python3\nx = (\n")
        with self.assertRaises(ci.Gate):
            ci.check_python_syntax(self.tmp, ["tool"])

    def test_shell_syntax_errors_fail(self):
        (self.tmp / "ok.sh").write_text("#!/bin/bash\necho ok\n")
        (self.tmp / "bad.sh").write_text("#!/bin/bash\nif then fi (\n")
        self.assertEqual(ci.check_shell_syntax(self.tmp, ["ok.sh"]), 1)
        with self.assertRaisesRegex(ci.Gate, "bad.sh"):
            ci.check_shell_syntax(self.tmp, ["bad.sh"])

    def test_invalid_json_fails(self):
        (self.tmp / "a.json").write_text("{")
        with self.assertRaises(ci.Gate):
            ci.check_json(self.tmp, ["a.json"])

    def assets(self, mutate=None):
        a = self.tmp / "assets"
        a.mkdir()
        (a / "x.svg").write_text("<svg/>")
        (a / "SHA256SUMS").write_text(hashlib.sha256(b"<svg/>").hexdigest() + "  x.svg\n")
        if mutate:
            mutate(a)
        return a

    def test_assets_ok_then_each_corruption_fails(self):
        self.assertEqual(ci.check_assets(self.assets()), 1)
        self.setUp()
        with self.assertRaisesRegex(ci.Gate, "difere"):
            ci.check_assets(self.assets(lambda a: (a / "x.svg").write_text("changed")))
        self.setUp()
        with self.assertRaisesRegex(ci.Gate, "divergem"):
            ci.check_assets(self.assets(lambda a: (a / "extra.png").write_bytes(b"1")))
        self.setUp()
        with self.assertRaisesRegex(ci.Gate, "divergem"):
            ci.check_assets(self.assets(lambda a: (a / "x.svg").unlink()))

    def test_real_repository_static_checks_pass(self):
        self.assertEqual(len(ci.static()), 4)


class Workflow(unittest.TestCase):
    """Static policy checks on .github/workflows/ci.yml (no YAML parser in the stdlib, so line patterns)."""
    text = (ci.REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    def test_every_action_is_pinned_to_a_full_commit_sha(self):
        import re
        uses = re.findall(r"^\s*uses:\s*(\S+)", self.text, re.M)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", u)

    def test_only_maintenance_push_and_maintenance_targeted_pull_requests_trigger_it(self):
        import re
        on = self.text.split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["push", "pull_request"])
        self.assertEqual(re.findall(r"^      - (\S+)", on, re.M), ['"maintenance/**"', '"maintenance/**"'])
        self.assertEqual(re.findall(r"^    (\w+):", on, re.M), ["branches", "branches"])   # no tags, paths or other filters

    def test_least_privilege_and_no_secrets(self):
        import re
        self.assertIn("permissions: {}", self.text)
        self.assertEqual(re.findall(r"^\s+(\w[\w-]*): (read|write|none)$", self.text, re.M), [("contents", "read")])
        for banned in ("secrets.", "pull_request_target", "workflow_dispatch", "upload-artifact", "gh release", "git push", "git commit", "ssh"):
            self.assertNotIn(banned, self.text, banned)
        self.assertEqual(self.text.count("persist-credentials: false"), 2)

    def test_pins_in_the_workflow_match_the_expectations(self):
        import re
        self.assertIn(f"ref: {EXP['ombro_commit']}", self.text)
        self.assertIn(f'python-version: "{EXP["python"]}"', self.text)
        self.assertIn("runs-on: macos-15", self.text)
        self.assertNotIn("intel", self.text)
        self.assertEqual(re.findall(r"ECHO_OMBRO_SRC", self.text).__len__(), 2)


class Coverage(unittest.TestCase):
    def test_executable_lines_and_a_hit(self):
        src = "def f():\n    return 1\n\nf()\n"
        lines = ci.LineCoverage.executable_lines(src, "m.py")
        self.assertTrue({1, 2, 4} <= lines)


if __name__ == "__main__":
    unittest.main()
