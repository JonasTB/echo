"""CP 012: ciclo de vida do runtime autônomo. SINTÉTICO: USB, fonte e relógio fictícios, diretório próprio temporário.
Sem USB real, sem SQLite do OpenBot, sem launchd. O que estes testes NÃO provam está na seção de lacunas do README."""
import errno
import io
import os
import signal
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import echo_capture as ec  # noqa: E402
import echo_demo as ed  # noqa: E402
import echo_screen as sc  # noqa: E402
import echo_view as ev  # noqa: E402
import echo_grok_usage as eg  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_observer as eo  # noqa: E402
import echo_openbot as odb  # noqa: E402
import echo_runtime as rt  # noqa: E402
import echo_stream as es  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from neutral_off import static_unknown  # noqa: E402

needs_oa = unittest.skipUnless(em.available(), "pacote mascotinhos ausente (venv isolada do Echo)")
OMBRO = Path(os.environ["ECHO_OMBRO_SRC"]) if os.environ.get("ECHO_OMBRO_SRC") else Path("/nonexistent/ombro-src")   # ECHO_OMBRO_SRC: checkout limpo do Ombro f48d6a44; sem ele, os testes que o exigem são pulados
GEN = (1, 1)
IDS = ["h1", "h2", "h3"]
MEMBERS = [(i, n, "m", "claude", "x", None) for i, n in zip(IDS, ("Maestro", "Builder", "Research"))]


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Usb:
    """Estado do USB fictício + objeto `ombro` com a mesma superfície que o runtime usa."""

    def __init__(self):
        self.present, self.busy, self.open_error, self.enum_error, self.transport_error = True, None, None, None, None
        self.devices, self.bad_descriptors = 1, False
        self.claimed = self.max_claimed = self.claims = self.releases = self.frames = self.enumerations = self.attempts = 0
        self.banners = []
        self._lock = threading.Lock()
        usb = self

        class Screen:
            def __init__(self, transport):
                self.aberta = False

            def abrir(self):
                with usb._lock:
                    usb.attempts += 1
                    if usb.busy:
                        raise usb.busy
                    if usb.open_error:
                        raise usb.open_error
                    if not usb.present:
                        raise OSError("sem aparelho")
                    usb.claimed += 1
                    usb.claims += 1
                    usb.max_claimed = max(usb.max_claimed, usb.claimed)
                    self.aberta = True

            def enviar_imagem(self, img):
                if not usb.present or not self.aberta:
                    raise OSError("USB desconectado")
                usb.frames += 1
                time.sleep(0.002)

            def fechar(self):
                if self.aberta:
                    self.aberta = False
                    with usb._lock:
                        usb.claimed -= 1
                        usb.releases += 1

        def procurar():
            usb.enumerations += 1
            if usb.enum_error:
                raise usb.enum_error
            return ["dev"] * usb.devices if usb.present else []

        def transporte(dev):
            if usb.transport_error:
                raise usb.transport_error
            return object()

        self.ombro = types.SimpleNamespace(
            problema=lambda: None, procurar=procurar,
            problema_nos_descritores=lambda dev: "descritor" if usb.bad_descriptors else None,
            TransporteUsb=transporte, TelaTurUsb=Screen)


class Source:
    """Roster e leitura de atividade fictícios, com falhas programáveis."""

    def __init__(self):
        self.roster_error, self.roster_fail_n, self.read_error, self.gen = None, 0, None, GEN
        self.working, self.roster_calls = {}, 0
        self.generations = []

    def roster(self, cid):
        self.roster_calls += 1
        if self.roster_fail_n > 0:
            self.roster_fail_n -= 1
            raise (self.roster_error or eo.SourceUnavailable("simulada"))
        return self.gen, ("CANAL", "h1", list(MEMBERS))

    def read(self, cid, ids):
        if self.read_error:
            raise self.read_error
        return self.gen, dict(self.working), []


class FakeServer:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


