"""CP 017-D: espera humana (perguntas e cartões pendentes) e reflexo nos olhos abertos. Dados sintéticos."""
import json
import threading
import unittest
from unittest import mock

import test_echo_associations as a
import test_echo_mascots as tm

eo, odb = a.eo, a.odb
import echo_demo as ed  # noqa: E402
import echo_mascots as em  # noqa: E402
import echo_stream as es  # noqa: E402

SCHEMA = "CREATE TABLE projection_thread_messages(thread_id TEXT, turn_id TEXT, message_id TEXT, item_type TEXT, message_json TEXT);"
HIDDEN = "TEXTO-DA-PERGUNTA-E-RESPOSTA"
PENDING = object()


class Prompts(a.Fixture):
    def setUp(self):
        super().setUp()
        self.w.executescript(SCHEMA)

    def context(self, aid, thread, channel=a.CID, owner=None):
        """Conversa com um turno em execução; channel=None é conversa privada."""
        self.w.execute("INSERT INTO projection_threads VALUES(?,?,?)", (thread, owner or aid, "turno-" + thread))
        self.w.execute("INSERT INTO projection_turns VALUES(?,?,?,?)", ("turno-" + thread, thread, None, "running"))
        if channel is not None:
            self.w.execute("INSERT INTO projection_channel_contexts VALUES(?,?,?)", (thread, aid, channel))

    def prompt(self, thread, resolution=None, kind="question_prompt", raw=None, body=PENDING, turn=None):
        if body is PENDING:
            body = {"requestId": "r", "questions": [HIDDEN], "resolution": resolution}
        doc = {"text": HIDDEN, "questionPrompt": body}
        self.w.execute("INSERT INTO projection_thread_messages VALUES(?,?,?,?,?)",
                       (thread, turn or "turno-" + thread, "m", kind, raw if raw is not None else json.dumps(doc)))

    def waiting(self, ids=a.IDS):
        return eo.read_channel_attention(a.CID, list(ids))[3]


class Query(Prompts):
    def test_only_unresolved_prompts_of_shown_members_count_in_any_context(self):
        for i, aid in enumerate(a.IDS):
            self.context(aid, "th-%d" % i)
        self.context("a-6", "th-other", channel="outro")
        self.context("a-2", "th-foreign", owner="estranho")
        self.context("a-3", "th-privada", channel=None)
        self.prompt("th-0")                                            # pendente
        self.prompt("th-0")
        self.prompt("th-1", {"status": "answered", "responses": HIDDEN})
        self.prompt("th-2", {"status": "expired"})
        self.prompt("th-3", kind="agent_message")
        self.prompt("th-4", body={"questions": []})                    # sem o campo resolution
        self.prompt("th-5", body="texto")
        self.prompt("th-other")
        self.prompt("th-foreign")
        self.prompt("th-privada")
        self.prompt("th-inexistente")
        self.assertEqual(self.waiting(), frozenset({"a-1", "a-3", "a-6"}))
        self.assertEqual(self.waiting(["a-2", "a-4"]), frozenset())
        self.assertNotIn(HIDDEN, repr(eo.read_channel_attention(a.CID, a.IDS)))

    def test_agent_to_agent_waiting_is_not_human_waiting(self):
        self.context("a-1", "th-0")
        self.pair("a-1", "a-2", parent_state="waiting")
        _, _, pairs, waiting = eo.read_channel_attention(a.CID, a.IDS)
        self.assertEqual((pairs, waiting), ((("a-1", "a-2"),), frozenset()))

    def test_local_failures_mean_nobody_waiting_and_keep_activity_and_links(self):
        self.rb.work("a-1")
        self.pair("a-1", "a-2")
        self.context("a-3", "th-2")
        self.prompt("th-2")
        expected = ({"a-1": "codex", "a-3": "UNKNOWN"}, (("a-1", "a-2"),))

        def check(label, waiting):
            self.assertEqual(eo.read_channel_attention(a.CID, a.IDS)[1:], (*expected, waiting), label)

        check("normal", frozenset({"a-3"}))
        with mock.patch.object(odb, "WAIT_BUDGET_S", -1.0):
            check("sem tempo", frozenset())
        self.prompt("th-2", raw="{quebrado")
        check("JSON inválido é ignorado", frozenset({"a-3"}))
        self.w.execute("ALTER TABLE projection_thread_messages RENAME COLUMN message_json TO outra")
        check("sem coluna", frozenset())
        self.w.execute("DROP TABLE projection_thread_messages")
        check("sem tabela", frozenset())

    def test_previous_snapshot_read_does_not_touch_messages(self):
        self.w.execute("DROP TABLE projection_thread_messages")
        self.assertEqual(len(eo.read_channel_snapshot(a.CID, a.IDS)), 3)


