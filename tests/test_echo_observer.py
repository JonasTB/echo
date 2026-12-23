import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import echo_observer as eo  # noqa: E402
import echo_openbot as odb  # noqa: E402

NOW = 1_800_000_000.0
SECRET = "SEGREDO-NAO-IMPRIMIR"


def write(directory, pid, **fields):
    """pid = nome do arquivo; fields['pid'] sobrescreve o pid do conteúdo."""
    record = {"pid": fields.pop("record_pid", pid), "sessionId": "aaaaaaaa-1111-2222-3333-444444444444", "status": "idle",
              "statusUpdatedAt": int((NOW - 5) * 1000), "cwd": "/home/x/" + SECRET, "startedAt": 1, "updatedAt": 2}
    record.update(fields)
    record = {k: v for k, v in record.items() if v is not ...}
    (Path(directory) / ("%d.json" % pid)).write_text(json.dumps(record))


def alive(*pids):
    return lambda pid: pid in pids


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="echo-test-")
        self.d = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def read(self, pids=(100, 101, 102), **kw):
        return eo.read_claude_sessions(self.d, now=NOW, pid_alive=alive(*pids), **kw)


class States(Base):
    def test_mapping(self):
        for status, expected in (("busy", eo.WORKING), ("waiting", eo.WAITING), ("idle", eo.IDLE)):
            write(self.d, 100, status=status)
            self.assertEqual(self.read()[0][0].state, expected, status)

    def test_unknown_missing_or_wrong_type_is_unknown_never_idle(self):
        for status in ("sleeping", None, 7, ...):
            write(self.d, 100, status=status)
            self.assertEqual(self.read()[0][0].state, eo.UNKNOWN, repr(status))

    def test_transition(self):
        write(self.d, 100, status="idle")
        self.assertEqual(self.read()[0][0].state, eo.IDLE)
        write(self.d, 100, status="busy")
        self.assertEqual(self.read()[0][0].state, eo.WORKING)
        write(self.d, 100, status="waiting")
        self.assertEqual(self.read()[0][0].state, eo.WAITING)

    def test_stale_boundary_and_clock(self):
        write(self.d, 100, status="busy", statusUpdatedAt=int((NOW - 600) * 1000))
        self.assertEqual(self.read()[0][0].state, eo.WORKING)       # exatamente no limite: ainda válido
        write(self.d, 100, status="busy", statusUpdatedAt=int((NOW - 601) * 1000))
        self.assertEqual(self.read()[0][0].state, eo.UNKNOWN)
        self.assertEqual(self.read(stale_after=1000)[0][0].state, eo.WORKING)   # configurável
        write(self.d, 100, status="busy", statusUpdatedAt=int((NOW + 3) * 1000))  # pequeno desvio de relógio
        self.assertEqual(self.read()[0][0].state, eo.WORKING)
        write(self.d, 100, status="busy", statusUpdatedAt=int((NOW + 60) * 1000))  # futuro
        s = self.read()[0][0]
        self.assertEqual((s.state, s.age_s), (eo.UNKNOWN, None))
        write(self.d, 100, status="busy", statusUpdatedAt=...)    # sem timestamp
        self.assertEqual(self.read()[0][0].state, eo.UNKNOWN)
        write(self.d, 100, status="busy", statusUpdatedAt="agora")  # tipo inválido
        self.assertEqual(self.read()[0][0].state, eo.UNKNOWN)

    def test_dead_pid_leaves_snapshot_without_inventing_completion(self):
        write(self.d, 100)
        self.assertEqual(len(self.read()[0]), 1)
        self.assertEqual(self.read(pids=())[0], [])

    def test_live_pid_does_not_define_activity(self):
        write(self.d, 100, status=...)
        self.assertEqual(self.read()[0][0].state, eo.UNKNOWN)


class Identity(Base):
    def test_repeated_id_in_two_pids_stays_distinct(self):
        write(self.d, 100)
        write(self.d, 101, status="busy")
        sessions, _ = self.read()
        self.assertEqual(len(sessions), 2)
        self.assertEqual(sessions[0].session_id, "aaaaaaaa-1111-2222-3333-444444444444")
        self.assertEqual(sessions[1].session_id, "aaaaaaaa-1111-2222-3333-444444444444#101")
        self.assertEqual({s.state for s in sessions}, {eo.IDLE, eo.WORKING})

    def test_missing_or_bad_id_uses_local_label(self):
        write(self.d, 100, sessionId=...)
        write(self.d, 101, sessionId="../etc/passwd")
        write(self.d, 102, sessionId="")
        self.assertEqual([s.session_id for s in self.read()[0]], ["pid-100", "pid-101", "pid-102"])


class Boundary(Base):
    def test_truncated_and_invalid_json_ignored(self):
        (self.d / "100.json").write_text('{"pid": 100, "status": "bu')
        (self.d / "101.json").write_text("[1,2,3]")
        (self.d / "102.json").write_bytes(b"\xff\xfe\x00")
        sessions, skipped = self.read()
        self.assertEqual((sessions, skipped), ([], 3))

    def test_out_of_scope_files_ignored(self):
        write(self.d, 100)
        (self.d / "notes.json").write_text(json.dumps({"pid": 5, "status": "busy"}))
        (self.d / "100.json.bak").write_text("{}")
        (self.d / "0100.json").write_text(json.dumps({"pid": 100}))
        (self.d / "sub").mkdir()
        (self.d / "sub" / "103.json").write_text(json.dumps({"pid": 103}))
        write(self.d, 102, record_pid=999)   # pid do conteúdo difere do nome
        sessions, skipped = self.read(pids=(100, 102, 103, 999))
        self.assertEqual([s.session_id[:8] for s in sessions], ["aaaaaaaa"])
        self.assertEqual(skipped, 5)  # notes, .bak, 0100, sub/, pid divergente

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory(prefix="echo-test-alvo-") as other:
            target = Path(other) / "alvo.txt"
            target.write_text(json.dumps({"pid": 100, "status": "busy"}))
            os.symlink(target, self.d / "100.json")
            self.assertEqual(self.read(), ([], 1))

    def test_oversized_rejected(self):
        write(self.d, 100, padding="x" * (eo.MAX_BYTES + 10))
        self.assertEqual(self.read(), ([], 1))

    def test_pid_bool_or_string_rejected(self):
        (self.d / "100.json").write_text(json.dumps({"pid": True}))
        (self.d / "101.json").write_text(json.dumps({"pid": "101"}))
        self.assertEqual(self.read()[0], [])


