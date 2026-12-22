"""Gate de desempenho do CP 012 (r2). SINTÉTICO: driver/USB e fonte simulados; mede o CÓDIGO do Echo, não o USB real.

    VENV/bin/python -B tests/bench_runtime.py ativo   [--janelas 5] [--aquecimento 10] [--grok] [--agy] [--codex]
    VENV/bin/python -B tests/bench_runtime.py ocioso  [--segundos 300]

ativo : laço de quadros real (es.run -> es.session) com seis agentes, dois animando o tempo todo, custo de envio 20 ms.
        Critério ABSOLUTO em CADA janela de 60 s, depois do aquecimento: FPS aceitos >= 14,90; aquisição média <= 1,05 s;
        descartes <= 1 por janela. Saída 0 se todas as janelas passam, 1 se alguma falha.
ocioso: tela AUSENTE (fictícia) por --segundos: CPU <= 1% de um núcleo, crescimento de RSS <= 10 MiB, zero renderização, zero
        leituras da fonte, zero quadros; depois a tela reaparece e mede a latência até o primeiro quadro (<= 10 s).
--grok (CP 013): liga a consulta real de franquia sobre uma CLI FICTÍCIA (script local, sem rede), a cada 10 s, com o cartão
no rodapé; a linha final traz quantas consultas rodaram e o estado do cartão.
--agy (CP 014-A): o mesmo para o Antigravity (CLI fictícia, 2 cartões); `--grok --agy` liga os dois ao mesmo tempo.
--intervalo S: segundos entre consultas de cada provedor (ensaio: 10, 12x o real; use 120 para o ritmo real).
--codex (CP 014-B): o mesmo para o Codex (`app-server` fictício falando JSON-RPC por stdio, 2 cartões); `--grok --agy --codex`
liga os três; as primeiras consultas saem defasadas em 5 s (Grok, Antigravity, Codex) e depois seguem a cada 10 s no ensaio.
Não prova: custo real de enumerar o USB, latência de reconexão física, nem o desempenho do driver real.
"""
import argparse
import contextlib
import functools
import json
import os
import resource
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import capture_harness as h  # noqa: E402

WINDOW_S = 60.0


def rss_mib():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)


@contextlib.contextmanager
def grok_on(grok=True, agy=False, codex=False, INTERVAL=10):
    """Workers reais + CLIs fictícias, injetados na sessão do laço (o harness usa es.run, que não liga a consulta)."""
    import echo_agy_usage as ea
    import echo_codex_usage as ecx
    import echo_grok_usage as eg
    with tempfile.TemporaryDirectory(prefix="echo-grok-bench-") as tmp:
        calls = Path(tmp) / "calls"
        bodies = {"grok": "{\"status\":\"ok\",\"usedPercent\":28,\"period\":\"weekly\",\"resetsAt\":\"2099-01-01T00:00:00Z\"}",
                  "agy": json.dumps({"command": {"data": {"groups": [{"id": "g", "name": "Pro", "buckets": [
                      {"id": "p5", "name": "p5", "window": "5h", "remaining_fraction": 0.72, "reset_time": "2099-01-01T00:00:00Z"},
                      {"id": "pw", "name": "pw", "window": "weekly", "remaining_fraction": 0.4,
                       "reset_time": "2099-01-01T00:00:00Z"}]}]}}})}
        paths = {}
        for name, body in bodies.items():
            cli = Path(tmp) / name
            cli.write_text("#!/bin/sh\necho %s >> '%s'\nprintf '%%s' '%s'\n" % (name, calls, body))
            cli.chmod(0o755)
            paths[name] = str(cli)
        if codex:
            fake = Path(tmp) / "codex-server.py"
            fake.write_text(
                "import json, sys\n"
                "res = {'rateLimits': {'primary': {'usedPercent': 28, 'windowDurationMins': 300, 'resetsAt': 4070908800},\n"
                "       'secondary': {'usedPercent': 60, 'windowDurationMins': 10080, 'resetsAt': 4070908800}}}\n"
                "for line in sys.stdin:\n"
                "    m = json.loads(line)\n"
                "    if 'id' in m:\n"
                "        if m['method'] == 'account/rateLimits/read':\n"
                "            open(%r, 'a').write('codex\\n')\n"
                "        sys.stdout.write(json.dumps({'id': m['id'], 'result': res if m['method'] != 'initialize' else {}}) + '\\n')\n"
                "        sys.stdout.flush()\n" % str(calls))
            cli = Path(tmp) / "codex"
            cli.write_text("#!/bin/sh\nexec '%s' '%s' \"$@\"\n" % (sys.executable, fake))
            cli.chmod(0o755)
            paths["codex"] = str(cli)
        g = eg.GrokUsage(paths["grok"], interval=INTERVAL, min_gap=0) if grok else None
        y = ea.AgyUsage(paths["agy"], interval=INTERVAL, min_gap=0) if agy else None
        x = ecx.CodexUsage(paths["codex"], interval=INTERVAL, min_gap=0) if codex else None
        usage = ea.Usages(g, y, x)
        usage.calls = lambda: len(calls.read_text().split()) if calls.exists() else 0
        usage.states = lambda: ([g.card().state] if g else []) + ([c.card.state for c in y.card()] if y else []) + ([c.card.state for c in x.card()] if x else [])
        with mock.patch.object(h.es, "session", functools.partial(h.es.session, usage=usage.card)):
            usage.start()
            try:
                yield usage
            finally:
                usage.stop()


