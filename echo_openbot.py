"""Echo: leitura do banco local do OpenBot, somente leitura.

Cada leitura abre a pasta sem seguir links, confere a identidade dos arquivos antes e depois, usa ``mode=ro`` e
``query_only`` e faz tudo em uma transação curta com prazo. Falha levanta Source*/PermissionError e nunca vira IDLE nem
retrato parcial. Só biblioteca padrão; não importa outro módulo do Echo.
"""
import os
import re
import sqlite3
import stat
import time
import unicodedata
from pathlib import Path
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple
from urllib.parse import quote

WORKING, WAITING, IDLE, UNKNOWN = "WORKING", "WAITING", "IDLE", "UNKNOWN"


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
# Atividade global por agente: vale em qualquer canal ou conversa privada, só para os membros da composição.
Q_ROSTER_ACTIVE = ("SELECT th.agent_id, t.turn_id, ps.provider FROM projection_turns t "
                   "JOIN projection_threads th ON th.active_turn_id = t.turn_id AND th.thread_id = t.thread_id "
                   "LEFT JOIN projection_provider_sessions ps ON ps.id = t.provider_session_id AND ps.thread_id = th.thread_id "
                   "WHERE t.status = 'running' AND th.agent_id IN ({ids}) LIMIT 257")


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
            active = conn.execute(Q_ROSTER_ACTIVE.format(ids=",".join("?" * len(ids))), ids).fetchall()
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
    """Membros com turno running comprovado, em qualquer contexto -> provedor efetivo (UNKNOWN se os turnos divergem)."""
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
# Vale em qualquer canal ou conversa privada, mas só no turno em execução: a pergunta mantém o próprio turno aberto, então
# a que sobrou de um turno encerrado é antiga, e o histórico das conversas não é percorrido.
WAIT_BUDGET_S = 0.1        # teto cooperativo da etapa, dentro de BUDGET_S
WAIT_REQUIRED = {
    "projection_thread_messages": ("thread_id", "turn_id", "item_type", "message_json"),
}
Q_WAITING = (
    "SELECT DISTINCT th.agent_id FROM projection_turns t "
    "JOIN projection_threads th ON th.active_turn_id = t.turn_id AND th.thread_id = t.thread_id "
    "CROSS JOIN projection_thread_messages m ON m.thread_id = t.thread_id AND m.turn_id = t.turn_id "
    "WHERE t.status = 'running' AND th.agent_id IN ({ids}) AND m.item_type = 'question_prompt' "
    "AND CASE WHEN json_valid(m.message_json) THEN json_type(m.message_json, '$.questionPrompt') = 'object' "
    "AND json_type(m.message_json, '$.questionPrompt.resolution') = 'null' END")


def _waiting(conn: sqlite3.Connection, check: Callable[[], None], ids: List[str]) -> FrozenSet[str]:
    """Membros exibidos com pergunta pendente no turno em execução, em qualquer contexto. Etapa isolada: qualquer falha
    local (esquema diferente, tempo esgotado) devolve vazio, ou seja, o comportamento anterior; o orçamento global segue
    fatal para a leitura inteira."""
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
        rows = conn.execute(Q_WAITING.format(ids=",".join("?" * len(ids))), ids)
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
    """Atividade (turnos running) dos membros já carregados, em qualquer contexto; a composição exibida não é relida.

    Com `links`, a mesma transação lê depois as associações e devolve (atividade, pares ou None);
    só elas continuam restritas ao canal `cid`.
    """
    def run(conn: sqlite3.Connection, check: Callable[[], None]):
        conn.execute("BEGIN")
        try:
            _check_source(conn, {k: ROSTER_REQUIRED[k] for k in (
                "projection_turns", "projection_threads", "projection_provider_sessions")})
            _check_turn_ids(conn)
            check()
            active = conn.execute(Q_ROSTER_ACTIVE.format(ids=",".join("?" * len(ids))), ids).fetchall()
            check()
            waiting = _waiting(conn, check, ids) if attention else frozenset()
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
