"""CP 010-B: captura sob demanda. Tudo sintético, em diretório temporário. Os testes de `Socket` e `echoctl` por
processo exigem criar socket Unix e são PULADOS (nunca simulados como aprovados) onde o ambiente proíbe."""
import errno
import io
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture_harness as h  # noqa: E402
from neutral_off import static_unknown  # noqa: E402

ec, ed, em, es = h.ec, h.ed, h.ed.em, h.es

try:
    from PIL import Image
except ImportError:
    Image = None


def _can_bind() -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        s = socket.socket(socket.AF_UNIX)
        try:
            s.bind(os.path.join(tmp, "s"))
            return True
        except OSError:
            return False
        finally:
            s.close()


needs_pil = unittest.skipIf(Image is None, "sem Pillow")
needs_loop = unittest.skipIf(Image is None or not em.available(), "sem Pillow/mascotinhos")
needs_bind = unittest.skipUnless(_can_bind(), "ambiente proíbe criar socket Unix")


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def picture(seed=0):
    """Quadro de transporte 720x1280 sem simetria, para a orientação ser verificável."""
    img = Image.new("RGB", (720, 1280), (seed, 20, 30))
    img.paste((255, 0, 0), (0, 0, 100, 60))
    img.paste((0, 255, 0), (600, 1000, 720, 1280))
    return img


