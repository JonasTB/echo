"""Testes SINTÉTICOS da demo (prévia PNG e tela USB): sem USB, sem banco real, sem rede."""
import ast
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import echo_demo as ed  # noqa: E402
import echo_draw as dr  # noqa: E402
import echo_observer as eo  # noqa: E402
import echo_openbot as odb  # noqa: E402
import echo_screen as sc  # noqa: E402
import echo_view as ev  # noqa: E402
import test_echo_observer as t  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

OMBRO = Path(os.environ["ECHO_OMBRO_SRC"]) if os.environ.get("ECHO_OMBRO_SRC") else Path("/nonexistent/ombro-src")   # ECHO_OMBRO_SRC: checkout limpo do Ombro f48d6a44; sem ele, os testes que o exigem são pulados


class Texts:
    """Captura os textos desenhados, para conferir o conteúdo sem OCR."""

    def __enter__(self):
        self.seen = []
        real = ImageDraw.ImageDraw.text

        def spy(draw, xy, text, *a, **kw):
            self.seen.append(text)
            return real(draw, xy, text, *a, **kw)
        self._patch = mock.patch.object(ImageDraw.ImageDraw, "text", spy)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()


class Preview(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-demo-")
        self.d = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_preview_png_is_1280x720_without_usb_or_sqlite(self):
        png = self.d / "p.png"
        out = io.StringIO()
        with mock.patch.object(odb, "_read_openbot", side_effect=AssertionError("SQLite")), \
                mock.patch.object(sc, "load_ombro", side_effect=AssertionError("USB")):
            self.assertEqual(ed.main(["--preview", str(png)], out=out), 0)
        img = Image.open(png)
        self.assertEqual(img.size, (1280, 720))
        colours = {c for _, c in img.convert("RGB").getcolors(1 << 20)}
        self.assertIn(ed.GOLD, colours)       # líder destacado
        self.assertIn(ed.GREEN, colours)      # WORKING
        self.assertIn(ed.GRAY, colours)       # UNKNOWN

    def test_content_leader_homonyms_states_and_no_ids(self):
        with Texts() as seen:
            ed.render_view(ed.fixture_view())
        texts = seen.seen
        self.assertIn("LÍDER", texts)
        self.assertTrue(any("Maestro · homônimo 1/2" in x for x in texts))
        self.assertTrue(any("Maestro · homônimo 2/2" in x for x in texts))
        self.assertIn("WORKING", texts)
        self.assertIn("UNKNOWN", texts)
        self.assertNotIn("IDLE", texts)
        self.assertFalse(any(x in ("m1", "m2", "m3") for x in texts))

    def test_unavailable_frame_hides_old_states_and_never_says_idle(self):
        png = self.d / "u.png"
        with Texts() as seen:
            self.assertEqual(ed.main(["--preview", str(png), "--unavailable"], out=io.StringIO()), 0)
        self.assertTrue(any("FONTE INDISPONÍVEL" in x for x in seen.seen))
        self.assertNotIn("WORKING", seen.seen)
        self.assertNotIn("UNKNOWN", seen.seen)
        self.assertNotIn("IDLE", seen.seen)
        self.assertIn("—", seen.seen)
        self.assertNotEqual(ed.view_key(ed.fixture_view()), ed.view_key(ed.fixture_view("unavailable")))

    def test_many_members_still_render_and_long_names_are_clipped(self):
        members = [("a%d" % i, "Nome " + "x" * 200 if i == 0 else "N%d" % i) for i in range(64)]
        img = ed.render_view(ed.build_view("C" * 300, "a0", members, {"a1": "codex"}))
        self.assertEqual(img.size, (1280, 720))
        crowd = [("h%d" % i, "Maestro") for i in range(30)]          # colunas estreitas: a marca (i/n) continua visível
        with Texts() as seen:
            ed.render_view(ed.build_view("C", None, crowd, {}))
        self.assertTrue(any(x.endswith(" (30/30)") for x in seen.seen))

    def test_orientation_follows_ombro_convention(self):
        img = Image.new("RGB", (1280, 720), (0, 0, 0))
        img.putpixel((0, 0), (255, 0, 0))
        native = ed.to_native(img)
        self.assertEqual(native.size, (720, 1280))
        self.assertEqual(native.getpixel((719, 0)), (255, 0, 0))     # ROTATE_270: canto sup. esq. -> sup. dir.
        flipped = ed.to_native(img, flip=True)
        self.assertEqual(flipped.size, (720, 1280))
        self.assertEqual(flipped.getpixel((0, 1279)), (255, 0, 0))   # ROTATE_90

    def test_preview_arguments_are_validated(self):
        png = self.d / "x.png"
        png.write_bytes(b"")
        for args in (["--preview", str(png)], ["--preview", str(self.d / "a.txt")],
                     ["--preview", str(self.d / "n.png"), "--channel-id", "x"], ["--usb"], ["--unavailable", "--usb"],
                     ["--preview", str(self.d / "n.png"), "--usb"]):
            with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
                ed.main(args, out=io.StringIO())
            self.assertEqual(e.exception.code, 2, args)
        self.assertEqual(png.read_bytes(), b"")                      # nunca sobrescreve


FAKE_FILES = {
    "logging_config.py": "X = 1\n",
    "usb_direto.py": "import logging_config\nY = logging_config.X\n",
    "tur_usb.py": ("import usb_direto\n"
                   "def procurar(): return []\ndef problema(): return None\n"
                   "def problema_nos_descritores(dev): return None\nclass TransporteUsb: pass\nclass TelaTurUsb: pass\n"),
}


class Loader(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-ombro-")
        self.d = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        for name, text in FAKE_FILES.items():
            (self.d / name).write_text(text)
        self.pins = {n: hashlib.sha256(s.encode()).hexdigest() for n, s in FAKE_FILES.items()}
        self.addCleanup(lambda: [sys.modules.pop(m, None) for m in ("logging_config", "usb_direto", "tur_usb")])

    def test_loads_pinned_bytes_without_sys_path_or_pycache(self):
        before = list(sys.path)
        ns = sc.load_ombro(self.d, self.pins)
        self.assertEqual(sys.path, before)
        self.assertEqual(ns.procurar(), [])
        self.assertEqual([p.name for p in self.d.iterdir() if p.name == "__pycache__"], [])

    def test_hash_mismatch_missing_and_symlink_are_refused_before_executing_anything(self):
        (self.d / "usb_direto.py").write_text("raise SystemExit('executou')\n")
        with self.assertRaises(ed.Refused):
            sc.load_ombro(self.d, self.pins)
        (self.d / "usb_direto.py").unlink()
        with self.assertRaises(ed.Refused):
            sc.load_ombro(self.d, self.pins)
        real = self.d / "real.py"
        real.write_text(FAKE_FILES["usb_direto.py"])
        os.symlink(real, self.d / "usb_direto.py")
        with self.assertRaises(ed.Refused):
            sc.load_ombro(self.d, self.pins)

    @unittest.skipUnless((OMBRO / "tur_usb.py").is_file(), "referência do Ombro ausente")
    def test_real_pinned_ombro_reference_imports_and_exposes_the_four_pieces_without_touching_usb(self):
        self.addCleanup(lambda: [sys.modules.pop(m, None) for m in ("logging_config", "usb_direto", "tur_usb")])
        before = {m for m in ("numpy", "psutil", "mascotinhos") if m in sys.modules}   # outros testes podem já ter importado
        with mock.patch.dict(os.environ, {"OMBRO_SEM_USB": "1"}):
            try:
                ns = sc.load_ombro(OMBRO)
            except ed.Refused as e:
                self.skipTest(str(e))           # outra referência no disco: o pino é que manda
            self.assertEqual(ns.procurar(), [])  # trava do Ombro: nada é enumerado
        for name in ("procurar", "problema_nos_descritores", "TransporteUsb", "TelaTurUsb"):
            self.assertTrue(callable(getattr(ns, name)))
        self.assertEqual({m for m in ("numpy", "psutil", "mascotinhos") if m in sys.modules}, before)   # o carregador não importa nada disso


class FakeTela:
    instances = []

    def __init__(self, transport, fail_open=False, fail_send_at=None):
        self.transport, self.aberta, self.closed, self.frames, self.fail_open, self.fail_send_at = transport, False, 0, [], fail_open, fail_send_at
        FakeTela.instances.append(self)

    def abrir(self):
        if self.fail_open:
            raise OSError("ocupada")
        self.aberta = True

    def enviar_imagem(self, img):
        assert img.size == (720, 1280)
        if self.fail_send_at is not None and len(self.frames) == self.fail_send_at:
            raise OSError("desconectada")
        self.frames.append(hashlib.sha256(img.tobytes()).hexdigest())
        return 1

    def fechar(self):
        self.aberta = False
        self.closed += 1


def fake_ombro(devs=(1,), ok=None, **tela_kw):
    ok = ok or (lambda d: True)
    calls = {"procurar": 0}

    def procurar():
        calls["procurar"] += 1
        return list(devs)
    ns = types.SimpleNamespace(problema=lambda: None, procurar=procurar,
                               problema_nos_descritores=lambda d: None if ok(d) else "diferente",
                               TransporteUsb=lambda dev: ("transporte", dev),
                               TelaTurUsb=lambda tr: FakeTela(tr, **tela_kw), calls=calls)
    return ns


class Acquire(unittest.TestCase):
    def setUp(self):
        FakeTela.instances.clear()

    def test_exactly_one_valid_device_is_opened(self):
        tela = ed.acquire_screen(fake_ombro(devs=(1, 2), ok=lambda d: d == 2))
        self.assertTrue(tela.aberta)
        self.assertEqual(tela.transport, ("transporte", 2))

    def test_absent_multiple_missing_dependency_and_busy_are_refused_without_force(self):
        for ombro in (fake_ombro(devs=()), fake_ombro(devs=(1, 2)), fake_ombro(devs=(1,), ok=lambda d: False)):
            with self.assertRaises(ed.Refused):
                ed.acquire_screen(ombro)
            self.assertEqual(FakeTela.instances, [])                 # nada foi aberto
        missing = fake_ombro()
        missing.problema = lambda: "falta o pyusb"
        with self.assertRaises(ed.Refused):
            ed.acquire_screen(missing)
        self.assertEqual(missing.calls["procurar"], 0)
        with self.assertRaises(ed.Refused) as e:
            ed.acquire_screen(fake_ombro(fail_open=True))
        self.assertIn("ocupada", str(e.exception))
        self.assertFalse(FakeTela.instances[-1].aberta)


class Run(unittest.TestCase):
    """run_usb com banco SINTÉTICO (HOME temporário) e tela falsa."""

    def setUp(self):
        FakeTela.instances.clear()
        self.rb = t.OpenBotRoster("test_member_without_turn_duplicate_names_leader_model_and_effective_provider")
        self.rb.setUp()
        self.addCleanup(self.rb.doCleanups)
        self.rb.basic()
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.rb.ob.home)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.args = types.SimpleNamespace(channel_id="chan-r", ombro_dir=None, interval=1.0, flip=False)

    def run_usb(self, steps, ombro=None, args=None):
        steps = list(steps)
        delays = []

        def sleep(d):
            delays.append(d)
            step = steps.pop(0) if steps else "stop"
            if step == "stop":
                raise KeyboardInterrupt
            if callable(step):
                step()
        err = io.StringIO()
        code = ed.run_usb(args or self.args, err, ombro=ombro or fake_ombro(), sleep=sleep)
        return code, err.getvalue(), delays

    def test_dedup_cadence_one_composition_read_and_release_on_ctrl_c(self):
        real = eo._roster_query
        with mock.patch.object(odb, "_roster_query", side_effect=real) as roster:
            code, err, delays = self.run_usb([None, lambda: self.rb.work("a-2"), None, "stop"])
        tela = FakeTela.instances[0]
        self.assertEqual(code, 0)
        self.assertEqual(roster.call_count, 1)                       # composição lida uma vez
        self.assertEqual(delays, [1.0, 1.0, 1.0, 1.0])               # cadência proposta, uma leitura por ciclo
        self.assertEqual(len(tela.frames), 3)                        # inicial + mudança + "encerrado"; repetidos não reenviam
        self.assertEqual(len(set(tela.frames)), 3)
        self.assertEqual(tela.closed, 1)
        self.assertFalse(tela.aberta)
        self.assertFalse(hasattr(tela, "definir_brilho"))
        self.assertEqual(err, "")

    def test_not_running_and_non_members_do_not_count_but_another_channel_does(self):
        self.run_usb(["stop"])
        quiet = FakeTela.instances[0].frames[0]
        FakeTela.instances.clear()
        self.rb.agent("a-9", "Fora")
        self.rb.work("a-3", status="completed")
        self.rb.work("a-9")
        code, _, _ = self.run_usb(["stop"])
        self.assertEqual(code, 0)
        base = FakeTela.instances[0].frames[0]
        FakeTela.instances.clear()
        self.assertEqual(base, quiet)
        self.rb.work("a-2", cid="outro-canal")                       # agora sim: turno running de um membro, em qualquer canal
        self.run_usb(["stop"])
        self.assertNotEqual(FakeTela.instances[0].frames[0], base)

    def test_unavailable_sends_one_warning_frame_backs_off_and_recovers(self):
        gen0 = eo._read_openbot(eo._activity_query("chan-r", ["a-1"]))[0]
        down = eo.SourceUnavailable("x")
        results = [None, down, down, None, None]

        def read(cid, ids):
            item = results.pop(0)
            if item:
                raise item
            return gen0, {}
        with mock.patch.object(odb, "read_channel_activity", read):
            code, err, delays = self.run_usb([None] * 4 + ["stop"])
        tela = FakeTela.instances[0]
        self.assertEqual(code, 0)
        self.assertEqual(delays, [1.0, 2.0, 4.0, 1.0, 1.0])          # recuo até 5 s e volta ao normal
        self.assertEqual(len(tela.frames), 4)                        # normal, aviso (uma vez), normal, encerrado
        self.assertEqual(tela.frames[0], tela.frames[2])             # recuperou o mesmo quadro normal
        self.assertNotEqual(tela.frames[0], tela.frames[1])
        self.assertEqual(err.count("quadro de aviso"), 1)

    def test_database_replaced_shows_warning_instead_of_stale_composition(self):
        def read(cid, ids):
            return (0, 0), {}
        with mock.patch.object(odb, "read_channel_activity", read):
            code, err, _ = self.run_usb(["stop"])
        tela = FakeTela.instances[0]
        self.assertEqual(code, 0)
        self.assertEqual(len(tela.frames), 2)                        # aviso + encerrado
        with Texts() as seen:
            ed.render_view(ed.build_view("C", None, [("x", "A")], None, "FONTE MUDOU"))
        self.assertNotIn("WORKING", seen.seen)

    def test_source_error_and_unsafe_path_stop_with_codes_and_release(self):
        for exc, expected in ((eo.SourceError("evidência"), 5), (PermissionError("x"), 3)):
            FakeTela.instances.clear()
            with mock.patch.object(odb, "read_channel_activity", side_effect=exc):
                code, err, _ = self.run_usb([])
            self.assertEqual(code, expected)
            self.assertEqual(FakeTela.instances[0].closed, 1)
            self.assertNotIn("chan-r", err)

    def test_usb_failure_releases_and_does_not_reconnect(self):
        ombro = fake_ombro(fail_send_at=1)
        code, err, _ = self.run_usb([lambda: self.rb.work("a-2"), None], ombro=ombro)
        self.assertEqual(code, 7)
        self.assertEqual(len(FakeTela.instances), 1)                 # nenhuma reabertura
        self.assertEqual(FakeTela.instances[0].closed, 1)
        self.assertEqual(ombro.calls["procurar"], 1)
        self.assertIn("reinicie manualmente", err)

    def test_refusals_happen_before_the_screen_is_touched_and_database_failures_before_usb(self):
        code, err, _ = self.run_usb([], ombro=fake_ombro(devs=(1, 2)))
        self.assertEqual(code, 6)
        self.assertEqual(FakeTela.instances, [])
        code, err, _ = self.run_usb([], ombro=fake_ombro(fail_open=True))
        self.assertEqual(code, 6)
        busy = FakeTela.instances[-1]
        self.assertFalse(busy.aberta)
        ombro = fake_ombro()
        bad = types.SimpleNamespace(**{**vars(self.args), "channel_id": "inexistente"})
        code, err, _ = self.run_usb([], ombro=ombro, args=bad)
        self.assertEqual(code, 5)
        self.assertEqual(ombro.calls["procurar"], 0)                 # banco falhou: USB nem foi enumerada
        os.remove(str(self.rb.ob.db) + "-shm")
        code, err, _ = self.run_usb([], ombro=ombro)
        self.assertEqual(code, 4)
        self.assertEqual(ombro.calls["procurar"], 0)
        self.assertNotIn("chan-r", err)

    def test_cli_requires_explicit_release_confirmation_and_valid_interval(self):
        ombro = fake_ombro()
        base = ["--usb", "--channel-id", "chan-r", "--ombro-dir", "/x"]
        for args in (base, base + ["--screen-released", "--interval", "0.4"], base + ["--screen-released", "--interval", "nan"],
                     base + ["--screen-released", "--interval", "inf"], ["--usb", "--screen-released"]):
            with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
                ed.main(args, out=io.StringIO(), ombro=ombro)
            self.assertEqual(e.exception.code, 2, args)
        self.assertEqual(ombro.calls["procurar"], 0)
        self.assertEqual(ed.DEFAULT_INTERVAL_S, 1.0)
        self.assertGreaterEqual(ed.MIN_INTERVAL_S, 0.5)
        with mock.patch.object(ed, "run_usb", return_value=0) as r:
            self.assertEqual(ed.main(base + ["--screen-released"], out=io.StringIO()), 0)
            self.assertEqual(r.call_args[0][0].interval, 1.0)

    def test_activity_query_reads_only_running_turns_of_loaded_members_and_keeps_watch_intact(self):
        self.rb.work("a-1", provider="codex")
        gen, working = odb.read_channel_activity("chan-r", ["a-1", "a-2"])
        self.assertEqual(working, {"a-1": "codex"})
        self.assertEqual(len(gen), 2)
        self.assertEqual(eo.OPENBOT_INTERVAL_S, 0.5)                 # watch contínuo preservado


class Modules(unittest.TestCase):
    """Fronteiras entre os módulos do Echo (CP 027-B)."""

    @staticmethod
    def local_imports():
        """Módulo -> módulos do Echo que ele importa, contando os imports dentro de funções."""
        local = {p.stem for p in ROOT.glob("echo_*.py")}
        graph = {}
        for m in local:
            nodes = list(ast.walk(ast.parse((ROOT / (m + ".py")).read_text(encoding="utf-8"))))
            names = [a.name for n in nodes if isinstance(n, ast.Import) for a in n.names]
            names += [n.module for n in nodes if isinstance(n, ast.ImportFrom) and n.module]
            graph[m] = {n.split(".")[0] for n in names} & local
        return graph

    def test_imports_have_no_cycle_and_nothing_depends_on_the_command(self):
        graph = self.local_imports()
        reach = {}
        for m in graph:
            seen, todo = set(), [m]
            while todo:
                for n in graph[todo.pop()] - seen:
                    seen.add(n)
                    todo.append(n)
            reach[m] = seen
        self.assertEqual(sorted(m for m in graph if m in reach[m]), [], "ciclo de imports")
        self.assertEqual(sorted(m for m in graph if "echo_demo" in graph[m]), [])
        self.assertEqual(graph["echo_draw"], {"echo_openbot"})
        self.assertEqual(graph["echo_screen"], {"echo_openbot"})
        self.assertEqual(graph["echo_view"], {"echo_draw", "echo_openbot", "echo_orbit", "echo_usage_base"})
        listed = next(ln for ln in (ROOT / "install.sh").read_text(encoding="utf-8").splitlines() if ln.startswith("for f in echo_"))
        missing = {m + ".py" for m in reach["echo_demo"] | {"echo_demo"}} - set(listed.split())
        self.assertEqual(sorted(missing), [], "módulos do comando echo_demo fora do instalador")

    def test_echo_demo_still_offers_the_moved_names_as_the_same_objects(self):
        moved = {dr: "CARD GOLD GRAY GREEN H RED USAGE_RED W _Pen state_label usage_color waiting_note",
                 sc: "BACKOFF_MAX_S DEFAULT_INTERVAL_S MIN_INTERVAL_S OMBRO_PINS Refused acquire_screen start",
                 ev: "DISPLAY_NAMES View build_view display_name provider_labels render_mascot_view render_view to_native"}
        for module, names in moved.items():
            for name in names.split():
                self.assertIs(getattr(ed, name), getattr(module, name), name)
        self.assertFalse(hasattr(ed, "load_ombro"))       # um teste que substitua o alvo antigo precisa quebrar, não passar em vão

    def test_modules_import_without_pillow(self):
        code = ("import sys; sys.modules['PIL'] = None; sys.path.insert(0, %r)\n"
                "import echo_openbot, echo_observer, echo_draw, echo_view, echo_screen, echo_demo, echo_runtime\n"
                "assert 'echo_orbit' not in sys.modules\nprint('ok')" % str(ROOT))
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr)

    def test_openbot_source_stands_alone_and_the_service_does_not_load_the_session_reader(self):
        nodes = list(ast.walk(ast.parse((ROOT / "echo_openbot.py").read_text(encoding="utf-8"))))
        names = {a.name for n in nodes if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module or "." for n in nodes if isinstance(n, ast.ImportFrom)}
        self.assertEqual(sorted(n for n in names if n.split(".")[0] not in sys.stdlib_module_names), [])
        graph = self.local_imports()
        self.assertEqual(graph["echo_observer"], {"echo_openbot"})
        self.assertEqual(sorted(m for m in graph if "echo_observer" in graph[m]), [])

    def test_echo_observer_still_offers_the_moved_names_as_the_same_objects(self):
        for name in ("AVATAR_HUE_HEX IDLE LINK_REQUIRED MAX_TASKS MAX_TURNS Q_AGENTS Q_LINK_COUNT Q_LINK_PAIRS ROSTER_REQUIRED "
                     "UNKNOWN WAITING WAIT_REQUIRED WORKING SourceError SourceUnavailable _REQUIRED _activity_query _check_source "
                     "_open_chain _read_openbot _roster_query read_channel_attention read_channel_snapshot read_openbot_snapshot "
                     "read_openbot_turns resolve_avatar_color").split():
            self.assertIs(getattr(eo, name), getattr(odb, name), name)
        for name in ("BUDGET_S LINK_BUDGET_S WAIT_BUDGET_S Q_COUNT Q_ROSTER_ACTIVE _associations _connect_openbot_ro _identity "
                     "_link_pairs read_channel_activity").split():
            self.assertFalse(hasattr(eo, name), name)     # alvo antigo ausente: a substituição errada quebra, não passa em vão


if __name__ == "__main__":
    unittest.main()
