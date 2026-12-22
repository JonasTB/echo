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
import sqlite3
import stat
import sys
import time
import unicodedata
from urllib.parse import quote
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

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


def _open_chain(names: Tuple[str, ...]) -> int:
    """Abre ``~/<names...>`` componente a componente e devolve o descritor já validado.

    Cada nível é aberto relativo ao anterior, com O_DIRECTORY|O_NOFOLLOW, e o dono é conferido
    no próprio descritor (fstat). Link em qualquer componente, dono diferente ou falta de
    suporte do sistema aos controles exigidos => recusa (PermissionError); ausência => FileNotFoundError.
    """
    needed = (hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
              and os.open in os.supports_dir_fd and os.scandir in os.supports_fd)
    if not needed:
        raise PermissionError("controles de abertura indisponíveis")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fds: List[int] = []
    try:
        fds.append(os.open(Path.home(), os.O_RDONLY | os.O_DIRECTORY))   # âncora: a própria home
        for name in names:
            try:
                fds.append(os.open(name, flags, dir_fd=fds[-1]))
            except FileNotFoundError:
                raise
            except OSError:
                raise PermissionError("componente não é diretório próprio") from None
            if not stat.S_ISDIR(os.fstat(fds[-1]).st_mode) or os.fstat(fds[-1]).st_uid != os.geteuid():
                raise PermissionError("componente de outro dono")
        return fds.pop()
    finally:
        for fd in fds:
            os.close(fd)


def _open_live_dir() -> int:
    return _open_chain((".claude", "sessions"))


# ---------------------------------------------------------------- --openbot: turnos ativos
OPENBOT_DB = ("Library", "Application Support", "OpenBot")
BUDGET_S = 0.5            # orçamento cooperativo (conexão + consultas); não é garantia temporal
BUSY_S = 0.25
MAX_TURNS = 32            # limite inicial do MVP, sem truncamento
MAX_NAME = 100
_REQUIRED = {
    "projection_turns": ("turn_id", "thread_id", "provider_session_id", "status"),
    "projection_threads": ("thread_id", "agent_id", "active_turn_id"),
    "projection_agents": ("agent_id", "agent_json"),
    "projection_channel_contexts": ("thread_id", "agent_id", "channel_id"),
    "projection_channels": ("channel_id", "channel_json"),
    "projection_provider_sessions": ("id", "thread_id", "provider"),
}
_PROVIDERS = {"claude": "claude", "codex": "codex", "opencode": "opencode", "grok": "grok",
              "gemini": "gemini/antigravity", "antigravity": "gemini/antigravity"}
_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# NULL e BLOB somem das contagens e junções abaixo ou misturam tipos na ordenação; por isso a pergunta é direta e vem antes.
Q_BAD_TURN_ID = "SELECT EXISTS (SELECT 1 FROM projection_turns WHERE status = 'running' AND typeof(turn_id) <> 'text')"
Q_COUNT = "SELECT COUNT(DISTINCT turn_id) FROM projection_turns WHERE status = 'running'"
Q_ORPHAN = ("SELECT COUNT(DISTINCT t.turn_id) FROM projection_turns t WHERE t.status = 'running' "
            "AND NOT EXISTS (SELECT 1 FROM projection_threads th WHERE th.active_turn_id = t.turn_id AND th.thread_id = t.thread_id)")
Q_TURNS = ("SELECT t.turn_id, ps.provider, "
           # Só nome textual sai do banco; JSON malformado continua sendo erro de leitura (json_type também o recusa).
           "CASE WHEN json_type(a.agent_json, '$.name') = 'text' THEN json_extract(a.agent_json, '$.name') END, "
           "CASE WHEN json_type(c.channel_json, '$.name') = 'text' THEN json_extract(c.channel_json, '$.name') END "
           "FROM projection_turns t "
           "JOIN projection_threads th ON th.active_turn_id = t.turn_id AND th.thread_id = t.thread_id "
           "LEFT JOIN projection_agents a ON a.agent_id = th.agent_id "
           "LEFT JOIN projection_channel_contexts cc ON cc.thread_id = th.thread_id AND cc.agent_id = th.agent_id "
           "LEFT JOIN projection_channels c ON c.channel_id = cc.channel_id "
           "LEFT JOIN projection_provider_sessions ps ON ps.id = t.provider_session_id AND ps.thread_id = th.thread_id "
           "WHERE t.status = 'running' ORDER BY t.turn_id LIMIT 257")