class HubRules(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.hub = ec.Hub(self.clock)

    def frame(self, key="a", number=1):
        rev = self.hub.source_ok(key)
        self.hub.publish(object(), rev, number, "t")
        return rev

    def test_refuses_before_any_source_and_stale_revision_is_never_published(self):
        with self.assertRaises(ec.CaptureError):
            self.hub.begin()
        old = self.hub.source_ok("a")
        self.hub.source_ok("b")
        self.hub.publish(object(), old, 1, "t")
        with mock.patch.object(ec, "FRESH_WAIT_S", 0.01), self.assertRaises(ec.CaptureError):
            self.hub.take(self.hub.begin())

    def test_failure_refuses_immediately_and_recovery_needs_a_new_frame(self):
        first = self.frame()
        epoch = self.hub.begin()
        self.hub.invalidate()                          # sem avançar o relógio: antes dos 2 s
        with self.assertRaises(ec.CaptureError):
            self.hub.begin()
        again = self.hub.source_ok("a")                # mesmo estado, revisão nova
        self.assertGreater(again, first)
        self.assertFalse(self.hub.still(epoch))        # o lote antigo continua inválido
        with mock.patch.object(ec, "FRESH_WAIT_S", 0.01), self.assertRaises(ec.CaptureError):
            self.hub.take(self.hub.begin())
        self.hub.publish(object(), first, 2, "t")      # quadro da revisão vencida
        with mock.patch.object(ec, "FRESH_WAIT_S", 0.01), self.assertRaises(ec.CaptureError):
            self.hub.take(self.hub.begin())

    def test_two_seconds_without_confirmation_and_gap_breaks_the_batch(self):
        rev = self.frame()
        epoch = self.hub.begin()
        self.clock.now += 2.0
        self.assertTrue(self.hub.still(epoch))
        self.clock.now += 0.01
        self.assertFalse(self.hub.still(epoch))
        self.assertGreater(self.hub.source_ok("a"), rev)
        self.assertFalse(self.hub.still(epoch))

    def test_static_state_stays_valid_and_normal_transition_waits_for_the_new_frame(self):
        rev = self.frame(number=7)
        for _ in range(5):
            self.clock.now += 1.0
            self.assertEqual(self.hub.source_ok("a"), rev)
        epoch = self.hub.begin()
        self.assertEqual(self.hub.take(epoch).number, 7)
        new = self.hub.source_ok("b")
        threading.Timer(0.05, self.hub.publish, (object(), new, 8, "t")).start()
        self.assertEqual(self.hub.take(epoch).number, 8)

    def test_close_is_permanent(self):
        self.frame()
        self.hub.close()
        self.frame()
        with self.assertRaises(ec.CaptureError):
            self.hub.begin()


@needs_pil
class Encoder(unittest.TestCase):
    def test_png_is_lossless_for_non_uniform_pixels_odd_sizes_and_other_modes(self):
        for size, mode in (((7, 5), "RGB"), ((1, 1), "RGB"), ((13, 3), "RGBA")):
            source = Image.frombytes("RGB", size, bytes((i * 37 + 11) % 256 for i in range(size[0] * size[1] * 3)))
            with Image.open(io.BytesIO(ec.png_bytes(source.convert(mode)))) as png:
                png.load()
                self.assertEqual((png.format, png.mode, png.size), ("PNG", "RGB", size))
                self.assertEqual(png.tobytes(), source.tobytes())


class Requests(unittest.TestCase):
    def test_only_the_two_commands_within_limits(self):
        self.assertEqual(ec.parse_request(b'{"cmd":"screenshot"}'), (1, 0.0))
        self.assertEqual(ec.parse_request(b'{"cmd":"capture","duration":5,"fps":2}'), (10, 0.5))
        for bad in (b"", b"[]", b"x", b'{"cmd":"screenshot","path":"/x"}', b'{"cmd":"capture","duration":6,"fps":2}',
                    b'{"cmd":"capture","duration":5,"fps":3}', b'{"cmd":"capture","duration":NaN,"fps":2}',
                    b'{"cmd":"capture","duration":true,"fps":2}', b'{"cmd":"capture","duration":5}', b"\xff"):
            with self.subTest(bad=bad), self.assertRaises(ec.CaptureError):
                ec.parse_request(bad)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ec-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.root = self.tmp / "vf"


@needs_pil
class Service(Base):
    def setUp(self):
        super().setUp()
        self.hub = ec.Hub()
        self.server = ec.Server(self.hub, self.root)
        self.server.prepare()
        self.addCleanup(self.server.close)
        self.img = picture()
        self.publish(self.img)

    def publish(self, img, key="a", number=1):
        self.hub.publish(img, self.hub.source_ok(key), number, "2026-01-01T00:00:00Z")

    def ask(self, payload: bytes):
        client, service = socket.socketpair()
        with client:
            client.sendall(payload)
            self.server.dispatch(service)
            client.settimeout(10)
            return json.loads(client.makefile("rb").readline())

    def batches(self):
        return [p for p in self.root.iterdir() if p.name != ec.LOCK_NAME]

    def test_screenshot_modes_manifest_and_exact_pixels_both_orientations(self):
        old = os.umask(0o277)
        self.addCleanup(os.umask, old)
        for flip in (False, True):
            landscape = ec.upright(picture(), False)
            self.hub.flip = flip
            self.publish(ed.to_native(landscape, flip), key=flip, number=5)
            answer = self.ask(b'{"cmd":"screenshot"}\n')
            self.assertTrue(answer["ok"], answer)
            batch = self.root / answer["batch"]
            with Image.open(batch / "frame-01.png") as png:
                self.assertEqual(png.size, (1280, 720))
                self.assertEqual(png.convert("RGB").tobytes(), landscape.tobytes())
            frame = json.loads((batch / "manifest.json").read_text())["frames"][0]
            self.assertEqual(set(frame), {"file", "frame", "rendered_utc", "sampled_utc", "source_generation"})
            self.assertEqual((frame["file"], frame["frame"]), ("frame-01.png", 5))
            self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(batch.stat().st_mode), 0o700)
            for path in batch.iterdir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_sequence_allows_normal_transitions(self):
        new = picture(9)
        real_png, published = ec.png_bytes, []

        def png_then_publish(image):
            data = real_png(image)               # a primeira amostra real já foi lida e codificada...
            if not published:
                published.append(True)
                self.publish(new, "b", 2)        # ...só então chega a transição normal, antes da segunda amostra
            return data
        with mock.patch.object(ec, "png_bytes", png_then_publish):
            answer = self.server.capture(3, 0.15)
        self.assertEqual(published, [True])
        frames = json.loads((self.root / answer["batch"] / "manifest.json").read_text())["frames"]
        self.assertEqual([f["frame"] for f in frames], [1, 2, 2])

    def test_interruption_aborts_the_batch_even_if_the_source_recovers(self):
        real_png, blinked = ec.png_bytes, []

        def png_then_blink(image):
            data = real_png(image)               # a primeira amostra já foi lida; a interrupção vem antes da segunda
            if not blinked:
                blinked.append(True)
                self.hub.invalidate()
                self.publish(self.img)
            return data
        with mock.patch.object(ec, "png_bytes", png_then_blink), self.assertRaises(ec.CaptureError):
            self.server.capture(3, 0.2)
        self.assertEqual(blinked, [True])
        self.assertEqual(self.batches(), [])

    def test_interruption_while_writing_or_releasing_leaves_nothing(self):
        real_upright, real_rename = ec.upright, os.rename

        def during_encode(*a):
            self.hub.invalidate()
            self.publish(self.img)
            return real_upright(*a)

        def during_release(a, b):
            real_rename(a, b)
            self.hub.invalidate()
        for patch in (mock.patch.object(ec, "upright", during_encode), mock.patch.object(ec.os, "rename", during_release)):
            self.publish(self.img)
            with patch, self.assertRaises(ec.CaptureError):
                self.server.capture(1, 0.0)
            self.assertEqual(self.batches(), [])

    def test_quota_counts_published_and_temporary_and_refuses_before_encoding(self):
        for name, count in (("batch-20260101T000000Z-aaaaaaaa", 10), (".tmp-bbbbbbbb", 9)):
            (self.root / name).mkdir()
            for i in range(count):
                (self.root / name / ("frame-%02d.png" % i)).write_bytes(b"x")
        with mock.patch.object(ec, "upright", side_effect=AssertionError("codificou")):
            with self.assertRaisesRegex(ec.CaptureError, "quota"):
                self.server.capture(2, 0.0)
        self.assertEqual(len(self.batches()), 2)
        self.assertTrue(self.server.capture(1, 0.0))
        self.assertEqual(ec.usage(self.root)[0], ec.QUOTA_PNGS)

    def test_byte_quota_refuses_and_writing_never_passes_the_reservation(self):
        with mock.patch.object(ec, "QUOTA_BYTES", ec.RESERVE_PER_PNG), self.assertRaisesRegex(ec.CaptureError, "quota"):
            self.server.capture(1, 0.0)
        with mock.patch.object(ec, "RESERVE_PER_PNG", 64), mock.patch.object(ec, "RESERVE_MANIFEST", 0):
            with self.assertRaisesRegex(ec.CaptureError, "bytes"):
                self.server.capture(1, 0.0)
        self.assertEqual(self.batches(), [])

    def test_io_failure_is_a_local_error_without_leftovers(self):
        with mock.patch.object(ec, "_create", side_effect=OSError(errno.ENOSPC, "cheio")):
            answer = self.ask(b'{"cmd":"screenshot"}\n')
        self.assertEqual(answer, {"ok": False, "error": "falha interna da captura"})
        self.assertEqual(self.batches(), [])
        self.assertTrue(self.ask(b'{"cmd":"screenshot"}\n')["ok"])

    def test_one_active_request_and_bounded_input(self):
        self.assertTrue(self.server._busy.acquire(blocking=False))
        self.assertIn("ocupado", self.ask(b'{"cmd":"screenshot"}\n')["error"])
        self.server._busy.release()
        self.assertEqual(self.ask(b"x" * 1000 + b"\n")["error"], "pedido inválido")
        with mock.patch.object(ec, "IO_TIMEOUT_S", 0.1):
            self.assertEqual(self.ask(b'{"cmd":')["error"], "pedido inválido")
        self.assertEqual(self.batches(), [])

    def test_expiry_cleanup_and_foreign_files_are_preserved(self):
        old = self.root / self.server.capture(1, 0.0)["batch"]
        recent = self.root / self.server.capture(1, 0.0)["batch"]
        os.utime(old, (time.time() - ec.EXPIRY_S - 5,) * 2)
        foreign = self.root / "batch-20260101T000000Z-cccccccc"
        foreign.mkdir()
        (foreign / "nota.txt").write_text("alheio")
        (self.root / "meu.png").write_bytes(b"x")
        outside = self.tmp / "fora"
        outside.mkdir()
        (self.root / "batch-20260101T000000Z-dddddddd").symlink_to(outside)
        self.server.expire()
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.server.close()
        self.assertFalse(recent.exists())
        self.assertTrue((foreign / "nota.txt").exists() and (self.root / "meu.png").exists() and outside.exists())

    def test_source_loss_removes_already_published_batches_even_if_the_source_recovers(self):
        first = self.root / self.server.capture(1, 0.0)["batch"]
        second = self.root / self.server.capture(1, 0.0)["batch"]
        foreign = self.root / "batch-20260101T000000Z-cccccccc"
        foreign.mkdir()
        (foreign / "nota.txt").write_text("alheio")
        for _ in range(3):
            self.server.drop_stale()                                  # fonte válida: nada é removido
        self.assertTrue(first.exists() and second.exists())
        self.hub.invalidate()                                         # perda detectada (SourceUnavailable)
        self.publish(self.img)                                        # a fonte volta antes da varredura
        self.server.drop_stale()
        self.assertFalse(first.exists() or second.exists())           # o PNG anterior não sobrevive à perda
        self.assertTrue((foreign / "nota.txt").exists())              # arquivo alheio intacto
        new = self.root / self.server.capture(1, 0.0)["batch"]        # lote da nova validade é preservado
        self.server.drop_stale()
        self.assertTrue(new.exists())
        self.assertEqual(self.server._published, [(new, self.hub.epoch)])

    def test_gap_in_validity_also_removes_published_batches(self):
        clock = Clock()
        hub = ec.Hub(clock=clock)
        server = ec.Server(hub, self.tmp / "vf2")
        server.prepare()
        self.addCleanup(server.close)
        hub.publish(self.img, hub.source_ok("a"), 1, "t")
        batch = server.root / server.capture(1, 0.0)["batch"]
        clock.now += ec.TTL_S + 1                                      # intervalo sem leitura positiva
        hub.publish(self.img, hub.source_ok("a"), 1, "t")
        server.drop_stale()
        self.assertFalse(batch.exists())

    def test_invalidation_during_publication_is_never_left_behind(self):
        real_rename = os.rename

        def lost_after_release(a, b):
            real_rename(a, b)
            self.hub.invalidate()                                      # perda logo após publicar, antes da conferência final
        with mock.patch.object(ec.os, "rename", lost_after_release), self.assertRaises(ec.CaptureError):
            self.server.capture(1, 0.0)
        self.publish(self.img)
        self.server.drop_stale()
        self.assertEqual(self.batches(), [])
        self.assertEqual(self.server._published, [])

    def test_service_loop_removes_published_batch_in_the_service_thread(self):
        batch = self.root / self.server.capture(1, 0.0)["batch"]

        class Quiet:
            def accept(self):
                time.sleep(0.02)
                raise socket.timeout()

            def close(self):
                pass
        self.server._listener = Quiet()
        loop = threading.Thread(target=self.server._serve, daemon=True)
        loop.start()
        self.addCleanup(loop.join, 5)
        self.addCleanup(self.server.stop.set)
        self.hub.invalidate()
        end = time.monotonic() + 5
        while batch.exists() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertFalse(batch.exists())

    def test_leftovers_are_recovered_on_start_and_second_instance_is_refused(self):
        other = ec.Server(self.hub, self.root)
        with self.assertRaisesRegex(ec.CaptureError, "outra instância"):
            other.prepare()
        other.close()
        self.server.close()
        left = self.root / ".tmp-eeeeeeee"
        left.mkdir()
        (left / "frame-01.png").write_bytes(b"x")
        other.stop.clear()
        other.prepare()
        self.addCleanup(other.close)
        self.assertFalse(left.exists())


