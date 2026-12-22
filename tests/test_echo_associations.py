"""Associação operacional (tarefa filha -> tarefa pai) com banco SINTÉTICO em HOME sintético: sem banco real, USB ou rede.

Entrada normal: eo.read_channel_snapshot (a mesma leitura do modo animado) e es.Acquirer."""
import io
import json
import os
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import echo_demo as ed  # noqa: E402
import echo_view as ev  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_observer as eo  # noqa: E402
import echo_openbot as odb  # noqa: E402
import echo_stream as es  # noqa: E402
import test_echo_observer as t  # noqa: E402

TASKS_SCHEMA = """
CREATE TABLE projection_channel_tasks(task_id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, task_json TEXT NOT NULL);
CREATE INDEX channel_tasks_channel ON projection_channel_tasks(channel_id);
"""
CID = "chan-r"
IDS = ["a-1", "a-2", "a-3", "a-4", "a-5", "a-6"]
FREE_TEXT = "TEXTO-LIVRE-DA-TAREFA"


class Fixture(unittest.TestCase):
    members = IDS

    def setUp(self):
        self.rb = t.OpenBotRoster("test_member_without_turn_duplicate_names_leader_model_and_effective_provider")
        self.rb.setUp()
        self.addCleanup(self.rb.doCleanups)
        self.w = self.rb.w
        self.w.executescript(TASKS_SCHEMA)
        for i, aid in enumerate(self.members):
            self.rb.agent(aid, "Ag%d" % (i + 1))
        self.rb.channel(members=[{"agentId": a} for a in self.members], lead=self.members[0])
        env = mock.patch.dict(os.environ, {"HOME": str(self.rb.ob.home)})
        env.start()
        self.addCleanup(env.stop)
        self.n = 0

    def task(self, owner, parent=None, state="running", channel=CID, tid=None, raw=None):
        self.n += 1
        tid = tid or "task-%d" % self.n
        doc = {"parentTaskId": parent, "ownerAgentId": owner, "state": state, "instruction": FREE_TEXT}
        self.w.execute("INSERT INTO projection_channel_tasks VALUES(?,?,?)",
                       (tid, channel, raw if raw is not None else json.dumps(doc)))
        return tid

    def pair(self, parent_owner, child_owner, parent_state="running", child_state="running"):
        return self.task(child_owner, self.task(parent_owner, state=parent_state), child_state)

    def clear(self):
        self.w.execute("DELETE FROM projection_channel_tasks")

    def read(self, ids=IDS):
        return eo.read_channel_snapshot(CID, list(ids))

    def pairs(self, ids=IDS):
        return self.read(ids)[2]