class AnyContext(Prompts):
    """v1.2.1: o canal define quem aparece; o estado de cada agente vale em qualquer canal ou conversa privada."""
    CONTEXTS = (("canal configurado", a.CID), ("outro canal", "outro"), ("conversa privada", None))

    def states(self):
        """{agente: estado desenhado} pelo mesmo caminho do painel; um mascote por membro, sempre."""
        _, active, _, waiting = eo.read_channel_attention(a.CID, a.IDS)
        view = ed.build_view("Echo", "a-1", [(i, i) for i in a.IDS], active, waiting=waiting)
        self.assertEqual([m.name for m in view.members], a.IDS)
        return {m.name: m.state for m in view.members if m.state != "UNKNOWN"}

    def finish(self, turn, status="completed"):
        self.w.execute("UPDATE projection_turns SET status = ? WHERE turn_id = ?", (status, turn))

    def answer(self, thread, status="answered"):
        self.w.execute("UPDATE projection_thread_messages SET message_json = json_set(message_json, "
                       "'$.questionPrompt.resolution', json(?)) WHERE thread_id = ?", (json.dumps({"status": status}), thread))

    def test_a_running_turn_counts_in_each_context_and_ends_with_the_turn(self):
        for label, channel in self.CONTEXTS:
            with self.subTest(label):
                _, turn = self.rb.work("a-2", cid=channel)
                self.assertEqual(eo.read_channel_attention(a.CID, a.IDS)[1], {"a-2": "codex"})
                self.assertEqual(eo._read_openbot(eo._roster_query(("id", a.CID)))[1][2][1][3:5], ("codex", eo.WORKING))
                self.assertEqual(self.states(), {"a-2": eo.WORKING})
                self.finish(turn)
                self.assertEqual(self.states(), {})

    def test_a_question_counts_in_each_context_until_it_is_resolved(self):
        for label, channel in self.CONTEXTS:
            for status in ("answered", "cancelled", "expired"):
                with self.subTest(label, status=status):
                    thread, turn = self.rb.work("a-3", cid=channel)
                    self.prompt(thread, turn=turn)
                    self.assertEqual(self.states(), {"a-3": eo.WAITING})
                    self.answer(thread, status)
                    self.assertEqual(self.states(), {"a-3": eo.WORKING})       # o turno continua depois da resposta
                    self.finish(turn)
                    self.assertEqual(self.states(), {})

    def test_an_old_question_left_by_a_finished_turn_is_not_waiting(self):
        for label, channel in self.CONTEXTS:
            with self.subTest(label):
                thread, turn = self.rb.work("a-3", cid=channel)
                self.prompt(thread, turn=turn)
                self.finish(turn, "interrupted")
                self.assertEqual(self.states(), {})
                self.w.execute("INSERT INTO projection_turns VALUES(?,?,?,?)", (turn + "-novo", thread, None, "running"))
                self.w.execute("UPDATE projection_threads SET active_turn_id = ? WHERE thread_id = ?", (turn + "-novo", thread))
                self.assertEqual(self.states(), {"a-3": eo.WORKING})           # turno novo não herda a pergunta velha
                self.finish(turn + "-novo")

    def test_simultaneous_activities_of_one_agent_keep_one_mascot_and_the_state_precedence(self):
        turns = [self.rb.work("a-2", cid=channel) for _, channel in self.CONTEXTS]
        self.assertEqual(self.states(), {"a-2": eo.WORKING})
        self.assertEqual(eo.read_channel_attention(a.CID, a.IDS)[1], {"a-2": "codex"})
        thread, turn = turns[2]
        self.prompt(thread, turn=turn)
        self.assertEqual(self.states(), {"a-2": eo.WAITING})                   # a pergunta vence os outros dois turnos
        self.answer(thread)
        self.assertEqual(self.states(), {"a-2": eo.WORKING})
        for i, (_, turn) in enumerate(turns):
            self.finish(turn)
            self.assertEqual(self.states(), {"a-2": eo.WORKING} if i < 2 else {})
        self.rb.work("a-2", provider="codex")
        self.rb.work("a-2", cid=None, provider="claude")
        self.assertEqual(eo.read_channel_attention(a.CID, a.IDS)[1], {"a-2": "UNKNOWN"})      # provedores divergentes

    def test_agents_outside_the_composition_never_leave_the_database(self):
        for _, channel in self.CONTEXTS:
            thread, turn = self.rb.work("estranho", cid=channel)
            self.prompt(thread, turn=turn)
        self.assertEqual(eo.read_channel_attention(a.CID, a.IDS)[1:], ({}, (), frozenset()))
        marks = ",".join("?" * len(a.IDS))
        for query in (odb.Q_ROSTER_ACTIVE, odb.Q_WAITING):
            self.assertEqual(self.w.execute(query.format(ids=marks), a.IDS).fetchall(), [])
        for _ in range(300):                                                   # nem consomem o limite de turnos
            self.rb.work("estranho", cid=None)
        self.rb.work("a-2", cid=None)
        self.assertEqual(self.states(), {"a-2": eo.WORKING})

    def test_associations_stay_in_the_configured_channel(self):
        parent = self.task("a-1", channel="outro")
        self.task("a-2", parent, channel="outro")
        self.rb.work("a-1", cid="outro")
        self.rb.work("a-2", cid="outro")
        self.assertEqual(eo.read_channel_attention(a.CID, a.IDS)[1:3], ({"a-1": "codex", "a-2": "codex"}, ()))
        self.pair("a-1", "a-3")
        self.assertEqual(eo.read_channel_attention(a.CID, a.IDS)[2], (("a-1", "a-3"),))

    def test_activity_elsewhere_wakes_the_doze_and_its_end_restarts_the_count(self):
        now, slot = [1000.0], es.Latest()
        gen = eo.read_channel_attention(a.CID, a.IDS)[0]
        acq = es.Acquirer(a.CID, a.IDS, gen, 1.0, slot, threading.Event(), clock=lambda: now[0], wall=lambda: now[0])

        def doze(seconds):
            for _ in range(seconds):
                now[0] += 1
                acq.step()
            return slot.get().doze
        for channel in ("outro", None):
            with self.subTest(channel=channel):
                self.assertIn("a-2", doze(302))
                _, turn = self.rb.work("a-2", cid=channel)
                self.assertEqual(doze(1), frozenset(a.IDS) - {"a-2"})
                self.finish(turn)
                self.assertNotIn("a-2", doze(299))
                self.assertIn("a-2", doze(2))


