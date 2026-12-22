"""CP 026-B: contrato entre o observador e o esquema SQLite do OpenBot. Só bancos SINTÉTICOS em HOME sintético.

Três superfícies com promessas diferentes: núcleo obrigatório (falta = erro explícito), vínculos (falta = None) e espera
humana (falta = ninguém esperando). O contrato está escrito aqui por extenso, de propósito: mudar o observador sem mudar
este arquivo tem de falhar."""
import contextlib
import json
import os
import sqlite3
import unittest
from unittest import mock

import test_echo_associations as a

eo, odb = a.eo, a.odb
CID, IDS = a.CID, a.IDS
SECRET = "SEGREDO-FORA-DO-CONTRATO"
MESSAGES = "CREATE TABLE projection_thread_messages(thread_id TEXT, item_type TEXT, message_json TEXT);"
LINK_INDEX = "channel_tasks_channel"
UNKNOWN_FIELD = "coluna_ausente"

ACTIVITY = {
    "projection_turns": {"turn_id", "thread_id", "provider_session_id", "status"},
    "projection_threads": {"thread_id", "agent_id", "active_turn_id"},
    "projection_channel_contexts": {"thread_id", "agent_id", "channel_id"},
    "projection_provider_sessions": {"id", "thread_id", "provider"},
}
TURNS = {**ACTIVITY, "projection_agents": {"agent_id", "agent_json"}, "projection_channels": {"channel_id", "channel_json"}}
ROSTER = {**TURNS, "projection_agents": {"agent_id", "agent_json", "model"}}
LINKS = {"projection_channels": {"channel_id", "channel_json"},
         "projection_channel_tasks": {"task_id", "channel_id", "task_json"}}
WAIT = {"projection_thread_messages": {"thread_id", "item_type", "message_json"}}
FULL = {**ROSTER, **LINKS, **WAIT}


def turns():
    return eo.read_openbot_turns()


def roster():
    return eo._read_openbot(eo._roster_query(("id", CID)))[1]


def activity():
    return odb.read_channel_activity(CID, IDS)[1]


def attention():
    """(atividade, vínculos, quem espera)"""
    return eo.read_channel_attention(CID, IDS)[1:]


CORE = ((turns, TURNS), (roster, ROSTER), (activity, ACTIVITY), (attention, ACTIVITY))
WORKING, PAIRS, WAITING = {"a-1": "codex"}, (("a-1", "a-2"),), frozenset({"a-3"})


class Contract(a.Fixture):
    """a-1 trabalha (codex), a-2 tem tarefa filha de a-1 e a-3 aguarda o humano."""

    def setUp(self):
        super().setUp()
        for budget in ("BUDGET_S", "LINK_BUDGET_S", "WAIT_BUDGET_S"):   # aqui o tema é esquema; máquina lenta não pode virar falha
            patch = mock.patch.object(odb, budget, 60.0)
            patch.start()
            self.addCleanup(patch.stop)
        self.w.executescript(MESSAGES)
        self.rb.work("a-1")
        self.pair("a-1", "a-2")
        self.asks("a-3", "th-3")
        self.assertEqual(attention(), (WORKING, PAIRS, WAITING))       # todo teste parte de uma leitura comprovadamente saudável

    def asks(self, aid, thread):
        self.w.execute("INSERT INTO projection_threads(thread_id, agent_id) VALUES(?,?)", (thread, aid))
        self.w.execute("INSERT INTO projection_channel_contexts(thread_id, agent_id, channel_id) VALUES(?,?,?)", (thread, aid, CID))
        self.message(thread, json.dumps({"text": SECRET, "questionPrompt": {"resolution": None}}))

    def message(self, thread, raw, kind="question_prompt"):
        self.w.execute("INSERT INTO projection_thread_messages(thread_id, item_type, message_json) VALUES(?,?,?)", (thread, kind, raw))

    def everything(self):
        return turns(), roster(), activity(), attention()

    def columns(self, table):
        return [r[1] for r in self.w.execute('PRAGMA table_info("%s")' % table)]

    @contextlib.contextmanager
    def without(self, table, column=None):
        """Tabela ou coluna ausente só dentro do bloco (renomear preserva os dados e permite voltar)."""
        if column is None:
            change, undo = ("ALTER TABLE %s RENAME TO outra_tabela" % table, "ALTER TABLE outra_tabela RENAME TO %s" % table)
        else:
            base = "ALTER TABLE %s RENAME COLUMN %s TO %s"
            change, undo = base % (table, column, UNKNOWN_FIELD), base % (table, UNKNOWN_FIELD, column)
        self.w.execute(change)
        try:
            yield
        finally:
            self.w.execute(undo)

    def for_each_gap(self, contract, check):
        for table, columns in sorted(contract.items()):
            for column in (None, *sorted(columns)):
                with self.subTest(table=table, column=column), self.without(table, column):
                    check()


