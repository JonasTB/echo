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
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OMBRO = Path(os.environ["ECHO_OMBRO_SRC"]) if os.environ.get("ECHO_OMBRO_SRC") else Path("/nonexistent/ombro-src")   # ECHO_OMBRO_SRC: checkout limpo do Ombro f48d6a44; sem ele, os testes que o exigem são pulados
DRIVER = ("tur_usb.py", "usb_direto.py", "logging_config.py")
FAKE = r'''#!/bin/bash
S="$FAKE_STATE"; echo "$*" >> "$S/calls"
dec() { n=$(cat "$1"); n=$((n-1)); if [ "$n" -le 0 ]; then rm -f "$1"; return 1; fi; echo "$n" > "$1"; return 0; }
case "$1" in
  print) if [ -e "$S/unloading" ]; then dec "$S/unloading" || rm -f "$S/loaded"; fi
         [ -e "$S/loaded" ] || exit 113
         # "crash" guarda um trecho do plist cujo processo não se sustenta; "flap" troca o pid a cada consulta
         if [ -e "$S/crash" ] && grep -q -- "$(cat "$S/crash")" "$S/loaded"; then echo "	state = spawn scheduled"; exit 0; fi
         if [ -e "$S/crash_n" ] && dec "$S/crash_n"; then echo "	state = spawn scheduled"; exit 0; fi
         pid=100; if [ -e "$S/flap" ] && grep -q -- "$(cat "$S/flap")" "$S/loaded"; then echo x >> "$S/pids"; pid=$((100 + $(wc -l < "$S/pids"))); fi
         printf '\tstate = running\n\tpid = %s\n' "$pid"; exit 0 ;;
  bootstrap) if [ -e "$S/kill_on_bootstrap" ]; then rm "$S/kill_on_bootstrap"; kill -TERM "$(cat "$S/installer_pid")"; exit 5; fi
             [ -e "$S/unloading" ] && { echo "Bootstrap failed: 5: Input/output error $3" >&2; exit 5; }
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
                    "ECHO_ACTIVATION_TIMEOUT_S": "1", "ECHO_ACTIVATION_POLL_S": "0.05",
                    "ECHO_ACTIVATION_SETTLE_S": "0.1"}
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
        for private in ("ombro-screen", str(ROOT)):         # sem dependência do checkout nem do Ombro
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

    def test_installed_tree_carries_the_echo_working_variant(self):
        self.assertEqual(self.install().returncode, 0)
        shipped = self.home / "app" / "anim-echo" / "trabalhando.json"
        self.assertEqual(shipped.read_bytes(), (ROOT / "anim-echo" / "trabalhando.json").read_bytes())
        r = subprocess.run([sys.executable, "-B", "-c", "import echo_mascots as m; print(m.OVERLAY)"],
                           cwd=str(self.home / "app"), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.strip(), str(self.home / "app" / "anim-echo"), r.stderr)
        self.assertEqual(self.sh("uninstall.sh").returncode, 0)
        self.assertFalse((self.home / "app").exists())

    def test_installed_tree_carries_the_echo_doze_variant(self):
        self.assertEqual(self.install().returncode, 0)
        shipped = self.home / "app" / "anim-echo" / "ocioso.json"
        self.assertEqual(shipped.read_bytes(), (ROOT / "anim-echo" / "ocioso.json").read_bytes())

    def test_missing_working_variant_aborts_without_touching_the_installed_version(self):
        plist = self.installed_v1()
        src = self.t / "sem variante"
        shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns("__pycache__", ".*", "anim-echo"))
        r = subprocess.run(["/bin/bash", str(src / "install.sh"), "--channel-id", "canal-x", "--ombro-src", str(self.ombro),
                            "--python", "/usr/bin/python3", "--no-pip"], env=self.env, capture_output=True, text=True, timeout=180)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("anim-echo/trabalhando.json", r.stderr)
        self.assert_v1_active(plist)
        self.assertEqual([c for c in self.calls() if c.startswith(("bootout", "bootstrap"))], [])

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

    # ------------------------------------------------------------ CP 016: caminhos, transição e restauração
    def python_link(self, *parts):
        link = self.t.joinpath(*parts)
        link.parent.mkdir(parents=True, exist_ok=True)
        link.write_text('#!/bin/bash\nexec "%s" "$@"\n' % sys.executable)
        link.chmod(0o755)
        return link

    @unittest.skipUnless(sys.version_info >= (3, 11), "precisa de um Python >= 3.11 para o ensaio")
    def test_python_selection_with_and_without_spaces(self):
        for parts in (("py dir com  espacos", "python3"), ("pydir", "python3")):
            link = str(self.python_link(*parts))
            for env, extra in ((self.offline(ECHO_PYTHON_CANDIDATES=link), ()), (self.offline(), ("--python", link)),
                               (self.offline(PATH=str(Path(link).parent) + ":/usr/bin:/bin"), ())):
                if not extra and "ECHO_PYTHON_CANDIDATES" not in env and any(os.access(p, os.X_OK) for p in (
                        "/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                        "/Library/Frameworks/Python.framework/Versions/Current/bin/python3")):
                    continue                                                        # um Python do sistema vem antes do PATH
                r = self.install_pip(*extra, env=env)
                self.assertIn("usando Python %s\n" % link, r.stdout, r.stderr)
                self.assert_untouched()

    def test_install_and_update_from_paths_without_spaces(self):
        base = self.t / "plain"
        src = base / "src"
        shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns("__pycache__", ".*"))
        self.home, self.agents = base / "Echo", base / "LaunchAgents"
        self.plist = self.agents / "local.echo.runtime.plist"
        self.env.update(ECHO_HOME=str(self.home), ECHO_LAUNCH_AGENTS=str(self.agents))
        for source in (src, src):
            r = subprocess.run(["/bin/bash", str(source / "install.sh"), "--channel-id", "canal-x", "--ombro-src", str(self.ombro),
                                "--python", "/usr/bin/python3", "--no-pip"], env=self.env, capture_output=True, text=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())
        self.assertEqual(self.residue(), [])

    def test_install_from_checkout_with_spaces(self):
        src = self.t / "meu checkout  do Echo"
        shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns("__pycache__", ".*"))
        r = subprocess.run(["/bin/bash", str(src / "install.sh"), "--channel-id", "canal-x", "--ombro-src", str(self.ombro),
                            "--python", "/usr/bin/python3", "--no-pip"], env=self.env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())

    def installed_v1(self):
        self.assertEqual(self.install().returncode, 0)
        (self.home / "app" / "marca").write_text("v1")
        (self.home / "venv" / "marca").write_text("v1")
        (self.home / "visual-feedback").mkdir()
        (self.home / "visual-feedback" / "marca").write_text("config")
        (self.state / "calls").unlink()
        return self.plist.read_bytes()

    def assert_v1_active(self, plist):
        self.assertTrue(self.loaded())
        self.assertEqual((self.state / "loaded").read_bytes(), plist)                  # o job ativo é o anterior
        self.assertEqual(self.plist.read_bytes(), plist)
        for part in ("app", "venv"):
            self.assertEqual((self.home / part / "marca").read_text(), "v1")
        self.assertEqual((self.home / "visual-feedback" / "marca").read_text(), "config")
        self.assertEqual(self.residue(), [])
        self.assertEqual([p.name for p in self.agents.iterdir()], [self.plist.name])

    def test_update_that_loads_but_does_not_run_is_rolled_back(self):
        before = self.installed_v1()
        (self.state / "crash").write_text("--flip")
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assertIn("não ficou em execução", r.stderr)
        self.assertNotIn("echoctl start", r.stderr)
        self.assert_v1_active(before)

    def test_update_that_keeps_restarting_is_rolled_back(self):
        before = self.installed_v1()
        (self.state / "flap").write_text("--flip")
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assertIn("não permaneceu em execução", r.stderr)
        self.assert_v1_active(before)

    def test_command_error_in_the_middle_of_the_swap_restores_and_reactivates(self):
        before = self.installed_v1()
        self.agents.chmod(0o500)                                                       # a troca do plist falha (set -e)
        self.addCleanup(self.agents.chmod, 0o700)
        r = self.install("--flip")
        self.assertNotEqual(r.returncode, 0)
        self.assert_v1_active(before)

    def test_signal_during_activation_restores_and_reactivates(self):
        before = self.installed_v1()
        (self.state / "kill_on_bootstrap").touch()
        proc = subprocess.Popen(["/bin/bash", str(ROOT / "install.sh"), "--channel-id", "canal-x", "--ombro-src", str(self.ombro),
                                 "--python", "/usr/bin/python3", "--no-pip", "--flip"], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        (self.state / "installer_pid").write_text(str(proc.pid))
        _, err = proc.communicate(timeout=180)
        self.assertEqual(proc.returncode, 143, err)
        self.assert_v1_active(before)

    def test_leftover_previous_copy_from_a_killed_run_is_not_deleted(self):
        before = self.installed_v1()
        (self.home / "app").rename(self.home / "app.prev")
        (self.home / "venv").rename(self.home / "venv.prev")
        (self.state / "crash").write_text("--flip")
        r = self.install("--flip")
        self.assertEqual(r.returncode, 1)
        self.assert_v1_active(before)

    def test_update_preserves_the_four_provider_arguments_without_duplicate_job(self):
        self.installed_v1()
        self.assertEqual(self.install().returncode, 0)
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        for flag in ("--grok-bin", "--agy-bin", "--codex-bin", "--opencode-go", "--capture"):
            self.assertEqual(args.count(flag), 1, flag)
        self.assertEqual([c.split()[0] for c in self.calls() if not c.startswith("print")], ["bootout", "bootstrap"])
        self.assertEqual((self.home / "visual-feedback" / "marca").read_text(), "config")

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

    # ------------------------------------------------------------ CP 016: echoctl e uninstall.sh
    def verbs(self):
        return [c.split()[0] for c in self.calls() if not c.startswith("print")]

    def stopped(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.echoctl("stop").returncode, 0)
        (self.state / "calls").unlink()

    def test_echoctl_start_retries_transient_bootstrap_failures(self):
        self.stopped()
        (self.state / "fail_bootstrap_n").write_text("4")
        r = self.echoctl("start")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())
        self.assertEqual(self.verbs(), ["bootstrap"] * 5)                               # 4 recusas e 1 aceite

    def test_echoctl_start_gives_up_on_permanent_bootstrap_failure_within_the_bound(self):
        self.stopped()
        (self.state / "fail_bootstrap").touch()
        r = self.echoctl("start")
        self.assertEqual(r.returncode, 1)
        self.assertIn("código 5", r.stderr)
        self.assertNotIn("Echo ativo", r.stdout)
        self.assertGreater(len(self.verbs()), 1)
        self.assertFalse(self.loaded())

    def test_echoctl_start_waits_for_a_process_that_recovers(self):
        self.stopped()
        (self.state / "crash_n").write_text("5")
        r = self.echoctl("start")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.verbs(), ["bootstrap"])

    def test_echoctl_reports_a_process_that_never_stays_up_without_duplicating_the_job(self):
        for flag in ("crash", "flap"):
            with self.subTest(flag):
                self.stopped()
                (self.state / flag).write_text("echo_runtime")
                for _ in range(2):                                                     # 2ª vez: job já registrado
                    r = self.echoctl("start")
                    self.assertEqual(r.returncode, 1)
                    self.assertIn("não ficou em execução", r.stderr)
                    self.assertNotIn("Echo ativo", r.stdout)
                self.assertEqual(self.verbs(), ["bootstrap"])
                (self.state / flag).unlink()

    def test_echoctl_start_on_a_running_job_does_not_bootstrap_again(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "calls").unlink()
        self.assertEqual(self.echoctl("start").returncode, 0)
        self.assertEqual(self.verbs(), [])

    def test_echoctl_restart_awaits_a_delayed_unload(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "calls").unlink()
        (self.state / "unload_polls").write_text("6")
        r = self.echoctl("restart")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.loaded())
        self.assertEqual(self.verbs(), ["bootout", "bootstrap"])

    def test_echoctl_stop_and_restart_report_an_unload_timeout(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "unload_polls").write_text("1000")
        for cmd in ("stop", "restart"):
            (self.state / "calls").unlink()
            r = self.echoctl(cmd)
            self.assertEqual(r.returncode, 1, cmd)
            self.assertIn("não parou", r.stderr)
            self.assertEqual(self.verbs(), ["bootout"])                                # nunca bootstrap sobre job presente

    def test_uninstall_awaits_a_delayed_unload_before_removing(self):
        self.assertEqual(self.install().returncode, 0)
        (self.state / "unload_polls").write_text("6")
        r = self.sh("uninstall.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.loaded() or self.plist.exists() or (self.home / "app").exists())

    def test_uninstall_unload_timeout_removes_nothing(self):
        self.assertEqual(self.install().returncode, 0)
        before = (self.tree(self.home), self.plist.read_bytes())
        (self.state / "unload_polls").write_text("1000")
        r = self.sh("uninstall.sh")
        self.assertEqual(r.returncode, 1)
        self.assertIn("nada foi removido", r.stderr)
        self.assertEqual((self.tree(self.home), self.plist.read_bytes()), before)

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
        env = self.offline(ECHO_PYTHON_CANDIDATES="%s\n/usr/bin/python3\n%s" % (self.old_python(), sys.executable))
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
        env = self.offline(ECHO_PYTHON_CANDIDATES="%s\n/usr/bin/python3" % self.old_python())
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
        install_doc = (ROOT / "docs" / "install.md").read_text()      # v1.0.0 public docs: prerequisite text moved here
        self.assertIn("Python 3.11 or newer", readme)
        self.assertIn("Python 3.11 or newer", install_doc)
        self.assertIn("/usr/bin/python3", install_doc)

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


class StatusVerbose(unittest.TestCase):
    """CP 026-A1: `echoctl status --verbose`. launchctl FALSO e echo.log sintético; o echoctl é o real, em processo próprio."""
    STAMP = "2020-01-02T03:04:05-0300 "
    CANARY = "sk-CANARIO-7f3a /Users/canario/segredo conversa-privada"
    PLAIN = {"não instalado": (4, "", "echoctl: Echo não instalado.\n"), "parado": (3, "Echo instalado, parado.\n", ""),
             "ativo": (0, "Echo ativo.\n", ""),
             "aguardando": (0, "Echo carregado, aguardando o launchd iniciar o processo.\n", "")}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="echo-status-")
        self.addCleanup(tmp.cleanup)
        self.t = Path(os.path.realpath(tmp.name))
        self.log = self.t / "home" / "logs" / "echo.log"
        self.log.parent.mkdir(parents=True)
        self.log.parent.chmod(0o700)
        self.agents = self.t / "agents"
        self.agents.mkdir()
        self.fake = self.t / "launchctl"
        self.scenario("ativo")

    def scenario(self, name, code=None, text=None):
        plist = self.agents / "local.echo.runtime.plist"
        plist.unlink(missing_ok=True)
        if name != "não instalado":
            plist.write_text("<plist>%s</plist>" % self.CANARY)
        rc, body = {"parado": (113, "Could not find service"), "aguardando": (0, "\tstate = spawn scheduled"),
                    "ativo": (0, "\tstate = running\n\tpid = 4242")}.get(name, (64, ""))
        (self.t / "answer").write_text("%s\n\tprogram = %s\n" % (body if text is None else text, self.CANARY))
        self.fake.write_text("#!/bin/sh\necho \"$*\" >> '%s/calls'\ncat '%s/answer'\necho '%s' >&2\nexit %d\n"
                             % (self.t, self.t, self.CANARY, rc if code is None else code))
        self.fake.chmod(0o755)

    def status(self, *args):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.t), "ECHO_HOME": str(self.t / "home"), "ECHO_GUI_UID": "501",
               "ECHO_LAUNCH_AGENTS": str(self.agents), "ECHO_LAUNCHCTL": str(self.fake), "PYTHONIOENCODING": "utf-8"}
        r = subprocess.run([sys.executable, "-B", str(ROOT / "echoctl"), *(args or ("status", "--verbose"))], env=env,
                           capture_output=True, timeout=60)
        return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8")

    def put(self, *events, stamp=STAMP):
        self.log.write_text("".join("%s%s\n" % (stamp, e) for e in events), encoding="utf-8")

    def facts(self, out):
        return [ln.split(": ", 1)[1] for ln in out.split("Serviço agora:\n")[1].split("\n\n")[0].splitlines()]

    def events(self, out):
        """Provedor -> último evento mostrado; confere de passagem que o estado atual nunca é afirmado."""
        rows = out.split("estado atual):\n")[1].splitlines()
        self.assertEqual([r.strip() for r in rows[::3]], ["Grok", "Antigravity", "Codex", "OpenCode Go"])
        self.assertEqual(rows[2::3], ["    estado atual: sem informação"] * 4)
        return {n.strip(): e.split("registrado: ", 1)[1] for n, e in zip(rows[::3], rows[1::3])}

    NOTHING = dict.fromkeys(("Grok", "Antigravity", "Codex", "OpenCode Go"), "sem informação")

    def test_plain_output_and_codes_are_exact_and_verbose_only_appends(self):
        self.put("consumo Grok: disponível")
        for name, plain in self.PLAIN.items():
            with self.subTest(name):
                self.scenario(name)
                self.assertEqual(self.status("status"), plain)
                (self.t / "calls").unlink(missing_ok=True)
                rc, out, err = self.status()
                self.assertEqual((rc, out[:len(plain[1])], err), plain)
                self.assertTrue(out[len(plain[1]):].startswith("\nServiço agora:\n"))
                calls = (self.t / "calls").read_text().splitlines() if (self.t / "calls").exists() else []
                self.assertEqual(calls, [] if name == "não instalado" else ["print gui/501/local.echo.runtime"])

    def test_verbose_exists_only_in_status(self):
        for cmd in ("start", "stop", "restart", "logs", "screenshot", "capture"):
            with self.subTest(cmd):
                rc, out, err = self.status(cmd, "--verbose")
                self.assertEqual((rc, out, "unrecognized arguments" in err), (2, "", True))
        self.assertFalse((self.t / "calls").exists())

    def test_service_facts_need_proof(self):
        unknown = "sem informação"
        for name, code, text, want in (
                ("ativo", None, None, ["encontrado", "encontrado", "em execução"]),
                ("aguardando", None, None, ["encontrado", "encontrado", unknown]),
                ("ativo", None, "\tstate = running", ["encontrado", "encontrado", unknown]),              # sem pid
                ("ativo", None, "\targ = state = running\n\tpid = 1", ["encontrado", "encontrado", unknown]),
                ("parado", None, None, ["encontrado", "não encontrado", unknown]),
                ("ativo", 1, None, ["encontrado", unknown, unknown]),                                    # o launchctl falhou
                ("não instalado", None, None, ["ausente ou recusado", unknown, unknown])):
            with self.subTest(name=name, code=code, text=text):
                self.scenario(name, code, text)
                self.assertEqual(self.facts(self.status()[1]), want + ["ausente"])

    def test_every_event_the_collectors_write_has_a_fixed_label(self):
        import echo_agy_usage as ea
        import echo_codex_usage as ecx
        import echo_grok_usage as eg
        import echo_opencode_usage as eoc
        import echo_runtime as er
        ctl = types.ModuleType("echoctl_status")
        exec(compile((ROOT / "echoctl").read_text(encoding="utf-8"), "echoctl", "exec"), ctl.__dict__)
        base = {eg.NOTE_OK, eg.NOTE_FAILED, eg.NOTE_TIMEOUT, eg.NOTE_INVALID}
        cli = base | {eg.NOTE_MISSING}                                             # o OpenCode Go nunca grava NOTE_MISSING
        notes = {"consumo Grok: ": cli | {eg.NOTE_NO_PLAN}, ea.AgyUsage.LABEL: cli | {ea.NOTE_NO_DATA},
                 ecx.CodexUsage.LABEL: cli | {ecx.NOTE_NO_DATA},
                 eoc.OpenCodeUsage.LABEL: base | {eoc.NOTE_NO_KEY, eoc.NOTE_DENIED, eoc.NOTE_NO_PLAN}}
        self.assertEqual({"consumo %s: " % n: set(e) for n, e in ctl.PROVIDER_EVENTS.items()}, notes)
        for prefix, known in notes.items():
            name = prefix[len("consumo "):-2]
            for note in known:
                self.assertEqual(ctl.last_events([self.STAMP + prefix + note]), {name: ctl.PROVIDER_EVENTS[name][note]})
        log = er.Log(self.log)                                                     # o formato vem do gravador real
        log.line(eoc.OpenCodeUsage.LABEL + eoc.NOTE_NO_KEY)
        log.line(eoc.OpenCodeUsage.LABEL + eg.NOTE_MISSING)                         # sem origem no coletor: não substitui o evento real
        self.assertEqual(self.events(self.status()[1]), {**self.NOTHING, "OpenCode Go": "integração desligada: sem chave no Porta-chaves"})
        eoc.OpenCodeUsage(log=log.line, security=str(self.t / "ausente")).poll(threading.Event())     # coletor real, executável ausente
        self.assertEqual(self.events(self.status()[1]), {**self.NOTHING, "OpenCode Go": "falha: consulta não concluída"})

    def test_last_event_per_provider_is_history_without_time_or_current_state(self):
        self.put("consumo Grok: indisponível (tempo esgotado)", "consumo Codex: disponível", "consumo Grok: disponível",
                 "consumo Codex: indisponível (sem franquia válida)", "consumo OpenCode Go: desligado (sem chave no Porta-chaves)",
                 "consumo OpenCode Go: disponível", "tela assumida")
        for name in ("ativo", "parado"):
            self.scenario(name)
            out = self.status()[1]
            self.assertEqual(self.events(out), {
                "Grok": "recuperação: consulta bem-sucedida depois de uma falha registrada", "Antigravity": "sem informação",
                "Codex": "falha: resposta sem franquia válida", "OpenCode Go": "consulta bem-sucedida"})
            self.assertNotRegex(out, r"[0-9]")                                      # nem horário, nem pid, nem percentual

    def test_unknown_malformed_and_private_lines_are_ignored_and_never_shown(self):
        good = "consumo Grok: disponível"
        self.put("consumo Grok: indisponível (%s)" % self.CANARY, good + " " + self.CANARY, self.CANARY + " " + good,
                 "consumo Claude: disponível", "consumo Codex: indisponível (sem dados de plano)", "consumo Grok: ", "consumo Grok: disponíve",
                 "erro da fonte: " + self.CANARY, "recusado: " + self.STAMP + good)            # evento inteiro dentro de outra linha
        with self.log.open("ab") as f:
            f.write((good + "\n2020-13-02T03:04:05-0300 " + good + "\n ontem " + good + "\n").encode())
            f.write(b"\xff\xfe\x00\x1b[31m " + good.encode() + b"\n" + (self.STAMP + good).encode()[:-1])
        (self.log.parent / "launchd.err").write_text(self.STAMP + good + "\n" + self.CANARY + "\n", encoding="utf-8")
        (self.log.parent / "echo.log.1").write_text(self.STAMP + good + "\n", encoding="utf-8")
        for name, plain in self.PLAIN.items():
            with self.subTest(name):
                self.scenario(name)
                rc, out, err = self.status()
                self.assertEqual((rc, err, self.events(out)), (plain[0], plain[2], self.NOTHING))
                for private in self.CANARY.split() + ["4242", "501", "local.echo", "\x1b", str(self.t)]:
                    self.assertNotIn(private, out + err)

    def test_degraded_log_keeps_the_exit_code_and_says_so(self):
        target = self.t / "alheio"
        target.write_text(self.STAMP + "consumo Grok: disponível\n", encoding="utf-8")
        for label, make in (("ausente", lambda: None), ("vazio", self.log.touch), ("inacessível", self.log.mkdir),
                            ("inacessível", lambda: self.log.symlink_to(target)), ("inacessível", lambda: os.mkfifo(self.log)),
                            ("inacessível", lambda: (self.put("consumo Grok: disponível"), self.log.chmod(0)))):
            make()
            for name, plain in self.PLAIN.items():
                with self.subTest(label, name=name):
                    self.scenario(name)
                    rc, out, err = self.status()
                    self.assertEqual((rc, err, self.facts(out)[3], self.events(out)), (plain[0], plain[2], label, self.NOTHING))
            if self.log.is_dir():
                self.log.rmdir()
            else:
                self.log.unlink(missing_ok=True)

    def test_only_the_bounded_tail_of_the_current_log_counts_and_nothing_is_written(self):
        first, filler = "consumo Grok: disponível", "tela assumida"
        for extra, want in ((499, "consulta bem-sucedida"), (500, "sem informação")):       # 500 linhas no máximo
            self.put(first, *[filler] * extra)
            self.assertEqual(self.events(self.status()[1])["Grok"], want)
        line = (self.STAMP + first + "\n").encode()
        for pad, want in ((64 * 1024 - len(line), "consulta bem-sucedida"), (64 * 1024 - len(line) + 1, "sem informação")):
            self.log.write_bytes(b"lixo\n" + line + b"x" * (pad - 1) + b"\n")               # 64 KiB: a linha cortada não conta
            self.assertEqual(self.events(self.status()[1])["Grok"], want)
        before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in (self.t / "home").rglob("*")}
        self.status()
        self.assertEqual({p: (p.stat().st_mtime_ns, p.stat().st_size) for p in (self.t / "home").rglob("*")}, before)


if __name__ == "__main__":
    unittest.main()