class Acquire(unittest.TestCase):
    def setUp(self):
        self.now, self.waiting, self.slot = 1000.0, frozenset(), es.Latest()
        self.acq = es.Acquirer("c", ["a", "b"], "g", 1.0, self.slot, threading.Event(),
                               read=lambda c, i: ("g", {"a": "claude"}, (), self.waiting),
                               clock=lambda: self.now, wall=lambda: self.now)

    def step(self, seconds=1):
        for _ in range(seconds):
            self.now += 1
            self.acq.step()
        return self.slot.get()

    def test_waiting_wakes_the_doze_restarts_its_count_and_changes_the_picture(self):
        before = self.step(301)
        self.assertEqual(before.doze, frozenset("b"))
        self.waiting = frozenset("b")
        snap = self.step()
        self.assertEqual((snap.waiting, snap.doze), (frozenset("b"), frozenset()))
        self.assertNotEqual(es._visual(snap), es._visual(before))
        self.waiting = frozenset()
        self.assertEqual(self.step(299).doze, frozenset())
        self.assertEqual(self.step(2).doze, frozenset("b"))


class View(unittest.TestCase):
    MEMBERS = [("a", "Um"), ("b", "Dois"), ("c", "Três")]

    def view(self, **kw):
        return ed.build_view("Echo", "a", self.MEMBERS, {"b": ""}, **kw)

    def test_waiting_beats_working_and_banner_hides_it(self):
        view = self.view(waiting={"b", "c"})
        self.assertEqual([m.state for m in view.members], ["UNKNOWN", eo.WAITING, eo.WAITING])
        self.assertEqual(ed.state_label(eo.WAITING), "ESPERANDO VOCÊ")
        self.assertEqual(ed.waiting_note(view.members), "2 ESPERANDO VOCÊ")
        self.assertEqual(ed.waiting_note(self.view().members), "")
        hidden = ed.build_view("Echo", "a", self.MEMBERS, None, "FONTE INDISPONÍVEL", waiting={"b"})
        self.assertEqual([m.state for m in hidden.members], [None] * 3)

    @tm.needs_oa
    def test_orbit_and_grid_draw_the_waiting_state(self):
        for extra in (0, 12):                                          # órbita e grade
            members = self.MEMBERS + [("x%d" % i, "X%d" % i) for i in range(extra)]
            frames = []
            for waiting in ((), ("b",)):
                mascots, geom = em.build([m[0] for m in members], "a")
                view = ed.build_view("Echo", "a", members, {}, waiting=waiting)
                for m, mascot in zip(members, mascots):
                    mascot.set_working(False, 0.0, waiting=m[0] in waiting)
                frames.append(ed.render_mascot_view(view, mascots, geom, 2.0).tobytes())
            self.assertNotEqual(*frames)