class SourceUnavailable(Exception):
    """Fonte ausente, ocupada ou interrompida: nunca equivale a retrato vazio."""


class SourceError(Exception):
    """Evidência incoerente, esquema incompatível ou limite excedido: erro explícito."""


def _sanitize(value: object) -> str:
    if not isinstance(value, str):
        return "UNKNOWN"
    text = _CSI.sub("", _OSC.sub("", value))
    text = "".join(" " if ch in "\t\n\r\v\f" else ch for ch in text)
    text = "".join(ch for ch in text if not unicodedata.category(ch).startswith("C"))
    return " ".join(text.split())[:MAX_NAME].strip() or "UNKNOWN"


def _one(items: List[tuple], index: int, normalize: Callable[[object], str]) -> str:
    """Valor único do campo entre os vínculos do turno; ausente ou ambíguo => UNKNOWN."""
    values = {row[index] for row in items if row[index] is not None}
    return normalize(next(iter(values))) if len(values) == 1 else "UNKNOWN"


def _provider(value: object) -> str:
    return _PROVIDERS.get(value.strip().lower(), "UNKNOWN") if isinstance(value, str) else "UNKNOWN"


def _identity(dir_fd: int, name: str) -> Tuple[int, int]:
    """(dispositivo, inode) de um arquivo regular, do usuário e sem link, relativo ao diretório validado."""
    info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise PermissionError("arquivo não é regular do usuário")
    return (info.st_dev, info.st_ino)


def _connect_openbot_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect("file:%s?mode=ro" % quote(str(path)), uri=True, timeout=BUSY_S, isolation_level=None)
    try:
        conn.execute("PRAGMA query_only = ON")
    except BaseException:
        conn.close()
        raise
    return conn


def _check_source(conn: sqlite3.Connection, required: Dict[str, Tuple[str, ...]]) -> None:
    if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
        raise SourceError("fonte fora do modo WAL (esquema incompatível)")
    for table, columns in required.items():
        have = {row[1] for row in conn.execute('PRAGMA table_info("%s")' % table)}
        if not set(columns) <= have:
            raise SourceError("esquema incompatível")


def _check_turn_ids(conn: sqlite3.Connection) -> None:
    """Todo turno running precisa de ID textual; sem isso não há retrato honesto (nem WORKING, nem ausência de turnos).

    SourceUnavailable é deliberado: este retrato não serve agora, então o painel oculta o anterior e segue tentando.
    Não afirma que a causa seja passageira.
    """
    if conn.execute(Q_BAD_TURN_ID).fetchone()[0]:
        raise SourceUnavailable("retrato inutilizável: turno em execução com ID ausente ou não textual")


def _query_openbot(conn: sqlite3.Connection, check: Callable[[], None]) -> List[Tuple[str, str, str, str]]:
    """Contagem e projeção na MESMA transação de leitura (mesmo snapshot)."""
    conn.execute("BEGIN")
    try:
        _check_source(conn, _REQUIRED)
        _check_turn_ids(conn)
        check()
        total = conn.execute(Q_COUNT).fetchone()[0]
        if total > MAX_TURNS:
            raise SourceError("mais de %d turnos ativos (limite do MVP): sem retrato parcial" % MAX_TURNS)
        if conn.execute(Q_ORPHAN).fetchone()[0]:
            raise SourceError("evidência incoerente: turno em execução sem thread que o aponte")
        rows = conn.execute(Q_TURNS).fetchall()
        check()
    finally:
        conn.execute("ROLLBACK")
    if len(rows) > 256:
        raise SourceError("evidência incoerente: vínculos em excesso")
    grouped: Dict[str, List[tuple]] = {}
    for row in rows:
        grouped.setdefault(row[0], []).append(row[1:])
    if len(grouped) != total:
        raise SourceError("evidência incoerente: contagem e projeção divergem")
    return [(tid, _one(items, 0, _provider), _one(items, 1, _sanitize), _one(items, 2, _sanitize))
            for tid, items in sorted(grouped.items())]