class Selection(Fixture):
    def test_inverted_and_repeated_associations_become_one_canonical_pair_even_with_nobody_working(self):
        self.pair("a-2", "a-1")
        self.pair("a-1", "a-2")
        self.pair("a-2", "a-1")
        _, working, pairs = self.read()
        self.assertEqual((working, pairs), ({}, (("a-1", "a-2"),)))

    def test_parent_and_child_must_both_be_queued_running_or_waiting(self):
        active = ("queued", "running", "waiting")
        for parent_state in active + ("completed", "failed", "cancelled", "RUNNING", "", None, 1):
            for child_state in active + ("completed", None):
                self.clear()
                self.pair("a-1", "a-2", parent_state, child_state)
                expected = (("a-1", "a-2"),) if parent_state in active and child_state in active else ()
                self.assertEqual(self.pairs(), expected, (parent_state, child_state))

    def test_parent_must_be_in_the_same_channel_and_owners_distinct_typed_current_members_on_screen(self):
        self.task("a-2", self.task("a-1", channel="outro"))                      # pai em outro canal
        self.task("a-2", self.task("a-1"), channel="outro")                      # filha em outro canal
        self.task("a-2", "pai-inexistente")
        self.pair("a-1", "a-1")                                                   # mesmo dono
        self.pair("a-1", "estranho")                                              # fora do canal
        self.pair(7, "a-2")                                                       # dono não textual
        self.task("a-2", 12345)                                                   # parentTaskId não textual
        self.task("a-1", tid="12345")
        self.assertEqual(self.pairs(), ())
        self.pair("a-3", "a-4")
        self.assertEqual(self.pairs(), (("a-3", "a-4"),))
        self.assertEqual(self.pairs(["a-1", "a-2", "a-3"]), ())                   # a-4 não está na tela
        self.w.execute("UPDATE projection_channels SET channel_json = ?",         # a-4 saiu do canal depois da partida
                       (json.dumps({"members": [{"agentId": a} for a in IDS if a != "a-4"]}),))
        self.assertEqual(self.pairs(), ())

    def test_binary_order_and_limit_of_four_are_applied_after_the_filters(self):
        for stranger in ("0-a", "0-b", "0-c", "0-d", "0-e"):                       # ordenariam antes, mas não são membros
            self.pair(stranger, "0-z")
        for a, b in (("a-6", "a-5"), ("a-4", "a-3"), ("a-3", "a-1"), ("a-2", "a-1"), ("a-5", "a-2"), ("a-1", "a-6")):
            self.pair(a, b)
        expected = (("a-1", "a-2"), ("a-1", "a-3"), ("a-1", "a-6"), ("a-2", "a-5"))
        self.assertEqual(self.pairs(), expected)
        self.assertEqual(self.pairs(list(reversed(IDS))), expected)

    def test_only_owner_ids_leave_the_database_and_the_plan_uses_the_channel_index_and_the_primary_key(self):
        self.pair("a-1", "a-2")
        result = self.read()
        for forbidden in (FREE_TEXT, "task-", t.SECRET):
            self.assertNotIn(forbidden, repr(result))
        marks = "?,?"
        plan = [r[3] for r in self.w.execute("EXPLAIN QUERY PLAN " + eo.Q_LINK_PAIRS.format(ids=marks),
                                             (CID, "a-1", "a-2", "a-1", "a-2"))]
        self.assertTrue(any("SEARCH c USING INDEX channel_tasks_channel" in p for p in plan), plan)
        self.assertTrue(any("SEARCH p USING INDEX sqlite_autoindex_projection_channel_tasks_1" in p for p in plan), plan)
        count = [r[3] for r in self.w.execute("EXPLAIN QUERY PLAN " + eo.Q_LINK_COUNT, (CID,))]
        self.assertTrue(any("channel_tasks_channel" in p for p in count), count)

    def test_static_mode_read_does_not_touch_tasks(self):
        self.w.execute("DROP TABLE projection_channel_tasks")
        self.rb.work("a-1")
        self.assertEqual(odb.read_channel_activity(CID, IDS)[1], {"a-1": "codex"})


class Cap(Fixture):
    def fill(self, n, channel=CID):
        doc = json.dumps({"parentTaskId": None, "ownerAgentId": "a-1", "state": "completed"})
        self.w.execute("BEGIN")
        self.w.executemany("INSERT INTO projection_channel_tasks VALUES(?,?,?)",
                           (("h-%s-%d" % (channel, i), channel, doc) for i in range(n)))
        self.w.execute("COMMIT")

    def test_4096_rows_including_parents_and_history_pass_and_4097_hide_every_link_but_keep_activity(self):
        self.rb.work("a-1")
        self.pair("a-1", "a-2")                       # 2 linhas
        self.fill(4094)                               # 4096 no canal
        self.fill(5000, "outro")                      # outros canais não contam
        self.assertEqual(self.read()[1:], ({"a-1": "codex"}, (("a-1", "a-2"),)))
        self.task("a-1", state="completed")           # 4097
        self.assertEqual(self.read()[1:], ({"a-1": "codex"}, None))
        self.w.execute("DELETE FROM projection_channel_tasks WHERE task_id LIKE 'h-chan-r-1%'")
        self.assertEqual(self.pairs(), (("a-1", "a-2"),))