def active(a):
    windows, grok = [], None
    with (grok_on(a.grok or not (a.agy or a.codex), a.agy, a.codex, a.intervalo) if a.grok or a.agy or a.codex else contextlib.nullcontext()) as usage, h.Scene(bind=False, capture=False, cost=0.02) as scene:
        time.sleep(a.aquecimento)
        m = scene.metrics
        for i in range(a.janelas):
            t0, f0, d0, r0, c0 = time.monotonic(), m.accepted, m.dropped, len(scene.acquirer.starts), time.process_time()
            time.sleep(WINDOW_S)
            t1, f1, d1, c1 = time.monotonic(), m.accepted, m.dropped, time.process_time()
            reads = scene.acquirer.starts[max(0, r0 - 1):]
            gaps = [y - x for x, y in zip(reads, reads[1:])]
            row = {"janela": i + 1, "fps": round((f1 - f0) / (t1 - t0), 3), "descartes": d1 - d0,
                   "aquisicao_media_s": round(sum(gaps) / len(gaps), 3), "cpu_pct": round(100 * (c1 - c0) / (t1 - t0), 2),
                   "rss_pico_mib": round(rss_mib(), 1)}
            row["ok"] = row["fps"] >= 14.90 and row["aquisicao_media_s"] <= 1.05 and row["descartes"] <= 1
            windows.append(row)
            print(json.dumps(row), flush=True)
        code_before = scene.code
        if usage:
            grok = {"consultas": usage.calls(), "cartoes": usage.states()}
    ok = all(w["ok"] for w in windows) and code_before is None
    if a.grok or a.agy or a.codex:
        ok = ok and grok["consultas"] >= 2 and bool(grok["cartoes"]) and all(x == "ok" for x in grok["cartoes"])
    print(json.dumps({"modo": "ativo", "janelas": len(windows), "grok": grok, "veredito": "OK" if ok else "FALHOU"}))
    return 0 if ok else 1


def idle(a):
    import echo_openbot as odb
    import echo_runtime as rt
    import echo_view as ev
    from test_echo_runtime import Source, Usb
    usb, src = Usb(), Source()
    usb.present = False
    stop = threading.Event()
    tmp = tempfile.mkdtemp(prefix="echo-idle-")
    os.environ["ECHO_HOME"] = tmp
    args = type("A", (), dict(channel_id="ocioso", flip=False, capture=False, capture_root=Path(tmp) / "vf", fps=15, interval=1.0,
                              metrics=False))()
    log = rt.Log(Path(tmp) / "logs" / "echo.log")
    service = rt.Service(args, log, stop, usb.ombro, read=src.read, roster=src.roster)
    boom = AssertionError("trabalho proibido sem tela")
    forbidden = [mock.patch.object(ev, "render_mascot_view", side_effect=boom), mock.patch.object(odb, "_read_openbot", side_effect=boom)]
    for f in forbidden:
        f.start()
    try:
        worker = threading.Thread(target=service.run)
        worker.start()
        time.sleep(5)                                                     # estabiliza (importações, primeira espera)
        t0, c0, rss0, e0 = time.monotonic(), time.process_time(), rss_mib(), usb.enumerations
        time.sleep(a.segundos)
        t1, c1, rss1, e1 = time.monotonic(), time.process_time(), rss_mib(), usb.enumerations
        row = {"modo": "ocioso", "segundos": round(t1 - t0, 1), "cpu_pct": round(100 * (c1 - c0) / (t1 - t0), 3),
               "rss_cresc_mib": round(rss1 - rss0, 2), "enumeracoes": e1 - e0, "quadros": usb.frames, "aberturas": usb.claims,
               "leituras_fonte": src.roster_calls}
        for f in forbidden:
            f.stop()
        forbidden = []
        usb.present = True
        t2 = time.monotonic()
        while usb.frames < 1 and time.monotonic() - t2 < 30:
            time.sleep(0.02)
        row["recuperacao_s"] = round(time.monotonic() - t2, 2) if usb.frames else None
        stop.set()
        worker.join(timeout=10)
    finally:
        for f in forbidden:
            f.stop()
    row["linhas_de_log"] = len((Path(tmp) / "logs" / "echo.log").read_text().splitlines())
    row["ok"] = (row["cpu_pct"] <= 1.0 and row["rss_cresc_mib"] <= 10 and row["quadros"] == 0 and
                 row["aberturas"] == 0 and row["leituras_fonte"] == 0 and row["recuperacao_s"] is not None and row["recuperacao_s"] <= 10 and
                 row["linhas_de_log"] <= 6 and not worker.is_alive())
    row["ok"] = bool(row["ok"])
    print(json.dumps({**row, "veredito": "OK" if row["ok"] else "FALHOU"}))
    return 0 if row["ok"] else 1


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("ativo")
    s.add_argument("--janelas", type=int, default=5)
    s.add_argument("--aquecimento", type=float, default=10)
    s.add_argument("--grok", action="store_true", help="com a consulta de franquia (CLI fictícia)")
    s.add_argument("--agy", action="store_true", help="com a consulta do Antigravity (CLI fictícia); sozinha, sem o Grok")
    s.add_argument("--intervalo", type=float, default=10, help="segundos entre consultas de cada provedor (padrão do ensaio 10; real 120)")
    s.add_argument("--codex", action="store_true", help="com a consulta do Codex (app-server fictício); sozinha, sem o Grok")
    s = sub.add_parser("ocioso")
    s.add_argument("--segundos", type=float, default=300)
    a = p.parse_args()
    return {"ativo": active, "ocioso": idle}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