@needs_oa
class Lifecycle(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-rt-")
        self.d = Path(os.path.realpath(self._tmp.name))
        self.addCleanup(self._tmp.cleanup)
        for target, value in ((rt, {"BACKOFF_MIN_S": 0.02, "BACKOFF_MAX_S": 0.08}), (es, {"PRESENCE_S": 0.1})):
            patcher = mock.patch.multiple(target, **value)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"ECHO_HOME": str(self.d / "home")})
        env.start()
        self.addCleanup(env.stop)
        self.usb, self.src = Usb(), Source()
        self.hubs, self.servers, self.banners = [], [], []
        real_view = ed.build_view

        def spy_view(*a, **k):
            view = real_view(*a, **k)
            if view.banner:
                self.banners.append(view.banner)
            return view
        self.args = types.SimpleNamespace(channel_id="canal-x", flip=False, capture=True, capture_root=self.d / "vf",
                                          fps=15, interval=0.1, metrics=False)

        def fake_capture(args, err, clock):
            hub, server = ec.Hub(clock), FakeServer()
            self.hubs.append(hub)
            self.servers.append(server)
            return hub, server
        for p in (mock.patch.object(ev, "build_view", spy_view), mock.patch.object(es, "_start_capture", fake_capture)):
            p.start()
            self.addCleanup(p.stop)
        self.log = rt.Log(self.d / "logs" / "echo.log")
        self.stop = threading.Event()
        self.thread = self.error = None

    def log_text(self):
        try:
            return (self.d / "logs" / "echo.log").read_text()
        except OSError:
            return ""

    def start(self, usb=None):
        service = rt.Service(self.args, self.log, self.stop, (usb or self.usb).ombro, read=self.src.read, roster=self.src.roster)

        def target():
            try:
                self.code = service.run()
            except BaseException as e:  # noqa: BLE001
                self.error = e
        self.service = service
        self.thread = threading.Thread(target=target, name="svc")
        self.thread.start()
        self.addCleanup(self.finish)
        return service

    def finish(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=10)

    def stopped(self, limit=3.0):
        self.stop.set()
        t0 = time.monotonic()
        self.thread.join(timeout=limit)
        self.assertFalse(self.thread.is_alive(), "o serviço não parou")
        return time.monotonic() - t0

    # ------------------------------------------------------------ classificação
    def test_classification_absent_busy_and_error_are_distinct(self):
        u = self.usb
        u.present = False
        self.assertEqual(rt.classify(u.ombro)[0], rt.ABSENT)
        u.present = True
        u.busy = OSError(errno.EBUSY, "ocupado")
        self.assertEqual(rt.classify(u.ombro)[0], rt.BUSY)
        u.busy = OSError(errno.EACCES, "sem acesso")
        self.assertEqual(rt.classify(u.ombro)[0], rt.BUSY)
        u.busy = None
        for setup in (lambda: setattr(u, "open_error", OSError(errno.EIO, "io")), lambda: setattr(u, "bad_descriptors", True),
                      lambda: setattr(u, "devices", 2), lambda: setattr(u, "enum_error", RuntimeError("libusb")),
                      lambda: setattr(u, "transport_error", OSError("bloqueado"))):
            u.open_error = u.enum_error = u.transport_error = None
            u.bad_descriptors, u.devices = False, 1
            setup()
            kind, tela, detail = rt.classify(u.ombro)
            self.assertEqual((kind, tela), (rt.ERROR, None), detail)
            self.assertEqual(u.claimed, 0)
        u.open_error = u.enum_error = u.transport_error = None
        u.bad_descriptors, u.devices = False, 1
        kind, tela, _ = rt.classify(u.ombro)
        self.assertEqual(kind, rt.READY)
        tela.fechar()
        self.assertEqual((u.claimed, u.releases), (0, 1))

    def test_missing_driver_dependencies_are_an_error_not_a_crash(self):
        u = self.usb
        u.ombro.problema = lambda: "falta o PyCryptodome"
        self.assertEqual(rt.classify(u.ombro)[0], rt.ERROR)

    # ------------------------------------------------------------ espera
    def test_absent_screen_waits_without_render_sqlite_or_repeated_logs(self):
        self.usb.present = False
        with mock.patch.object(es, "session", side_effect=AssertionError("renderizou sem tela")), \
                mock.patch.object(ev, "render_mascot_view", side_effect=AssertionError("render")), \
                mock.patch.object(odb, "_read_openbot", side_effect=AssertionError("SQLite")):
            self.start()
            self.assertTrue(wait_for(lambda: self.usb.enumerations >= 4))
            self.assertLess(self.stopped(), 1.0)
        self.assertEqual((self.src.roster_calls, self.usb.frames, self.usb.claims, self.hubs), (0, 0, 0, []))
        self.assertEqual(self.log_text().count("ausente"), 1)                    # uma linha por mudança, não por tentativa
        self.assertIsNone(self.error)

    def test_busy_screen_is_never_claimed_sent_to_or_read_for(self):
        self.usb.busy = OSError(errno.EBUSY, "Ombro")
        self.start()
        self.assertTrue(wait_for(lambda: self.usb.attempts >= 4))
        self.assertEqual((self.usb.frames, self.usb.claims, self.src.roster_calls), (0, 0, 0))
        self.assertEqual(self.log_text().count("ocupada"), 1)
        self.usb.busy = None                                                      # o Ombro liberou
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))   # quadro estático: um envio basta
        self.assertEqual(self.usb.max_claimed, 1)
        self.assertEqual(self.stopped() < 3, True)
        self.assertEqual(self.usb.claimed, 0)

    def test_screen_with_error_keeps_waiting_and_recovers(self):
        self.usb.open_error = OSError(errno.EIO, "io")
        self.start()
        self.assertTrue(wait_for(lambda: self.usb.attempts >= 3))
        self.assertEqual(self.log_text().count("erro"), 1)
        self.usb.open_error = None
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))

    def test_backoff_is_capped_and_resets(self):
        with mock.patch.multiple(rt, BACKOFF_MIN_S=1.0, BACKOFF_MAX_S=5.0):
            b = rt.Backoff()
            self.assertEqual([b.next() for _ in range(6)], [1, 2, 4, 5, 5, 5])
            b.reset()
            self.assertEqual(b.next(), 1)

    def test_backoff_survives_a_very_long_absence(self):
        # regressão: 2 ** n estourava o float em n=1024 (~85 min de tela ausente) e derrubava o serviço
        with mock.patch.multiple(rt, BACKOFF_MIN_S=1.0, BACKOFF_MAX_S=5.0):
            b = rt.Backoff()
            for _ in range(5000):
                self.assertLessEqual(b.next(), 5.0)
            self.assertEqual(b.next(), 5.0)
            b.n = 10 ** 6                      # estado absurdo também não derruba
            self.assertEqual(b.next(), 5.0)
            b.reset()
            self.assertEqual(b.next(), 1.0)

    # ------------------------------------------------------------ reconexão e perda
    @static_unknown
    def test_three_reconnections_with_static_frame_release_and_never_overlap(self):
        self.start()
        for cycle in range(3):
            self.assertTrue(wait_for(lambda: self.usb.claims == cycle + 1 and self.usb.frames > 0), cycle)
            hub = self.hubs[-1]
            self.assertTrue(wait_for(lambda: hub.rev > 0))
            epoch = hub.begin()                                                   # captura possível durante a sessão
            sent = self.usb.frames
            time.sleep(0.4)                                                        # quadro estático: nada novo é enviado
            self.assertEqual(self.usb.frames, sent)
            self.usb.present = False                                              # desconexão SEM nenhum envio para falhar
            self.assertTrue(wait_for(lambda: self.usb.releases == cycle + 1), "interface não liberada")
            self.assertTrue(wait_for(lambda: self.servers[cycle].closed))
            with self.assertRaises(ec.CaptureError):                              # nenhuma captura antiga recuperável
                hub.begin()
            with self.assertRaises(ec.CaptureError):
                hub.take(epoch)
            self.assertEqual(self.usb.claimed, 0)
            self.usb.frames = 0
            self.usb.present = True
        self.assertTrue(wait_for(lambda: self.usb.claims == 4 and len(self.hubs) == 4))   # o hub nasce depois da tela
        self.assertEqual(len({h.generation for h in self.hubs}), 4)               # geração opaca nova a cada sessão
        self.assertEqual(self.usb.max_claimed, 1)
        self.assertIsNone(self.error)

    def test_disconnect_during_animation_ends_session_and_releases(self):
        self.src.working = {"h1": "claude"}
        self.start()
        self.assertTrue(wait_for(lambda: self.usb.frames >= 5))
        self.usb.present = False
        self.assertTrue(wait_for(lambda: self.usb.releases == 1))
        self.assertTrue(wait_for(lambda: self.servers[0].closed))
        self.assertEqual(self.service.counts.get(es.OUT_USB), 1)
        self.usb.present = True
        self.assertTrue(wait_for(lambda: self.usb.claims == 2 and self.usb.frames > 0))

    def test_disconnect_during_a_pending_capture_invalidates_it(self):
        self.src.working = {"h1": "claude"}
        self.start()
        self.assertTrue(wait_for(lambda: self.hubs and self.hubs[0].rev > 0 and self.usb.frames > 3))
        hub = self.hubs[0]
        epoch = hub.begin()
        self.usb.present = False
        self.assertTrue(wait_for(lambda: self.usb.releases == 1))
        self.assertFalse(hub.still(epoch))
        with self.assertRaises(ec.CaptureError):
            hub.take(epoch)

    # ------------------------------------------------------------ fonte
    def test_source_missing_at_start_shows_banner_once_keeps_screen_and_recovers(self):
        self.src.roster_fail_n = 4
        self.start()
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1 and self.src.roster_calls >= 5))
        self.assertEqual(self.banners.count("FONTE INDISPONÍVEL: dados anteriores ocultados"), 1)
        self.assertEqual((self.usb.claims, self.usb.releases), (1, 0))          # a tela segue assumida, sem relançar
        self.assertEqual(self.log_text().count("fonte do OpenBot indisponível"), 1)

    def test_source_lost_and_back_rereads_composition_with_new_generation_and_old_capture_dies(self):
        self.src.working = {"h1": "claude"}
        self.start()
        self.assertTrue(wait_for(lambda: self.hubs and self.usb.frames > 3))
        first = self.hubs[0]
        epoch = first.begin()
        self.src.read_error = eo.SourceUnavailable("simulada")
        self.assertTrue(wait_for(lambda: not first.still(epoch)))                  # invalidada na hora da perda
        with self.assertRaises(ec.CaptureError):
            first.take(epoch)
        self.assertTrue(wait_for(lambda: "FONTE INDISPONÍVEL: dados anteriores ocultados" in self.banners))
        self.src.read_error = None
        self.assertTrue(wait_for(lambda: len(self.hubs) == 2), "a composição não foi relida")
        self.assertEqual(self.src.roster_calls, 2)
        self.assertEqual(self.usb.releases, 0)                                     # sem soltar a tela por causa da fonte
        self.assertNotEqual(first.generation, self.hubs[1].generation)
        self.assertTrue(self.servers[0].closed)

    def test_reread_order_is_not_lost_when_the_frame_loop_is_slower_than_the_reads(self):
        """CP 026-A1: a leitura saudável seguinte apagava o pedido de releitura se o laço ainda estivesse no envio de um quadro."""
        guard = 30.0                                                               # só contra deadlock; a ordem vem dos eventos
        hold, held, release, healthy = threading.Event(), threading.Event(), threading.Event(), []
        self.addCleanup(release.set)
        real_read = self.src.read

        def read(cid, ids):
            result = real_read(cid, ids)
            healthy.append(1)
            return result
        self.src.read = read

        class Slow(self.usb.ombro.TelaTurUsb):
            def enviar_imagem(self, img):
                if hold.is_set() and not held.is_set():
                    held.set()
                    release.wait(guard)
                return super().enviar_imagem(img)
        self.usb.ombro.TelaTurUsb = Slow
        self.src.working = {"h1": "claude"}                                        # animado: há sempre um próximo envio
        self.start()
        self.assertTrue(wait_for(lambda: self.hubs and self.hubs[0].rev > 0 and self.usb.frames > 3))
        epoch = self.hubs[0].begin()
        hold.set()
        self.assertTrue(held.wait(guard))
        self.src.read_error = eo.SourceUnavailable("simulada")
        self.assertTrue(wait_for(lambda: not self.hubs[0].still(epoch)))
        before = len(healthy)
        self.src.read_error = None                                                 # com o envio ainda preso, a fonte volta e...
        self.assertTrue(wait_for(lambda: len(healthy) - before >= 3                # ...ou leituras seguintes já publicaram por cima,
                                 or (len(healthy) > before and not any(t.name == "echo-acquirer" for t in threading.enumerate()))))   # ou o pedido foi o último retrato
        release.set()
        self.assertTrue(wait_for(lambda: len(self.hubs) == 2), "o pedido de releitura se perdeu")
        self.assertEqual((self.src.roster_calls, self.usb.releases), (2, 0))

    def test_changed_source_generation_rereads_composition(self):
        self.start()
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1 and self.hubs))
        self.src.gen = (2, 2)
        self.assertTrue(wait_for(lambda: self.src.roster_calls >= 2 and len(self.hubs) == 2))

    def test_source_permission_and_source_errors_are_waits_with_banner(self):
        for error, text in ((PermissionError("x"), "FONTE RECUSADA"), (eo.SourceError("x"), "FONTE COM ERRO")):
            self.banners.clear()
            self.src.roster_error, self.src.roster_fail_n = error, 3
            self.src.roster_calls = 0
            if self.thread is None:
                self.start()
            else:                                                                  # força nova sessão de espera
                self.usb.present = False
                self.assertTrue(wait_for(lambda: self.usb.claimed == 0))
                self.usb.present = True
            self.assertTrue(wait_for(lambda: any(b.startswith(text) for b in self.banners)), text)
            self.assertTrue(wait_for(lambda: self.src.roster_calls >= 4))

    # ------------------------------------------------------------ falhas na abertura e arrumação
    def test_unexpected_error_in_composition_releases_the_screen(self):
        self.src.roster = lambda cid: (_ for _ in ()).throw(RuntimeError("bug"))
        self.start()
        self.thread.join(timeout=5)
        self.assertIsInstance(self.error, RuntimeError)
        self.assertEqual((self.usb.claimed, self.usb.releases), (0, 1))

    def test_failure_in_session_setup_closes_capture_and_screen(self):
        with mock.patch.object(es.em, "build", side_effect=RuntimeError("etapa de abertura")):
            self.start()
            self.thread.join(timeout=5)
        self.assertIsInstance(self.error, RuntimeError)
        self.assertEqual((self.usb.claimed, self.usb.releases), (0, 1))
        self.assertTrue(self.servers and all(s.closed for s in self.servers))
        with self.assertRaises(ec.CaptureError):
            self.hubs[0].begin()

    def test_each_opening_step_failure_is_a_wait_never_a_claim(self):
        for name, setup in (("procurar", lambda u: setattr(u, "enum_error", OSError("usb"))),
                            ("transporte", lambda u: setattr(u, "transport_error", OSError("bloqueado"))),
                            ("abrir", lambda u: setattr(u, "open_error", OSError(errno.EIO, "io"))),
                            ("descritores", lambda u: setattr(u, "bad_descriptors", True)),
                            ("duas telas", lambda u: setattr(u, "devices", 2))):
            usb, stop = Usb(), threading.Event()
            setup(usb)
            service = rt.Service(self.args, self.log, stop, usb.ombro, read=self.src.read, roster=self.src.roster)
            t = threading.Thread(target=service.run)
            t.start()
            time.sleep(0.15)
            stop.set()
            t.join(timeout=3)
            self.assertFalse(t.is_alive(), name)
            self.assertEqual((usb.claims, usb.frames, usb.claimed), (0, 0, 0), name)

    # ------------------------------------------------------------ sinais
    def run_main(self, usb, signal_after, ready, extra=(), release=None):
        """rt.main na thread principal, com SIGTERM real entregue por outra thread quando `ready()` vale."""
        before = signal.getsignal(signal.SIGTERM)
        err = io.StringIO()

        def sender():
            wait_for(ready, 10)
            time.sleep(signal_after)
            os.kill(os.getpid(), signal.SIGTERM)
        t = threading.Thread(target=sender)
        t.start()
        code = rt.main(["--channel-id", "canal-x", "--ombro-dir", str(self.d), "--stderr", *extra], err=err, ombro=usb.ombro,
                       read=self.src.read, roster=self.src.roster)
        t.join()
        if release:
            release()
        self.assertIs(signal.getsignal(signal.SIGTERM), before)                   # o tratador foi restaurado
        lock = rt.InstanceLock()
        lock.acquire()                                                              # a trava foi liberada
        lock.release()
        return code, err.getvalue()

    def test_sigterm_while_waiting_for_absent_and_busy_screen_exits_zero(self):
        for setup in (lambda u: setattr(u, "present", False), lambda u: setattr(u, "busy", OSError(errno.EBUSY, "o"))):
            usb = Usb()
            setup(usb)
            code, _ = self.run_main(usb, 0.05, lambda: usb.enumerations >= 2 or usb.attempts >= 2)
            self.assertEqual((code, usb.claimed, usb.frames), (0, 0, 0))

    def test_sigterm_in_operation_exits_zero_with_goodbye_frame_and_clean_release(self):
        self.src.working = {"h1": "claude"}
        usb = self.usb
        code, err = self.run_main(usb, 0.1, lambda: usb.frames >= 5, extra=("--capture",))
        self.assertEqual(code, 0)
        self.assertEqual((usb.claimed, usb.releases), (0, 1))
        self.assertIn("ECHO ENCERRADO: dados não são atuais", self.banners)
        self.assertTrue(all(s.closed for s in self.servers))
        self.assertNotIn("canal-x", err)
        self.assertNotIn("h1", err)

    def test_sigterm_in_manual_mode_is_like_ctrl_c(self):
        before = signal.getsignal(signal.SIGTERM)
        started = threading.Event()

        def fake_run(args, err, ombro=None):
            started.set()
            threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGTERM)).start()   # só com o tratador já instalado
            time.sleep(5)                                                          # só um SIGTERM o interrompe
            return 99
        args = ["--usb", "--mascots", "--channel-id", "c", "--ombro-dir", "/x", "--screen-released"]
        with mock.patch.object(es, "run", fake_run):
            t0 = time.monotonic()
            self.assertEqual(ed.main(args, out=io.StringIO()), 0)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertTrue(started.is_set())
        self.assertIs(signal.getsignal(signal.SIGTERM), before)

    # ------------------------------------------------------------ instância única
    def test_second_instance_is_refused_in_manual_mode_and_waits_in_service_mode(self):
        holder = rt.InstanceLock()
        holder.acquire()
        released = []
        self.addCleanup(lambda: released or holder.release())
        err = io.StringIO()
        with mock.patch.object(sc, "load_ombro", side_effect=AssertionError("tocou no driver")), \
                mock.patch.object(es, "run", side_effect=AssertionError("rodou")):
            code = ed.main(["--usb", "--mascots", "--channel-id", "c", "--ombro-dir", "/x", "--screen-released"],
                           out=io.StringIO(), err=err)
        self.assertEqual(code, rt.EX_BUSY)
        self.assertIn("outra instância", err.getvalue())
        usb = Usb()
        with mock.patch.object(sc, "load_ombro", side_effect=AssertionError("tocou no driver")):
            code, text = self.run_main(usb, 0.05, lambda: True, release=lambda: (holder.release(), released.append(1)))
        self.assertEqual((code, usb.enumerations, usb.attempts), (0, 0, 0))
        self.assertIn("aguardando", text)

    def test_manual_mode_releases_the_lock_when_done(self):
        with mock.patch.object(es, "run", return_value=0):
            self.assertEqual(ed.main(["--usb", "--mascots", "--channel-id", "c", "--ombro-dir", "/x", "--screen-released"],
                                     out=io.StringIO()), 0)
        lock = rt.InstanceLock()
        lock.acquire()
        lock.release()