def read_openbot_turns() -> List[Tuple[str, str, str]]:
    """Consulta pontual (provedor do turno, agente, canal) dos turnos running, ou levanta Source*/PermissionError."""
    return sorted((p, a, c) for _, p, a, c in read_openbot_snapshot()[1])


def read_openbot_snapshot() -> Tuple[Tuple[int, int], List[Tuple[str, str, str, str]]]:
    """Uma leitura: ((st_dev, st_ino) de openbot.db, [(turn_id, provedor, agente, canal)]).

    A geração é só a identidade do arquivo principal, tirada da leitura já validada; -wal e -shm
    entram apenas na checagem durante a leitura, nunca na geração.
    """
    return _read_openbot(_query_openbot)


def _read_openbot(query: Callable[[sqlite3.Connection, Callable[[], None]], object]):
    """Acesso único e validado ao banco (caminho, arquivos, mode=ro, orçamento); devolve (geração, query(...))."""
    deadline = time.monotonic() + BUDGET_S

    def check() -> None:
        if time.monotonic() > deadline:
            raise SourceUnavailable("orçamento de tempo esgotado")

    try:
        dir_fd = _open_chain(OPENBOT_DB)
    except FileNotFoundError:
        raise SourceUnavailable("banco ausente") from None
    conn = None
    try:
        names = ("openbot.db", "openbot.db-wal", "openbot.db-shm")
        try:
            before = [_identity(dir_fd, n) for n in names]
        except FileNotFoundError:
            raise SourceUnavailable("banco ou arquivos auxiliares do WAL ausentes") from None
        check()
        try:
            conn = _connect_openbot_ro(Path.home().joinpath(*OPENBOT_DB, "openbot.db"))
            conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
            turns = query(conn, check)
        except sqlite3.Error:
            raise SourceUnavailable("leitura ocupada, interrompida ou ilegível") from None
        try:
            after = [_identity(dir_fd, n) for n in names]
        except FileNotFoundError:
            raise SourceUnavailable("arquivos mudaram durante a leitura") from None
        if after != before:
            raise SourceUnavailable("arquivos mudaram durante a leitura")
        return before[0], turns
    finally:
        if conn is not None:
            conn.close()
        os.close(dir_fd)


MAX_MEMBERS = 64
ROSTER_REQUIRED = {
    "projection_channels": ("channel_id", "channel_json"),
    "projection_agents": ("agent_id", "agent_json", "model"),
    "projection_turns": ("turn_id", "thread_id", "provider_session_id", "status"),
    "projection_threads": ("thread_id", "agent_id", "active_turn_id"),
    "projection_channel_contexts": ("thread_id", "agent_id", "channel_id"),
    "projection_provider_sessions": ("id", "thread_id", "provider"),
}
Q_ROSTER_BY_ID = "SELECT channel_id FROM projection_channels WHERE channel_id = ? LIMIT 2"
Q_ROSTER_BY_NAME = ("SELECT channel_id FROM projection_channels "
                    "WHERE json_valid(channel_json) AND json_extract(channel_json, '$.name') = ? LIMIT 2")
Q_ROSTER_VALID = "SELECT json_valid(channel_json) FROM projection_channels WHERE channel_id = ?"
Q_ROSTER_HEAD = ("SELECT CASE WHEN json_type(channel_json, '$.name') = 'text' THEN json_extract(channel_json, '$.name') END, "
                 "json_type(channel_json, '$.members'), "
                 "json_array_length(channel_json, '$.members'), json_type(channel_json, '$.leadAgentId'), "
                 "json_extract(channel_json, '$.leadAgentId') FROM projection_channels WHERE channel_id = ?")
