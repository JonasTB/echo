"""Benchmark pareado do CP 010-B: laço de quadros real, fonte e driver simulados, três modalidades.

    VENV/bin/python -B tests/bench_capture.py [--segundos 60] [--aquecimento 10] [--rodadas 3] [--sem-bind]

desligada | ociosa (--capture sem pedidos) | capturando (sequências de 5 s a 2 FPS, uma atrás da outra).
Cada execução é um processo novo (o pico de RSS é dele). Uma linha JSON por execução e o veredito pelas medianas.
Com --sem-bind (ambiente que proíbe socket) o resultado é PARCIAL: não há a thread de escuta nem o echoctl em processo.

A porcentagem de CPU é tempo de CPU / tempo de relógio, e o mesmo trabalho custa mais ou menos conforme o núcleo e o
clock que o sistema dá ao processo. Por isso: a ordem das modalidades é rodiziada a cada rodada e uma "régua" (trabalho
fixo, sem código do Echo) é medida antes de cada execução e depois da última. Se a régua variar mais que REGUA_MAX, o
regime da máquina mudou e o veredito é INCONCLUSIVO (saída 3). Limites e medianas por modalidade são os mesmos.
Rodar com a máquina sem outro trabalho.
"""
import argparse
import json
import resource
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture_harness as h  # noqa: E402

MODES = ("desligada", "ociosa", "capturando")
REGUA_MAX = 1.25      # razão máxima entre a maior e a menor leitura da régua na mesma tentativa
REGUA = """
import time
c, n, end = 0.0, 0, time.monotonic() + 5
while time.monotonic() < end:
    t = time.process_time(); sum(range(300000)); c += time.process_time() - t; n += 1
    time.sleep(1 / 15)
print(1000 * c / n)
"""


def order(i):
    """Quadrado latino: em 3 rodadas, cada modalidade ocupa cada posição uma vez."""
    k = i % len(MODES)
    return MODES[k:] + MODES[:k]


def ruler():
    return round(float(subprocess.check_output([sys.executable, "-B", "-c", REGUA], text=True, timeout=60)), 3)


def one(mode, seconds, warmup, bind):
    with h.Scene(bind=bind, capture=mode != "desligada", cost=0.02) as scene:
        if mode != "desligada" and scene.server is None:
            raise SystemExit("captura não iniciou")
        time.sleep(warmup)
        batches, failures, done = [], [], threading.Event()

        def client():
            while not done.is_set():
                started = time.monotonic()
                code, out, err = scene.ctl("capture", "--duration", "5", "--fps", "2")
                if code:
                    failures.append(err.strip())
                else:
                    answer = json.loads(out)
                    batches.append(len(answer["files"]))
                    shutil.rmtree(Path(answer["manifest"]).parent)   # só no temporário do ensaio: não encher a quota
                done.wait(max(0.0, started + 5 - time.monotonic()))

        m = scene.metrics
        t0, cpu0, frames0, drops0, reads0 = (time.monotonic(), time.process_time(), m.accepted, m.dropped,
                                             len(scene.acquirer.starts))
        worker = threading.Thread(target=client)
        if mode == "capturando":
            worker.start()
        time.sleep(seconds)
        t1, cpu1, frames1, drops1 = time.monotonic(), time.process_time(), m.accepted, m.dropped
        reads = scene.acquirer.starts[max(0, reads0 - 1):]
        done.set()
        if worker.ident:
            worker.join()
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    gaps = [b - a for a, b in zip(reads, reads[1:])]
    return {"modo": mode, "fps": round((frames1 - frames0) / (t1 - t0), 3), "descartes": drops1 - drops0,
            "descartes_min": round((drops1 - drops0) * 60 / (t1 - t0), 2),
            "aquisicao_media_s": round(statistics.mean(gaps), 3), "aquisicao_max_s": round(max(gaps), 3),
            "cpu_pct": round(100 * (cpu1 - cpu0) / (t1 - t0), 2),
            "rss_pico_mib": round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1),
            "lotes": len(batches), "imagens": sum(batches), "falhas": failures, "codigo_echo": scene.code}


def verdict(runs):
    med = {mode: {k: statistics.median(r[k] for r in runs if r["modo"] == mode)
                  for k in ("fps", "descartes_min", "aquisicao_media_s", "cpu_pct", "rss_pico_mib")} for mode in MODES}
    base, checks = med["desligada"], {}
    for mode in MODES[1:]:
        m = med[mode]
        checks[mode] = {
            "fps>=14,90": m["fps"] >= 14.90, "queda_fps<=0,05": base["fps"] - m["fps"] <= 0.05,
            "descartes_extra<=1/min": m["descartes_min"] - base["descartes_min"] <= 1,
            "aquisicao<=1,05s": m["aquisicao_media_s"] <= 1.05, "cpu_delta<=5": m["cpu_pct"] - base["cpu_pct"] <= 5,
            "rss_delta<=40MiB": m["rss_pico_mib"] - base["rss_pico_mib"] <= 40}
    ok = all(all(c.values()) for c in checks.values()) and not any(r["falhas"] or r["codigo_echo"] for r in runs)
    return {"medianas": med, "criterios": checks, "veredito": "OK" if ok else "FALHOU"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--segundos", type=float, default=60)
    p.add_argument("--aquecimento", type=float, default=10)
    p.add_argument("--rodadas", type=int, default=3)
    p.add_argument("--sem-bind", action="store_true")
    p.add_argument("--modo", choices=MODES, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.modo:
        print(json.dumps(one(a.modo, a.segundos, a.aquecimento, not a.sem_bind), ensure_ascii=False))
        return 0
    print(json.dumps({"segundos": a.segundos, "aquecimento": a.aquecimento, "rodadas": a.rodadas,
                      "rota": "socketpair (PARCIAL)" if a.sem_bind else "socket Unix + echoctl"}, ensure_ascii=False),
          flush=True)
    runs, rulers = [], []
    for i in range(a.rodadas):
        for mode in order(i):
            rulers.append(ruler())
            cmd = [sys.executable, "-B", __file__, "--modo", mode, "--segundos", str(a.segundos),
                   "--aquecimento", str(a.aquecimento)] + (["--sem-bind"] if a.sem_bind else [])
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=a.segundos + a.aquecimento + 60)
            if done.returncode:
                print(done.stderr, file=sys.stderr)
                return 2
            runs.append(json.loads(done.stdout))
            print(json.dumps({"rodada": i + 1, "regua_ms_antes": rulers[-1], "fim_utc": h.ec.utc_now(), **runs[-1]},
                             ensure_ascii=False), flush=True)
    rulers.append(ruler())
    result = verdict(runs)
    ratio = round(max(rulers) / min(rulers), 3)
    result["regua"] = {"leituras_ms": rulers, "razao_max_min": ratio, "limite": REGUA_MAX}
    result["veredito_pelas_medianas"] = result["veredito"]
    if ratio > REGUA_MAX:
        result["veredito"] = "INCONCLUSIVO"
    print(json.dumps(result, ensure_ascii=False))
    return {"OK": 0, "FALHOU": 1, "INCONCLUSIVO": 3}[result["veredito"]]


if __name__ == "__main__":
    sys.exit(main())