class NoLeak(Base):
    def test_no_extra_data_in_output_or_errors(self):
        write(self.d, 100, extra="CONTEUDO-BRUTO", prompt="PROMPT-PRIVADO")
        write(self.d, os.getpid(), extra="CONTEUDO-BRUTO", status="busy", statusUpdatedAt=int(time.time() * 1000))
        (self.d / "101.json").write_text('{"pid": 101, "cwd": "/x/%s", "oops' % SECRET)
        out = io.StringIO()
        err = io.StringIO()
        old = sys.stderr
        sys.stderr = err
        try:
            eo.read_claude_sessions(self.d, now=NOW, pid_alive=alive(100, 101))
            eo.main(["--dir", str(self.d)], out=out)
        finally:
            sys.stderr = old
        text = out.getvalue() + err.getvalue()
        for forbidden in (SECRET, "CONTEUDO-BRUTO", "PROMPT-PRIVADO", "/home/x", "cwd", str(self.d), "101.json"):
            self.assertNotIn(forbidden, text)
        self.assertIn(eo.ATTRIBUTION, text)

    def test_session_object_has_only_minimal_fields(self):
        write(self.d, 100)
        s = self.read()[0][0]
        self.assertEqual(set(vars(s)), {"provider", "session_id", "state", "age_s"})


class Cli(Base):
    def run_cli(self, *args, env=None):
        e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        e.update(env or {})
        return subprocess.run([sys.executable, str(ROOT / "echo_observer.py"), *args], capture_output=True, text=True, env=e, timeout=30)

    def test_snapshot(self):
        # pid do próprio processo de teste: vivo de verdade; timestamp atual
        write(self.d, os.getpid(), status="busy", statusUpdatedAt=int(time.time() * 1000))
        r = self.run_cli("--dir", str(self.d))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude", r.stdout)
        self.assertIn("WORKING", r.stdout)
        self.assertIn("1 sessão", r.stdout)
        self.assertIn(eo.ATTRIBUTION, r.stdout)

    def test_requires_explicit_dir_and_valid_args(self):
        self.assertEqual(self.run_cli().returncode, 2)
        self.assertEqual(self.run_cli("--dir", str(self.d / "nao-existe")).returncode, 2)
        self.assertEqual(self.run_cli("--dir", str(self.d), "--interval", "0").returncode, 2)

    def test_refuses_real_claude_directory_before_reading(self):
        home = self.d / "home"
        (home / ".claude" / "sessions").mkdir(parents=True)
        write(home / ".claude" / "sessions", os.getpid(), cwd="/x/" + SECRET)
        r = self.run_cli("--dir", str(home / ".claude" / "sessions"), env={"HOME": str(home)})
        self.assertEqual(r.returncode, 3)
        self.assertNotIn("claude  ", r.stdout)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        cfg = self.d / "cfg"
        cfg.mkdir()
        r = self.run_cli("--dir", str(cfg), env={"CLAUDE_CONFIG_DIR": str(cfg), "HOME": str(home)})
        self.assertEqual(r.returncode, 3)

    def test_watch_transitions_and_clean_ctrl_c(self):
        pid = os.getpid()
        write(self.d, pid, status="idle", statusUpdatedAt=int(time.time() * 1000))
        e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.Popen([sys.executable, "-u", str(ROOT / "echo_observer.py"), "--dir", str(self.d), "--watch", "--interval", "0.3"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=e)
        lines = []

        def pump():
            for line in proc.stdout:
                lines.append(line)

        def shown(text):                    # espera a saída que prova o passo anterior; o prazo só protege contra travamento
            end = time.monotonic() + 15
            while text not in "".join(lines) and proc.poll() is None and time.monotonic() < end:
                time.sleep(0.01)
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        shown("IDLE")
        write(self.d, pid, status="busy", statusUpdatedAt=int(time.time() * 1000))
        shown("IDLE -> WORKING")
        proc.send_signal(2)  # SIGINT
        proc.wait(timeout=10)
        reader.join(timeout=5)
        text = "".join(lines)
        self.assertEqual(proc.returncode, 0)
        err = proc.stderr.read()
        proc.stdout.close()
        proc.stderr.close()
        self.assertNotIn("Traceback", err)
        self.assertIn("IDLE", text)
        self.assertIn("IDLE -> WORKING", text)


class Live(Base):
    """--live: só ~/.claude/sessions do HOME; HOME sintético, nunca o real."""

    def setUp(self):
        super().setUp()
        self.home = self.d / "home"
        self.sessions = self.home / ".claude" / "sessions"
        self.sessions.mkdir(parents=True)

    def run_live(self, *args):
        e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", HOME=str(self.home))
        return subprocess.run([sys.executable, str(ROOT / "echo_observer.py"), *args], capture_output=True, text=True, env=e, timeout=30)

    def test_live_and_dir_are_mutually_exclusive_and_dir_still_refuses_real_path(self):
        self.assertEqual(self.run_live("--live", "--dir", str(self.d)).returncode, 2)
        write(self.sessions, os.getpid(), status="busy", statusUpdatedAt=int(time.time() * 1000))
        r = self.run_live("--dir", str(self.sessions))
        self.assertEqual((r.returncode, r.stdout), (3, ""))

    def test_live_reads_default_dir_with_opaque_labels_and_no_extras(self):
        write(self.sessions, os.getpid(), status="busy", statusUpdatedAt=int(time.time() * 1000), extra="CONTEUDO-BRUTO")
        write(self.sessions, 100, status="busy", statusUpdatedAt=int(time.time() * 1000))   # pid morto: fora
        r = self.run_live("--live")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("WORKING", r.stdout)
        self.assertIn("1 sessão", r.stdout)
        self.assertIn(eo.ATTRIBUTION, r.stdout)
        for forbidden in (SECRET, "CONTEUDO-BRUTO", "aaaaaaaa", "/home/x", str(self.home)):
            self.assertNotIn(forbidden, r.stdout + r.stderr)

    def test_live_keeps_entry_protections(self):
        write(self.sessions, os.getpid(), status="idle", statusUpdatedAt=int(time.time() * 1000))
        write(self.sessions, 101, padding="x" * (eo.MAX_BYTES + 10))
        (self.sessions / "102.json").write_text('{"pid": 102, "oops')
        with tempfile.TemporaryDirectory(prefix="echo-test-alvo-") as other:
            (Path(other) / "alvo.txt").write_text(json.dumps({"pid": 103}))
            os.symlink(Path(other) / "alvo.txt", self.sessions / "103.json")
            r = self.run_live("--live")
        self.assertIn("1 sessão(ões); 3 arquivo(s) ignorado(s)", r.stdout)

    def test_live_refuses_symlinked_chain_and_missing_dir_without_leaking_paths(self):
        with tempfile.TemporaryDirectory(prefix="echo-test-alvo-") as other:
            write(Path(other), os.getpid(), cwd="/x/" + SECRET)
            (self.home / ".claude" / "sessions").rmdir()
            os.symlink(other, self.sessions)                      # sessions -> outro lugar
            r = self.run_live("--live")
            self.assertEqual((r.returncode, r.stdout), (3, ""))
            self.sessions.unlink()
            claude = self.home / ".claude"
            claude.rmdir()
            os.symlink(other, claude)                             # .claude -> outro lugar
            r2 = self.run_live("--live")
            self.assertEqual((r2.returncode, r2.stdout), (3, ""))
            claude.unlink()
        r3 = self.run_live("--live")                              # nada existe
        self.assertEqual((r3.returncode, r3.stdout), (2, ""))
        for r in (r, r2, r3):
            self.assertNotIn(SECRET, r.stderr)
            self.assertNotIn(str(self.home), r.stderr)

    def test_live_fails_safe_without_required_controls_or_wrong_owner(self):
        write(self.sessions, os.getpid(), status="busy", statusUpdatedAt=int(time.time() * 1000))
        for patch in (mock.patch.object(os, "supports_dir_fd", set()), mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1)):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"HOME": str(self.home)}), patch, mock.patch.object(sys, "stderr", err):
                code = eo.main(["--live"], out=out)
            self.assertEqual((code, out.getvalue()), (3, ""))
            self.assertNotIn(str(self.home), err.getvalue())

    def test_live_reads_the_validated_descriptor_even_if_the_path_changes_afterwards(self):
        write(self.sessions, os.getpid(), status="busy", statusUpdatedAt=int(time.time() * 1000))
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            fd = eo._open_live_dir()
        try:
            self.assertEqual(len(eo.read_claude_sessions(None, dir_fd=fd)[0]), 1)
            with tempfile.TemporaryDirectory(prefix="echo-test-alvo-") as other:
                write(Path(other), os.getpid(), status="idle", sessionId="outro-lugar-0001", statusUpdatedAt=int(time.time() * 1000))
                write(Path(other), os.getppid(), status="idle", sessionId="outro-lugar-0002", statusUpdatedAt=int(time.time() * 1000))
                self.sessions.rename(self.home / ".claude" / "antigo")
                os.symlink(other, self.sessions)                  # o caminho agora aponta para outro lugar
                sessions, _ = eo.read_claude_sessions(None, dir_fd=fd)    # segunda leitura, mesmo descritor
        finally:
            os.close(fd)
        self.assertEqual([(s.session_id[:8], s.state) for s in sessions], [("aaaaaaaa", eo.WORKING)])


