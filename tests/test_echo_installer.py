"""CP 012: instalador, desinstalador e controle do serviço. FIXTURE ISOLADA: launchctl FALSO (script que só registra o estado),
ECHO_HOME e LaunchAgents em diretórios temporários, sem pip/rede. Real aqui: os scripts bash, a cópia/validação SHA-256 do driver,
a venv, o plist (plistlib + plutil) e o echoctl. NÃO é real: o launchd (ativação, KeepAlive, ThrottleInterval em execução)."""
import io
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OMBRO = Path("/Users/jonas/Projects/ombro-screen")
DRIVER = ("tur_usb.py", "usb_direto.py", "logging_config.py")
FAKE = r'''#!/bin/bash
S="$FAKE_STATE"; echo "$*" >> "$S/calls"
dec() { n=$(cat "$1"); n=$((n-1)); if [ "$n" -le 0 ]; then rm -f "$1"; return 1; fi; echo "$n" > "$1"; return 0; }
case "$1" in
  print) if [ -e "$S/unloading" ]; then dec "$S/unloading" || rm -f "$S/loaded"; fi
         [ -e "$S/loaded" ] && exit 0 || exit 113 ;;
  bootstrap) [ -e "$S/unloading" ] && { echo "Bootstrap failed: 5: Input/output error $3" >&2; exit 5; }
             if [ -e "$S/fail_bootstrap_n" ]; then dec "$S/fail_bootstrap_n"; echo "Bootstrap failed: 5: Input/output error $3" >&2; exit 5; fi
             if [ -e "$S/fail_bootstrap" ]; then [ -e "$S/fail_once" ] && rm -f "$S/fail_bootstrap" "$S/fail_once"; echo "Bootstrap failed: 5: Input/output error $3" >&2; exit 5; fi
             [ -e "$S/loaded" ] && exit 5; cp "$3" "$S/loaded"; exit 0 ;;
  bootout) [ -e "$S/bootout_hard_fail" ] && { echo "Boot-out failed: 1: Operation not permitted $HOME/segredo" >&2; exit 1; }
           [ -e "$S/loaded" ] || exit 3
           if [ -e "$S/unload_polls" ]; then cp "$S/unload_polls" "$S/unloading"; exit 0; fi
           rm -f "$S/loaded"; exit 0 ;;
esac
exit 64
'''


