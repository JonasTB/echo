"""Echo: observador local de sessões Claude (primeiro provedor).

Somente leitura, Python 3 + biblioteca padrão. Sem daemon, banco, GUI ou escrita.

Reaproveita as ideias de identidade e verificação de vida de ``ColetorClaude._sessoes``
(Ombro v0.9.0-beta.4, f48d6a44bbb059930d7a136ab64c4a6363cdff53, MIT). Aviso em
THIRD_PARTY_NOTICES.md.

Diferenças deliberadas em relação à fonte: estado ausente, desconhecido ou desatualizado
vira UNKNOWN (nunca IDLE); links simbólicos, arquivos fora da forma ``<pid>.json`` e
arquivos grandes são rejeitados; nada além de provedor, id, estado e idade é guardado ou
impresso (nem cwd, nem nome de projeto, nem conteúdo bruto).

A atribuição de uma sessão a agente/canal do OpenBot NÃO é comprovada e não é afirmada.
"""
import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

WORKING, WAITING, IDLE, UNKNOWN = "WORKING", "WAITING", "IDLE", "UNKNOWN"
_STATES = {"busy": WORKING, "waiting": WAITING, "idle": IDLE}

MAX_BYTES = 16 * 1024            # registro de sessão acima disso é rejeitado
STALE_AFTER_S = 600.0            # HIPÓTESE configurável: estado mais velho que isso vira UNKNOWN
FUTURE_SKEW_S = 5.0              # relógio adiantado além disso => UNKNOWN
_NAME = re.compile(r"^([1-9][0-9]{0,9})\.json$")
_SID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
ATTRIBUTION = "atribuição ao OpenBot não comprovada"


@dataclass(frozen=True)
class Session:
    """Representação mínima e comum a qualquer provedor."""
    provider: str
    session_id: str
    state: str
    age_s: Optional[float]   # idade do último estado informado; None se desconhecida

    @property
    def key(self) -> Tuple[str, str]:
        return (self.provider, self.session_id)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_record(entry: "os.DirEntry[str]") -> Optional[dict]:
    """Lê um registro com as rejeições da fronteira; None se não for aceitável."""
    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(entry.path, flags)
    except OSError:
        return None
    try:
        data = os.read(fd, MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        return None
    try:
        record = json.loads(data)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _int(value: object) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def read_claude_sessions(directory: Path, now: Optional[float] = None,
                         stale_after: float = STALE_AFTER_S,
                         pid_alive: Callable[[int], bool] = _pid_alive) -> Tuple[List[Session], int]:
    """Retrato das sessões Claude vivas em ``directory``. Devolve (sessões, arquivos ignorados).

    O PID vivo só confirma presença; o estado vem do registro e expira (UNKNOWN).
    """
    now = time.time() if now is None else now
    sessions: List[Session] = []
    skipped = 0
    seen = set()
    with os.scandir(directory) as it:
        entries = sorted(it, key=lambda e: e.name)
    found = []
    for entry in entries:
        match = _NAME.match(entry.name)
        record = _read_record(entry) if match else None
        pid = _int(record.get("pid")) if record else None
        if record is None or pid is None or pid != int(match.group(1)):
            skipped += 1
            continue
        found.append((pid, record))
    for pid, record in sorted(found, key=lambda item: item[0]):
        if not pid_alive(pid):
            continue  # processo encerrado: sai do retrato, sem inventar conclusão
        raw_id = record.get("sessionId")
        sid = raw_id if isinstance(raw_id, str) and _SID.match(raw_id) else "pid-%d" % pid
        if sid in seen:  # mesmo ID em outro processo: instância distinta
            sid = "%s#%d" % (sid, pid)
        seen.add(sid)
        stamp = _int(record.get("statusUpdatedAt"))
        age = None if stamp is None else now - stamp / 1000.0
        status = record.get("status")
        state = _STATES.get(status, UNKNOWN) if isinstance(status, str) else UNKNOWN
        if age is None or age < -FUTURE_SKEW_S or age > stale_after:
            state = UNKNOWN
        sessions.append(Session("claude", sid, state, age if age is not None and age >= 0 else None))
    return sessions, skipped


def _label(session: Session) -> str:
    sid = session.session_id
    base, _, pid = sid.partition("#")
    return (base[:8] + ("#" + pid if pid else "")) if not base.startswith("pid-") else sid


def format_line(session: Session) -> str:
    age = "?" if session.age_s is None else "%ds" % int(session.age_s)
    return "%s  %-14s %-8s idade=%s  (%s)" % (session.provider, _label(session), session.state, age, ATTRIBUTION)


def _real_roots() -> List[Path]:
    roots = [Path.home() / ".claude"]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        roots.append(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    return [r.resolve() for r in roots]


def _is_real_claude_dir(directory: Path) -> bool:
    resolved = directory.resolve()
    return any(resolved == root or root in resolved.parents for root in _real_roots())


def _snapshot(directory: Path, stale_after: float) -> Tuple[Dict[Tuple[str, str], Session], int]:
    sessions, skipped = read_claude_sessions(directory, stale_after=stale_after)
    return {s.key: s for s in sessions}, skipped


def main(argv: Optional[List[str]] = None, out=None) -> int:
    out = out or sys.stdout
    p = argparse.ArgumentParser(prog="echo_observer", description="Observa sessões Claude locais (somente leitura).")
    p.add_argument("--dir", required=True, type=Path, help="diretório de registros <pid>.json (explícito)")
    p.add_argument("--watch", action="store_true", help="observa e imprime só as mudanças")
    p.add_argument("--interval", type=float, default=2.0, help="segundos entre leituras (padrão 2)")
    p.add_argument("--stale-after", type=float, default=STALE_AFTER_S, help="segundos até o estado virar UNKNOWN")
    args = p.parse_args(argv)
    if args.interval < 0.2 or args.stale_after <= 0:
        print("erro: parâmetros inválidos", file=sys.stderr)
        return 2
    if not args.dir.is_dir():
        print("erro: diretório inválido", file=sys.stderr)
        return 2
    if _is_real_claude_dir(args.dir):
        print("recusado: leitura de sessões reais bloqueada até a condição de segurança do plano r1 "
              "(campos presentes comprovados antes da leitura). Use fixtures.", file=sys.stderr)
        return 3
    try:
        current, skipped = _snapshot(args.dir, args.stale_after)
        for key in sorted(current):
            print(format_line(current[key]), file=out)
        print("-- %d sessão(ões); %d arquivo(s) ignorado(s)" % (len(current), skipped), file=out, flush=True)
        while args.watch:
            time.sleep(args.interval)
            previous, (current, _) = current, _snapshot(args.dir, args.stale_after)
            for key in sorted(set(previous) | set(current)):
                before, after = previous.get(key), current.get(key)
                if before is None:
                    print("+ " + format_line(after), file=out, flush=True)
                elif after is None:
                    print("- %s %s saiu do retrato" % (key[0], _label(before)), file=out, flush=True)
                elif before.state != after.state:
                    print("~ %s %s %s -> %s" % (key[0], _label(after), before.state, after.state), file=out, flush=True)
    except KeyboardInterrupt:
        pass
    except OSError:
        print("erro: não foi possível ler o diretório", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