# ---------------------------------------------------------------- --openbot (banco SINTÉTICO)
SCHEMA = """
CREATE TABLE projection_turns(turn_id TEXT PRIMARY KEY, thread_id TEXT, provider_session_id TEXT, status TEXT);
CREATE TABLE projection_threads(thread_id TEXT PRIMARY KEY, agent_id TEXT, active_turn_id TEXT);
CREATE TABLE projection_agents(agent_id TEXT PRIMARY KEY, agent_json TEXT);
CREATE TABLE projection_channel_contexts(thread_id TEXT UNIQUE, agent_id TEXT, channel_id TEXT);
CREATE TABLE projection_channels(channel_id TEXT PRIMARY KEY, channel_json TEXT);
CREATE TABLE projection_provider_sessions(id TEXT PRIMARY KEY, thread_id TEXT, provider TEXT, state TEXT);
"""


class OpenBot(Base):
    """Banco SINTÉTICO em HOME sintético; o escritor fica aberto para existirem -wal/-shm."""

    def setUp(self):
        super().setUp()
        self.home = self.d / "home"
        self.dbdir = self.home / "Library" / "Application Support" / "OpenBot"
        self.dbdir.mkdir(parents=True)
        self.db = self.dbdir / "openbot.db"
        self.w = sqlite3.connect(self.db, isolation_level=None)
        self.w.execute("PRAGMA journal_mode=WAL")
        self.w.executescript(SCHEMA)
        self.addCleanup(self.w.close)
        self.n = 0

    def turn(self, provider="codex", agent="Agente", channel="Canal", status="running", session=True,
             agent_json=None, link=True, ctx=True, session_thread=None, sstate="active"):
        """Cria thread+turno (+ agente, canal, contexto, sessão). IDs internos só no banco."""
        self.n += 1
        i = self.n
        t, th, a, c, ps = "turn-%d" % i, "thr-%d" % i, "agent-%d" % i, "chan-%d" % i, "sess-%d" % i
        w = self.w
        w.execute("INSERT INTO projection_agents VALUES(?,?)", (a, agent_json or json.dumps({"name": agent, "provider": "claude", "memory": SECRET})))
        w.execute("INSERT INTO projection_channels VALUES(?,?)", (c, json.dumps({"name": channel, "instructions": SECRET})))
        w.execute("INSERT INTO projection_threads VALUES(?,?,?)", (th, a, t if link else None))
        if ctx:
            w.execute("INSERT INTO projection_channel_contexts VALUES(?,?,?)", (th, a, c))
        if session:
            w.execute("INSERT INTO projection_provider_sessions VALUES(?,?,?,?)", (ps, session_thread or th, provider, sstate))
        w.execute("INSERT INTO projection_turns VALUES(?,?,?,?)", (t, th, ps if session else None, status))

    def run_ob(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}), mock.patch.object(sys, "stderr", err):
            code = eo.main(["--openbot", *extra], out=out)
        return code, out.getvalue(), err.getvalue()

    def files(self):
        return sorted((p.name, p.stat().st_size) for p in self.dbdir.iterdir())

    def test_six_provider_cases_use_the_turn_bound_session_and_hide_ids_and_content(self):
        for prov in ("claude", "Codex", "opencode", "gemini", "grok", "outro-desconhecido"):
            self.turn(provider=prov, agent="Ag " + prov, channel="Canal")
        self.turn(provider="antigravity", agent="Ag antigravity")
        code, out, err = self.run_ob()
        self.assertEqual(code, 0, err)
        lines = [l for l in out.splitlines() if l.startswith("openbot")]
        self.assertEqual(len(lines), 7)
        self.assertEqual([l.split()[1] for l in lines].count("UNKNOWN"), 1)
        for expected in ("claude", "codex", "opencode", "gemini/antigravity", "grok"):
            self.assertTrue(any(" %s " % expected in l for l in lines), expected)
        self.assertIn("7 turno(s) ativo(s)", out)
        for forbidden in (SECRET, "turn-", "thr-", "sess-", "chan-", str(self.home)):
            self.assertNotIn(forbidden, out + err)
        self.assertEqual([l for l in lines if "claude" in l and "Ag claude" not in l], [])   # provedor do cadastro (decoy) não é usado

    def test_simultaneous_same_names_and_missing_or_conflicting_links_become_unknown(self):
        self.turn(agent="Igual", channel="Igual")
        self.turn(agent="Igual", channel="Igual")
        self.turn(session=False)                                  # sem sessão vinculada
        self.turn(ctx=False)                                      # sem canal
        self.turn(session_thread="outra-thread")                  # sessão de outra thread
        self.turn(sstate="inactive", agent_json="{}")             # agente sem nome
        self.turn(provider="grok", sstate="failed")
        code, out, err = self.run_ob()
        self.assertEqual(code, 0, err)
        lines = [l for l in out.splitlines() if l.startswith("openbot")]
        self.assertEqual(len(lines), 7)
        self.assertEqual(sum(l.split()[1] == "UNKNOWN" for l in lines), 2)    # sem sessão; sessão de outra thread
        self.assertTrue(any("canal=UNKNOWN" in l for l in lines))
        self.assertTrue(any("agente=UNKNOWN" in l for l in lines))           # nome ausente
        self.assertTrue(any(" grok " in l for l in lines))                   # failed/inactive não filtram o provedor

    def test_names_are_sanitized_and_limited_to_100_chars(self):
        self.turn(agent="A\x1b[31mzul\x07\x1b]0;titulo\x07\nX​", channel="C" * 300)
        code, out, _ = self.run_ob()
        line = [l for l in out.splitlines() if l.startswith("openbot")][0]
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\x07", out)
        self.assertNotIn("titulo", out)
        self.assertIn("agente=Azul X ", line)
        self.assertIn("canal=" + "C" * 100 + " ", line)
        self.assertNotIn("C" * 101, line)

    def test_empty_is_not_idle_and_orphan_running_turn_is_an_explicit_error(self):
        code, out, _ = self.run_ob()
        self.assertEqual(code, 0)
        self.assertIn("0 turno(s) ativo(s)", out)
        self.assertNotIn("IDLE", out)
        self.turn(status="completed")                             # não conta
        self.assertEqual(self.run_ob()[0], 0)
        self.turn(link=False)                                     # running sem thread que o aponte
        code, out, err = self.run_ob()
        self.assertEqual((code, out), (5, ""))
        self.assertIn("incoerente", err)

    def test_limit_32_passes_and_33_fails_without_partial_output(self):
        for _ in range(32):
            self.turn()
        code, out, _ = self.run_ob()
        self.assertEqual(code, 0)
        self.assertIn("32 turno(s) ativo(s)", out)
        self.turn()
        code, out, err = self.run_ob()
        self.assertEqual((code, out), (5, ""))
        self.assertIn("32", err)

    def test_incompatible_schema_is_an_explicit_error_not_an_empty_snapshot(self):
        self.w.execute("ALTER TABLE projection_turns RENAME COLUMN provider_session_id TO outra")
        code, out, err = self.run_ob()
        self.assertEqual((code, out), (5, ""))
        self.assertIn("esquema", err)

    def test_unavailable_when_db_or_sidecars_missing_and_nothing_is_created(self):
        self.turn()
        os.remove(str(self.db) + "-shm")                          # sidecar ausente (o escritor segue aberto)
        before = self.files()
        code, out, err = self.run_ob()
        self.assertEqual((code, out), (4, ""))
        self.assertIn("INDISPONÍVEL", err)
        self.assertEqual(self.files(), before)                    # nada criado
        self.db.unlink()
        self.assertEqual(self.run_ob()[0:2], (4, ""))
        self.assertNotIn(str(self.home), self.run_ob()[2])

    def test_read_only_database_and_sidecars_unchanged(self):
        self.turn()
        h = hashlib.sha256(self.db.read_bytes()).hexdigest()
        before = self.files()
        self.assertEqual(self.run_ob()[0], 0)
        self.assertEqual((hashlib.sha256(self.db.read_bytes()).hexdigest(), self.files()), (h, before))
        conn = odb._connect_openbot_ro(self.db)
        try:
            with self.assertRaises(sqlite3.Error):
                conn.execute("INSERT INTO projection_agents VALUES('x','{}')")
        finally:
            conn.close()

    def test_symlinks_in_path_are_refused(self):
        self.turn()
        moved = self.home / "Library2"
        (self.home / "Library").rename(moved)
        os.symlink(moved, self.home / "Library")                  # ancestral é link
        self.assertEqual(self.run_ob()[0:2], (3, ""))
        (self.home / "Library").unlink()
        moved.rename(self.home / "Library")
        real = self.dbdir / "real.db"
        self.db.rename(real)
        os.symlink(real, self.db)                                 # arquivo é link
        self.assertEqual(self.run_ob()[0:2], (3, ""))

    def test_deadline_busy_and_identity_change_are_unavailable_not_empty(self):
        self.turn()
        ticks = iter(x * 0.3 for x in range(1000))
        with mock.patch.object(eo.time, "monotonic", lambda: next(ticks)):
            self.assertEqual(self.run_ob()[0:2], (4, ""))         # orçamento estourado
        with mock.patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual(self.run_ob()[0:2], (4, ""))         # ocupado
        real = odb._identity
        calls = []
        def changing(fd, name):
            calls.append(name)
            ident = real(fd, name)
            return ident if len(calls) <= 3 else (ident[0], ident[1] + 1)
        with mock.patch.object(odb, "_identity", changing):
            self.assertEqual(self.run_ob()[0:2], (4, ""))         # dispositivo/inode mudou
        self.assertEqual(self.run_ob()[0], 0)

    def test_sqlite_progress_handler_really_interrupts_a_long_query_as_unavailable(self):
        self.turn()
        long_query = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 1000000000000) "
                      "SELECT COUNT(*) FROM c")
        started = time.monotonic()
        with mock.patch.object(odb, "Q_COUNT", long_query), mock.patch.object(odb, "BUDGET_S", 0.3):
            code, out, err = self.run_ob()
        self.assertEqual((code, out), (4, ""))                    # só o handler do SQLite pode ter parado a consulta
        self.assertIn("INDISPONÍVEL", err)
        self.assertLess(time.monotonic() - started, 10)

    def test_turn_must_match_the_thread_that_points_to_it(self):
        self.turn()
        self.assertEqual(self.run_ob()[0], 0)
        self.w.execute("UPDATE projection_turns SET thread_id = 'outra-thread' WHERE turn_id = 'turn-1'")
        code, out, err = self.run_ob()                            # thread aponta o turno, mas o turno é de outra thread
        self.assertEqual((code, out), (5, ""))
        self.assertIn("incoerente", err)

    def test_connection_is_closed_when_query_only_fails_at_startup(self):
        fake = mock.Mock()
        fake.execute.side_effect = sqlite3.OperationalError("falha")
        with mock.patch.object(sqlite3, "connect", return_value=fake):
            with self.assertRaises(sqlite3.Error):
                odb._connect_openbot_ro(self.db)
        fake.close.assert_called_once_with()

    def test_openbot_is_exclusive_and_rejects_interval_without_watch_and_stale_after_before_opening_anything(self):
        shutil.rmtree(self.dbdir)                                 # se abrisse o banco, daria 4
        for extra in (("--interval", "1"), ("--stale-after", "9"), ("--watch", "--stale-after", "9")):
            with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
                with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
                    eo.main(["--openbot", *extra], out=io.StringIO())
            self.assertEqual(e.exception.code, 2)
        for other in ("--live", "--dir"):
            with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
                eo.main(["--openbot", other] + ([str(self.d)] if other == "--dir" else []), out=io.StringIO())
            self.assertEqual(e.exception.code, 2)


