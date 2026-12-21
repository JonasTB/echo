"""Identidade fixa do time: forma e cor por ID estável, sem mudar o que vale para os demais agentes.
Os IDs aqui são fictícios; a configuração local é gerada em arquivo temporário (CP 020), nunca lida do usuário."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import echo_mascots as em  # noqa: E402

MAESTRO = "agent-00000000-0000-4000-8000-000000000001"
BUILDER = "agent-00000000-0000-4000-8000-000000000002"
REVIEWER = "agent-00000000-0000-4000-8000-000000000003"
KNOWLEDGE = "agent-00000000-0000-4000-8000-000000000004"
RESEARCH = "agent-00000000-0000-4000-8000-000000000005"
DESIGNER = "agent-00000000-0000-4000-8000-000000000006"
TEAM = [MAESTRO, BUILDER, REVIEWER, KNOWLEDGE, RESEARCH, DESIGNER]
SHAPES = dict(zip(TEAM, ("orbita", "ombro-cloud", "fantasma", "nova", "maestro", "maestro")))
PROFILE = {MAESTRO: "#8b5cf6", BUILDER: "#f08a24", REVIEWER: "#3ecf8e", RESEARCH: "#e8483f", DESIGNER: "#3b93f0"}
OTHERS = ["id%02d" % i for i in range(9)]
CONFIG = {"agents": {
    MAESTRO: {"shape": "orbita"}, BUILDER: {"shape": "ombro-cloud", "color": "#f49029"}, REVIEWER: {"shape": "fantasma"},
    KNOWLEDGE: {"shape": "nova", "fallback_color": "#e152b0"}, RESEARCH: {"shape": "maestro"}, DESIGNER: {"shape": "maestro"}}}


def write_config(directory, data, mode=0o600, raw=None):
    path = Path(directory) / "identities.json"
    path.write_bytes(raw if raw is not None else json.dumps(data).encode())
    os.chmod(path, mode)
    return path


def with_team_config(cls):
    """Cada teste roda com a configuração local do time (a de um usuário que migrou), lida do arquivo como no serviço."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(em._FIXED, em.load_identities(write_config(tmp.name, CONFIG)), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
    cls.setUp = setUp
    return cls


@with_team_config
@unittest.skipUnless(em.available(), "pacote mascotinhos ausente")
class FixedIdentityTest(unittest.TestCase):
    def test_team_shapes_do_not_depend_on_composition_or_order(self):
        for ids in (TEAM, TEAM[::-1], TEAM + OTHERS, TEAM[2:4]) + tuple([i] for i in TEAM):
            got = em.assign(ids, PROFILE)
            for i in set(ids) & set(TEAM):
                self.assertEqual(got[i][0], SHAPES[i])

    def test_profile_colors_with_builder_override_and_knowledge_fallback(self):
        got = em.assign(TEAM, PROFILE)
        expected = dict(PROFILE, **{BUILDER: "#f49029", KNOWLEDGE: "#e152b0"})
        self.assertEqual({i: got[i][1] for i in TEAM}, {i: em.hex_rgb(c) for i, c in expected.items()})

    def test_builder_override_holds_without_any_profile_color(self):
        for colors in (None, {}, {BUILDER: "#000000"}):
            self.assertEqual(em.assign(TEAM, colors)[BUILDER][1], (244, 144, 41))

    def test_knowledge_profile_color_wins_over_the_pink_fallback(self):
        self.assertEqual(em.assign(TEAM, {KNOWLEDGE: "#0a1b2c"})[KNOWLEDGE][1], (10, 27, 44))
        self.assertEqual(em.assign(TEAM, None)[KNOWLEDGE][1], (225, 82, 176))

    def test_designer_and_research_share_the_shape_and_differ_by_color(self):
        got = em.assign(TEAM, PROFILE)
        self.assertEqual(got[DESIGNER][0], got[RESEARCH][0])
        self.assertNotEqual(got[DESIGNER][1], got[RESEARCH][1])

    def test_other_agents_are_exactly_as_without_the_fixed_table(self):
        for extra in (OTHERS[:1], OTHERS, ["x%02d" % i for i in range(30)]):
            ids, colors = TEAM + extra, {extra[0]: "#123456"}
            with mock.patch.dict(em._FIXED, clear=True):
                before = em.assign(ids, colors)
            after = em.assign(ids, colors)
            self.assertEqual({i: after[i] for i in extra}, {i: before[i] for i in extra})

    def test_every_fixed_shape_exists_and_all_twelve_remain(self):
        self.assertEqual(len(em.shape_ids()), 12)
        self.assertLessEqual({shape for shape, _, _ in em._FIXED.values()}, set(em.shape_ids()))
        self.assertEqual(set(em._FIXED), set(TEAM))

    def test_build_gives_the_same_identity_to_leader_and_satellite(self):
        for lead in (MAESTRO, BUILDER, None):
            mascots, _ = em.build(TEAM, lead, PROFILE)
            expected = em.assign(TEAM, PROFILE)
            self.assertEqual([(m.color, m.phase) for m in mascots], [(expected[i][1], em.phase_of(i)) for i in TEAM])