def white(image):
    """Pixels do reflexo (claros e opacos) numa camada de mascote."""
    return sum(1 for r, g, b, al in image.getdata() if al > 200 and r > 180 and g > 180 and b > 170)


@tm.needs_oa
class Eyes(unittest.TestCase):
    SIZES = (em.LEAD_MASCOT_H, em.SAT_MASCOT_H)

    def mascot(self, shape="nova", h=em.SAT_MASCOT_H):
        return em.Mascot(shape, (90, 60, 140), em.mascot_size(h), em.phase_of("e-1"))

    def test_neutral_eyes_have_the_reflection_in_every_shape_and_size(self):
        self.assertEqual(len(em.shape_ids()), 12)
        for shape in em.shape_ids():
            for h in self.SIZES:
                m = self.mascot(shape, h)
                self.assertGreater(white(m.layer(0.0)), 0, (shape, h))
                self.assertIs(m.layer(99.0), m._still)

    def test_only_open_pill_eyes_change_style(self):
        native = em.oa.Biblioteca.carregar(em.OVERLAY, pacote=em.PACKAGE)
        ours = em._Phased(em._library())
        for state in ("ocioso", "esperando", "trabalhando"):
            for k in range(0, 1300, 3):
                before, after = native.get(state).olhos_em(k / 100), ours.get(state).olhos_em(k / 100)
                self.assertEqual(after, tuple("redondos" if s == "pilulas" else s for s in before), state)
                mine, stock = ours.parametros(state, k / 100), native.parametros(state, k / 100)
                skip = ("dx", "dy", "rot") if state == "trabalhando" else ()    # CP 018: o 2.0 só mexe nesses três, em WORKING
                self.assertEqual({a: b for a, b in mine.items() if a not in skip}, {a: b for a, b in stock.items() if a not in skip})
        self.assertIn(("fechados", "redondos"), {ours.get("ocioso").olhos_em(k / 10) for k in range(126)})

    def test_peek_shows_the_reflection_and_closed_eyes_do_not(self):
        for shape in em.shape_ids():
            for h in self.SIZES:
                m = self.mascot(shape, h)
                m.set_working(False, 0.0, dozing=True)
                counts = {}
                for k in range(0, 126):                                # relógio do cochilo = k/10 (fase descontada)
                    t = 12.6 * 2 + k / 10
                    counts[k / 10] = white(m.layer(t - m.phase))
                self.assertGreater(max(v for s, v in counts.items() if 8.8 <= s <= 9.9), 0, (shape, h))

    def test_waiting_animates_in_color_on_its_own_phase_without_clipping(self):
        for shape in em.shape_ids():
            for h in self.SIZES:
                m, size = self.mascot(shape, h), em.mascot_size(h)
                self.assertTrue(m.set_working(True, 0.0, waiting=True))
                self.assertEqual((m.anim.estado, m.working, m.waiting, m.anim.cor),
                                 ("esperando", False, True, (90, 60, 140)))
                for k in range(0, 87):
                    box = m.layer(1.0 + k / 10).getchannel("A").getbbox()
                    self.assertTrue(box[0] > 0 and box[1] > 0 and box[2] < size[0] and box[3] < size[1], (shape, h, k))
        one, two = self.mascot(), em.Mascot("nova", (90, 60, 140), em.mascot_size(em.SAT_MASCOT_H), em.phase_of("e-2"))
        for m in (one, two):
            m.set_working(False, 0.0, waiting=True)
        self.assertNotEqual(one.layer(20.0).tobytes(), two.layer(20.0).tobytes())


if __name__ == "__main__":
    unittest.main()
