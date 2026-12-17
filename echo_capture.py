"""Echo CP 010-B: feedback visual sob demanda a partir do quadro aceito pelo driver.

Hub    : um único slot com a cópia do último quadro aceito e a validade da fonte (revisão e interrupções).
Server : socket Unix privado no próprio processo do Echo, um pedido por vez; codifica e grava fora do laço de quadros.
Nada é gravado sem pedido. O PNG prova o quadro aceito pelo driver, não o que o painel físico exibiu.
"""
import errno
import fcntl
import json
import os
import re
import secrets
import shutil
import socket
import stat
import struct
import threading
import time
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

TTL_S = 2.0                     # sem leitura positiva por mais que isso: quadro vencido
FRESH_WAIT_S = 0.5              # espera pelo quadro da revisão corrente após uma transição normal
MAX_DURATION_S, MAX_FPS, MAX_SAMPLES = 5.0, 2.0, 10
QUOTA_PNGS, QUOTA_BYTES = 20, 32 * 1024 * 1024
RESERVE_PER_PNG, RESERVE_MANIFEST = 1024 * 1024, 16 * 1024
EXPIRY_S = 15 * 60
SOCKET_NAME, LOCK_NAME = "ctl.sock", "lock"
SOCKET_PATH_MAX = 103           # sun_path do macOS tem 104 bytes com o NUL
REQUEST_MAX, IO_TIMEOUT_S = 256, 1.0
_BATCH = re.compile(r"^(batch-\d{8}T\d{6}Z-[0-9a-f]{8}|\.tmp-[0-9a-f]{8})$")
_FILE = re.compile(r"^(frame-\d{2}\.png|manifest\.json)$")


class CaptureError(Exception):
    """Recusa de captura. A mensagem é fixa e pode ir ao cliente (sem caminhos nem dados da fonte)."""


def echo_home() -> Path:
    """Diretório privado do Echo no usuário. ECHO_HOME só existe para ensaios isolados (fixture); em produção não é definido."""
    return Path(os.environ.get("ECHO_HOME") or Path.home() / "Library" / "Application Support" / "Echo")


def default_root() -> Path:
    return echo_home() / "visual-feedback"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class Frame:
    image: object               # cópia própria, na orientação de transporte; ninguém altera
    rev: int
    number: int
    rendered_utc: str


class Hub:
    """Validade da fonte e último quadro aceito. `rev` avança a cada mudança visual ou invalidação (mesmo que o estado
    volte a ser igual); `epoch` avança só quando a validade é interrompida e derruba o lote em andamento."""

    def __init__(self, clock=time.monotonic, flip: bool = False):
        self.clock, self.flip = clock, flip
        self.generation = secrets.token_hex(8)          # opaca, por sessão
        self._cv = threading.Condition()
        self.rev = self.epoch = 0
        self._key = self._frame = None
        self._valid = self._closed = False
        self._last_ok = 0.0

    def source_ok(self, key) -> int:
        with self._cv:
            now = self.clock()
            if self._closed:
                return self.rev
            if self._valid and now - self._last_ok > TTL_S:        # houve um intervalo sem validade
                self.epoch += 1
                self._key, self._frame = None, None
            if not self._valid or key != self._key:
                self.rev += 1
                self._key = key
            self._valid, self._last_ok = True, now
            self._cv.notify_all()
            return self.rev

    def invalidate(self) -> None:
        with self._cv:
            self.rev += 1
            self.epoch += 1
            self._valid, self._key, self._frame = False, None, None
            self._cv.notify_all()

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self.invalidate()

    def publish(self, image, rev: int, number: int, rendered_utc: str) -> None:
        """Só depois de o driver aceitar o quadro. Revisão vencida é descartada."""
        with self._cv:
            if self._valid and rev == self.rev:
                self._frame = Frame(image, rev, number, rendered_utc)
                self._cv.notify_all()

    def _ok(self, epoch: int) -> bool:
        return self._valid and not self._closed and self.epoch == epoch and self.clock() - self._last_ok <= TTL_S

    def still(self, epoch: int) -> bool:
        with self._cv:
            return self._ok(epoch)

    def begin(self) -> int:
        with self._cv:
            if not self._ok(self.epoch):
                raise CaptureError("sem fonte válida")
            return self.epoch

    def take(self, epoch: int) -> Frame:
        """Quadro da revisão corrente; espera um pouco se uma transição normal ainda não chegou ao driver."""
        end = time.monotonic() + FRESH_WAIT_S
        with self._cv:
            while True:
                if not self._ok(epoch):
                    raise CaptureError("validade da fonte interrompida")
                if self._frame is not None and self._frame.rev == self.rev:
                    return self._frame
                left = end - time.monotonic()
                if left <= 0:
                    raise CaptureError("sem quadro atual aceito pelo driver")
                self._cv.wait(left)