Q_ROSTER_MEMBERS = ("SELECT m.type, CASE WHEN m.type = 'object' THEN json_type(m.value, '$.agentId') END, "
                    "CASE WHEN m.type = 'object' THEN json_extract(m.value, '$.agentId') END "
                    "FROM projection_channels c, json_each(c.channel_json, '$.members') m WHERE c.channel_id = ? LIMIT 65")
Q_ROSTER_ACTIVE = ("SELECT th.agent_id, t.turn_id, ps.provider FROM projection_turns t "
                   "JOIN projection_threads th ON th.active_turn_id = t.turn_id AND th.thread_id = t.thread_id "
                   "JOIN projection_channel_contexts cc ON cc.thread_id = th.thread_id AND cc.agent_id = th.agent_id AND cc.channel_id = ? "
                   "LEFT JOIN projection_provider_sessions ps ON ps.id = t.provider_session_id AND ps.thread_id = th.thread_id "
                   "WHERE t.status = 'running' LIMIT 257")


# Cor do perfil (só renderização): `avatarColor` (#rrggbb minúsculo estrito) > `avatarHue` oficial (OpenBot 0.86.1) > paleta
# determinística do Echo. Só os dois escalares são extraídos de agent_json; nada é exportado, persistido ou registrado.
AVATAR_HUE_HEX = {0: "#e8483f", 30: "#f08a24", 55: "#f0b429", 100: "#8ece34", 150: "#3ecf8e",
                  185: "#2fbfa0", 215: "#3b93f0", 245: "#5d67ee", 280: "#8b5cf6", 320: "#e152b0"}
_HEX = re.compile(r"#[0-9a-f]{6}")
Q_AGENTS = ("SELECT agent_id, CASE WHEN json_valid(agent_json) AND json_type(agent_json, '$.name') = 'text' "
            "THEN json_extract(agent_json, '$.name') END, model, typeof(model), "
            "CASE WHEN json_valid(agent_json) THEN json_type(agent_json, '$.avatarColor') END, "
            "CASE WHEN json_valid(agent_json) AND json_type(agent_json, '$.avatarColor') = 'text' "
            "THEN substr(json_extract(agent_json, '$.avatarColor'), 1, 16) END, "
            "CASE WHEN json_valid(agent_json) THEN json_type(agent_json, '$.avatarHue') END, "
            "CASE WHEN json_valid(agent_json) AND json_type(agent_json, '$.avatarHue') = 'integer' "
            "THEN json_extract(agent_json, '$.avatarHue') END "
            "FROM projection_agents WHERE agent_id IN (%s)")


def resolve_avatar_color(ctype: object, color: object, htype: object, hue: object) -> Optional[str]:
    """'#rrggbb' do perfil ou None (usa a paleta do Echo). Tipo errado (booleano, real, texto no hue...) ou valor fora da
    tabela oficial nunca gera erro: cai para o próximo critério."""
    if ctype == "text" and isinstance(color, str) and _HEX.fullmatch(color):
        return color
    if htype == "integer" and type(hue) is int:
        return AVATAR_HUE_HEX.get(hue)
    return None