@unittest.skipUnless(OMBRO.is_dir() and shutil.which("bash"), "referência do Ombro ausente")
class Installer(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-inst-")
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(os.path.realpath(self._tmp.name))
        self.home = self.t / "Application Support" / "Echo"          # com espaço, como em produção
        self.agents = self.t / "Launch Agents"
        self.state = self.t / "fake state"
        self.state.mkdir()
        self.fake = self.t / "fake launchctl"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o755)
        self.ombro = self.t / "ombro src"
        self.ombro.mkdir()
        for name in DRIVER + ("LICENSE",):
            shutil.copy(OMBRO / name, self.ombro / name)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.t / "home"), "ECHO_HOME": str(self.home),
                    "ECHO_LAUNCH_AGENTS": str(self.agents), "ECHO_LAUNCHCTL": str(self.fake), "FAKE_STATE": str(self.state),
                    "ECHO_GUI_UID": "501", "TMPDIR": str(self.t),
                    "ECHO_ACTIVATION_TIMEOUT_S": "1", "ECHO_ACTIVATION_POLL_S": "0.05"}
        self.plist = self.agents / "local.echo.runtime.plist"

    def sh(self, script, *args, env=None):
        return subprocess.run(["bash", str(ROOT / script), *args], env=env or self.env, capture_output=True, text=True, timeout=180)

    def install(self, *extra, **kw):
        return self.sh("install.sh", "--channel-id", "canal-x", "--ombro-src", str(self.ombro), "--python", "/usr/bin/python3",
                       "--no-pip", *extra, **kw)

    def calls(self):
        f = self.state / "calls"
        return f.read_text().splitlines() if f.exists() else []

    def loaded(self):
        return (self.state / "loaded").exists()

    def tree(self, base):
        return sorted(str(p.relative_to(base)) for p in base.rglob("*")) if base.exists() else []

    # ------------------------------------------------------------ instalar
    def test_install_builds_private_independent_copy_and_valid_plist(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())
        app = self.home / "app"
        for name in DRIVER:                                                         # byte a byte
            self.assertEqual((app / "driver" / name).read_bytes(), (OMBRO / name).read_bytes())
        self.assertTrue((app / "echo_runtime.py").is_file() and (app / "THIRD_PARTY_NOTICES.md").is_file())
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o700)
        data = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(data["Label"], "local.echo.runtime")
        self.assertEqual(data["ThrottleInterval"], 10)
        self.assertEqual(data["KeepAlive"], {"SuccessfulExit": False})
        self.assertTrue(data["RunAtLoad"])
        args = data["ProgramArguments"]
        self.assertEqual(args[:2], [str(self.home / "venv" / "bin" / "python"), str(app / "echo_runtime.py")])
        self.assertTrue(all(os.path.isabs(a) for a in args if a.startswith("/")) and "--capture" in args)
        self.assertEqual(args[args.index("--ombro-dir") + 1], str(app / "driver"))
        blob = self.plist.read_text()
        for private in ("ombro-screen", "/Users/jonas/Projects", str(ROOT)):         # sem dependência do checkout nem do Ombro
            self.assertNotIn(private, blob)
        self.assertEqual(subprocess.run(["plutil", "-lint", str(self.plist)], capture_output=True).returncode, 0)
        self.assertEqual([c for c in self.calls() if c.startswith("bootstrap")], ["bootstrap gui/501 %s" % self.plist])

    def test_grok_binary_is_absolute_in_the_plist_with_default_and_override(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.home / "app" / "echo_grok_usage.py").is_file())
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[args.index("--grok-bin") + 1], str(self.t / "home" / ".grok" / "bin" / "grok"))
        r = self.install("--grok-bin", "/opt/grok dir/grok")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[args.index("--grok-bin") + 1], "/opt/grok dir/grok")
        before = self.plist.read_bytes()
        r = self.install("--grok-bin", "grok")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--grok-bin", r.stderr)
        self.assertEqual(self.plist.read_bytes(), before)

    def test_agy_binary_is_absolute_in_the_plist_with_default_and_override(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.home / "app" / "echo_agy_usage.py").is_file())
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[args.index("--agy-bin") + 1], str(self.t / "home" / ".local" / "bin" / "agy"))
        self.assertEqual(args[args.index("--grok-bin") + 1], str(self.t / "home" / ".grok" / "bin" / "grok"))
        r = self.install("--agy-bin", "/opt/agy dir/agy")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[args.index("--agy-bin") + 1], "/opt/agy dir/agy")
        before = self.plist.read_bytes()
        r = self.install("--agy-bin", "agy")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--agy-bin", r.stderr)
        self.assertEqual(self.plist.read_bytes(), before)

    def test_codex_binary_is_absolute_in_the_plist_with_default_path_lookup_and_override(self):
        env = dict(self.env, PATH="/usr/bin:/bin")                      # sem `codex` no PATH: padrão fixo na casa do usuário
        r = self.install(env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.home / "app" / "echo_codex_usage.py").is_file())
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[args.index("--codex-bin") + 1], str(self.t / "home" / ".local" / "bin" / "codex"))
        self.assertEqual(args[args.index("--agy-bin") + 1], str(self.t / "home" / ".local" / "bin" / "agy"))
        bindir = self.t / "bin dir"
        bindir.mkdir()
        (bindir / "codex").write_text("#!/bin/sh\n")
        (bindir / "codex").chmod(0o755)
        r = self.install(env=dict(self.env, PATH=str(bindir) + ":/usr/bin:/bin"))      # `codex` absoluto achado no PATH
        self.assertEqual(r.returncode, 0, r.stderr)
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[args.index("--codex-bin") + 1], str(bindir / "codex"))
        r = self.install("--codex-bin", "/opt/codex dir/codex", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[args.index("--codex-bin") + 1], "/opt/codex dir/codex")
        before = self.plist.read_bytes()
        r = self.install("--codex-bin", "codex", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--codex-bin", r.stderr)
        self.assertEqual(self.plist.read_bytes(), before)

    def test_scripts_never_use_sudo_or_unpinned_installs(self):
        for name in ("install.sh", "uninstall.sh"):
            code = [ln for ln in (ROOT / name).read_text().splitlines() if not ln.lstrip().startswith("#")]
            self.assertFalse([ln for ln in code if "sudo " in ln and "die" not in ln and "echo" not in ln], name)
            self.assertFalse([ln for ln in code if "curl" in ln or "wget" in ln], name)
        self.assertIn("--require-hashes", (ROOT / "install.sh").read_text())

    def test_installed_copy_runs_without_the_checkout(self):
        self.assertEqual(self.install().returncode, 0)
        data = plistlib.loads(self.plist.read_bytes())
        env = {"PATH": "/usr/bin:/bin", "ECHO_HOME": str(self.home), "HOME": str(self.t / "home")}
        run = subprocess.run(data["ProgramArguments"], env=env, cwd="/", capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 2, run.stderr)                              # sem pip: recusa por falta do mascotinhos
        self.assertIn("mascotinhos", run.stderr)
        self.assertNotIn(str(ROOT), run.stderr)

    def test_installed_tree_contains_every_local_module_the_runtime_imports(self):
        import ast
        self.assertEqual(self.install().returncode, 0)
        app = self.home / "app"
        self.assertTrue((app / "echo_provider_usage.py").is_file())                   # CP 015: importado por echo_orbit
        shipped = {p.stem for p in app.glob("*.py")}
        local = {p.stem for p in ROOT.glob("echo_*.py")}
        seen, todo = set(), ["echo_runtime"]
        while todo:                                                                    # fecho transitivo dos imports locais
            mod = todo.pop()
            if mod in seen:
                continue
            seen.add(mod)
            for node in ast.walk(ast.parse((ROOT / (mod + ".py")).read_text())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                        [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
                todo += [n.split(".")[0] for n in names if n.split(".")[0] in local]
        self.assertIn("echo_provider_usage", seen)
        self.assertEqual(sorted(seen - shipped), [], "módulos importados e não instalados")

    def test_staged_installed_tree_imports_runtime_in_isolation(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow ausente neste Python")
        self.assertEqual(self.install().returncode, 0)
        app = self.home / "app"
        code = ("import sys; sys.path.insert(0, %r); import echo_runtime, echo_orbit, echo_provider_usage as pu; "
                "print(pu.__file__)" % str(app))
        run = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd="/", capture_output=True, text=True, timeout=120,
                             env={"PATH": "/usr/bin:/bin", "HOME": str(self.t / "home")})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), str(app / "echo_provider_usage.py"))

    def test_install_twice_is_idempotent(self):
        self.assertEqual(self.install().returncode, 0)
        first = (self.tree(self.home), self.plist.read_bytes())
        (self.state / "calls").unlink()
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())
        self.assertEqual((self.tree(self.home), self.plist.read_bytes()), first)
        names = [c.split()[0] for c in self.calls() if not c.startswith("print")]
        self.assertEqual(names, ["bootout", "bootstrap"])                            # reinicia o job, sem duplicar
        self.assertFalse(any(p.name.endswith((".new", ".prev")) for p in self.home.iterdir()))

    def test_first_install_failure_leaves_nothing_active_or_installed(self):
        (self.state / "fail_bootstrap").touch()
        r = self.install()
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.loaded() or self.plist.exists() or (self.home / "app").exists() or (self.home / "venv").exists())
        self.assertFalse(any(p.name.endswith((".new", ".prev")) for p in self.home.iterdir()))

    def test_failed_update_restores_previous_version_and_reactivates(self):
        self.assertEqual(self.install().returncode, 0)
        (self.home / "app" / "marca-antiga").write_text("v1")
        before = self.plist.read_bytes()
        (self.state / "fail_bootstrap_n").write_text("21")                           # falha toda a ativação nova (1+20 tentativas); o rollback reativa
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assertEqual((self.home / "app" / "marca-antiga").read_text(), "v1")
        self.assertEqual(self.plist.read_bytes(), before)
        self.assertTrue(self.loaded())
        self.assertFalse(any(p.name.endswith((".new", ".prev")) for p in self.home.iterdir()))

    def residue(self):
        return [p.name for p in self.home.iterdir() if p.name.endswith((".new", ".prev"))]

    def test_delayed_unload_is_awaited_before_files_change_and_bootstrap_succeeds(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "calls").unlink()
        (self.state / "unload_polls").write_text("6")                               # segue carregado por 5 consultas após o bootout
        r = self.install("--flip")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())
        self.assertEqual(self.residue(), [])
        self.assertNotIn("Input/output", r.stderr)
        self.assertEqual([c.split()[0] for c in self.calls() if not c.startswith("print")], ["bootout", "bootstrap"])

    def test_hard_bootout_failure_aborts_with_nothing_changed_and_sanitized_message(self):
        self.assertEqual(self.install().returncode, 0)
        (self.home / "app" / "marca").write_text("v1")
        before = (self.tree(self.home), self.plist.read_bytes())
        (self.state / "bootout_hard_fail").touch()
        (self.state / "calls").unlink()
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(self.loaded())                                              # job anterior intacto
        self.assertEqual((self.tree(self.home), self.plist.read_bytes()), before)
        self.assertEqual((self.home / "app" / "marca").read_text(), "v1")
        self.assertNotIn("bootstrap", [c.split()[0] for c in self.calls()])
        self.assertIn("não descarregou", r.stderr)
        self.assertIn("echoctl restart", r.stderr)
        self.assertNotIn(str(self.t / "home"), r.stderr)
        self.assertIn("~/", r.stderr)                                               # HOME abreviado

    def test_transient_bootstrap_failures_are_retried_within_the_bound(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "fail_bootstrap_n").write_text("4")
        r = self.install("--flip")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())
        self.assertEqual(self.residue(), [])

    def test_persistent_bootstrap_failure_is_bounded_and_rolls_back_with_clear_error(self):
        self.assertEqual(self.install().returncode, 0)
        (self.home / "app" / "marca").write_text("v1")
        before = self.plist.read_bytes()
        (self.state / "fail_bootstrap_n").write_text("30")                          # esgota o prazo da ativação nova
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ativação falhou", r.stderr)
        self.assertIn("Input/output error", r.stderr)
        self.assertNotIn(str(self.home), r.stderr)                                  # caminhos não vazam
        self.assertEqual((self.home / "app" / "marca").read_text(), "v1")
        self.assertEqual(self.plist.read_bytes(), before)
        self.assertEqual(self.residue(), [])

    def test_rollback_reactivation_retries_and_reports_start_hint_if_it_cannot(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "fail_bootstrap_n").write_text("200")                         # nada reativa dentro do prazo
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.loaded())
        self.assertIn("echoctl start", r.stderr)
        self.assertEqual(self.residue(), [])
        self.assertTrue(self.plist.exists())                                        # arquivos anteriores restaurados

    def test_rollback_reactivation_succeeds_after_transient_failures(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "fail_bootstrap_n").write_text("25")                          # 21 tentativas ativação (falha) + 4 no rollback
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(self.loaded(), r.stderr)
        self.assertNotIn("echoctl start", r.stderr)

    def test_tampered_or_missing_driver_is_refused_before_any_change(self):
        (self.ombro / "tur_usb.py").write_bytes(b"# adulterado\n")
        r = self.install()
        self.assertEqual(r.returncode, 1)
        self.assertIn("pinada", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.plist.exists() or (self.home / "app").exists())
        (self.ombro / "tur_usb.py").unlink()
        self.assertEqual(self.install().returncode, 1)
        self.assertEqual(self.calls(), [])

    def test_bad_arguments_and_foreign_plist_are_refused_without_changes(self):
        for extra in (["--channel-id", "bad id; rm -rf"], ["--ombro-src", str(self.t / "nao")], ["--bogus"]):
            args = ["--channel-id", "canal-x", "--ombro-src", str(self.ombro), "--no-pip"]
            for i in range(0, len(extra), 2):
                if extra[i] in args:
                    args[args.index(extra[i]) + 1] = extra[i + 1]
                else:
                    args += extra[i:i + 2]
            self.assertEqual(self.sh("install.sh", *args).returncode, 1, extra)
        self.assertEqual(self.calls(), [])
        self.agents.mkdir()
        self.plist.write_text("<plist>de outro programa</plist>")
        r = self.install()
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.plist.read_text(), "<plist>de outro programa</plist>")
        self.assertEqual(self.calls(), [])

    # ------------------------------------------------------------ desinstalar
    def test_uninstall_boots_out_first_removes_only_echo_artifacts_and_can_repeat(self):
        self.assertEqual(self.install().returncode, 0)
        (self.home / "visual-feedback").mkdir()
        (self.home / "arquivo-do-usuario.txt").write_text("meu")
        (self.agents / "outro.plist").write_text("x")
        (self.state / "calls").unlink()
        r = self.sh("uninstall.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls()[0].split()[0], "bootout")
        self.assertFalse(self.loaded() or self.plist.exists())
        self.assertEqual(self.tree(self.home), ["arquivo-do-usuario.txt"])             # nada além do que é do Echo
        self.assertTrue((self.agents / "outro.plist").exists())
        self.assertEqual(self.sh("uninstall.sh").returncode, 0)                        # segunda vez
        (self.home / "arquivo-do-usuario.txt").unlink()
        self.assertEqual(self.sh("uninstall.sh").returncode, 0)
        self.assertFalse(self.home.exists())

    def test_uninstall_never_removes_a_foreign_plist_or_active_job(self):
        self.agents.mkdir()
        self.plist.write_text("<plist>alheio</plist>")
        self.assertEqual(self.sh("uninstall.sh").returncode, 0)
        self.assertEqual(self.plist.read_text(), "<plist>alheio</plist>")
        self.assertEqual(self.install().returncode, 1)                                 # e o instalador também não o toca
        self.plist.unlink()
        self.assertEqual(self.install().returncode, 0)
        (self.state / "loaded").touch()
        broken = self.t / "stubborn"                                                   # launchctl que não consegue desativar
        broken.write_text("#!/bin/bash\n[ \"$1\" = print ] && exit 0\nexit 1\n")
        broken.chmod(0o755)
        r = self.sh("uninstall.sh", env={**self.env, "ECHO_LAUNCHCTL": str(broken)})
        self.assertEqual(r.returncode, 1)
        self.assertTrue(self.plist.exists() and (self.home / "app").exists())

    # ------------------------------------------------------------ echoctl
    def echoctl(self, *args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "echoctl"), *args], env=self.env, capture_output=True, text=True,
                              timeout=60)

    def test_echoctl_status_start_stop_restart_logs_preserve_capture_root(self):
        r = self.echoctl("status")
        self.assertEqual((r.returncode, "não instalado" in r.stderr), (4, True))
        self.assertEqual(self.install().returncode, 0)
        capture = self.home / "visual-feedback"
        capture.mkdir(exist_ok=True)
        (capture / "marca").write_text("1")
        self.assertEqual(self.echoctl("status").returncode, 0)
        self.assertEqual(self.echoctl("stop").returncode, 0)
        self.assertFalse(self.loaded())
        self.assertEqual(self.echoctl("stop").returncode, 0)                           # idempotente
        r = self.echoctl("status")
        self.assertEqual((r.returncode, "parado" in r.stdout), (3, True))
        self.assertEqual(self.echoctl("start").returncode, 0)
        self.assertTrue(self.loaded())
        self.assertEqual(self.echoctl("start").returncode, 0)                          # já ativo
        self.assertEqual(self.echoctl("restart").returncode, 0)
        self.assertTrue(self.loaded())
        self.assertEqual((capture / "marca").read_text(), "1")
        self.assertEqual(self.echoctl("logs").returncode, 1)                           # ainda sem log
        logs = self.home / "logs"
        (logs / "echo.log").write_text("".join("linha %d\n" % i for i in range(2000)))
        out = self.echoctl("logs", "--lines", "3").stdout.splitlines()
        self.assertEqual(out, ["linha 1997", "linha 1998", "linha 1999"])
        self.assertLessEqual(len(self.echoctl("logs", "--lines", "100000").stdout.splitlines()), 500)
        names = [c.split()[0] for c in self.calls() if not c.startswith("print")]
        self.assertEqual(names.count("bootout"), 2)                                    # stop real e o do restart; o 2º stop não repete

    def test_echoctl_reports_failures_without_pretending(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.echoctl("stop").returncode, 0)
        (self.state / "fail_bootstrap").touch()
        r = self.echoctl("start")
        self.assertEqual((r.returncode, "não foi possível" in r.stderr), (1, True))
        self.assertFalse(self.loaded())

    # ------------------------------------------------------------ escolha do Python (regressão do CP 012 r2b)
    def old_python(self, name="python-antigo"):
        fake = self.t / name
        fake.write_text('#!/bin/bash\ncase "$*" in *print*) echo 3.9;; *) exit 1;; esac\n')
        fake.chmod(0o755)
        return fake

    def offline(self, **extra):
        # pip sem rede: falha rápido DEPOIS da escolha do Python, sem tocar no estado instalado
        return {**self.env, "PIP_NO_INDEX": "1", "PIP_RETRIES": "0", "PIP_DISABLE_PIP_VERSION_CHECK": "1", **extra}

    def install_pip(self, *extra, env):
        return self.sh("install.sh", "--channel-id", "canal-x", "--ombro-src", str(self.ombro), *extra, env=env)

    def assert_untouched(self):
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.plist.exists() or (self.home / "app").exists() or (self.home / "venv").exists())

    @unittest.skipUnless(sys.version_info >= (3, 11), "precisa de um Python >= 3.11 para o ensaio")
    def test_default_selection_skips_old_pythons_and_picks_a_compatible_one(self):
        env = self.offline(ECHO_PYTHON_CANDIDATES="%s /usr/bin/python3 %s" % (self.old_python(), sys.executable))
        r = self.install_pip(env=env)
        self.assertIn("usando Python %s" % sys.executable, r.stdout)
        self.assertEqual(r.returncode, 1)                                            # parou no pip offline, depois da escolha
        self.assertIn("dependências pinadas", r.stderr)
        self.assert_untouched()

    @unittest.skipUnless(sys.version_info >= (3, 11), "precisa de um Python >= 3.11 para o ensaio")
    def test_explicit_python_overrides_discovery(self):
        env = self.offline(ECHO_PYTHON_CANDIDATES=str(self.old_python()))
        r = self.install_pip("--python", sys.executable, env=env)
        self.assertIn("usando Python %s" % sys.executable, r.stdout)
        self.assertNotIn("nenhum Python", r.stderr)

    def test_no_compatible_python_fails_early_with_actionable_message(self):
        env = self.offline(ECHO_PYTHON_CANDIDATES="%s /usr/bin/python3" % self.old_python())
        r = self.install_pip(env=env)
        self.assertEqual(r.returncode, 1)
        for hint in ("nenhum Python >= 3.11", "Pillow 13.0.0", "brew install python", "--python", "Nada foi alterado"):
            self.assertIn(hint, r.stderr)
        self.assert_untouched()
        self.assertFalse((self.home / "venv.new").exists())

    def test_explicit_old_python_is_refused_early_unless_no_pip_fixture(self):
        old = self.old_python()
        r = self.install_pip("--python", str(old), env=self.offline())
        self.assertEqual(r.returncode, 1)
        self.assertIn("3.9", r.stderr)
        self.assertIn(">= 3.11", r.stderr)
        self.assert_untouched()
        r = self.install_pip("--python", "/usr/bin/python3", env=self.offline())
        self.assertEqual(r.returncode, 1)
        self.assertIn(">= 3.11", r.stderr)
        self.assert_untouched()

    def test_pins_are_untouched_and_prerequisite_documented(self):
        lines = [ln for ln in (ROOT / "requirements-demo.txt").read_text().splitlines() if ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 6)
        self.assertTrue(all("==" in ln and "--hash=sha256:" in ln for ln in lines))
        self.assertIn("pillow==13.0.0", "\n".join(lines))
        self.assertIn("--require-hashes", (ROOT / "install.sh").read_text())
        readme = (ROOT / "README.md").read_text()
        self.assertIn("Python >= 3.11", readme)
        self.assertIn("/usr/bin/python3", readme)

    def test_label_and_nominal_supervision_contract(self):
        import echo_runtime as rt
        ns = {}
        exec(compile((ROOT / "echoctl").read_text(), "echoctl", "exec"), ns)
        self.assertEqual(ns["LABEL"], rt.LABEL)
        self.assertEqual(self.install().returncode, 0)
        data = plistlib.loads(self.plist.read_bytes())
        relaunch = lambda code: code != 0 if data["KeepAlive"] == {"SuccessfulExit": False} else True  # noqa: E731
        self.assertTrue(relaunch(2) and relaunch(6) and relaunch(-9))                  # saída inesperada: relança
        self.assertFalse(relaunch(0))                                                  # SIGTERM tratado (0): não relança
        self.assertGreaterEqual(data["ThrottleInterval"], 10)                          # intervalo mínimo nominal entre lançamentos


if __name__ == "__main__":
    unittest.main()