def upright(image, flip: bool):
    """Desfaz só a rotação de transporte (sem reamostrar): 720x1280 -> 1280x720."""
    from PIL import Image
    transpose = getattr(Image, "Transpose", Image)
    return image.transpose(transpose.ROTATE_270 if flip else transpose.ROTATE_90)


def png_bytes(image) -> bytes:
    """PNG RGB de 8 bits sem filtro por linha: mesmos pixels com cerca de metade da CPU do codificador do Pillow."""
    if image.mode != "RGB":
        image = image.convert("RGB")
    width, height = image.size
    raw, row = image.tobytes(), width * 3
    data = b"".join(b"\x00" + raw[i:i + row] for i in range(0, len(raw), row))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(data, 1)) + chunk(b"IEND", b""))


def parse_request(line: bytes):
    """Devolve (nº de amostras, intervalo). Só os dois comandos, sem nenhum outro campo."""
    try:
        req = json.loads(line.decode("ascii"))
        if req == {"cmd": "screenshot"}:
            return 1, 0.0
        if set(req) == {"cmd", "duration", "fps"} and req["cmd"] == "capture":
            duration, fps = req["duration"], req["fps"]
            if all(type(v) in (int, float) for v in (duration, fps)) \
                    and 0 < duration <= MAX_DURATION_S and 0 < fps <= MAX_FPS:
                return min(MAX_SAMPLES, max(1, int(round(duration * fps)))), 1.0 / fps
    except (ValueError, TypeError, UnicodeError, RecursionError):
        pass
    raise CaptureError("pedido inválido")


# ---------------------------------------------------------------- arquivos privados
def check_root(root: Path) -> None:
    """Diretório próprio, 0700, sem link simbólico em nenhum componente."""
    info = os.lstat(root)
    if os.path.realpath(root) != os.path.abspath(root) or not stat.S_ISDIR(info.st_mode) \
            or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise CaptureError("diretório de captura sem os controles exigidos")
    if len(os.fsencode(os.path.join(root, SOCKET_NAME))) > SOCKET_PATH_MAX:
        raise CaptureError("caminho do socket longo demais para o macOS")


def _make_dir(path: Path) -> None:
    os.mkdir(path, 0o700)
    os.chmod(path, 0o700)       # independe da umask, sem mudá-la no processo


def prepare_root(root: Path) -> None:
    missing = []
    probe = Path(os.path.abspath(root))
    while not os.path.lexists(probe):
        missing.append(probe)
        probe = probe.parent
    if os.path.realpath(probe) != str(probe):
        raise CaptureError("diretório de captura sem os controles exigidos")
    for path in reversed(missing):
        _make_dir(path)
    check_root(root)


def _create(path: Path) -> int:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    os.fchmod(fd, 0o600)
    return fd


class _Budget:
    """Bytes ainda reservados para o lote."""

    def __init__(self, total: int):
        self.left = total


class _Limited:
    """Arquivo que recusa a escrita ANTES de passar da reserva."""

    def __init__(self, handle, budget: _Budget):
        self.handle, self.budget = handle, budget

    def write(self, data) -> int:
        size = len(data)
        if size > self.budget.left:
            raise CaptureError("quota de bytes do lote esgotada")
        self.budget.left -= size
        return self.handle.write(data)

    def flush(self) -> None:
        self.handle.flush()


def _entries(root: Path):
    """(caminho, nomes) dos lotes que o próprio Echo reconhece; o resto nunca é tocado."""
    with os.scandir(root) as it:
        for entry in it:
            if _BATCH.match(entry.name) and entry.is_dir(follow_symlinks=False) \
                    and entry.stat(follow_symlinks=False).st_uid == os.getuid():
                yield Path(entry.path), os.listdir(entry.path)