def _roster_query(selector: Tuple[str, str]):
    """Composição declarada do canal (members[].agentId), na mesma transação curta de leitura.

    Devolve (nome do canal, líder consistente ou None, [(agent_id, nome, modelo, provedor efetivo, estado, cor do perfil ou None)]).
    Só escalares mínimos; qualquer dado inválido é SourceError, sem roster parcial.
    """
    def run(conn: sqlite3.Connection, check: Callable[[], None]):
        conn.execute("BEGIN")
        try:
            _check_source(conn, ROSTER_REQUIRED)
            _check_turn_ids(conn)
            check()
            kind, value = selector
            found = conn.execute(Q_ROSTER_BY_ID if kind == "id" else Q_ROSTER_BY_NAME, (value,)).fetchall()
            if not found:
                raise SourceError("canal não encontrado")
            if len(found) > 1:
                raise SourceError("seleção ambígua: mais de um canal corresponde (use --channel-id)")
            cid = found[0][0]
            if conn.execute(Q_ROSTER_VALID, (cid,)).fetchone()[0] != 1:
                raise SourceError("evidência incoerente: metadados do canal inválidos")
            name, mtype, mlen, ltype, lead = conn.execute(Q_ROSTER_HEAD, (cid,)).fetchone()
            if mtype != "array":
                raise SourceError("evidência incoerente: lista de membros ausente ou inválida")
            if mlen > MAX_MEMBERS:
                raise SourceError("mais de %d membros (limite): sem roster parcial" % MAX_MEMBERS)
            ids: List[str] = []
            for etype, itype, aid in conn.execute(Q_ROSTER_MEMBERS, (cid,)).fetchall():
                if etype != "object" or itype != "text" or not aid:
                    raise SourceError("evidência incoerente: vínculo de membro inválido")
                ids.append(aid)
            if len(ids) != mlen or len(set(ids)) != len(ids):
                raise SourceError("evidência incoerente: membros duplicados ou contagem divergente")
            check()
            agents: Dict[str, tuple] = {}
            if ids:
                marks = ",".join("?" * len(ids))
                for aid, aname, model, mt, ct, color, ht, hue in conn.execute(Q_AGENTS % marks, ids):
                    if aid in agents or mt not in ("text", "null"):
                        raise SourceError("evidência incoerente: agente duplicado ou modelo inválido")
                    agents[aid] = (aname, model, resolve_avatar_color(ct, color, ht, hue))
            if set(agents) != set(ids):
                raise SourceError("evidência incoerente: membro sem agente correspondente")
            active = conn.execute(Q_ROSTER_ACTIVE, (cid,)).fetchall()
            check()
        finally:
            conn.execute("ROLLBACK")
        working = _working(active, set(ids))
        members = []
        for aid in ids:
            members.append((aid, _sanitize(agents[aid][0]), _sanitize(agents[aid][1]), working.get(aid, "UNKNOWN"),
                            WORKING if aid in working else UNKNOWN, agents[aid][2]))
        return _sanitize(name), (lead if ltype == "text" and lead in set(ids) else None), members
    return run


def _working(active: List[tuple], ids: set) -> Dict[str, str]:
    """Membros com turno running comprovado neste canal -> provedor efetivo (UNKNOWN se os turnos divergem)."""
    if len(active) > 256:
        raise SourceError("evidência incoerente: turnos em excesso")
    per_turn: Dict[Tuple[str, str], List[tuple]] = {}
    for aid, tid, provider in active:
        if aid in ids:
            per_turn.setdefault((aid, tid), []).append((provider,))
    seen: Dict[str, set] = {}
    for (aid, _), items in sorted(per_turn.items()):
        seen.setdefault(aid, set()).add(_one(items, 0, _provider))
    return {aid: (next(iter(provs)) if len(provs) == 1 else "UNKNOWN") for aid, provs in seen.items()}


MAX_TASKS = 4096           # linhas do canal (pais e histórico incluídos); acima disso não há associação nenhuma
LINK_BUDGET_S = 0.1        # teto cooperativo da etapa de associações, dentro de BUDGET_S
LINK_REQUIRED = {
    "projection_channels": ("channel_id", "channel_json"),
    "projection_channel_tasks": ("task_id", "channel_id", "task_json"),
}
Q_LINK_MEMBERS_TYPE = "SELECT json_type(channel_json, '$.members') FROM projection_channels WHERE channel_id = ?"
Q_LINK_COUNT = ("SELECT COUNT(*) FROM (SELECT 1 FROM projection_channel_tasks INDEXED BY channel_tasks_channel "
                "WHERE channel_id = ? LIMIT 4097)")