class Pieces(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-rt-")
        self.d = Path(os.path.realpath(self._tmp.name))
        self.addCleanup(self._tmp.cleanup)

    def test_log_is_private_limited_rotated_and_single_line(self):
        log = rt.Log(self.d / "logs" / "echo.log", limit=300)
        for i in range(40):
            log.line("linha %d\x1b[31m\nsegunda" % i)
        log.line("x" * 5000)
        main, backup = self.d / "logs" / "echo.log", self.d / "logs" / "echo.log.1"
        self.assertTrue(backup.exists())
        self.assertLess(main.stat().st_size, 300 + rt.LOG_LINE_MAX + 100)
        self.assertEqual(os.stat(main).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(main.parent).st_mode & 0o777, 0o700)
        text = main.read_text() + backup.read_text()
        self.assertNotIn("\x1b", text)
        self.assertTrue(all(len(line) <= rt.LOG_LINE_MAX + 40 for line in text.splitlines()))
        log.write("parcial sem quebra")
        log.write(" completa\n")
        self.assertIn("parcial sem quebra completa", main.read_text())

    def test_private_dir_rejects_loose_modes_and_links(self):
        loose = self.d / "loose"
        loose.mkdir(mode=0o755)
        os.chmod(loose, 0o755)
        with self.assertRaises(OSError):
            rt.private_dir(loose)
        link = self.d / "link"
        link.symlink_to(loose)
        with self.assertRaises(OSError):
            rt.private_dir(link)
        rt.private_dir(self.d / "a" / "b")
        self.assertEqual(os.stat(self.d / "a" / "b").st_mode & 0o777, 0o700)

    def test_instance_lock_is_exclusive_and_reusable(self):
        a, b = rt.InstanceLock(self.d / "h"), rt.InstanceLock(self.d / "h")
        a.acquire()
        with self.assertRaises(rt.InstanceBusy):
            b.acquire()
        a.release()
        b.acquire()
        b.release()

    @unittest.skipUnless(OMBRO.is_dir(), "referência do Ombro ausente")
    def test_verify_driver_dir_checks_pins_without_executing(self):
        self.assertTrue(rt.verify_driver_dir(OMBRO))
        copy = self.d / "drv"
        copy.mkdir()
        for name in ed.OMBRO_PINS:
            (copy / name).write_bytes((OMBRO / name).read_bytes())
        self.assertTrue(rt.verify_driver_dir(copy))
        (copy / "tur_usb.py").write_bytes(b"# alterado\n")
        self.assertFalse(rt.verify_driver_dir(copy))
        self.assertEqual(rt.main(["verify-driver", str(copy)], err=io.StringIO()), 6)
        (copy / "tur_usb.py").unlink()
        self.assertFalse(rt.verify_driver_dir(copy))

    def test_main_refuses_bad_arguments_and_tampered_driver(self):
        with mock.patch.dict(os.environ, {"ECHO_HOME": str(self.d / "h")}):
            for argv in (["--channel-id", "bad id!", "--ombro-dir", str(self.d)],
                         ["--channel-id", "ok", "--ombro-dir", str(self.d), "--interval", "0.1"]):
                with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
                    rt.main(argv, err=io.StringIO())
                self.assertEqual(e.exception.code, 2)
            if em.available():
                err = io.StringIO()
                code = rt.main(["--channel-id", "ok", "--ombro-dir", str(self.d), "--stderr"], err=err, install_signals=False)
                self.assertEqual(code, 6)
                self.assertIn("recusado", err.getvalue())

    def test_runtime_does_not_depend_on_a_checkout_or_ombro_runtime(self):
        text = (ROOT / "echo_runtime.py").read_text()
        for forbidden in ("ombro-screen", "Ombro.app", "sys.path.insert", "subprocess", "os.system"):
            self.assertNotIn(forbidden, text)


class FakeUsage:
    """Consulta do Grok fictícia: só registra início/parada e devolve o cartão que o teste escolher."""

    def __init__(self, usb):
        self.usb, self.events, self.current = usb, [], eg.UNAVAILABLE

    def start(self):
        self.events.append(("start", self.usb.claimed))

    def stop(self):
        self.events.append(("stop", self.usb.claimed))

    def card(self):
        return self.current


@needs_oa
class GrokLifecycle(Lifecycle):
    """CP 013: a consulta da franquia acompanha a posse da tela e o cartão redesenha o quadro estático."""

    def launch(self, usage):
        self.rendered = []
        real = ed.render_mascot_view

        def spy(view, *a):
            self.rendered.append(view)
            return real(view, *a)
        patcher = mock.patch.object(ev, "render_mascot_view", spy)
        patcher.start()
        self.addCleanup(patcher.stop)
        service = rt.Service(self.args, self.log, self.stop, self.usb.ombro, read=self.src.read, roster=self.src.roster,
                             usage=usage)
        self.thread = threading.Thread(target=service.run, name="svc")
        self.thread.start()
        self.addCleanup(self.finish)

    def cards(self):
        return [v.usage for v in self.rendered]

    def test_no_query_without_the_screen_then_start_on_ready_stop_on_disconnect_and_again_on_reconnect(self):
        usage = FakeUsage(self.usb)
        self.usb.present = False
        self.launch(usage)
        self.assertTrue(wait_for(lambda: self.usb.enumerations >= 3))
        self.assertEqual(usage.events, [])
        self.usb.busy = OSError(errno.EBUSY, "ocupada")
        self.usb.present = True
        self.assertTrue(wait_for(lambda: self.usb.attempts >= 2))
        self.assertEqual(usage.events, [])
        self.usb.busy = None
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        self.assertEqual(usage.events, [("start", 1)])
        self.usb.present = False
        self.assertTrue(wait_for(lambda: len(usage.events) == 2))
        self.assertEqual(usage.events[-1], ("stop", 0))            # tela já liberada
        self.usb.present = True
        self.assertTrue(wait_for(lambda: len(usage.events) == 3))
        self.stopped()
        self.assertEqual([e for e, _ in usage.events], ["start", "stop", "start", "stop"])

    @static_unknown
    def test_static_frame_is_resent_when_percent_countdown_or_staleness_change_and_only_then(self):
        usage = FakeUsage(self.usb)
        usage.current = eg.Card("ok", 72, "semanal", "2d 4h")
        self.launch(usage)
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        time.sleep(0.6)                                             # várias aquisições e períodos de quadro
        self.assertEqual(self.usb.frames, 1)
        for card in (eg.Card("ok", 71, "semanal", "2d 4h"), eg.Card("ok", 71, "semanal", "2d 3h"), eg.STALE,
                     eg.UNAVAILABLE, eg.Card("ok", 5, "mensal", "")):
            before = self.usb.frames
            usage.current = card
            self.assertTrue(wait_for(lambda: self.usb.frames > before), card)
            time.sleep(0.3)
            self.assertEqual((self.usb.frames, self.cards()[-1]), (before + 1, card))
            self.assertIn("Grok", self.rendered[-1].providers)
        self.stopped()
        self.assertIn('"state_changes": 0', self.log_text() or '"state_changes": 0')
        self.assertIsNone(self.cards()[-1])                        # quadro "encerrado" não mostra franquia

    def test_source_unavailable_hides_the_card(self):
        usage = FakeUsage(self.usb)
        usage.current = eg.Card("ok", 72, "semanal", "2d 4h")
        self.launch(usage)
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        self.src.read_error = eo.SourceUnavailable("simulada")
        self.assertTrue(wait_for(lambda: self.rendered and self.rendered[-1].banner))
        self.assertIsNone(self.rendered[-1].usage)
        self.assertEqual(self.rendered[-1].providers, ())

    @static_unknown
    def test_antigravity_cards_follow_the_screen_and_resend_the_static_frame_only_on_change(self):
        import echo_agy_usage as ea
        grok, agy = FakeUsage(self.usb), FakeUsage(self.usb)
        grok.current = eg.Card("ok", 72, "semanal", "2d 4h")
        two = ea.cards_of((ea.Entry("Pro", eg.Sample(72, "5h", None, 1.0, 1.0)), ea.Entry("Pro", eg.Sample(40, "semanal", None, 1.0, 1.0))),
                          1.0, 1.0)
        agy.current = two
        self.launch(ea.Usages(grok, agy))
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        time.sleep(0.6)
        self.assertEqual(self.usb.frames, 1)                         # nada mudou: nenhum reenvio
        view = self.rendered[-1]
        self.assertEqual((view.usage, view.agy), (grok.current, two))
        self.assertIn("Antigravity 5h", view.providers)
        for change in (ea.cards_of(None, 0, 0), ea.cards_of((ea.Entry("Pro", eg.Sample(71, "5h", None, 1.0, 1.0)),), 1.0, 1.0)):
            before = self.usb.frames
            agy.current = change
            self.assertTrue(wait_for(lambda: self.usb.frames > before))
            time.sleep(0.3)
            self.assertEqual((self.usb.frames, self.rendered[-1].agy, self.rendered[-1].usage), (before + 1, change, grok.current))
        before = self.usb.frames
        grok.current = eg.STALE                                       # estado do Grok independente do Antigravity
        self.assertTrue(wait_for(lambda: self.usb.frames > before))
        self.assertEqual((self.rendered[-1].usage, self.rendered[-1].agy), (eg.STALE, change))
        self.stopped()
        self.assertEqual([e for e, _ in grok.events], ["start", "stop"])
        self.assertEqual([e for e, _ in agy.events], ["start", "stop"])
        self.assertEqual(agy.events[0], ("start", 1))                 # só com a tela assumida
        self.assertEqual(agy.events[-1], ("stop", 0))

    @static_unknown
    def test_codex_cards_follow_the_screen_replace_the_generic_label_and_keep_the_others(self):
        import echo_agy_usage as ea
        import echo_codex_usage as ec
        grok, agy, codex = FakeUsage(self.usb), FakeUsage(self.usb), FakeUsage(self.usb)
        grok.current = eg.Card("ok", 72, "semanal", "2d 4h")
        agy.current = ea.cards_of((ea.Entry("Pro", eg.Sample(72, "5h", None, 1.0, 1.0)),), 1.0, 1.0)
        two = ec.cards_of((ea.Entry("Codex", eg.Sample(72, "5h", None, 1.0, 1.0)), ea.Entry("Codex", eg.Sample(40, "semanal", None, 1.0, 1.0))),
                          1.0, 1.0)
        codex.current = two
        self.launch(ea.Usages(grok, agy, codex))
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        time.sleep(0.6)
        self.assertEqual(self.usb.frames, 1)                         # nada mudou: nenhum reenvio
        view = self.rendered[-1]
        self.assertEqual((view.usage, view.agy), (grok.current, agy.current + two))
        self.assertIn("Codex 5h", view.providers)
        self.assertNotIn("Codex", view.providers)
        before = self.usb.frames
        codex.current = ec.cards_of(None, 0, 0)
        self.assertTrue(wait_for(lambda: self.usb.frames > before))
        time.sleep(0.3)
        self.assertEqual((self.usb.frames, self.rendered[-1].usage, self.rendered[-1].providers.count("Codex")), (before + 1, grok.current, 1))
        self.stopped()
        for u in (grok, agy, codex):
            self.assertEqual([e for e, _ in u.events], ["start", "stop"])
            self.assertEqual((u.events[0], u.events[-1]), (("start", 1), ("stop", 0)))

    def test_codex_alone_hides_with_the_source_banner(self):
        import echo_agy_usage as ea
        import echo_codex_usage as ec
        codex = FakeUsage(self.usb)
        codex.current = ec.cards_of(None, 0, 0)
        self.launch(ea.Usages(None, None, codex))
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        self.assertEqual(self.rendered[-1].providers, ("Codex",))
        self.src.read_error = eo.SourceUnavailable("simulada")
        self.assertTrue(wait_for(lambda: self.rendered and self.rendered[-1].banner))
        self.assertEqual((self.rendered[-1].agy, self.rendered[-1].providers), ((), ()))

    def test_antigravity_alone_hides_with_the_source_banner(self):
        import echo_agy_usage as ea
        agy = FakeUsage(self.usb)
        agy.current = ea.cards_of(None, 0, 0)
        self.launch(ea.Usages(None, agy))
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        self.assertEqual(self.rendered[-1].providers, ("Antigravity",))
        self.src.read_error = eo.SourceUnavailable("simulada")
        self.assertTrue(wait_for(lambda: self.rendered and self.rendered[-1].banner))
        self.assertEqual((self.rendered[-1].agy, self.rendered[-1].providers), ((), ()))

    def cli(self, body):
        path = self.d / "grok"
        path.write_text("#!/bin/sh\necho $$ >> '%s'\n%s\n" % (self.d / "pids", body))
        path.chmod(0o755)
        return str(path)

    def pids(self):
        f = self.d / "pids"
        return [int(x) for x in f.read_text().split()] if f.exists() else []

    def test_disconnect_cancels_and_reaps_the_query_in_progress(self):
        usage = eg.GrokUsage(self.cli("exec sleep 30"), log=self.log.line, min_gap=0)
        self.launch(usage)
        self.assertTrue(wait_for(lambda: self.pids()))
        self.usb.present = False
        self.assertTrue(wait_for(lambda: not usage._thread.is_alive(), 5))
        with self.assertRaises(ProcessLookupError):
            os.kill(self.pids()[0], 0)
        self.assertEqual(self.usb.claimed, 0)

    def test_unavailable_grok_leaves_echo_running_with_neutral_card_and_one_fixed_log_line(self):
        usage = eg.GrokUsage(self.cli("echo SEGREDO; echo SEGREDO >&2; exit 1"), log=self.log.line)
        self.launch(usage)
        self.assertTrue(wait_for(lambda: self.pids() and "consumo Grok" in self.log_text()))
        self.assertTrue(wait_for(lambda: self.usb.frames >= 1))
        self.assertEqual(self.cards()[-1], eg.UNAVAILABLE)
        self.stopped()
        text = self.log_text()
        self.assertEqual(text.count("consumo Grok: indisponível (falha na consulta)"), 1)
        self.assertNotIn("SEGREDO", text)
        self.assertEqual(len(self.pids()), 1)                       # próxima tentativa só no ciclo seguinte

    def test_grok_bin_is_optional_and_must_be_absolute(self):
        seen = []

        class Spy:
            def __init__(self, *a):
                seen.append(a[-1])

            def run(self):
                return 0
        base = ["--channel-id", "c", "--ombro-dir", str(self.d), "--stderr"]
        with mock.patch.object(rt, "Service", Spy):
            for extra in ((), ("--grok-bin", "/nao/existe/grok")):
                self.assertEqual(rt.main(base + list(extra), err=io.StringIO(), ombro=self.usb.ombro,
                                         install_signals=False), 0)
            with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                rt.main(base + ["--grok-bin", "grok"], err=io.StringIO(), ombro=self.usb.ombro, install_signals=False)
        self.assertIsNone(seen[0])
        self.assertEqual(seen[1].path, "/nao/existe/grok")
        with mock.patch.object(rt, "Service", Spy):
            self.assertEqual(rt.main(base + ["--agy-bin", "/nao/existe/agy"], err=io.StringIO(), ombro=self.usb.ombro,
                                     install_signals=False), 0)
            with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                rt.main(base + ["--agy-bin", "agy"], err=io.StringIO(), ombro=self.usb.ombro, install_signals=False)
        self.assertEqual((seen[2].agy.path, seen[2].grok), ("/nao/existe/agy", None))
        with mock.patch.object(rt, "Service", Spy):
            self.assertEqual(rt.main(base + ["--codex-bin", "/nao/existe/codex"], err=io.StringIO(), ombro=self.usb.ombro,
                                     install_signals=False), 0)
            with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                rt.main(base + ["--codex-bin", "codex"], err=io.StringIO(), ombro=self.usb.ombro, install_signals=False)
            self.assertEqual(rt.main(base + ["--grok-bin", "/g", "--agy-bin", "/a", "--codex-bin", "/c"], err=io.StringIO(),
                                     ombro=self.usb.ombro, install_signals=False), 0)
        self.assertEqual((seen[3].codex.path, seen[3].grok, seen[3].agy), ("/nao/existe/codex", None, None))
        self.assertEqual((seen[4].grok.path, seen[4].agy.path, seen[4].codex.path), ("/g", "/a", "/c"))


for _name in [n for n in vars(Lifecycle) if n.startswith("test_")]:
    setattr(GrokLifecycle, _name, None)


if __name__ == "__main__":
    unittest.main()
