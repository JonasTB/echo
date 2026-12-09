"""Benchmark pareado do CP 011: árvore BASE (CP 010-B r3 exato) contra CANDIDATA, mesma carga animada, sem e com captura.

    VENV/bin/python -B tests/bench_cp011.py --base DIR_BASE --candidata DIR_CANDIDATA [--segundos 60] [--aquecimento 10]
                                            [--rodadas 3] [--sem-bind]

Reaproveita a metodologia r3 sem mudar critérios: cada execução é um processo novo do `bench_capture.py --modo` da PRÓPRIA
árvore (laço de quadros real, fonte e driver simulados, seis agentes, dois em WORKING animando o tempo todo). Modalidades:
"sem" (captura desligada) e "com" (sequências de 5 s a 2 FPS, uma atrás da outra). Em cada rodada a ordem das modalidades
alterna e, dentro de cada modalidade, a ordem base/candidata alterna. Régua (trabalho fixo) antes de cada execução e depois
da última; razão máx/mín > 1,25 = INCONCLUSIVO (saída 3). Veredito pelas medianas por (árvore, modalidade) em 3 rodadas:
  FPS candidata >= 14,90; aquisição média <= 1,05 s; descartes candidata - base <= 1/min; CPU candidata - base <= 5 pontos;
  RSS pico candidata - base <= 40 MiB; nenhuma falha de captura e saída 0 do Echo.
Com --sem-bind (sandbox sem AF_UNIX) o resultado é PARCIAL (sem a thread de escuta nem o echoctl). Rodar sem outro trabalho.
"""
import argparse
import json
import statistics
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_capture as bc  # noqa: E402

MODS = {"sem": "desligada", "com": "capturando"}
KEYS = ("fps", "descartes_min", "aquisicao_media_s", "cpu_pct", "rss_pico_mib")


def schedule(i):
    """Rodada i: ordem das modalidades e, em cada uma, de quem vai primeiro (alterna entre rodadas e modalidades)."""
    mods = ("sem", "com") if i % 2 == 0 else ("com", "sem")
    return [(m, ("base", "candidata") if (i + k) % 2 == 0 else ("candidata", "base")) for k, m in enumerate(mods)]


def verdict(runs):
    med = {(t, m): {k: statistics.median(r[k] for r in runs if (r["arvore"], r["mod"]) == (t, m)) for k in KEYS}
           for t in ("base", "candidata") for m in MODS}
    crit = {}
    for m in MODS:
        b, c = med[("base", m)], med[("candidata", m)]
        crit[m] = {"fps>=14,90": c["fps"] >= 14.90, "descartes_extra<=1/min": c["descartes_min"] - b["descartes_min"] <= 1,
                   "aquisicao<=1,05s": c["aquisicao_media_s"] <= 1.05, "cpu_delta<=5": c["cpu_pct"] - b["cpu_pct"] <= 5,
                   "rss_delta<=40MiB": c["rss_pico_mib"] - b["rss_pico_mib"] <= 40}
    ok = all(all(c.values()) for c in crit.values()) and not any(r["falhas"] or r["codigo_echo"] for r in runs)
    return {"medianas": {"%s/%s" % k: v for k, v in med.items()}, "criterios": crit, "veredito": "OK" if ok else "FALHOU"}


def run_one(tree, mode, a):
    cmd = [sys.executable, "-B", str(Path(tree) / "tests" / "bench_capture.py"), "--modo", MODS[mode], "--segundos", str(a.segundos),
           "--aquecimento", str(a.aquecimento)] + (["--sem-bind"] if a.sem_bind else [])
    done = subprocess.run(cmd, capture_output=True, text=True, cwd=str(tree), timeout=a.segundos + a.aquecimento + 90)
    if done.returncode:
        print(done.stderr, file=sys.stderr)
        raise SystemExit(2)
    return json.loads(done.stdout)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base", required=True)
    p.add_argument("--candidata", required=True)
    p.add_argument("--segundos", type=float, default=60)
    p.add_argument("--aquecimento", type=float, default=10)
    p.add_argument("--rodadas", type=int, default=3)
    p.add_argument("--sem-bind", action="store_true")
    a = p.parse_args()
    trees = {"base": a.base, "candidata": a.candidata}
    print(json.dumps({"segundos": a.segundos, "aquecimento": a.aquecimento, "rodadas": a.rodadas, **trees,
                      "rota": "socketpair (PARCIAL)" if a.sem_bind else "socket Unix + echoctl"}, ensure_ascii=False), flush=True)
    runs, rulers = [], []
    for i in range(a.rodadas):
        for mod, order in schedule(i):
            for name in order:
                rulers.append(bc.ruler())
                r = run_one(trees[name], mod, a)
                r.update(arvore=name, mod=mod)
                runs.append(r)
                print(json.dumps({"rodada": i + 1, "regua_ms_antes": rulers[-1], **r}, ensure_ascii=False), flush=True)
    rulers.append(bc.ruler())
    result = verdict(runs)
    ratio = round(max(rulers) / min(rulers), 3)
    result["regua"] = {"leituras_ms": rulers, "razao_max_min": ratio, "limite": bc.REGUA_MAX}
    result["veredito_pelas_medianas"] = result["veredito"]
    if ratio > bc.REGUA_MAX:
        result["veredito"] = "INCONCLUSIVO"
    print(json.dumps(result, ensure_ascii=False))
    return {"OK": 0, "FALHOU": 1, "INCONCLUSIVO": 3}[result["veredito"]]


if __name__ == "__main__":
    sys.exit(main())
