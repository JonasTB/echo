"""CP 014-B: ensaio do consumo do Codex (`codex app-server --stdio`) no ambiente do launchd, ISOLADO. SINTÉTICO: tela e fonte fictícias, sem USB nem SQLite.

    VENV/bin/python -B tests/check_codex_launchagent.py [--cli-real /caminho/absoluto/codex] [--sem-launchd]

Cria um LaunchAgent temporário (label próprio, nunca o do Echo instalado) com PATH=/usr/bin:/bin, HOME e ECHO_HOME
temporários, roda o `echo_runtime.main` real em cada cenário, para com `bootout` e confere: tela atendida, uma frase fixa de
indisponibilidade no log, nenhuma saída da CLI em echo.log/launchd.out/launchd.err, job, processo e temporários removidos.
Cenários: CLI ausente, CLI fictícia que falha despejando texto e `app-server` fictício válido (consulta ok, uma frase fixa). `--cli-real` acrescenta a CLI verdadeira com HOME vazio
(partida fria: sem login e sem serviço de fundo); ela pode deixar um processo do codex, que é LISTADO, nunca encerrado.
`--sem-launchd` roda o mesmo programa como processo comum com o mesmo ambiente: resultado PARCIAL, não prova o launchd.
Saída: 0 passou, 1 falhou, 2 o launchd recusou o job (não executado).
"""
import argparse
import functools
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
LABEL = "local.echo.cp014b.check"
MARK = "SEGREDO-SINTETICO"
SERVER = (
    "import json, sys\n"
    "res = {'rateLimits': {'primary': {'usedPercent': 28, 'windowDurationMins': 300, 'resetsAt': 4070908800},\n"
    "       'secondary': {'usedPercent': 60, 'windowDurationMins': 10080, 'resetsAt': 4070908800}}}\n"
    "for line in sys.stdin:\n"
    "    m = json.loads(line)\n"
    "    if 'id' in m:\n"
    "        sys.stdout.write(json.dumps({'id': m['id'], 'result': {} if m['method'] == 'initialize' else res}) + '\\n')\n"
    "        sys.stdout.flush()\n")
LAUNCHCTL = "/bin/launchctl"
PATH_MIN = "/usr/bin:/bin"


def service(tmp: Path) -> int:
    """O processo do job: o serviço real com tela e fonte fictícias."""
    sys.path.insert(0, str(HERE))
    sys.path.insert(0, str(HERE.parent))
    import echo_runtime as rt
    from test_echo_runtime import Source, Usb
    usb, src = Usb(), Source()

    def report():
        while True:
            (tmp / "status.tmp").write_text(json.dumps(
                {"pid": os.getpid(), "quadros": usb.frames, "PATH": os.environ.get("PATH"), "HOME": os.environ.get("HOME")}))
            os.replace(tmp / "status.tmp", tmp / "status.json")
            time.sleep(0.2)

    threading.Thread(target=report, daemon=True).start()
    cli_path = (tmp / "cli-path").read_text()
    return rt.main(["--channel-id", "ensaio", "--ombro-dir", str(tmp), "--codex-bin", cli_path], ombro=usb.ombro,
                   read=src.read, roster=src.roster)


def read(path: Path) -> str:
    return path.read_text(errors="replace") if path.exists() else ""


def status(tmp: Path) -> dict:
    try:
        return json.loads(read(tmp / "status.json"))
    except ValueError:
        return {}


def alive(pid) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, TypeError):
        return False


def wait(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.1)
    return bool(condition())