@unittest.skipUnless(em.available(), "pacote mascotinhos ausente")
class LocalConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def test_new_user_without_config_gets_the_general_rule_and_nothing_is_fixed(self):
        with mock.patch.dict(os.environ, {"ECHO_HOME": self.dir}):
            self.assertEqual(em.load_identities(), {})
        self.assertEqual(em.assign(OTHERS, None), self.default_assign_for(OTHERS))

    def default_assign_for(self, ids):
        with mock.patch.dict(em._FIXED, clear=True):
            return em.assign(ids, None)

    def test_shipped_code_and_example_carry_no_real_identifiers(self):
        root = Path(__file__).resolve().parents[1]
        example = json.loads((root / "identities.example.json").read_text())
        self.assertTrue(example["agents"])
        self.assertTrue(all(i.startswith("agent-00000000-0000-4000-8000-") for i in example["agents"]))
        self.assertEqual(set(em.load_identities(root / "identities.example.json")), set(example["agents"]))
        for name in ("echo_mascots.py", "README.md"):
            self.assertNotRegex((root / name).read_text(), r"agent-(?!00000000-0000-4000-8000-)[0-9a-f]{8}-[0-9a-f]{4}-")

    def test_config_reproduces_the_six_exact_appearances(self):
        path = write_config(self.dir, CONFIG)
        fixed = em.load_identities(path)
        self.assertEqual(fixed[BUILDER], ("ombro-cloud", "#f49029", None))
        self.assertEqual(fixed[KNOWLEDGE], ("nova", None, "#e152b0"))
        self.assertEqual({i: fixed[i][0] for i in TEAM}, SHAPES)
        with mock.patch.dict(em._FIXED, fixed, clear=True):
            got = em.assign(TEAM, PROFILE)
            self.assertEqual(got[DESIGNER][0], "maestro")
            self.assertEqual(got[BUILDER][1], (244, 144, 41))
            self.assertEqual(em.assign(TEAM, None)[KNOWLEDGE][1], (225, 82, 176))

    def test_default_behaviour_when_config_is_absent_or_invalid(self):
        good = write_config(self.dir, CONFIG)
        bad_inputs = [
            b"", b"not json", b"[]", b'{"agents": []}', b'{"agents": 3}', b'{"x": {}}', b'{"agents": {"a": 1}}',
            b"\xff\xfe", b"[" * 5000, b'{"agents": {"id": {"shape": "orbita"}}, "pad": "' + b"x" * (em.IDENTITIES_MAX_BYTES + 1) + b'"}']
        for raw in bad_inputs:
            self.assertEqual(em.load_identities(write_config(self.dir, None, raw=raw)), {}, raw[:20])
        self.assertEqual(em.load_identities(Path(self.dir) / "missing.json"), {})
        self.assertEqual(em.load_identities(Path(self.dir)), {})                         # diretório, não arquivo
        write_config(self.dir, CONFIG)
        self.assertEqual(em.load_identities(write_config(self.dir, CONFIG, mode=0o666)), {})   # gravável por outros
        self.assertEqual(em.load_identities(write_config(self.dir, CONFIG, mode=0o620)), {})
        link = Path(self.dir) / "link.json"
        link.symlink_to(good)
        self.assertEqual(em.load_identities(link), {})                                   # nunca segue symlink
        write_config(self.dir, CONFIG)
        self.assertEqual(len(em.load_identities(good)), 6)

    def test_invalid_entries_are_dropped_alone(self):
        entries = {
            "ok-1": {"shape": "orbita", "color": "#ABCDEF"},
            "bad shape": {"shape": "orbita"}, "no-shape": {}, "unknown": {"shape": "nao-existe"},
            "bad-color": {"shape": "orbita", "color": "red"}, "bad-fallback": {"shape": "orbita", "fallback_color": "#12345"},
            "not-dict": "orbita", "ok-2": {"shape": "fantasma", "fallback_color": "#000000"},
            "": {"shape": "orbita"}, "x" * 200: {"shape": "orbita"}, "typed": {"shape": 3}, "color-num": {"shape": "nova", "color": 7}}
        got = em.load_identities(write_config(self.dir, {"agents": entries}))
        self.assertEqual(got, {"ok-1": ("orbita", "#abcdef", None), "ok-2": ("fantasma", None, "#000000")})

    def test_at_most_64_agents_are_read(self):
        data = {"agents": {"a%03d" % i: {"shape": "orbita"} for i in range(100)}}
        self.assertEqual(len(em.load_identities(write_config(self.dir, data))), em.IDENTITIES_MAX_AGENTS)

    def test_environment_selects_the_default_location_and_failures_never_raise(self):
        write_config(self.dir, CONFIG)
        with mock.patch.dict(os.environ, {"ECHO_HOME": self.dir}):
            self.assertEqual(em.identities_path(), Path(self.dir) / "identities.json")
            self.assertEqual(len(em.load_identities()), 6)
        with mock.patch("os.open", side_effect=PermissionError):
            self.assertEqual(em.load_identities(Path(self.dir) / "identities.json"), {})

    def test_owner_check_rejects_files_of_other_users(self):
        path = write_config(self.dir, CONFIG)
        with mock.patch("os.getuid", return_value=os.getuid() + 1):
            self.assertEqual(em.load_identities(path), {})

    def test_unconfigured_ids_never_change_because_of_the_config(self):
        ids = TEAM + OTHERS
        with mock.patch.dict(em._FIXED, em.load_identities(write_config(self.dir, CONFIG)), clear=True):
            configured = em.assign(ids, PROFILE)
        with mock.patch.dict(em._FIXED, clear=True):
            plain = em.assign(ids, PROFILE)
        self.assertEqual({i: configured[i] for i in OTHERS}, {i: plain[i] for i in OTHERS})


if __name__ == "__main__":
    unittest.main()