class Failures(Fixture):
    def setUp(self):
        super().setUp()
        self.rb.work("a-1")
        self.pair("a-1", "a-2")
        self.gen0 = self.read()[0]

    def assert_local(self, label=""):
        generation, working, pairs = self.read()
        self.assertEqual((generation, working, pairs), (self.gen0, {"a-1": "codex"}, None), label)

    def test_malformed_task_json_is_local(self):
        self.task("a-1", raw="{não é json " + FREE_TEXT)
        self.assert_local()

    def test_invalid_channel_members_are_local(self):
        many = [{"agentId": "m-%d" % i} for i in range(65)]
        for doc in ("{quebrado", json.dumps({}), json.dumps({"members": {"x": {"agentId": "a-1"}}}),
                    json.dumps({"members": ["a-1"]}), json.dumps({"members": [{"agentId": 1}]}),
                    json.dumps({"members": [{"agentId": "a-1"}, {"agentId": "a-1"}]}), json.dumps({"members": many})):
            self.w.execute("UPDATE projection_channels SET channel_json = ?", (doc,))
            self.assert_local(doc[:60])

    def test_missing_index_column_or_table_is_local(self):
        self.w.execute("DROP INDEX channel_tasks_channel")
        self.assert_local("sem índice")
        self.w.execute("ALTER TABLE projection_channel_tasks RENAME COLUMN task_json TO outra")
        self.assert_local("sem coluna")
        self.w.execute("DROP TABLE projection_channel_tasks")
        self.assert_local("sem tabela")

    def test_subdeadline_is_local_both_when_sqlite_is_interrupted_and_when_it_ends_late(self):
        self.w.execute("BEGIN")
        for i in range(1500):
            self.pair("a-1", "a-2")
        self.w.execute("COMMIT")
        with mock.patch.object(odb, "LINK_BUDGET_S", -1.0):
            self.assert_local("interrompido")
        real = odb._link_pairs

        def late(*a):
            result = real(*a)
            time.sleep(0.12)
            return result
        with mock.patch.object(odb, "_link_pairs", late):
            self.assert_local("terminou tarde")

    def test_global_budget_exhausted_during_the_link_step_is_not_a_local_failure(self):
        real = odb._link_pairs

        def slow(*a):
            result = real(*a)
            time.sleep(odb.BUDGET_S + 0.05)
            return result
        with mock.patch.object(odb, "_link_pairs", slow), self.assertRaises(eo.SourceUnavailable):
            self.read()

    def acquirer(self, read=None):
        slot = es.Latest()
        return slot, es.Acquirer(CID, IDS, self.gen0, 1.0, slot, threading.Event(), read=read)

    def test_acquirer_keeps_activity_on_local_failure_without_backoff_or_immediate_retry(self):
        slot, acq = self.acquirer()
        acq.step()
        self.assertEqual((slot.get().links, slot.get().links_off), ((("a-1", "a-2", False),), False))
        self.task("a-1", raw="{")
        with mock.patch.object(odb, "_link_pairs", wraps=odb._link_pairs) as calls:
            self.assertTrue(acq.step())
        snap = slot.get()
        self.assertEqual((snap.working, snap.banner, snap.fatal, snap.links, snap.links_off, snap.providers),
                         (frozenset({"a-1"}), None, None, (), True, ("Codex",)))
        self.assertEqual((acq.delay(), acq.fails, calls.call_count), (1.0, 0, 1))

    def test_global_failure_and_changed_generation_drop_the_links(self):
        slot, acq = self.acquirer()
        acq.step()
        self.assertTrue(slot.get().links)
        os.remove(str(self.rb.ob.db) + "-shm")
        acq.step()
        snap = slot.get()
        self.assertIn("INDISPON", snap.banner)
        self.assertEqual((snap.working, snap.links, snap.links_off), (frozenset(), (), False))
        slot, acq = self.acquirer(lambda c, i: ((0, 0), {"a-1": "codex"}, (("a-1", "a-2"),)))
        acq.step()
        self.assertIn("FONTE MUDOU", slot.get().banner)
        self.assertEqual((slot.get().working, slot.get().links), (frozenset(), ()))

    def invalid_turn(self, tid):
        self.w.execute("BEGIN")
        self.w.execute("INSERT INTO projection_turns(turn_id, thread_id, status) VALUES(?, 'th-x', 'running')", (tid,))
        self.w.execute("INSERT INTO projection_threads(thread_id, agent_id, active_turn_id) VALUES('th-x', 'a-1', ?)", (tid,))
        self.w.execute("INSERT INTO projection_channel_contexts(thread_id, agent_id, channel_id) VALUES('th-x', 'a-1', ?)", (CID,))
        self.w.execute("COMMIT")

    def repair(self):
        self.w.execute("BEGIN")
        for table in ("projection_turns", "projection_threads", "projection_channel_contexts"):
            self.w.execute("DELETE FROM %s WHERE thread_id = 'th-x'" % table)
        self.w.execute("COMMIT")

    def test_invalid_turn_id_hides_the_previous_picture_and_the_same_session_recovers(self):
        slot, acq = self.acquirer()
        good = (frozenset({"a-1"}), (("a-1", "a-2", False),), None, None)

        def shown():
            snap = slot.get()
            return snap.working, snap.links, snap.banner, snap.fatal
        self.assertTrue(acq.step())
        self.assertEqual(shown(), good)
        for tid in (b"\x01", None):
            with self.subTest(tid=tid):
                self.invalid_turn(tid)
                for fails in (1, 2):
                    self.assertTrue(acq.step())                       # continua tentando, com recuo
                    self.assertEqual((shown(), acq.fails), ((frozenset(), (), "FONTE INDISPONÍVEL: dados anteriores ocultados", None), fails))
                    self.assertGreater(acq.delay(), 1.0)
                self.repair()
                self.assertTrue(acq.step())
                self.assertEqual((shown(), acq.fails, acq.delay()), (good, 0, 1.0))

    def test_acquirer_thread_survives_an_invalid_turn_id_and_recovers(self):
        slot, stop = es.Latest(), threading.Event()
        acq = es.Acquirer(CID, IDS, self.gen0, 0.02, slot, stop)
        self.addCleanup(acq.join, 10)
        self.addCleanup(stop.set)

        def wait_for(condition, label):
            deadline = time.monotonic() + 10
            while not (slot.get() and condition(slot.get())):
                self.assertTrue(acq.is_alive(), "a thread de aquisição morreu: " + label)
                self.assertLess(time.monotonic(), deadline, label)
                time.sleep(0.005)

        def healthy(snap):
            return snap.working == {"a-1"} and snap.banner is None
        acq.start()
        wait_for(healthy, "primeiro retrato")
        self.invalid_turn(b"\x01")
        wait_for(lambda snap: snap.banner and not snap.working, "retrato antigo ocultado")
        self.repair()
        wait_for(healthy, "recuperação")
        self.assertTrue(acq.is_alive())


