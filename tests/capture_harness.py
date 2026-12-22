"""Ensaio sintético do CP 010-B: o laço de quadros REAL do Echo, com fonte e driver simulados.

    VENV/bin/python -B tests/capture_harness.py --out DIR_NOVO [--sem-bind] [--flip]

Sem USB, sem SQLite e sem a raiz real: o Echo usa um diretório temporário próprio, apagado no fim; as imagens
retornadas são copiadas para DIR_NOVO. Roda, mostra os caminhos e termina (nada fica rodando).

Padrão: executa `echoctl` como processo separado pelo socket Unix. `--sem-bind` é para ambiente que proíbe criar o
socket: o mesmo código do `echoctl` roda no próprio processo, ligado ao serviço por socketpair. Essa rota NÃO prova
o socket (bind, permissões, órfão, segundo processo).
"""
import argparse
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

import echo_capture as ec  # noqa: E402
import echo_demo as ed  # noqa: E402
import echo_screen as sc  # noqa: E402
import echo_observer as eo  # noqa: E402
import echo_stream as es  # noqa: E402

GEN = (1, 1)
NAMES = ("Maestro", "Builder", "Research", "Reviewer", "Designer", "Knowledge")
IDS = ["h%d" % i for i in range(1, 7)]
PHASES = {      # fase -> (quem está em WORKING, ligações; None = só as associações falharam)
    "A": (("h1", "h2"), [("h1", "h2")]),
    "B": (("h2", "h3"), [("h2", "h3")]),
    "C": (("h2", "h3"), None),
    "parado": ((), []),
}


def load_echoctl():
    loader = importlib.machinery.SourceFileLoader("echoctl", str(PROJECT / "echoctl"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("echoctl", loader))
    loader.exec_module(module)
    return module


class Screen:
    """Driver simulado: aceita o quadro depois de `cost` s, como um envio USB."""

    def __init__(self, cost):
        self.cost, self.aberta, self.fail, self.sent, self.last = cost, True, False, 0, None

    def enviar_imagem(self, img):
        if self.fail:
            raise OSError("simulada")
        time.sleep(self.cost)
        self.sent += 1
        self.last = img

    def fechar(self):
        self.aberta = False


class Scene:
    def __init__(self, bind=True, capture=True, flip=False, interval=1.0, cost=0.02, root=None):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="echo-vf-")))
        self.root = Path(root) if root else self.tmp / "vf"
        self.bind, self.phase, self.failing, self.code = bind, "A", False, None
        self.screen, self.stop, self.err = Screen(cost), threading.Event(), io.StringIO()
        self.server = self.metrics = self.acquirer = None
        self.args = types.SimpleNamespace(channel_id="ensaio", ombro_dir=None, interval=interval, flip=flip, fps=15,
                                          metrics=False, capture=capture, capture_root=self.root)

    def read(self, cid, ids):
        if self.failing:
            raise eo.SourceUnavailable("simulada")
        working, pairs = PHASES[self.phase]
        return GEN, {a: "claude" for a in working}, pairs

    def _start(self, args, err, ombro=None):
        members = [(i, n) for i, n in zip(IDS, NAMES)]
        return None, (self.screen, "ensaio", "ENSAIO SINTÉTICO CP 010-B", "h1", members, list(IDS), GEN)

    def __enter__(self):
        scene = self

        class Metrics(es.Metrics):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                scene.metrics = self

        class Acquirer(es.Acquirer):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                scene.acquirer = self

        real_start = ec.Server.start

        def start(server):
            if scene.bind:
                real_start(server)
            else:
                server.prepare()
            scene.server = server

        self._patches = [mock.patch.object(sc, "start", self._start), mock.patch.object(es, "Metrics", Metrics),
                         mock.patch.object(es, "Acquirer", Acquirer), mock.patch.object(ec.Server, "start", start)]
        for p in self._patches:
            p.start()

        def run():
            self.code = es.run(self.args, self.err, read=self.read, stop=self.stop)

        self.thread = threading.Thread(target=run, name="echo-harness")
        self.thread.start()
        end = time.monotonic() + 10
        while self.screen.sent < 1 and time.monotonic() < end and self.thread.is_alive():
            time.sleep(0.02)
        time.sleep(0.2)
        return self

    def __exit__(self, *exc):
        self.close()
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=15)

    def pair(self, root=None):
        client, service = socket.socketpair()
        if self.server is None or self.server.stop.is_set():
            client.close()
            service.close()
            raise OSError("sem serviço")
        self.server.dispatch(service)
        return client

    def ctl(self, *argv):
        """(código, saída, erro) do echoctl."""
        argv = ["--root", str(self.root), *argv]
        if self.bind:
            done = subprocess.run([sys.executable, "-B", str(PROJECT / "echoctl"), *argv],
                                  capture_output=True, text=True, timeout=30)
            return done.returncode, done.stdout, done.stderr
        out, err = io.StringIO(), io.StringIO()
        code = load_echoctl().main(argv, out=out, err=err, connector=self.pair)
        return code, out.getvalue(), err.getvalue()


def keep(result, dest: Path):
    """Copia o lote retornado para a evidência e devolve o manifesto."""
    answer = json.loads(result)
    dest.mkdir()
    for path in answer["files"] + [answer["manifest"]]:
        shutil.copyfile(path, dest / Path(path).name)
    return json.loads((dest / "manifest.json").read_text())["frames"]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Ensaio sintético da captura do Echo (sem USB nem SQLite).")
    p.add_argument("--out", type=Path, required=True, help="diretório NOVO para as imagens")
    p.add_argument("--sem-bind", action="store_true", help="ambiente que proíbe socket: ver a docstring")
    p.add_argument("--flip", action="store_true")
    args = p.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=False)
    with Scene(bind=not args.sem_bind, flip=args.flip) as scene:
        if scene.server is None:
            print("captura não iniciou: " + scene.err.getvalue().strip(), file=sys.stderr)
            return 2
        print("rota: " + ("echoctl em processo separado, socket Unix" if scene.bind else
                          "echoctl no próprio processo, socketpair (SEM socket; parcial)"))
        code, out, err = scene.ctl("screenshot")
        print("screenshot: código %d %s" % (code, err.strip()))
        if code:
            return 1
        frames = keep(out, args.out / "screenshot")
        print(json.dumps(frames))
        # a troca só aparece na próxima leitura (até 1 s depois); C precisa chegar antes da última amostra (4,5 s)
        timers = [threading.Timer(1.2, setattr, (scene, "phase", "B")),
                  threading.Timer(2.8, setattr, (scene, "phase", "C"))]
        for t in timers:
            t.start()
        code, out, err = scene.ctl("capture", "--duration", "5", "--fps", "2")
        for t in timers:
            t.cancel()
        print("capture 5 s a 2 FPS (fase A -> B -> C degradada): código %d %s" % (code, err.strip()))
        if code:
            return 1
        for f in keep(out, args.out / "capture"):
            print("  %s quadro %d render %s amostra %s" % (f["file"], f["frame"], f["rendered_utc"], f["sampled_utc"]))
        scene.failing = True
        time.sleep(1.3)
        code, _, err = scene.ctl("screenshot")
        print("fonte indisponível: código %d %s" % (code, err.strip()))
        refused = code == 1
    print("encerrado: código do Echo %s; temporários removidos: %s" % (scene.code, not scene.tmp.exists()))
    print("imagens em %s" % args.out.resolve())
    return 0 if refused and scene.code == 0 else 1


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        sys.exit(main())
