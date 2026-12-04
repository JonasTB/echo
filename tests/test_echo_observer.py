import io
import json
import os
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
        reader = threading.Thread(target=lambda: lines.extend(iter(proc.stdout.readline, "")), daemon=True)
        reader.start()
        time.sleep(1.0)
        write(self.d, pid, status="busy", statusUpdatedAt=int(time.time() * 1000))
        time.sleep(1.0)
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


if __name__ == "__main__":
    unittest.main()