# Filha pelo índice do canal; pai pela chave primária (o "+" impede o índice do canal no pai) e no mesmo canal.
# Só saem os dois donos, já filtrados e em ordem binária: nunca IDs de tarefa, JSON inteiro ou texto.
Q_LINK_PAIRS = (
    "SELECT DISTINCT min(child, parent) AS a, max(child, parent) AS b FROM ("
    "SELECT json_extract(c.task_json, '$.ownerAgentId') AS child, json_extract(p.task_json, '$.ownerAgentId') AS parent "
    "FROM projection_channel_tasks c INDEXED BY channel_tasks_channel "
    "CROSS JOIN projection_channel_tasks p "
    "ON p.task_id = json_extract(c.task_json, '$.parentTaskId') AND +p.channel_id = c.channel_id "
    "WHERE c.channel_id = ? AND json_type(c.task_json, '$.parentTaskId') = 'text' "
    "AND json_type(c.task_json, '$.ownerAgentId') = 'text' AND json_type(p.task_json, '$.ownerAgentId') = 'text' "
    "AND json_type(c.task_json, '$.state') = 'text' AND json_type(p.task_json, '$.state') = 'text' "
    "AND json_extract(c.task_json, '$.state') IN ('queued', 'running', 'waiting') "
    "AND json_extract(p.task_json, '$.state') IN ('queued', 'running', 'waiting')"
    ") WHERE child <> parent AND child IN ({ids}) AND parent IN ({ids}) ORDER BY a, b LIMIT 4")


def _link_pairs(conn: sqlite3.Connection, cid: str, ids: List[str]) -> Tuple[Tuple[str, str], ...]:
    """Até 4 pares de donos distintos (tarefa filha e pai ativas) entre os membros atuais que estão na tela."""
    _check_source(conn, LINK_REQUIRED)
    valid = conn.execute(Q_ROSTER_VALID, (cid,)).fetchone()
    if not valid or valid[0] != 1 or conn.execute(Q_LINK_MEMBERS_TYPE, (cid,)).fetchone()[0] != "array":
        raise SourceError("membros do canal ilegíveis")
    rows = conn.execute(Q_ROSTER_MEMBERS, (cid,)).fetchall()
    if len(rows) > MAX_MEMBERS or any(r[0] != "object" or r[1] != "text" or not r[2] for r in rows):
        raise SourceError("membros do canal inválidos")
    current = {r[2] for r in rows}
    if len(current) != len(rows):
        raise SourceError("membros do canal repetidos")
    if conn.execute(Q_LINK_COUNT, (cid,)).fetchone()[0] > MAX_TASKS:
        raise SourceError("histórico de tarefas acima do teto")
    shown = sorted(current & set(ids))
    if len(shown) < 2:
        return ()
    query = Q_LINK_PAIRS.format(ids=",".join("?" * len(shown)))
    return tuple((a, b) for a, b in conn.execute(query, (cid, *shown, *shown)))


def _associations(conn: sqlite3.Connection, check: Callable[[], None], cid: str, ids: List[str]):
    """Etapa isolada: falha local devolve None (a atividade já lida continua valendo); o orçamento global segue fatal
    para a leitura inteira."""
    limit = time.monotonic() + LINK_BUDGET_S

    def interrupt() -> int:
        try:
            check()
        except SourceUnavailable:
            return 1
        return 1 if time.monotonic() > limit else 0

    conn.set_progress_handler(interrupt, 1000)
    try:
        pairs = _link_pairs(conn, cid, ids)
        if time.monotonic() > limit:
            pairs = None
    except (sqlite3.Error, SourceError, ValueError, TypeError):
        pairs = None
    finally:
        conn.set_progress_handler(None, 0)
    check()
    return pairs