def cli_processes():
    try:
        out = subprocess.run(["/bin/ps", "-axo", "pid=,comm="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return {line.strip() for line in out.splitlines() if "codex" in line.lower()}


class Refused(Exception):
    pass


def scenario(name: str, cli_arg: str, launchd: bool) -> dict:
    tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="echo-cp014b-la-")))
    home, echo_home = tmp / "home", tmp / "echo"
    home.mkdir()
    echo_home.mkdir(mode=0o700)
    expect_ok = cli_arg == "valid"
    if cli_arg == "fake":
        cli = tmp / "codex"
        cli.write_text("#!/bin/sh\necho %s\necho %s >&2\nexit 1\n" % (MARK, MARK))
        cli.chmod(0o755)
        cli = str(cli)
    elif cli_arg == "valid":
        server = tmp / "server.py"
        server.write_text(SERVER)
        cli = tmp / "codex"
        cli.write_text("#!/bin/sh\nexec '%s' '%s' \"$@\"\n" % (sys.executable, server))
        cli.chmod(0o755)
        cli = str(cli)
    elif cli_arg == "missing":
        cli = str(tmp / "nao-existe" / "codex")
    else:
        cli = cli_arg
    (tmp / "cli-path").write_text(cli)
    argv = [sys.executable, "-B", str(HERE / Path(__file__).name), "--servico", str(tmp)]
    env = {"PATH": PATH_MIN, "HOME": str(home), "ECHO_HOME": str(echo_home), "PYTHONDONTWRITEBYTECODE": "1"}
    out, err, log = tmp / "launchd.out", tmp / "launchd.err", echo_home / "logs" / "echo.log"
    domain = "gui/%d" % os.getuid()
    proc, loaded, pid = None, False, None
    before = cli_processes()
    row = {"cenario": name, "rota": "launchd" if launchd else "processo comum (PARCIAL)"}
    try:
        if launchd:
            plist = tmp / (LABEL + ".plist")
            with open(plist, "wb") as f:
                plistlib.dump({"Label": LABEL, "ProgramArguments": argv, "RunAtLoad": True, "WorkingDirectory": str(echo_home),
                               "EnvironmentVariables": env, "StandardOutPath": str(out), "StandardErrorPath": str(err)}, f)
            done = subprocess.run([LAUNCHCTL, "bootstrap", domain, str(plist)], capture_output=True, text=True, timeout=30)
            if done.returncode:
                raise Refused("bootstrap código %d: %s" % (done.returncode, done.stderr.strip().splitlines()[0]))
            loaded = True
        else:
            with open(out, "wb") as o, open(err, "wb") as e:
                proc = subprocess.Popen(argv, env=env, cwd=str(echo_home), stdin=subprocess.DEVNULL, stdout=o, stderr=e)
        ready = wait(lambda: status(tmp).get("quadros", 0) >= 1 and "consumo Codex:" in read(log), 30)
        time.sleep(1.0)
        seen = status(tmp)
        pid = seen.get("pid")
        row.update({"tela_atendida": seen.get("quadros", 0) >= 1, "path_do_job": seen.get("PATH"),
                    "vivo_apos_falha": alive(pid), "pronto": ready})
        if launchd:
            subprocess.run([LAUNCHCTL, "bootout", "%s/%s" % (domain, LABEL)], capture_output=True, timeout=30)
            row["job_removido"] = wait(lambda: subprocess.run(
                [LAUNCHCTL, "print", "%s/%s" % (domain, LABEL)], capture_output=True, timeout=10).returncode != 0, 30)
            loaded = not row["job_removido"]
            row["processo_encerrado"] = pid is not None and wait(lambda: not alive(pid), 30)
        else:
            proc.terminate()
            row["codigo_saida"] = proc.wait(timeout=30)
            row["processo_encerrado"] = True
        text = read(log)
        notes = [line.split(" ", 1)[1] for line in text.splitlines() if "consumo Codex:" in line]
        row["notas"] = notes
        row["sem_saida_da_cli"] = all(MARK not in read(f) for f in (log, out, err))
        row["launchd_out_bytes"], row["launchd_err_bytes"] = len(read(out)), len(read(err))
    finally:
        if loaded:
            subprocess.run([LAUNCHCTL, "bootout", "%s/%s" % (domain, LABEL)], capture_output=True, timeout=30)
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        shutil.rmtree(tmp, ignore_errors=True)
    row["temporarios_removidos"] = not tmp.exists()
    after = cli_processes()
    row["processos_codex_novos"] = None if before is None or after is None else sorted(after - before)
    row["ok"] = bool(row["pronto"] and row["tela_atendida"] and row["vivo_apos_falha"] and row["path_do_job"] == PATH_MIN
                     and row["sem_saida_da_cli"] and row["processo_encerrado"] and row["temporarios_removidos"]
                     and row.get("job_removido", True) and row.get("codigo_saida", 0) == 0
                     and len(row["notas"]) == 1 and (row["notas"][0] == "consumo Codex: disponível" if expect_ok else row["notas"][0].startswith("consumo Codex: indisponível"))
                     and row["launchd_out_bytes"] == 0 and row["launchd_err_bytes"] == 0)
    return row


def main() -> int:
    p = argparse.ArgumentParser(description="Ensaio isolado do consumo do Codex sob o launchd (sintético).")
    p.add_argument("--cli-real", help="caminho absoluto da CLI verdadeira (partida fria, HOME vazio)")
    p.add_argument("--sem-launchd", action="store_true", help="processo comum com o mesmo ambiente (PARCIAL)")
    p.add_argument("--servico", type=Path, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.servico:
        return service(a.servico)
    if a.cli_real and not os.path.isabs(a.cli_real):
        p.error("--cli-real deve ser um caminho absoluto")
    cases = [("cli ausente", "missing"), ("cli que falha com saída", "fake"), ("app-server fictício válido", "valid")]
    if a.cli_real:
        cases.append(("cli real, partida fria", a.cli_real))
    ok = True
    for name, cli_arg in cases:
        try:
            row = scenario(name, cli_arg, not a.sem_launchd)
        except Refused as e:
            print(json.dumps({"cenario": name, "executado": False, "motivo": str(e)}, ensure_ascii=False))
            return 2
        ok = ok and row["ok"]
        print(json.dumps(row, ensure_ascii=False), flush=True)
    verdict = ("PARCIAL-OK" if a.sem_launchd else "OK") if ok else "FALHOU"
    print(json.dumps({"veredito": verdict}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
