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

Modos: ``--dir`` (fixtures; recusa os caminhos reais conhecidos), ``--live`` (opt-in explícito,
somente ``~/.claude/sessions``) e ``--openbot`` (consulta pontual, somente leitura, dos turnos
ativos no banco do OpenBot, todos os provedores). A recusa de caminhos é portão de política,
não isolamento.
"""
import argparse
import hashlib
import json
import math
import os
import re
import secrets
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

# A leitura do banco do OpenBot mora em echo_openbot. Quem usa estes nomes por echo_observer recebe os mesmos objetos.
from echo_openbot import (AVATAR_HUE_HEX, IDLE, LINK_REQUIRED, MAX_TASKS, MAX_TURNS, Q_AGENTS, Q_LINK_COUNT,  # noqa: F401
                          Q_LINK_PAIRS, ROSTER_REQUIRED, UNKNOWN, WAIT_REQUIRED, WAITING, WORKING, SourceError,
                          SourceUnavailable, _activity_query, _check_source, _open_chain, _read_openbot, _REQUIRED,
                          _roster_query, read_channel_attention, read_channel_snapshot, read_openbot_snapshot,
                          read_openbot_turns, resolve_avatar_color)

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


def _read_record(entry: "os.DirEntry[str]", dir_fd: int) -> Optional[dict]:
    """Lê um registro com as rejeições da fronteira; None se não for aceitável.

    A abertura é relativa ao descritor do diretório já aberto, sem seguir links, e o arquivo
    aberto é revalidado (regular, tamanho) para que troca entre listar e abrir não passe.
    """
    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(entry.name, flags, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return None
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


def read_claude_sessions(directory: Optional[Path], now: Optional[float] = None,
                         stale_after: float = STALE_AFTER_S,
                         pid_alive: Callable[[int], bool] = _pid_alive,
                         dir_fd: Optional[int] = None) -> Tuple[List[Session], int]:
    """Retrato das sessões Claude vivas em ``directory``. Devolve (sessões, arquivos ignorados).

    O PID vivo só confirma presença; o estado vem do registro e expira (UNKNOWN).
    ``dir_fd`` é um descritor de diretório já validado (modo ao vivo): é usado como está e
    quem o abriu o fecha; sem ele, ``directory`` é aberto e fechado aqui.
    """
    now = time.time() if now is None else now
    sessions: List[Session] = []
    skipped = 0
    seen = set()
    own_fd = dir_fd is None
    if own_fd:
        dir_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        with os.scandir(dir_fd) as it:
            entries = sorted(it, key=lambda e: e.name)
        found = []
        for entry in entries:
            match = _NAME.match(entry.name)
            record = _read_record(entry, dir_fd) if match else None
            pid = _int(record.get("pid")) if record else None
            if record is None or pid is None or pid != int(match.group(1)):
                skipped += 1
                continue
            found.append((pid, record))
    finally:
        if own_fd:
            os.close(dir_fd)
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


def _opaque_labeler() -> Callable[[Session], str]:
    """Rótulo opaco por execução (sal aleatório): distingue sessões sem expor o ID nativo."""
    salt = secrets.token_bytes(16)
    return lambda s: "sess-" + hashlib.sha256(salt + s.session_id.encode()).hexdigest()[:6]


def format_line(session: Session, label: Optional[Callable[[Session], str]] = None) -> str:
    age = "?" if session.age_s is None else "%ds" % int(session.age_s)
    return "%s  %-14s %-8s idade=%s  (%s)" % (session.provider, (label or _label)(session), session.state, age, ATTRIBUTION)


def _open_live_dir() -> int:
    return _open_chain((".claude", "sessions"))


def _run_roster(out, selector: Tuple[str, str]) -> int:
    try:
        _, (channel, lead, members) = _read_openbot(_roster_query(selector))
    except PermissionError:
        print("recusado: caminho do banco do OpenBot sem os controles exigidos (diretórios e arquivos próprios, sem links).",
              file=sys.stderr)
        return 3
    except SourceUnavailable as e:
        print("INDISPONÍVEL: fonte do OpenBot (%s); isto não é uma composição vazia." % e, file=sys.stderr)
        return 4
    except SourceError as e:
        print("erro: %s." % e, file=sys.stderr)
        return 5
    salt = secrets.token_bytes(16)
    names = [m[1] for m in members]
    print("canal  %s  membros=%d  lider=%s" % (channel, len(members), "consistente" if lead else "UNKNOWN"), file=out)
    for aid, name, model, effective, state, _ in members:
        label = "ag-" + hashlib.sha256(salt + aid.encode()).hexdigest()[:6]
        dup = " (nome duplicado)" if names.count(name) > 1 else ""
        print("membro  %s  nome=%s%s  modelo=%s  provedor_configurado=UNKNOWN  provedor_efetivo=%s  estado=%s%s"
              % (label, name, dup, model, effective, state, "  lider" if aid == lead else ""), file=out)
    print("-- composição declarada do canal (consulta pontual); estado UNKNOWN = sem turno ativo comprovado, não indica ociosidade",
          file=out, flush=True)
    return 0


def _run_openbot(out) -> int:
    try:
        turns = read_openbot_turns()
    except PermissionError:
        print("recusado: caminho do banco do OpenBot sem os controles exigidos (diretórios e arquivos próprios, sem links).",
              file=sys.stderr)
        return 3
    except SourceUnavailable as e:
        print("INDISPONÍVEL: fonte do OpenBot (%s); isto não é um retrato vazio." % e, file=sys.stderr)
        return 4
    except SourceError as e:
        print("erro: %s." % e, file=sys.stderr)
        return 5
    for provider, agent, channel in turns:
        print("openbot  %s  agente=%s  canal=%s  WORKING" % (provider, agent, channel), file=out)
    print("-- %d turno(s) ativo(s) (consulta pontual; ausência de turno não indica ociosidade)" % len(turns),
          file=out, flush=True)
    return 0


OPENBOT_MIN_INTERVAL_S = 0.5     # piso só do watch do OpenBot (--live/--dir seguem com 0,2 s)
OPENBOT_INTERVAL_S = 0.5         # padrão do watch do OpenBot: menor intervalo que passou na fixture sintética (0,5/1/2 s)
BACKOFF_MAX_S = 5.0


def _watch_openbot(out, interval: float) -> int:
    """Leituras pontuais repetidas, uma por vez; imprime a base e depois só diferenças.

    Estado só em memória (até 32 turnos). Falha transitória: avisa uma vez, retém o último mapa
    e não imprime saídas. Após lacuna ou geração nova, mapa diferente vira nova base, sem delta
    retroativo. Saída do retrato não é conclusão; retrato vazio não é IDLE.
    """
    last_gen: Optional[Tuple[int, int]] = None
    last: Optional[Dict[Tuple[Tuple[int, int], str], Tuple[str, str, str]]] = None
    labels: Dict[Tuple[Tuple[int, int], str], str] = {}
    counter = 0
    fails = 0
    gap = False

    def show(key, fields, prefix="") -> str:
        return "%sopenbot  %s  %s  agente=%s  canal=%s  WORKING" % (prefix, labels[key], fields[0], fields[1], fields[2])

    try:
        while True:
            try:
                gen, rows = read_openbot_snapshot()
            except PermissionError:
                print("recusado: caminho do banco do OpenBot sem os controles exigidos (diretórios e arquivos próprios, sem links).",
                      file=sys.stderr)
                return 3
            except SourceError as e:
                print("erro: %s." % e, file=sys.stderr)
                return 5
            except SourceUnavailable as e:
                fails += 1
                if not gap:
                    gap = True
                    print("INDISPONÍVEL: fonte do OpenBot (%s); último retrato retido, sem inferir saídas." % e, file=sys.stderr)
                time.sleep(max(interval, min(BACKOFF_MAX_S, interval * 2 ** fails)))
                continue
            current = {(gen, tid): (p, a, c) for tid, p, a, c in rows}
            for key in sorted(current):
                if key not in labels:
                    counter += 1
                    labels[key] = "t%d" % counter
            if gap:
                print("fonte do OpenBot recuperada; o que ocorreu durante a lacuna não é reconstruído.", file=sys.stderr)
            if last is None or gen != last_gen or (gap and current != last):
                for key in sorted(current, key=lambda k: labels[k]):
                    print(show(key, current[key]), file=out)
                print("-- %s: %d turno(s) ativo(s) (retrato; ausência de turno não indica ociosidade)"
                      % ("base inicial" if last is None else "nova base, sem delta retroativo", len(current)), file=out)
            elif current != last:
                for key in sorted(set(last) | set(current), key=lambda k: labels[k]):
                    before, after = last.get(key), current.get(key)
                    if before is None:
                        print(show(key, after, "+ "), file=out)
                    elif after is None:
                        print("- openbot  %s  saiu do retrato (não indica conclusão)" % labels[key], file=out)
                    elif before != after:
                        names = ("provedor", "agente", "canal")
                        changes = "; ".join("%s %s -> %s" % (n, b, a) for n, b, a in zip(names, before, after) if b != a)
                        print("~ openbot  %s  %s" % (labels[key], changes), file=out)
            out.flush()
            for key in [k for k in labels if k not in current]:
                del labels[key]
            last_gen, last, gap, fails = gen, current, False, 0
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def _real_roots() -> List[Path]:
    roots = [Path.home() / ".claude"]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        roots.append(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    return [r.resolve() for r in roots]


def _is_real_claude_dir(directory: Path) -> bool:
    resolved = directory.resolve()
    return any(resolved == root or root in resolved.parents for root in _real_roots())


def _snapshot(directory: Optional[Path], stale_after: float,
              dir_fd: Optional[int] = None) -> Tuple[Dict[Tuple[str, str], Session], int]:
    sessions, skipped = read_claude_sessions(directory, stale_after=stale_after, dir_fd=dir_fd)
    return {s.key: s for s in sessions}, skipped


def main(argv: Optional[List[str]] = None, out=None) -> int:
    out = out or sys.stdout
    p = argparse.ArgumentParser(prog="echo_observer", description="Observa sessões Claude locais (somente leitura).")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--dir", type=Path, help="diretório de registros <pid>.json (fixtures; explícito)")
    source.add_argument("--live", action="store_true", help="lê ~/.claude/sessions (opt-in; rótulos opacos)")
    source.add_argument("--openbot", action="store_true", help="consulta pontual dos turnos ativos no banco do OpenBot")
    source.add_argument("--openbot-roster", action="store_true",
                        help="consulta pontual da composição declarada de um canal do OpenBot (use --channel-id ou --channel-name)")
    p.add_argument("--channel-id", help="ID estável do canal (com --openbot-roster)")
    p.add_argument("--channel-name", help="nome do canal como filtro de conveniência; erro se ambíguo (com --openbot-roster)")
    p.add_argument("--watch", action="store_true", help="observa e imprime só as mudanças")
    p.add_argument("--interval", type=float, default=None, help="segundos entre leituras (padrão 2)")
    p.add_argument("--stale-after", type=float, default=None, help="segundos até o estado virar UNKNOWN (padrão 600)")
    args = p.parse_args(argv)
    if (args.channel_id is not None or args.channel_name is not None) and not args.openbot_roster:
        p.error("--channel-id e --channel-name só valem com --openbot-roster")
    if args.openbot_roster:
        chosen = [(k, v) for k, v in (("id", args.channel_id), ("name", args.channel_name)) if v is not None]
        if len(chosen) != 1 or not chosen[0][1]:
            p.error("--openbot-roster exige exatamente um entre --channel-id e --channel-name, não vazio")
        if args.watch or args.interval is not None or args.stale_after is not None:
            p.error("--openbot-roster é consulta pontual e não aceita --watch, --interval nem --stale-after")
        return _run_roster(out, chosen[0])
    if args.openbot:
        if args.stale_after is not None or (args.interval is not None and not args.watch):
            p.error("--openbot não aceita --stale-after; --interval só vale com --watch")
        if not args.watch:
            return _run_openbot(out)
        interval = OPENBOT_INTERVAL_S if args.interval is None else args.interval
        if not math.isfinite(interval) or interval < OPENBOT_MIN_INTERVAL_S:
            p.error("--interval do --openbot --watch deve ser finito e >= %s s" % OPENBOT_MIN_INTERVAL_S)
        return _watch_openbot(out, interval)
    args.interval = 2.0 if args.interval is None else args.interval
    args.stale_after = STALE_AFTER_S if args.stale_after is None else args.stale_after
    if args.interval < 0.2 or args.stale_after <= 0:
        print("erro: parâmetros inválidos", file=sys.stderr)
        return 2
    live_fd: Optional[int] = None
    directory: Optional[Path] = None
    try:
        if args.live:
            live_fd = _open_live_dir()
        else:
            directory = args.dir
            if not directory.is_dir():
                print("erro: diretório inválido", file=sys.stderr)
                return 2
            if _is_real_claude_dir(directory):
                print("recusado: caminho real do Claude; use --live para observação real ou fixtures com --dir.", file=sys.stderr)
                return 3
    except PermissionError:
        print("recusado: ~/.claude/sessions não pôde ser aberto com os controles exigidos "
              "(diretório próprio do usuário, sem links).", file=sys.stderr)
        return 3
    except OSError:
        print("erro: diretório inválido", file=sys.stderr)
        return 2
    label = _opaque_labeler() if args.live else None
    try:
        return _run(args, directory, live_fd, label, out)
    finally:
        if live_fd is not None:
            os.close(live_fd)


def _run(args: argparse.Namespace, directory: Optional[Path], live_fd: Optional[int],
         label: Optional[Callable[[Session], str]], out) -> int:
    try:
        current, skipped = _snapshot(directory, args.stale_after, live_fd)
        for key in sorted(current, key=lambda k: (label or _label)(current[k])):
            print(format_line(current[key], label), file=out)
        print("-- %d sessão(ões); %d arquivo(s) ignorado(s)" % (len(current), skipped), file=out, flush=True)
        while args.watch:
            time.sleep(args.interval)
            previous, (current, _) = current, _snapshot(directory, args.stale_after, live_fd)
            for key in sorted(set(previous) | set(current)):
                before, after = previous.get(key), current.get(key)
                name = (label or _label)(before or after)
                if before is None:
                    print("+ " + format_line(after, label), file=out, flush=True)
                elif after is None:
                    print("- %s %s saiu do retrato" % (key[0], name), file=out, flush=True)
                elif before.state != after.state:
                    print("~ %s %s %s -> %s" % (key[0], name, before.state, after.state), file=out, flush=True)
    except KeyboardInterrupt:
        pass
    except OSError:
        print("erro: não foi possível ler o diretório", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