# CP 017-D: perguntas e cartões aguardando o humano. Só o dono sai do banco: `message_json` é apenas testado
# (tipo do item e resolução ainda nula); título, texto, opções e respostas nunca são selecionados.
WAIT_BUDGET_S = 0.1        # teto cooperativo da etapa, dentro de BUDGET_S
WAIT_REQUIRED = {
    "projection_thread_messages": ("thread_id", "item_type", "message_json"),
}
Q_WAITING = (
    "SELECT DISTINCT cc.agent_id FROM projection_channel_contexts cc "
    "JOIN projection_threads th ON th.thread_id = cc.thread_id AND th.agent_id = cc.agent_id "
    "CROSS JOIN projection_thread_messages m ON m.thread_id = cc.thread_id "
    "WHERE cc.channel_id = ? AND cc.agent_id IN ({ids}) AND m.item_type = 'question_prompt' "
    "AND CASE WHEN json_valid(m.message_json) THEN json_type(m.message_json, '$.questionPrompt') = 'object' "
    "AND json_type(m.message_json, '$.questionPrompt.resolution') = 'null' END")


def _waiting(conn: sqlite3.Connection, check: Callable[[], None], cid: str, ids: List[str]) -> FrozenSet[str]:
    """Membros exibidos com pergunta pendente neste canal. Etapa isolada: qualquer falha local (esquema diferente, tempo
    esgotado) devolve vazio, ou seja, o comportamento anterior; o orçamento global segue fatal para a leitura inteira."""
    if not ids:
        return frozenset()
    limit = time.monotonic() + WAIT_BUDGET_S

    def interrupt() -> int:
        try:
            check()
        except SourceUnavailable:
            return 1
        return 1 if time.monotonic() > limit else 0

    conn.set_progress_handler(interrupt, 1000)
    try:
        _check_source(conn, WAIT_REQUIRED)
        rows = conn.execute(Q_WAITING.format(ids=",".join("?" * len(ids))), (cid, *ids))
        found = frozenset(row[0] for row in rows)
        if time.monotonic() > limit:
            found = frozenset()
    except (sqlite3.Error, SourceError, ValueError, TypeError):
        found = frozenset()
    finally:
        conn.set_progress_handler(None, 0)
    check()
    return found


def _activity_query(cid: str, ids: List[str], links: bool = False, attention: bool = False):
    """Atividade (turnos running) do canal e dos membros já carregados; a composição exibida não é relida.

    Com `links`, a mesma transação lê depois as associações e devolve (atividade, pares ou None).
    """
    def run(conn: sqlite3.Connection, check: Callable[[], None]):
        conn.execute("BEGIN")
        try:
            _check_source(conn, {k: ROSTER_REQUIRED[k] for k in (
                "projection_turns", "projection_threads", "projection_channel_contexts", "projection_provider_sessions")})
            _check_turn_ids(conn)
            check()
            active = conn.execute(Q_ROSTER_ACTIVE, (cid,)).fetchall()
            check()
            waiting = _waiting(conn, check, cid, ids) if attention else frozenset()
            pairs = _associations(conn, check, cid, ids) if links else None
        finally:
            conn.execute("ROLLBACK")
        working = _working(active, set(ids))
        if attention:
            return working, pairs, waiting
        return (working, pairs) if links else working
    return run


def read_channel_activity(cid: str, ids: List[str]):
    """Uma leitura curta: ((st_dev, st_ino), {agent_id: provedor efetivo} dos membros com turno running)."""
    return _read_openbot(_activity_query(cid, ids))


def read_channel_snapshot(cid: str, ids: List[str]):
    """Leitura do modo animado: (geração, atividade, pares de associação ou None se só eles falharam)."""
    generation, (working, pairs) = _read_openbot(_activity_query(cid, ids, links=True))
    return generation, working, pairs


def read_channel_attention(cid: str, ids: List[str]):
    """read_channel_snapshot mais quem aguarda o humano (CP 017-D), na mesma transação."""
    generation, (working, pairs, waiting) = _read_openbot(_activity_query(cid, ids, links=True, attention=True))
    return generation, working, pairs, waiting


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