def usage(root: Path):
    pngs = size = 0
    for path, names in _entries(root):
        for name in names:
            try:
                size += os.lstat(path / name).st_size
                pngs += name.endswith(".png")
            except FileNotFoundError:
                pass
    return pngs, size


def remove_batches(root: Path, older_than: float = None) -> None:
    for path, names in list(_entries(root)):
        try:
            if older_than is not None and (path.name.startswith(".tmp-") or os.lstat(path).st_mtime > older_than):
                continue
            if all(_FILE.match(n) and stat.S_ISREG(os.lstat(path / n).st_mode) for n in names):
                shutil.rmtree(path)
        except OSError:
            pass


def remove_batch(path: Path) -> None:
    """Remove um lote que o próprio Echo reconhece (só arquivos esperados, regulares); qualquer dúvida preserva."""
    try:
        if _BATCH.match(path.name) and stat.S_ISDIR(os.lstat(path).st_mode) \
                and all(_FILE.match(n) and stat.S_ISREG(os.lstat(path / n).st_mode) for n in os.listdir(path)):
            shutil.rmtree(path)
    except OSError:
        pass


def _identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid


def remove_orphan(path: Path, factory=socket.socket) -> None:
    """Só remove socket próprio que recusa explicitamente a conexão e não mudou; qualquer dúvida preserva."""
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(before.st_mode) or before.st_uid != os.getuid():
        raise CaptureError("há outro arquivo no lugar do socket")
    probe = factory(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.5)
        probe.connect(str(path))
        raise CaptureError("outra instância do Echo já atende capturas")
    except OSError as e:
        if e.errno != errno.ECONNREFUSED:
            raise CaptureError("socket existente em estado ambíguo; preservado") from None
    finally:
        probe.close()
    if _identity(os.lstat(path)) != _identity(before):
        raise CaptureError("socket mudou durante a verificação; preservado")
    os.unlink(path)