# ---------------------------------------------------------------- --openbot --watch
G1, G2 = (1, 100), (1, 200)


def row(turn, provider="codex", agent="Ag", channel="Canal"):
    return (turn, provider, agent, channel)


class OpenBotWatch(unittest.TestCase):
    """Laço do watch com leituras roteirizadas; o fim do roteiro vira Ctrl-C."""

    def watch(self, script, interval=1.0):
        script = list(script)
        state = {"reading": False}
        delays = []

        def fake_read():
            state["reading"] = True
            try:
                if not script:
                    raise KeyboardInterrupt
                item = script.pop(0)
                if isinstance(item, BaseException):
                    raise item
                return item
            finally:
                state["reading"] = False

        def fake_sleep(delay):
            self.assertFalse(state["reading"])               # intervalo só depois de fechar a leitura
            delays.append(delay)

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(eo, "read_openbot_snapshot", fake_read), mock.patch.object(eo.time, "sleep", fake_sleep), \
                mock.patch.object(sys, "stderr", err):
            code = eo._watch_openbot(out, interval)
        return code, out.getvalue(), err.getvalue(), delays

    def test_initial_base_includes_valid_zero_and_equal_snapshots_are_silent(self):
        code, out, err, _ = self.watch([(G1, []), (G1, []), (G1, [])])
        self.assertEqual(code, 0)
        self.assertEqual(out.count("0 turno(s)"), 1)
        self.assertNotIn("IDLE", out + err)
        code, out, _, _ = self.watch([(G1, [row("t-a")]), (G1, [row("t-a")]), (G1, [row("t-a")])])
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("openbot")]), 1)
        self.assertEqual([l for l in out.splitlines() if l[:2] in ("+ ", "- ", "~ ")], [])

    def test_delta_between_consecutive_valid_snapshots_entry_exit_and_field_change(self):
        script = [(G1, [row("t-a"), row("t-b")]),
                  (G1, [row("t-a"), row("t-b"), row("t-c", "grok")]),
                  (G1, [row("t-a", "UNKNOWN"), row("t-c", "grok")])]
        _, out, _, _ = self.watch(script)
        lines = out.splitlines()
        self.assertEqual(len([l for l in lines if l.startswith("+ ")]), 1)
        self.assertIn(" grok ", [l for l in lines if l.startswith("+ ")][0])
        self.assertEqual(len([l for l in lines if l.startswith("- ")]), 1)
        self.assertIn("não indica conclusão", [l for l in lines if l.startswith("- ")][0])
        self.assertEqual(len([l for l in lines if l.startswith("~ ")]), 1)
        self.assertIn("codex -> UNKNOWN", [l for l in lines if l.startswith("~ ")][0])

    def test_distinct_turns_with_equal_fields_have_distinct_keys_and_labels(self):
        script = [(G1, [row("t-a"), row("t-b")]), (G1, [row("t-b")])]
        _, out, _, _ = self.watch(script)
        base = [l for l in out.splitlines() if l.startswith("openbot")]
        self.assertEqual(len(base), 2)
        self.assertNotEqual(base[0].split()[1], base[1].split()[1])
        exits = [l for l in out.splitlines() if l.startswith("- ")]
        self.assertEqual(len(exits), 1)                          # só um dos dois saiu
        self.assertEqual(exits[0].split()[2], base[0].split()[1])
        self.assertNotIn("t-a", out)
        self.assertNotIn("t-b", out)

    def test_labels_are_opaque_and_hide_native_ids_and_generation(self):
        _, out, err, _ = self.watch([((7, 4242), [row("turn-segredo")])])
        for forbidden in ("turn-segredo", "4242", "(7"):
            self.assertNotIn(forbidden, out + err)

    def test_new_generation_emits_a_new_base_without_retroactive_delta(self):
        _, out, _, _ = self.watch([(G1, [row("t-a")]), (G2, [row("t-a"), row("t-b")])])
        self.assertEqual([l for l in out.splitlines() if l[:2] in ("+ ", "- ", "~ ")], [])
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("openbot")]), 3)
        self.assertEqual(out.count("-- "), 2)

    def test_transient_failure_warns_once_keeps_last_map_and_backs_off_up_to_5s(self):
        down = eo.SourceUnavailable("ocupado")
        script = [(G1, [row("t-a")]), down, down, down, down, (G1, [row("t-a")]), (G1, [row("t-a")])]
        code, out, err, delays = self.watch(script, interval=1.0)
        self.assertEqual(code, 0)
        self.assertEqual(err.count("INDISPONÍVEL"), 1)           # aviso uma vez na transição
        self.assertEqual(err.count("recuperada"), 1)             # recuperação uma vez
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("openbot")]), 1)   # mapa igual: sem reimprimir
        self.assertEqual([l for l in out.splitlines() if l[:2] in ("+ ", "- ", "~ ")], [])               # nada atribuído à lacuna
        self.assertEqual(delays[:7], [1.0, 2.0, 4.0, 5.0, 5.0, 1.0, 1.0])
        self.assertLessEqual(max(delays), 5.0)

    def test_different_map_after_gap_emits_base_without_deltas(self):
        down = eo.SourceUnavailable("ocupado")
        _, out, err, _ = self.watch([(G1, [row("t-a")]), down, (G1, [row("t-b")])])
        self.assertEqual([l for l in out.splitlines() if l[:2] in ("+ ", "- ", "~ ")], [])
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("openbot")]), 2)
        self.assertEqual(out.count("-- "), 2)
        _, out, _, _ = self.watch([(G1, [row("t-a")]), down, (G2, [row("t-a")])])      # geração nova após lacuna
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("openbot")]), 2)

    def test_source_error_exits_5_unsafe_path_exits_3_and_ctrl_c_exits_0(self):
        code, out, err, _ = self.watch([(G1, [row("t-a")]), eo.SourceError("mais de 32")])
        self.assertEqual(code, 5)
        self.assertIn("erro:", err)
        self.assertEqual(self.watch([PermissionError("x")])[0], 3)
        self.assertEqual(self.watch([])[0], 0)

    def test_real_database_flow_detects_entry_closes_each_read_and_ctrl_c_is_clean(self):
        helper = OpenBot("test_read_only_database_and_sidecars_unchanged")
        helper.setUp()
        try:
            helper.turn(agent="Primeiro")

            def interrupt():
                raise KeyboardInterrupt
            steps = iter([lambda: helper.turn(agent="Segundo"), interrupt])
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"HOME": str(helper.home)}), \
                    mock.patch.object(eo.time, "sleep", lambda d: next(steps)()):
                code = eo.main(["--openbot", "--watch", "--interval", "0.5"], out=out)
            self.assertEqual(code, 0)
            self.assertEqual(len([l for l in out.getvalue().splitlines() if l.startswith("openbot")]), 1)
            self.assertEqual(len([l for l in out.getvalue().splitlines() if l.startswith("+ ")]), 1)
            with mock.patch.dict(os.environ, {"HOME": str(helper.home)}):
                gen, rows = eo.read_openbot_snapshot()
            info = os.stat(helper.db)
            self.assertEqual(gen, (info.st_dev, info.st_ino))   # geração = só (dev, ino) do principal
            self.assertEqual(len(rows), 2)
        finally:
            helper.doCleanups()

    def test_interval_is_finite_and_at_least_half_second_only_for_openbot_watch(self):
        for bad in ("0.4", "nan", "inf", "-1"):
            with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
                eo.main(["--openbot", "--watch", "--interval", bad], out=io.StringIO())
            self.assertEqual(e.exception.code, 2, bad)
        with mock.patch.object(eo, "_watch_openbot", return_value=0) as w:
            self.assertEqual(eo.main(["--openbot", "--watch", "--interval", "0.5"], out=io.StringIO()), 0)
            self.assertEqual(w.call_args[0][1], 0.5)
            eo.main(["--openbot", "--watch"], out=io.StringIO())
            self.assertEqual(w.call_args[0][1], eo.OPENBOT_INTERVAL_S)
        self.assertGreaterEqual(eo.OPENBOT_INTERVAL_S, 0.5)
        with tempfile.TemporaryDirectory() as tmp:               # --dir mantém piso 0,2 s e padrão 2 s
            with mock.patch.object(eo, "_run", return_value=0) as r:
                self.assertEqual(eo.main(["--dir", tmp, "--watch", "--interval", "0.2"], out=io.StringIO()), 0)
                self.assertEqual(r.call_args[0][0].interval, 0.2)
                eo.main(["--dir", tmp], out=io.StringIO())
                self.assertEqual(r.call_args[0][0].interval, 2.0)