class Roots(Base):
    def test_symlink_open_permissions_and_long_path_are_refused(self):
        real = self.tmp / "real"
        real.mkdir(0o700)
        link = self.tmp / "link"
        link.symlink_to(real)
        open_dir = self.tmp / "aberto"
        open_dir.mkdir()
        os.chmod(open_dir, 0o755)
        for bad in (link, link / "vf", open_dir, self.tmp / ("n" * 100)):
            with self.subTest(bad=bad.name), self.assertRaises(ec.CaptureError):
                ec.prepare_root(bad)
        self.assertEqual(list(real.iterdir()), [])

    def test_default_root_is_the_authorized_one_and_fits_the_socket_limit(self):
        with mock.patch.dict(os.environ, {"HOME": "/Users/" + "u" * 30}):
            root = ec.default_root()
        self.assertTrue(str(root).endswith("Library/Application Support/Echo/visual-feedback"))
        self.assertLessEqual(len(str(root / ec.SOCKET_NAME)), ec.SOCKET_PATH_MAX)


class Orphan(unittest.TestCase):
    """Decisão sobre socket existente, com o sistema de arquivos simulado."""

    def run_case(self, connect_error, changed=False, mode=stat.S_IFSOCK | 0o600):
        info = lambda ino: os.stat_result((mode, ino, 1, 1, os.getuid(), 0, 0, 0, 0, 0))
        probe = mock.Mock()
        probe.connect.side_effect = connect_error
        stats = [info(5), info(6 if changed else 5)]
        with mock.patch.object(ec.os, "lstat", side_effect=stats), mock.patch.object(ec.os, "unlink") as unlink:
            try:
                ec.remove_orphan(Path("/x/ctl.sock"), factory=lambda *a: probe)
                refused = False
            except ec.CaptureError:
                refused = True
        return refused, unlink.called

    def test_only_an_explicit_refusal_with_stable_identity_removes(self):
        refused_conn = OSError(errno.ECONNREFUSED, "recusada")
        self.assertEqual(self.run_case(refused_conn), (False, True))
        self.assertEqual(self.run_case(None), (True, False))                              # ativo
        self.assertEqual(self.run_case(socket.timeout()), (True, False))                  # ambíguo
        self.assertEqual(self.run_case(OSError(errno.EPERM, "x")), (True, False))
        self.assertEqual(self.run_case(refused_conn, changed=True), (True, False))
        self.assertEqual(self.run_case(refused_conn, mode=stat.S_IFREG), (True, False))   # não é socket


