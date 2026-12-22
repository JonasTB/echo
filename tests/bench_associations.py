"""Medição SINTÉTICA da aquisição integral do modo animado (es.Acquirer.step), reproduzível e fora da suíte.

    python -B tests/bench_associations.py [amostras] [--render]

`--render` desenha em paralelo o quadro do Mission Control a 15 FPS (precisa do pacote mascotinhos).
Cada amostra: validação do caminho, conexão nova mode=ro, atividade, membros, contagem do teto, junção e publicação
do retrato. Banco em disco num HOME temporário (nunca o banco real). Cache de páginas do sistema aquecido; sem
escritor concorrente.

Sai com 1 se algum cenário falhar:
- todos: nenhuma leitura > 500 ms, nenhum aviso global ou fatal, atividade completa;
- p95 total <= 100 ms, exceto no estresse (8 KiB, 4.096 linhas todas ativas), exceção aceita pelo Tech Lead;
- até o teto: perda local das ligações é só relatada quando veio do subprazo; por outra causa, falha;
- acima do teto: todas as leituras sem ligações."""
import json
import os
import platform
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import echo_observer as eo  # noqa: E402
import echo_openbot as odb  # noqa: E402
import echo_stream as es  # noqa: E402
import test_echo_observer as t  # noqa: E402

OTHER_TASKS = 10000       # tarefas de outros 10 canais
OLD_TURNS = 5000          # turnos concluídos no banco


def document(size, parent, owner, state):
    """task_json com `size` bytes; o texto livre vem antes dos campos lidos (pior caso para o parser)."""
    doc = {"instruction": "", "expectedResult": "", "parentTaskId": parent, "ownerAgentId": owner, "state": state}
    pad = size - len(json.dumps(doc))
    doc["instruction"], doc["expectedResult"] = "x" * (pad // 2), "y" * (pad - pad // 2)
    return json.dumps(doc)


def build(home, size, rows, members, history):
    """`rows` linhas no canal, metade pais e metade filhas; `history` = fração de pares já concluídos."""
    folder = home / "Library" / "Application Support" / "OpenBot"
    folder.mkdir(parents=True)
    w = sqlite3.connect(folder / "openbot.db", isolation_level=None)
    w.execute("PRAGMA journal_mode=WAL")
    w.executescript(t.SCHEMA)
    w.executescript("CREATE TABLE projection_channel_tasks(task_id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, "
                    "task_json TEXT NOT NULL CHECK(json_valid(task_json)));"
                    "CREATE INDEX channel_tasks_channel ON projection_channel_tasks(channel_id);")
    ids = ["agent-%02d" % i for i in range(members)]
    w.execute("BEGIN")
    w.execute("INSERT INTO projection_channels VALUES(?,?)",
              ("echo", json.dumps({"name": "Echo", "members": [{"agentId": a} for a in ids]})))
    for i in range(OLD_TURNS + members):
        running = i >= OLD_TURNS
        aid, turn, thread, session = ids[i % members], "u%d" % i, "h%d" % i, "s%d" % i
        w.execute("INSERT INTO projection_threads VALUES(?,?,?)", (thread, aid, turn))
        w.execute("INSERT INTO projection_channel_contexts VALUES(?,?,?)", (thread, aid, "echo"))
        w.execute("INSERT INTO projection_provider_sessions VALUES(?,?,?,?)", (session, thread, "codex", "active"))
        w.execute("INSERT INTO projection_turns VALUES(?,?,?,?)", (turn, thread, session, "running" if running else "completed"))
    insert = "INSERT INTO projection_channel_tasks VALUES(?,?,?)"
    for i in range(OTHER_TASKS):
        w.execute(insert, ("o%d" % i, "other-%d" % (i % 10), document(size, None, ids[0], "running")))
    done = int(rows // 2 * history)
    for i in range(rows // 2):
        state = "completed" if i < done else "running"
        w.execute(insert, ("p%d" % i, "echo", document(size, None, ids[i % members], state)))
        w.execute(insert, ("c%d" % i, "echo", document(size, "p%d" % i, ids[(i + 1 + i % 3) % members], state)))
    if rows % 2:
        w.execute(insert, ("extra", "echo", document(size, None, ids[0], "completed")))
    w.execute("COMMIT")
    w.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return w, ids


def pct(values, p):
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * p))], 2)


def judge(size, rows, history, samples, total, outcomes, other_local):
    """(é estresse, passou). `other_local` = perdas locais que terminaram antes do subprazo (outra causa)."""
    stress = size == 8192 and rows == eo.MAX_TASKS and history == 0.0
    ok = max(total) <= 500 and outcomes["aviso_global_ou_fatal"] == 0 and (stress or pct(total, .95) <= 100)
    if rows > eo.MAX_TASKS:
        ok = ok and outcomes["sem_associacao_local"] == samples
    else:
        ok = ok and outcomes["pares"] + outcomes["sem_associacao_local"] == samples and other_local == 0
    return stress, ok