# ---------------------------------------------------------------- --openbot-roster (banco SINTÉTICO)
class OpenBotRoster(Base):
    """Composição declarada do canal (members[].agentId), independente de threads e turnos."""

    def setUp(self):
        super().setUp()
        self.ob = OpenBot("test_read_only_database_and_sidecars_unchanged")
        self.ob.setUp()
        self.addCleanup(self.ob.doCleanups)
        self.w = self.ob.w
        self.w.execute("ALTER TABLE projection_agents ADD COLUMN model TEXT")
        self.n = 0

    def agent(self, aid, name="Ag", model="modelo-x", agent_json=None):
        self.w.execute("INSERT INTO projection_agents(agent_id, agent_json, model) VALUES(?,?,?)",
                       (aid, agent_json if agent_json is not None else json.dumps(
                           {"name": name, "provider": "claude", "memory": SECRET, "avatar": "file:///" + SECRET}), model))

    def channel(self, cid="chan-r", name="Echo", members=None, lead="UNSET", raw=None):
        doc = {"name": name, "instructions": SECRET, "avatar": SECRET}
        if members is not None:
            doc["members"] = members
        if lead != "UNSET":
            doc["leadAgentId"] = lead
        self.w.execute("INSERT INTO projection_channels VALUES(?,?)", (cid, raw if raw is not None else json.dumps(doc)))

    def work(self, aid, cid="chan-r", provider="codex", status="running"):
        self.n += 1
        t, th, ps = "rt-%d" % self.n, "rth-%d" % self.n, "rps-%d" % self.n
        self.w.execute("INSERT INTO projection_threads VALUES(?,?,?)", (th, aid, t))
        if cid is not None:                                             # None = conversa privada: sem contexto de canal
            self.w.execute("INSERT INTO projection_channel_contexts VALUES(?,?,?)", (th, aid, cid))
        self.w.execute("INSERT INTO projection_provider_sessions VALUES(?,?,?,?)", (ps, th, provider, "active"))
        self.w.execute("INSERT INTO projection_turns VALUES(?,?,?,?)", (t, th, ps, status))
        return th, t

    def run_r(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"HOME": str(self.ob.home)}), mock.patch.object(sys, "stderr", err):
            code = eo.main(["--openbot-roster", *args], out=out)
        return code, out.getvalue(), err.getvalue()

    # ---- CP 011: cor do perfil (só dois escalares; só renderização)
    def colors(self, profiles):
        """profiles: {id: JSON do agente (dict ou texto bruto)} -> {id: cor resolvida} lida pela composição."""
        for aid, doc in profiles.items():
            self.agent(aid, agent_json=doc if isinstance(doc, str) else json.dumps(doc))
        self.channel(members=[{"agentId": a} for a in profiles], lead=None)
        with mock.patch.dict(os.environ, {"HOME": str(self.ob.home)}):
            _, (_, _, members) = eo._read_openbot(eo._roster_query(("id", "chan-r")))
        return {m[0]: m[5] for m in members}, members

    def test_profile_color_precedence_valid_hex_then_official_hue_then_none(self):
        got, members = self.colors({
            "c1": {"name": "A", "avatarColor": "#0a1b2c", "avatarHue": 150},      # cor válida vence o hue
            "c2": {"name": "B", "avatarColor": None, "avatarHue": 215},           # hue oficial
            "c3": {"name": "C", "avatarColor": "#ABCDEF", "avatarHue": 0},        # maiúsculas inválidas: tenta o hue
            "c4": {"name": "D"},                                                  # ausentes: paleta determinística
            "c5": {"name": "E", "avatarColor": "#12345", "avatarHue": 7},         # curta + hue fora da tabela
            "c6": {"name": "F", "avatarColor": 123456, "avatarHue": "150"},       # tipos errados
        })
        self.assertEqual(got, {"c1": "#0a1b2c", "c2": "#3b93f0", "c3": "#e8483f", "c4": None, "c5": None, "c6": None})
        self.assertTrue(all(len(m) == 6 for m in members))

    def test_profile_hue_accepts_only_json_integers_in_the_official_table(self):
        for hue, want in ((0, "#e8483f"), (30, "#f08a24"), (55, "#f0b429"), (100, "#8ece34"), (150, "#3ecf8e"),
                          (185, "#2fbfa0"), (215, "#3b93f0"), (245, "#5d67ee"), (280, "#8b5cf6"), (320, "#e152b0")):
            self.assertEqual(eo.resolve_avatar_color(None, None, "integer", hue), want)
        self.assertEqual(set(eo.AVATAR_HUE_HEX), {0, 30, 55, 100, 150, 185, 215, 245, 280, 320})
        for htype, hue in (("true", 1), ("false", 0), ("real", 150.0), ("text", "150"), ("null", None), ("array", None),
                           ("object", None), ("integer", 151), ("integer", -30), ("integer", True), (None, None)):
            self.assertIsNone(eo.resolve_avatar_color(None, None, htype, hue), (htype, hue))
        for ctype, color in (("text", "#ABCDEF"), ("text", "#abcde"), ("text", "#abcdefa"), ("text", "abcdef"),
                             ("text", "#abcdeg"), ("text", "#abcdef\n"), ("text", " #abcdef"), ("integer", "#abcdef"),
                             ("true", "#abcdef"), ("text", None)):
            self.assertIsNone(eo.resolve_avatar_color(ctype, color, None, None), (ctype, color))
        self.assertEqual(eo.resolve_avatar_color("text", "#abcdef", None, None), "#abcdef")

    def test_profile_color_sql_rejects_booleans_reals_strings_and_invalid_json_without_failing_the_roster(self):
        got, _ = self.colors({
            "b1": {"name": "A", "avatarHue": True}, "b2": {"name": "B", "avatarHue": 150.0},
            "b3": {"name": "C", "avatarHue": "150"}, "b4": {"name": "D", "avatarColor": True},
            "b5": {"name": "E", "avatarColor": ["#abcdef"]}, "b6": '{"name": "F", "avatarColor": "#abcdef"',   # JSON inválido
            "b7": {"name": "G", "avatarColor": "#abcdef", "avatarHue": False}, "b8": {"name": "H", "avatarHue": 245},
            "b9": {"name": "I", "avatarColor": "#" + "a" * 5000}})
        self.assertEqual(got, {"b1": None, "b2": None, "b3": None, "b4": None, "b5": None, "b6": None, "b7": "#abcdef",
                               "b8": "#5d67ee", "b9": None})

    def test_profile_color_never_exposes_raw_profile_json_in_members_or_the_roster_listing(self):
        got, members = self.colors({"c1": {"name": "A", "avatarColor": "#0a1b2c", "memory": SECRET, "avatar": SECRET}})
        self.assertNotIn(SECRET, repr(members))
        self.assertEqual(members[0][5], "#0a1b2c")
        self.channel(cid="chan-x", members=[{"agentId": "c1"}], lead=None)
        code, out, err = self.run_r("--channel-id", "chan-x")
        self.assertEqual(code, 0)
        self.assertNotIn("0a1b2c", out + err)                       # a listagem de diagnóstico não mostra a cor
        self.assertNotIn(SECRET, out + err)

    def test_profile_color_is_read_in_the_composition_query_only_not_in_the_one_second_activity_query(self):
        self.assertIn("avatarColor", eo.Q_AGENTS)
        self.assertIn("avatarHue", eo.Q_AGENTS)
        self.assertIn("agent_id IN (%s)", eo.Q_AGENTS)               # só os IDs já selecionados
        for q in (odb.Q_ROSTER_ACTIVE,):
            self.assertNotIn("avatar", q)
        import inspect
        self.assertNotIn("avatar", inspect.getsource(eo._activity_query))

    def basic(self, lead="a-1"):
        self.agent("a-1", "Maestro", "modelo-m")
        self.agent("a-2", "Sem Turno", None)
        self.agent("a-3", "Maestro", "modelo-n")                       # nome duplicado
        self.channel(members=[{"agentId": "a-1", "role": SECRET}, {"agentId": "a-2"}, {"agentId": "a-3"}], lead=lead)

    def test_member_without_turn_duplicate_names_leader_model_and_effective_provider(self):
        self.basic()
        self.work("a-1", provider="codex")
        self.work("a-3", cid="outro-canal", provider="grok")           # turno de outro canal conta (v1.2.1)
        self.agent("a-9", "De Fora")
        self.work("a-9", cid="chan-r")                                 # quem não é da composição não conta nem aparece
        self.work("a-2", provider="claude", status="completed")        # não running não conta
        code, out, err = self.run_r("--channel-id", "chan-r")
        self.assertEqual(code, 0, err)
        members = [l for l in out.splitlines() if l.startswith("membro")]
        self.assertEqual(len(members), 3)
        self.assertEqual(len([l for l in members if "nome=Maestro" in l and "nome duplicado" in l]), 2)
        working = [l for l in members if "estado=WORKING" in l]
        self.assertEqual(len(working), 2)
        self.assertIn("provedor_efetivo=grok", working[1])
        self.assertIn("modelo=modelo-n", working[1])
        self.assertNotIn("De Fora", out)
        self.assertIn("provedor_efetivo=codex", working[0])
        self.assertIn("modelo=modelo-m", working[0])
        self.assertIn("lider", working[0])
        sem = [l for l in members if "nome=Sem Turno" in l][0]                 # membro sem turno aparece
        self.assertIn("estado=UNKNOWN", sem)
        self.assertIn("provedor_efetivo=UNKNOWN", sem)
        self.assertIn("modelo=UNKNOWN", sem)
        self.assertTrue(all("provedor_configurado=UNKNOWN" in l for l in members))   # decoy "claude" do cadastro ignorado
        self.assertNotIn("IDLE", out)
        for forbidden in (SECRET, "a-1", "a-2", "a-3", "chan-r", "rt-", "rth-", "avatar", str(self.ob.home)):
            self.assertNotIn(forbidden, out + err)
        self.assertEqual(len({l.split()[1] for l in members}), 3)              # rótulos distintos

    def test_selection_by_name_is_a_filter_and_ambiguity_or_absence_is_an_error(self):
        self.basic()
        self.assertEqual(self.run_r("--channel-name", "Echo")[0], 0)
        self.channel(cid="chan-2", name="Echo", members=[])
        code, out, err = self.run_r("--channel-name", "Echo")
        self.assertEqual((code, out), (5, ""))
        self.assertIn("ambígua", err)
        self.assertNotIn("chan-", err)
        self.assertEqual(self.run_r("--channel-id", "chan-r")[0], 0)           # ID estável resolve
        self.assertEqual(self.run_r("--channel-name", "Nenhum")[0:2], (5, ""))
        self.assertEqual(self.run_r("--channel-id", "chan-inexistente")[0:2], (5, ""))

    def test_leader_only_with_consistent_link(self):
        self.basic()
        members = [{"agentId": "a-1"}, {"agentId": "a-2"}, {"agentId": "a-3"}]
        out = self.run_r("--channel-id", "chan-r")[1]
        self.assertIn("lider=consistente", out)
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("membro") and l.endswith("  lider")]), 1)
        for lead in ("fora-do-conjunto", 42, None, {"x": 1}):
            self.w.execute("DELETE FROM projection_channels")
            self.channel(members=members, lead=lead)
            code, out, err = self.run_r("--channel-id", "chan-r")
            self.assertEqual(code, 0, (lead, err))
            self.assertIn("lider=UNKNOWN", out)
            self.assertEqual([l for l in out.splitlines() if l.startswith("membro") and l.endswith("  lider")], [])
        self.w.execute("DELETE FROM projection_channels")
        self.channel(members=members)                              # ausente
        code, out, _ = self.run_r("--channel-id", "chan-r")
        self.assertEqual(code, 0)
        self.assertIn("lider=UNKNOWN", out)
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("membro")]), 3)

    def test_invalid_metadata_is_an_explicit_error_without_partial_roster(self):
        self.agent("a-1", "Um")
        self.agent("a-2", "Dois")
        cases = {
            "members objeto": {"members": {"agentId": "a-1"}},
            "members texto": {"members": "a-1"},
            "id não textual": {"members": [{"agentId": "a-1"}, {"agentId": 7}]},
            "elemento não objeto": {"members": [{"agentId": "a-1"}, "a-2"]},
            "id duplicado": {"members": [{"agentId": "a-1"}, {"agentId": "a-1"}]},
            "id não resolvido": {"members": [{"agentId": "a-1"}, {"agentId": "fantasma"}]},
            "sem agentId": {"members": [{"agentId": "a-1"}, {"x": 1}]},
            "mais de 64": {"members": [{"agentId": "a-%d" % i} for i in range(65)]},
            "sem members": {},
        }
        for label, doc in cases.items():
            self.w.execute("DELETE FROM projection_channels")
            self.channel(members=doc.get("members"), name="Echo") if "members" in doc else self.channel(name="Echo")
            code, out, err = self.run_r("--channel-id", "chan-r")
            self.assertEqual((code, out), (5, ""), label)
            self.assertNotIn("fantasma", err)
        self.w.execute("DELETE FROM projection_channels")
        self.channel(raw="{não é json")
        self.assertEqual(self.run_r("--channel-id", "chan-r")[0:2], (5, ""))
        self.w.execute("DELETE FROM projection_channels")
        self.channel(members=[{"agentId": "a-1"}])
        self.w.execute("UPDATE projection_agents SET model = x'00ff' WHERE agent_id='a-1'")   # modelo não textual
        self.assertEqual(self.run_r("--channel-id", "chan-r")[0:2], (5, ""))

    def test_exactly_64_members_pass_and_names_models_are_sanitized(self):
        for i in range(64):
            self.agent("a-%d" % i, "N\x1b[31m%d\x07" % i if i == 0 else "N%d" % i, "m" * 300 if i == 0 else "m")
        self.channel(members=[{"agentId": "a-%d" % i} for i in range(64)])
        code, out, err = self.run_r("--channel-id", "chan-r")
        self.assertEqual(code, 0, err)
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("membro")]), 64)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("m" * 101, out)

    def test_unavailable_and_unsafe_paths_keep_exit_codes_and_database_is_unchanged(self):
        self.basic()
        before = hashlib.sha256(self.ob.db.read_bytes()).hexdigest()
        files = self.ob.files()
        self.assertEqual(self.run_r("--channel-id", "chan-r")[0], 0)
        self.assertEqual((hashlib.sha256(self.ob.db.read_bytes()).hexdigest(), self.ob.files()), (before, files))
        os.remove(str(self.ob.db) + "-shm")
        self.assertEqual(self.run_r("--channel-id", "chan-r")[0:2], (4, ""))
        self.ob.db.unlink()
        self.assertEqual(self.run_r("--channel-id", "chan-r")[0:2], (4, ""))

    def test_incompatible_schema_is_an_explicit_error(self):
        self.basic()
        self.w.execute("ALTER TABLE projection_agents RENAME COLUMN model TO outra")
        self.assertEqual(self.run_r("--channel-id", "chan-r")[0:2], (5, ""))

    def test_arguments_are_validated_before_opening_anything(self):
        shutil.rmtree(self.ob.dbdir)
        for args in (["--openbot-roster"], ["--openbot-roster", "--channel-id", "x", "--channel-name", "y"],
                     ["--openbot-roster", "--channel-id", "x", "--watch"],
                     ["--openbot-roster", "--channel-id", "x", "--interval", "1"],
                     ["--openbot-roster", "--channel-id", "x", "--stale-after", "9"],
                     ["--openbot-roster", "--channel-id", ""],
                     ["--openbot-roster", "--channel-id", "x", "--openbot"],
                     ["--openbot", "--channel-id", "x"], ["--live", "--channel-name", "x"]):
            with self.assertRaises(SystemExit) as e, mock.patch.object(sys, "stderr", io.StringIO()):
                with mock.patch.dict(os.environ, {"HOME": str(self.ob.home)}):
                    eo.main(args, out=io.StringIO())
            self.assertEqual(e.exception.code, 2, args)

    def test_continuous_watch_is_preserved_with_the_extra_model_column(self):
        self.w.execute("ALTER TABLE projection_agents DROP COLUMN model")     # esquema do watch inalterado
        self.ob.turn(agent="Obs")
        self.w.execute("ALTER TABLE projection_agents ADD COLUMN model TEXT")  # com a coluna extra, o watch segue igual
        self.assertEqual(eo.OPENBOT_INTERVAL_S, 0.5)
        with mock.patch.dict(os.environ, {"HOME": str(self.ob.home)}):
            gen, rows = eo.read_openbot_snapshot()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.ob.run_ob()[0], 0)


if __name__ == "__main__":
    unittest.main()