@needs_loop
class Loop(unittest.TestCase):
    """O laço de quadros real, com fonte e driver simulados; echoctl pelo socketpair."""

    def scene(self, **kw):
        scene = h.Scene(bind=False, interval=0.5, **kw)
        scene.__enter__()
        self.addCleanup(scene.__exit__, None, None, None)
        return scene

    def shot(self, scene):
        code, out, err = scene.ctl("screenshot")
        if code:
            return code, err
        answer = json.loads(out)
        with Image.open(answer["files"][0]) as png:
            pixels = png.convert("RGB").tobytes()
        return code, (pixels, json.loads(Path(answer["manifest"]).read_text())["frames"][0])

    def wait(self, check):
        end = time.monotonic() + 5
        while not check() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertTrue(check())

    @static_unknown
    def test_png_is_the_accepted_frame_and_static_state_is_reused(self):
        for flip in (False, True):
            scene = h.Scene(bind=False, flip=flip, interval=0.5)
            scene.phase = "parado"
            with scene:
                time.sleep(0.3)
                (code, (pixels, first)), sent = self.shot(scene), scene.screen.sent
                self.assertEqual(pixels, ec.upright(scene.screen.last, flip).tobytes())
                self.assertEqual(first["frame"], sent)
                time.sleep(0.7)
                self.assertEqual(scene.screen.sent, sent)             # estático não é reenviado
                self.assertEqual(self.shot(scene)[1][1]["frame"], sent)

    def test_source_failure_banner_is_never_captured_and_recovery_works(self):
        scene = self.scene()
        scene.failing = True
        self.wait(lambda: scene.acquirer.fails > 0)
        sent = scene.screen.sent
        self.wait(lambda: scene.screen.sent > sent)                   # o aviso foi aceito pelo driver
        self.assertEqual(self.shot(scene)[0], 1)
        scene.failing = False
        self.wait(lambda: self.shot(scene)[0] == 0)

    def test_source_loss_removes_the_published_png_from_disk(self):
        """Regressão do CP 012 (USB real): o PNG já publicado não pode sobreviver à perda da fonte."""
        scene = self.scene()
        code, out, _ = scene.ctl("screenshot")
        self.assertEqual(code, 0)
        files = [Path(f) for f in json.loads(out)["files"]]
        self.assertTrue(all(f.exists() for f in files))
        scene.failing = True                                           # SourceUnavailable pelo callback de leitura suportado
        self.wait(lambda: scene.acquirer.fails > 0)
        self.wait(lambda: (scene.server.drop_stale(), not any(f.exists() for f in files))[1])
        self.assertFalse(any(f.parent.exists() for f in files))
        scene.failing = False
        self.wait(lambda: scene.ctl("screenshot")[0] == 0)             # recuperação volta a capturar

    def test_static_frame_is_resent_after_an_interruption_the_loop_never_saw(self):
        scene = h.Scene(bind=False, interval=0.5)
        scene.phase = "parado"
        with scene:
            time.sleep(0.3)
            sent = scene.screen.sent
            scene.server.hub.invalidate()
            self.wait(lambda: scene.screen.sent > sent and self.shot(scene)[0] == 0)

    def test_degraded_associations_frame_is_capturable(self):
        scene = self.scene()
        before = self.shot(scene)[1][1]["frame"]
        scene.phase = "C"
        time.sleep(0.8)
        code, (_, manifest) = self.shot(scene)
        self.assertEqual(code, 0)
        self.assertGreater(manifest["frame"], before)

    def test_driver_failure_and_shutdown_refuse_and_clean(self):
        scene = self.scene()
        self.assertEqual(self.shot(scene)[0], 0)
        scene.screen.fail = True
        self.wait(lambda: not scene.thread.is_alive())
        self.assertEqual(scene.code, 7)
        with self.assertRaises(ec.CaptureError):
            scene.server.hub.begin()
        self.assertEqual([p.name for p in scene.root.iterdir()], [ec.LOCK_NAME])

    def test_shutdown_interrupts_a_running_sequence(self):
        scene = self.scene()
        result = []
        client = threading.Thread(target=lambda: result.append(scene.ctl("capture", "--duration", "5", "--fps", "2")))
        client.start()
        time.sleep(0.8)
        started = time.monotonic()
        scene.close()
        client.join(timeout=5)
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual((scene.code, result[0][0]), (0, 1))
        self.assertEqual([p.name for p in scene.root.iterdir()], [ec.LOCK_NAME])

    def test_capture_that_cannot_start_does_not_stop_the_screen(self):
        with tempfile.TemporaryDirectory() as tmp:
            open_dir = Path(os.path.realpath(tmp))
            os.chmod(open_dir, 0o755)
            scene = self.scene(root=open_dir)
            self.assertIn("captura desativada", scene.err.getvalue())
            sent = scene.screen.sent
            self.wait(lambda: scene.screen.sent > sent)
            scene.close()
            self.assertEqual(scene.code, 0)

    def test_capture_disabled_creates_nothing(self):
        scene = self.scene(capture=False)
        self.assertIsNone(scene.server)
        self.assertFalse(scene.root.exists())

    def test_flag_requires_the_animated_usb_mode(self):
        with mock.patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
            ed.main(["--preview", "x.png", "--capture"])


@needs_bind
@needs_pil
class Socket(Base):
    def test_real_socket_modes_echoctl_process_active_and_orphan(self):
        hub = ec.Hub()
        server = ec.Server(hub, self.root)
        server.start()
        self.addCleanup(server.close)
        path = self.root / ec.SOCKET_NAME
        self.assertEqual(stat.S_IMODE(os.lstat(path).st_mode), 0o600)
        hub.publish(picture(), hub.source_ok("a"), 1, "t")
        import subprocess
        done = subprocess.run([sys.executable, "-B", str(h.PROJECT / "echoctl"), "--root", str(self.root), "screenshot"],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        with self.assertRaisesRegex(ec.CaptureError, "outra instância"):
            ec.remove_orphan(path)
        server.close()
        self.assertFalse(path.exists())
        dead = socket.socket(socket.AF_UNIX)
        dead.bind(str(path))
        dead.close()
        ec.remove_orphan(path)
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