def measure(size, rows, members, history, samples):
    with tempfile.TemporaryDirectory(prefix="echo-bench-") as tmp:
        home = Path(tmp).resolve() / "home"
        writer, ids = build(home, size, rows, members, history)
        try:
            with mock.patch.dict(os.environ, {"HOME": str(home)}):
                gen0 = odb.read_channel_activity("echo", ids)[0]
                slot = es.Latest()
                acquirer = es.Acquirer("echo", ids, gen0, 1.0, slot, threading.Event())
                total, links, real = [], [], odb._associations

                def timed(*a):
                    start = time.perf_counter()
                    try:
                        return real(*a)
                    finally:
                        links.append((time.perf_counter() - start) * 1000)
                outcomes = {"pares": 0, "sem_associacao_local": 0, "aviso_global_ou_fatal": 0}
                by_deadline = other_local = 0
                with mock.patch.object(odb, "_associations", timed):
                    for _ in range(samples):
                        start = time.perf_counter()
                        acquirer.step()
                        total.append((time.perf_counter() - start) * 1000)
                        snap = slot.get()
                        if snap.banner or snap.fatal or len(snap.working) != members:
                            outcomes["aviso_global_ou_fatal"] += 1
                        elif snap.links_off:
                            outcomes["sem_associacao_local"] += 1
                            if links[-1] >= odb.LINK_BUDGET_S * 1000:
                                by_deadline += 1
                            else:
                                other_local += 1
                        else:
                            assert len(snap.links) == 4, snap.links
                            outcomes["pares"] += 1
            size_mb = round((home / "Library/Application Support/OpenBot/openbot.db").stat().st_size / 1e6, 1)
        finally:
            writer.close()
    stress, ok = judge(size, rows, history, samples, total, outcomes, other_local)
    return {"json_kib": size // 1024, "linhas_canal": rows, "membros": members, "historico": history, "banco_mb": size_mb,
            "amostras": samples, "total_ms": {"p50": pct(total, .5), "p95": pct(total, .95), "max": round(max(total), 2)},
            "etapa_links_ms": {"p50": pct(links, .5), "p95": pct(links, .95), "max": round(max(links), 2)},
            "resultados": outcomes, "perdas_por_subprazo": by_deadline, "perdas_locais_outra_causa": other_local,
            "classe": "estresse" if stress else "aceite", "p95_ate_100ms": pct(total, .95) <= 100,
            "criterio": "OK" if ok else "FALHOU"}


def render_load(stop, frames):
    """Carga paralela do laço de quadros (sem USB): 6 mascotes WORKING e 4 ligações a 15 FPS."""
    import echo_demo as ed
    import echo_mascots as em
    ids = ["m%d" % i for i in range(6)]
    mascots, geom = em.build(ids, ids[0])
    for mascot in mascots:
        mascot.set_working(True, 0.0)
    view = ed.build_view("Echo", ids[0], [(i, i) for i in ids], {i: "" for i in ids},
                         links=tuple((ids[0], ids[i], False) for i in range(1, 5)))
    deadline = time.monotonic()
    while not stop.is_set():
        ed.to_native(ed.render_mascot_view(view, mascots, geom, time.monotonic()), False)
        frames.append(time.monotonic())
        deadline += 1 / 15
        stop.wait(max(0.0, deadline - time.monotonic()))


def main():
    args = [a for a in sys.argv[1:] if a != "--render"]
    render = "--render" in sys.argv
    samples = int(args[0]) if args else 200
    print(json.dumps({"python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "maquina": platform.machine(),
                      "outras_tarefas": OTHER_TASKS, "turnos_concluidos": OLD_TURNS, "render_paralelo": render}))
    stop, frames = threading.Event(), []
    if render:
        threading.Thread(target=render_load, args=(stop, frames), daemon=True).start()
    failed = False
    for size in (4096, 8192):
        for rows, members, history in ((128, 6, 0.9), (4096, 6, 0.9), (4096, 6, 0.0), (4096, 64, 0.0), (4097, 6, 0.9)):
            result = measure(size, rows, members, history, samples)
            failed |= result["criterio"] != "OK"
            print(json.dumps(result), flush=True)
    stop.set()
    if len(frames) > 1:
        print(json.dumps({"quadros_s_medio": round((len(frames) - 1) / (frames[-1] - frames[0]), 2)}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