class Schema(Contract):
    def test_declared_requirements_are_exactly_the_documented_contract(self):
        for declared, expected in ((eo._REQUIRED, TURNS), (eo.ROSTER_REQUIRED, ROSTER),
                                   (eo.LINK_REQUIRED, LINKS), (eo.WAIT_REQUIRED, WAIT)):
            self.assertEqual({table: set(columns) for table, columns in declared.items()}, expected)

    def test_required_columns_and_the_link_index_alone_are_enough(self):
        before = self.everything()
        self.w.execute("ALTER TABLE projection_provider_sessions DROP COLUMN state")
        self.assertEqual({table: set(self.columns(table)) for table in FULL}, FULL)
        self.assertEqual(self.everything(), before)

    def test_every_column_read_by_sql_is_declared_and_every_action_is_a_read(self):
        read, actions = {}, set()
        real = odb._connect_openbot_ro

        def connect(path):
            conn = real(path)

            def authorize(action, first, second, *_):
                actions.add(action)
                if action == sqlite3.SQLITE_READ and first in FULL and second:
                    read.setdefault(first, set()).add(second)
                return sqlite3.SQLITE_OK
            conn.set_authorizer(authorize)
            return conn
        with mock.patch.object(odb, "_connect_openbot_ro", connect):
            for reader, contract in ((turns, TURNS), (roster, ROSTER), (activity, ACTIVITY), (attention, {**ACTIVITY, **LINKS, **WAIT})):
                read.clear()
                reader()
                self.assertEqual(read, contract, reader.__name__)
        self.assertLessEqual(actions, {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                                       sqlite3.SQLITE_PRAGMA, sqlite3.SQLITE_TRANSACTION})

    def test_additive_columns_tables_and_indexes_change_nothing_even_when_names_collide(self):
        before = self.everything()
        names = sorted(set().union(*FULL.values()) | {"novo_campo", "type", "value"})
        for table in FULL:
            for name in set(names) - set(self.columns(table)):          # nome repetido em outra tabela = risco de ambiguidade
                self.w.execute("ALTER TABLE %s ADD COLUMN %s TEXT NOT NULL DEFAULT '%s'" % (table, name, SECRET))
        self.w.execute("CREATE TABLE projection_nova(turn_id TEXT, conteudo TEXT)")
        self.w.execute("INSERT INTO projection_nova VALUES('x', ?)", (SECRET,))
        self.w.execute("CREATE INDEX indice_novo ON projection_channel_tasks(channel_id, task_id)")
        after = self.everything()
        self.assertEqual(after, before)
        self.assertNotIn(SECRET, repr(after))

    def test_each_missing_required_table_or_column_is_an_explicit_schema_error(self):
        for reader, contract in CORE:
            healthy = reader()

            def check():
                with self.assertRaisesRegex(eo.SourceError, "^esquema incompatível$"):
                    reader()
            with self.subTest(reader=reader.__name__):
                self.for_each_gap(contract, check)
                self.assertEqual(reader(), healthy)                     # esquema de volta: a mesma leitura volta a valer

    def test_schema_outside_a_reading_contract_does_not_affect_that_reading(self):
        healthy = {reader: reader() for reader in (turns, roster, activity)}
        for reader, contract in CORE[:3]:
            for table in sorted(set(FULL) - set(contract)):
                with self.subTest(reader=reader.__name__, table=table), self.without(table):
                    self.assertEqual(reader(), healthy[reader])

    def test_database_outside_wal_mode_is_never_an_empty_snapshot(self):
        with contextlib.closing(sqlite3.connect(":memory:")) as conn:
            with self.assertRaisesRegex(eo.SourceError, "WAL"):
                eo._check_source(conn, {})
        self.assertEqual(self.w.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
        for reader, _ in CORE:
            with self.assertRaises(eo.SourceUnavailable):               # sem -wal/-shm não há leitura
                reader()


class Links(Contract):
    def test_each_missing_table_or_column_hides_only_the_links(self):
        self.for_each_gap(LINKS, lambda: self.assertEqual(attention(), (WORKING, None, WAITING)))
        self.assertEqual(attention(), (WORKING, PAIRS, WAITING))

    def test_missing_or_unusable_index_hides_only_the_links_and_no_task_is_not_a_failure(self):
        self.w.execute("DROP INDEX " + LINK_INDEX)
        self.assertEqual(attention(), (WORKING, None, WAITING))
        self.w.execute("CREATE INDEX %s ON projection_channel_tasks(channel_id) WHERE channel_id = 'outro'" % LINK_INDEX)
        self.assertEqual(attention(), (WORKING, None, WAITING))
        self.w.execute("DROP INDEX " + LINK_INDEX)
        self.w.execute("CREATE INDEX %s ON projection_channel_tasks(channel_id)" % LINK_INDEX)
        self.assertEqual(attention(), (WORKING, PAIRS, WAITING))
        self.clear()
        self.assertEqual(attention(), (WORKING, (), WAITING))            # () = lido e vazio; None = não foi possível ler

    def test_unreadable_task_hides_only_the_links_and_unknown_shapes_are_ignored(self):
        for raw in ("", "{quebrado", b"\xff\x00"):
            with self.subTest(raw=raw):
                tid = self.task("a-1", raw=raw)
                self.assertEqual(attention(), (WORKING, None, WAITING))
                self.w.execute("DELETE FROM projection_channel_tasks WHERE task_id = ?", (tid,))
        parent = self.task("a-3")
        for raw in ("[]", "7", "null", '"texto"', "{}",
                    json.dumps({"parentTaskId": parent, "ownerAgentId": "a-4"}),
                    json.dumps({"parentTaskId": parent, "ownerAgentId": "a-4", "state": "estado-novo"}),
                    json.dumps({"parentTaskId": [parent], "ownerAgentId": "a-4", "state": "running"}),
                    json.dumps({"parentTaskId": parent, "ownerAgentId": {"id": "a-4"}, "state": "running"})):
            with self.subTest(raw=raw):
                self.task("a-4", raw=raw)
                self.assertEqual(attention(), (WORKING, PAIRS, WAITING))


class Wait(Contract):
    def test_each_missing_table_or_column_hides_only_the_waiting(self):
        self.for_each_gap(WAIT, lambda: self.assertEqual(attention(), (WORKING, PAIRS, frozenset())))
        self.assertEqual(attention(), (WORKING, PAIRS, WAITING))

    def test_invalid_or_unknown_messages_never_mean_waiting_and_do_not_hide_a_valid_one(self):
        self.asks("a-4", "th-4")
        self.w.execute("DELETE FROM projection_thread_messages WHERE thread_id = 'th-4'")
        for raw in (None, "", "{quebrado", b"\xff\x00", "[]", "null", "7", "{}", '{"questionPrompt": null}', '{"questionPrompt": []}',
                    '{"questionPrompt": {}}', '{"questionPrompt": {"resolution": false}}',
                    '{"questionPrompt": {"resolution": "estado-novo"}}'):
            with self.subTest(raw=raw):
                self.message("th-4", raw)
                self.assertEqual(attention(), (WORKING, PAIRS, WAITING))
        pending = '{"questionPrompt": {"resolution": null}}'
        for kind in (None, "", "QUESTION_PROMPT", "tipo-novo", 7, b"question_prompt"):
            with self.subTest(kind=kind):
                self.message("th-4", pending, kind)
                self.assertEqual(attention(), (WORKING, PAIRS, WAITING))
        self.message("th-4", pending)                                   # controle: só a forma conhecida conta
        self.assertEqual(attention(), (WORKING, PAIRS, WAITING | {"a-4"}))

    def test_both_optional_steps_can_fail_together_but_never_hide_a_core_failure(self):
        self.w.execute("DROP TABLE projection_channel_tasks")
        self.w.execute("DROP TABLE projection_thread_messages")
        self.assertEqual(attention(), (WORKING, None, frozenset()))
        with self.without("projection_turns", "status"), self.assertRaises(eo.SourceError):
            attention()


class Values(Contract):
    def test_unknown_or_mistyped_provider_is_unknown_without_losing_the_activity(self):
        for value in ("provedor-" + SECRET, "", "claude2", None, b"codex", 7):
            with self.subTest(value=value):
                self.w.execute("UPDATE projection_provider_sessions SET provider = ?", (value,))
                self.assertEqual(turns(), [("UNKNOWN", "Ag1", "Echo")])
                self.assertEqual(roster()[2][0][3:5], ("UNKNOWN", eo.WORKING))
                self.assertEqual(attention(), ({"a-1": "UNKNOWN"}, PAIRS, WAITING))
        self.w.execute("UPDATE projection_provider_sessions SET provider = ' CoDeX '")
        self.assertEqual(activity(), WORKING)
        self.w.execute("DELETE FROM projection_provider_sessions")
        self.assertEqual(activity(), {"a-1": "UNKNOWN"})

    def test_only_the_exact_running_status_is_activity_and_its_absence_is_never_idle(self):
        for value in ("completed", "RUNNING", " running", "estado-novo", "", None, 1, b"running"):
            with self.subTest(value=value):
                self.w.execute("UPDATE projection_turns SET status = ?", (value,))
                self.assertEqual((turns(), attention()), ([], ({}, PAIRS, WAITING)))
                self.assertEqual({m[4] for m in roster()[2]}, {eo.UNKNOWN})
        code, out, err = self.rb.ob.run_ob()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("não indica ociosidade", out)
        self.assertNotIn(eo.IDLE, out)

    def test_missing_or_non_textual_names_become_unknown_and_keep_the_turn(self):
        for doc in ({}, {"name": None}, {"name": 7}, {"name": 1.5}, {"name": True}, {"name": ""}, {"name": "\x1b[31m"}):
            with self.subTest(doc=doc):
                raw = json.dumps(doc)
                self.w.execute("UPDATE projection_agents SET agent_json = ? WHERE agent_id = 'a-1'", (raw,))
                self.w.execute("UPDATE projection_channels SET channel_json = json_set(?, '$.members', json('[{\"agentId\": \"a-1\"}]'))", (raw,))
                self.assertEqual(turns(), [("codex", "UNKNOWN", "UNKNOWN")])
                name, _, members = roster()
                self.assertEqual((name, members[0][:2], members[0][4]), ("UNKNOWN", ("a-1", "UNKNOWN"), eo.WORKING))

    def test_structured_names_never_reach_the_output_and_keep_the_turn(self):
        for value in ({"interno": SECRET}, [SECRET], {}, []):
            with self.subTest(value=value):
                self.w.execute("UPDATE projection_agents SET agent_json = ? WHERE agent_id = 'a-1'", (json.dumps({"name": value}),))
                self.w.execute("UPDATE projection_channels SET channel_json = json_set(channel_json, '$.name', json(?))", (json.dumps(value),))
                self.assertEqual(turns(), [("codex", "UNKNOWN", "UNKNOWN")])
                name, lead, members = roster()
                self.assertEqual((name, lead, members[0][:2], members[0][3:5]), ("UNKNOWN", "a-1", ("a-1", "UNKNOWN"), ("codex", eo.WORKING)))
                self.assertEqual(attention(), (WORKING, PAIRS, WAITING))
                for code, out, err in (self.rb.ob.run_ob(), self.rb.run_r("--channel-id", CID)):
                    self.assertEqual((code, err), (0, ""))
                    self.assertNotIn(SECRET, out)

    def test_corrupt_agent_profile_is_isolated_in_the_roster_and_explicit_in_the_turn_listing(self):
        healthy = roster()[2]
        for raw in ("{quebrado", b"\xff\x00"):
            with self.subTest(raw=raw):
                self.w.execute("UPDATE projection_agents SET agent_json = ? WHERE agent_id = 'a-1'", (raw,))
                members = roster()[2]
                self.assertEqual((members[0][1], members[0][3:5], members[1:]), ("UNKNOWN", ("codex", eo.WORKING), healthy[1:]))
                self.assertEqual(attention(), (WORKING, PAIRS, WAITING))
                with self.assertRaises((eo.SourceError, eo.SourceUnavailable)):       # nunca lista vazia ou parcial
                    turns()

    def test_corrupt_channel_is_explicit_and_does_not_hide_the_activity(self):
        for raw in ("{quebrado", b"\xff\x00"):
            with self.subTest(raw=raw):
                self.w.execute("UPDATE projection_channels SET channel_json = ?", (raw,))
                for reader in (turns, roster):
                    with self.assertRaises((eo.SourceError, eo.SourceUnavailable)):
                        reader()
                self.assertEqual(attention(), (WORKING, None, WAITING))

    def test_undecodable_text_in_a_required_column_is_unavailable_without_leaking_it(self):
        self.w.execute("UPDATE projection_provider_sessions SET provider = CAST(? AS TEXT)", (SECRET.encode() + b"\xff",))
        for reader, _ in CORE:
            with self.subTest(reader=reader.__name__), self.assertRaises(eo.SourceUnavailable) as caught:
                reader()
            self.assertNotIn(SECRET, str(caught.exception))


class TurnIds(Contract):
    """Turno running sem ID textual: nenhuma leitura devolve retrato, e a causa é dita."""

    def turn(self, tid, status="running", linked=True):
        self.w.execute("INSERT INTO projection_turns(turn_id, thread_id, status) VALUES(?, 'th-x', ?)", (tid, status))
        if linked:
            self.w.execute("INSERT INTO projection_threads(thread_id, agent_id, active_turn_id) VALUES('th-x', 'a-1', ?)", (tid,))
            self.w.execute("INSERT INTO projection_channel_contexts(thread_id, agent_id, channel_id) VALUES('th-x', 'a-1', ?)", (CID,))

    def drop(self):
        for table in ("projection_turns", "projection_threads", "projection_channel_contexts"):
            self.w.execute("DELETE FROM %s WHERE thread_id = 'th-x'" % table)

    def test_invalid_running_id_makes_every_reading_unavailable_with_its_cause_and_repair_restores_it(self):
        healthy = self.everything()
        for tid in (None, b"\x01", b"rt-1", SECRET.encode()):
            for linked in (True, False):
                self.turn(tid, linked=linked)
                for reader, _ in CORE:
                    with self.subTest(tid=tid, linked=linked, reader=reader.__name__):
                        with self.assertRaisesRegex(eo.SourceUnavailable, "ID ausente ou não textual") as caught:
                            reader()
                        self.assertNotIn(SECRET, str(caught.exception))
                self.drop()
                self.assertEqual(self.everything(), healthy)

    def test_it_is_unavailable_even_when_no_valid_turn_is_left(self):
        self.w.execute("DELETE FROM projection_turns")
        self.turn(None, linked=False)
        for reader, _ in CORE:
            with self.subTest(reader=reader.__name__), self.assertRaisesRegex(eo.SourceUnavailable, "ID ausente"):
                reader()
        code, out, err = self.rb.ob.run_ob()
        self.assertNotEqual(code, 0)
        self.assertIn("ID ausente ou não textual", out + err)
        self.assertNotIn("não indica ociosidade", out)                  # não pode parecer "nenhum turno em execução"

    def test_invalid_id_outside_running_does_not_matter(self):
        healthy = self.everything()
        for tid in (None, b"\x01"):
            for status in ("completed", None):
                with self.subTest(tid=tid, status=status):
                    self.turn(tid, status)
                    self.assertEqual(self.everything(), healthy)
                    self.drop()

    def test_textual_ids_keep_the_existing_paths(self):
        self.turn(7)                                                    # a afinidade TEXT da coluna converte: é ID válido
        self.assertEqual(len(turns()), 2)
        self.drop()
        self.turn("rt-orfao", linked=False)
        with self.assertRaisesRegex(eo.SourceError, "sem thread que o aponte"):
            turns()
        self.assertEqual(attention(), (WORKING, PAIRS, WAITING))
        self.w.executemany("INSERT INTO projection_turns(turn_id, status) VALUES(?, 'running')", [("x-%d" % i,) for i in range(eo.MAX_TURNS)])
        with self.assertRaisesRegex(eo.SourceError, "limite do MVP"):
            turns()


class Boundary(Contract):
    def descriptors(self):
        """Quantos descritores deste processo apontam para a pasta do banco ou para os arquivos dela."""
        ours = {(i.st_dev, i.st_ino) for i in map(os.stat, (self.rb.ob.dbdir, *self.rb.ob.dbdir.iterdir()))}
        count = 0
        for name in os.listdir("/dev/fd"):
            with contextlib.suppress(OSError):                          # o descritor da própria listagem já fechou
                info = os.fstat(int(name))
                count += (info.st_dev, info.st_ino) in ours
        return count

    def test_reading_recovers_after_each_kind_of_failure_without_keeping_state_or_descriptors(self):
        healthy, shm = self.everything(), self.rb.ob.dbdir / "openbot.db-shm"
        away = shm.with_name("guardado")
        descriptors = self.descriptors()
        for _ in range(3):
            with self.without("projection_turns", "status"), self.assertRaises(eo.SourceError):
                attention()
            self.assertEqual(self.everything(), healthy)
            shm.rename(away)
            try:
                with self.assertRaises(eo.SourceUnavailable):
                    attention()
            finally:
                away.rename(shm)
            self.assertEqual(self.everything(), healthy)
            with mock.patch.object(odb, "Q_ROSTER_ACTIVE", "SELECT falha_no_meio_da_leitura"), self.assertRaises(eo.SourceUnavailable):
                attention()
            self.assertEqual(self.everything(), healthy)
        self.assertEqual(self.descriptors(), descriptors)

    def test_uncommitted_changes_are_invisible_and_do_not_block_the_reading(self):
        healthy = self.everything()
        self.w.execute("BEGIN IMMEDIATE")
        self.w.execute("UPDATE projection_turns SET status = 'completed'")
        self.assertEqual(self.everything(), healthy)
        self.w.execute("COMMIT")
        self.assertEqual((turns(), activity()), ([], {}))
        # uma leitura é um retrato só: o que for gravado depois que ela começou não pode aparecer nela
        self.w.execute("UPDATE projection_turns SET status = 'running'")
        check = odb._check_turn_ids

        def committed_meanwhile(conn):
            self.w.execute("UPDATE projection_turns SET status = 'completed'")
            self.w.execute("DELETE FROM projection_channel_tasks")
            self.w.execute("DELETE FROM projection_thread_messages")
            check(conn)
        for reader in (attention, turns, roster):
            with self.subTest(reader=reader.__name__):
                self.w.execute("UPDATE projection_turns SET status = 'running'")
                expected = reader()
                with mock.patch.object(odb, "_check_turn_ids", committed_meanwhile):
                    self.assertEqual(reader(), expected)
                self.assertNotEqual(reader(), expected)

    def test_the_connection_refuses_writes_even_if_query_only_is_turned_off(self):
        for prepare in ("SELECT 1", "PRAGMA query_only = OFF"):
            for sql in ("INSERT INTO projection_channels VALUES('novo', '{}')", "DELETE FROM projection_turns",
                        "CREATE TABLE intrusa(x)", "DROP TABLE projection_agents"):
                with self.subTest(prepare=prepare, sql=sql):
                    def query(conn, check):
                        conn.execute(prepare)
                        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                            conn.execute(sql)
                        return "recusado"
                    self.assertEqual(eo._read_openbot(query)[1], "recusado")
        self.assertEqual(attention(), (WORKING, PAIRS, WAITING))

    def test_success_and_failure_leave_the_database_the_wal_and_the_directory_untouched(self):
        def state():
            files = {p.name: p for p in self.rb.ob.dbdir.iterdir()}
            return sorted(files), files["openbot.db"].read_bytes(), files["openbot.db-wal"].read_bytes()
        before = state()
        self.everything()
        self.assertEqual(state(), before)
        self.w.execute("UPDATE projection_channels SET channel_json = '{quebrado'")
        before = state()
        for reader in (turns, roster):
            with self.assertRaises((eo.SourceError, eo.SourceUnavailable)):
                reader()
        self.assertEqual(attention(), (WORKING, None, WAITING))
        self.assertEqual(state(), before)


if __name__ == "__main__":
    unittest.main()