# ---------------------------------------------------------------- serviço
class Server:
    def __init__(self, hub: Hub, root: Path, wall=time.time):
        self.hub, self.root, self.wall = hub, Path(os.path.abspath(root)), wall
        self.stop = threading.Event()
        self._busy = threading.Lock()
        self._plock = threading.Lock()
        self._published: list = []      # (caminho, época da fonte) dos lotes que ESTE processo publicou e ainda não removeu
        self._lock_fd = self._listener = self._socket_id = self._accept = self._worker = None

    def prepare(self) -> None:
        """Raiz privada, exclusão entre instâncias e limpeza de sobras. Não abre o socket."""
        prepare_root(self.root)
        fd = os.open(self.root / LOCK_NAME, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise CaptureError("outra instância do Echo usa o diretório de captura") from None
        self._lock_fd = fd
        remove_batches(self.root)

    def start(self) -> None:
        try:
            self.prepare()
            path = self.root / SOCKET_NAME
            remove_orphan(path)
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._listener = listener
            listener.bind(str(path))
            self._socket_id = _identity(os.lstat(path))[:2]
            os.chmod(path, 0o600)               # a raiz 0700 já protege o intervalo até aqui
            listener.listen(2)
            listener.settimeout(0.5)
            self._accept = threading.Thread(target=self._serve, name="echo-capture", daemon=True)
            self._accept.start()
        except BaseException:
            self.close()
            raise

    def _serve(self) -> None:
        while not self.stop.is_set():
            self.expire()
            self.drop_stale()
            try:
                conn, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                if self.stop.wait(0.5):
                    return
                continue
            self.dispatch(conn)

    def expire(self) -> None:
        try:
            remove_batches(self.root, older_than=self.wall() - EXPIRY_S)
        except OSError:
            pass

    def drop_stale(self) -> None:
        """Remove os lotes já publicados cuja validade da fonte foi interrompida depois (perda da fonte detectada).
        Roda no laço do serviço de captura (nunca no laço de quadros nem na aquisição); só toca lotes próprios."""
        epoch = self.hub.epoch
        with self._plock:
            stale = [p for p, e in self._published if e != epoch]
            self._published = [(p, e) for p, e in self._published if e == epoch and os.path.lexists(p)]
        for path in stale:
            remove_batch(path)

    def dispatch(self, conn) -> None:
        """Um pedido ativo; o segundo é recusado na hora, sem fila."""
        if not self._busy.acquire(blocking=False):
            self._reply(conn, {"ok": False, "error": "ocupado: já há uma captura em andamento"})
            return
        self._worker = threading.Thread(target=self._handle, args=(conn,), name="echo-capture-request", daemon=True)
        self._worker.start()

    def _handle(self, conn) -> None:
        try:
            try:
                answer = {"ok": True, **self.capture(*parse_request(self._read(conn)))}
            except CaptureError as e:
                answer = {"ok": False, "error": str(e)}
            except Exception:  # noqa: BLE001 - falha da captura nunca chega à renderização
                answer = {"ok": False, "error": "falha interna da captura"}
        finally:
            self._busy.release()
        self._reply(conn, answer)

    @staticmethod
    def _read(conn) -> bytes:
        end, data = time.monotonic() + IO_TIMEOUT_S, b""
        while b"\n" not in data:
            left = end - time.monotonic()
            if left <= 0 or len(data) > REQUEST_MAX:
                raise CaptureError("pedido inválido")
            try:
                conn.settimeout(left)
                chunk = conn.recv(REQUEST_MAX + 1)
            except OSError:
                raise CaptureError("pedido inválido") from None
            if not chunk:
                raise CaptureError("pedido inválido")
            data += chunk
        if len(data) > REQUEST_MAX:
            raise CaptureError("pedido inválido")
        return data.split(b"\n", 1)[0]

    @staticmethod
    def _reply(conn, answer: dict) -> None:
        try:
            conn.settimeout(IO_TIMEOUT_S)
            conn.sendall(json.dumps(answer).encode("ascii") + b"\n")
        except OSError:
            pass
        finally:
            conn.close()

    def capture(self, samples: int, interval: float) -> dict:
        epoch = self.hub.begin()
        self.expire()
        pngs, size = usage(self.root)
        reserve = samples * RESERVE_PER_PNG + RESERVE_MANIFEST
        if pngs + samples > QUOTA_PNGS or size + reserve > QUOTA_BYTES:
            raise CaptureError("quota cheia; aguarde a expiração dos lotes anteriores")
        token = secrets.token_hex(4)
        tmp = self.root / (".tmp-" + token)
        final = self.root / ("batch-%s-%s" % (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), token))
        budget, frames, done = _Budget(reserve), [], False
        try:
            _make_dir(tmp)
            start = time.monotonic()
            for i in range(samples):
                if self.stop.wait(max(0.0, start + i * interval - time.monotonic())):
                    raise CaptureError("Echo encerrando")
                frame = self.hub.take(epoch)
                sampled = utc_now()
                name = "frame-%02d.png" % (i + 1)
                with os.fdopen(_create(tmp / name), "wb") as handle:
                    _Limited(handle, budget).write(png_bytes(upright(frame.image, self.hub.flip)))
                frames.append({"file": name, "frame": frame.number, "rendered_utc": frame.rendered_utc,
                               "sampled_utc": sampled, "source_generation": self.hub.generation})
            with os.fdopen(_create(tmp / "manifest.json"), "wb") as handle:
                _Limited(handle, budget).write(json.dumps({"frames": frames}, indent=1).encode("ascii"))
            if not self.hub.still(epoch):
                raise CaptureError("validade da fonte interrompida")
            os.rename(tmp, final)
            with self._plock:                    # registrado ANTES da conferência final: invalidação posterior é varrida
                self._published.append((final, epoch))
            if not self.hub.still(epoch):
                raise CaptureError("validade da fonte interrompida")
            done = True
            return {"batch": final.name, "files": [f["file"] for f in frames], "manifest": "manifest.json"}
        finally:
            if not done:
                for path in (tmp, final):
                    shutil.rmtree(path, ignore_errors=True)

    def close(self) -> None:
        self.stop.set()
        for thread in (self._accept, self._worker):
            if thread is not None:
                thread.join(timeout=3)
        if self._listener is not None:
            self._listener.close()
            self._listener = None
        if self._lock_fd is None:       # nunca foi dono: não toca em nada
            return
        try:
            remove_batches(self.root)
            path = self.root / SOCKET_NAME
            if self._socket_id and _identity(os.lstat(path))[:2] == self._socket_id:
                os.unlink(path)
        except OSError:
            pass
        os.close(self._lock_fd)
        self._lock_fd = None