@unittest.skipUnless(em.available(), "pacote mascotinhos ausente (venv isolada do Echo)")
class Frame(Fixture):
    """Do banco sintético até o quadro desenhado."""
    MEMBERS = [(a, "Ag%d" % (i + 1)) for i, a in enumerate(IDS)]

    def frame(self, snap, now=2.0):
        from test_echo_demo import Texts
        mascots, geom = em.build(IDS, "a-1")
        for aid, mascot in zip(IDS, mascots):
            mascot.set_working(aid in snap.working, 0.0)
        view = ed.build_view("Echo", "a-1", self.MEMBERS, {a: "" for a in snap.working}, snap.banner,
                             links=snap.links, providers=snap.providers, links_off=snap.links_off)
        drawn = []
        real = ed._Pen.text

        def text(pen, xy, value, *a, **k):
            drawn.append(value)
            return real(pen, xy, value, *a, **k)
        with mock.patch.object(ed._Pen, "text", text):
            img = ed.render_mascot_view(view, mascots, geom, now)
        return img, drawn, geom, view

    def snapshot(self):
        slot = es.Latest()
        es.Acquirer(CID, IDS, self.read()[0], 1.0, slot, threading.Event()).step()
        return slot.get()

    def test_healthy_frame_lists_the_pair_with_neutral_separator(self):
        self.pair("a-4", "a-2")
        _, drawn, _, _ = self.frame(self.snapshot())
        self.assertIn("Associação operacional · Ag2 / Ag4", drawn)

    def test_local_failure_frame_keeps_states_and_activity_and_only_the_strip_changes(self):
        self.rb.work("a-2")
        healthy_img, healthy_texts, geom, _ = self.frame(self.snapshot())     # sem nenhuma associação
        self.task("a-1", raw="{")
        img, drawn, _, view = self.frame(self.snapshot())
        self.assertIsNone(view.banner)
        self.assertEqual([m.state for m in view.members], ["UNKNOWN", "WORKING"] + ["UNKNOWN"] * 4)
        self.assertIn("1 WORKING / 6 agentes", drawn)
        self.assertIn("Associação operacional · indisponível nesta leitura", drawn)
        top = (0, 0, 1280, geom.strip.y)
        self.assertEqual(img.crop(top).tobytes(), healthy_img.crop(top).tobytes())
        self.assertNotEqual(img.tobytes(), healthy_img.tobytes())
        self.assertNotEqual(ed.view_key(view), ed.view_key(self.frame(es.Snapshot(frozenset({"a-2"})))[3]))

    def test_four_long_names_are_shortened_without_dropping_a_drawn_pair(self):
        long = [(a, "Agente de nome muito comprido número %d" % i) for i, a in enumerate(IDS)]
        with mock.patch.object(Frame, "MEMBERS", long):
            snap = es.Snapshot(frozenset(), links=tuple((a, b, False) for a, b in
                                                        (("a-1", "a-2"), ("a-1", "a-3"), ("a-2", "a-3"), ("a-4", "a-5"))))
            import echo_orbit
            with mock.patch.object(echo_orbit, "routes", wraps=echo_orbit.routes) as routes:
                _, drawn, _, view = self.frame(snap)
                shown = echo_orbit.routes(*routes.call_args[0])
        strip = next(x for x in drawn if x.startswith("Associação operacional · "))
        self.assertEqual(strip.count(" / "), len(shown))
        self.assertGreater(len(shown), 0)


@unittest.skipUnless(em.available(), "pacote mascotinhos ausente (venv isolada do Echo)")
class Run(Fixture):
    def test_animated_mode_reads_synthetic_associations_through_its_normal_entry(self):
        from test_echo_demo import FakeTela, fake_ombro
        FakeTela.instances.clear()
        self.pair("a-1", "a-2")
        args = types.SimpleNamespace(channel_id=CID, ombro_dir=None, interval=0.2, flip=False, fps=15, metrics=False)
        stop, seen = threading.Event(), []
        real = ed.build_view

        def build(*a, **k):
            seen.append((k.get("links"), k.get("links_off")))
            return real(*a, **k)
        timer = threading.Timer(0.8, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with mock.patch.object(ev, "build_view", build):
            code = es.run(args, io.StringIO(), ombro=fake_ombro(), stop=stop)
        self.assertEqual(code, 0)
        self.assertIn(((("a-1", "a-2", False),), False), seen)


if __name__ == "__main__":
    unittest.main()
