"""CP 014-C: franquia do OpenCode Go com Porta-chaves e curl falsos (nenhuma rede, nenhuma chave real)."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import echo_agy_usage as ea
import echo_grok_usage as eg
import echo_opencode_usage as oc

KEY = "sk-fake-0123456789"
RESET = "2099-01-01T00:00:00Z"


def body(**windows):
    base = {k: {"status": "ok", "percent": 0, "resetsAt": RESET} for k in ("rolling", "weekly", "monthly")}
    base.update(windows)
    return json.dumps({"usage": {k: v for k, v in base.items() if v is not None}}).encode()


class Fakes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        self.security = self.script("security", "printf '%%s\\n' '%s'" % KEY)
        self.logs = []
        self.curl = self.reply(body(), 200)

    def script(self, name, code):
        p = self.t / name
        p.write_text("#!/bin/sh\n" + code + "\n")
        p.chmod(0o755)
        return str(p)

    def reply(self, data: bytes, status: int):
        (self.t / "body").write_bytes(data)
        return self.script("curl", 'printf "%%s\\n" "$@" > "%s/argv"; cat > "%s/stdin"; cat "%s/body"; printf "\\n%d"'
                           % (self.t, self.t, self.t, status))

    def worker(self, **kw):
        return oc.OpenCodeUsage(log=self.logs.append, security=self.security, curl=self.curl, **kw)

    def polled(self, **kw):
        w = self.worker(**kw)
        w.poll(threading.Event())
        return w

    def test_three_windows_show_remaining_and_key_only_goes_through_stdin(self):
        self.reply(body(rolling={"status": "ok", "percent": 30, "resetsAt": RESET},
                        weekly={"status": "rate-limited", "percent": 99, "resetsAt": RESET},
                        monthly={"status": "ok", "percent": 50.5, "resetsAt": "x"}), 200)
        cards = self.polled().card()
        self.assertEqual([c.slot for c in cards], ["OpenCode 5h", "OpenCode semanal", "OpenCode mensal"])
        self.assertEqual({c.title for c in cards}, {"OpenCode · Go"})
        self.assertEqual([c.card.percent for c in cards], [70, 0, 49])
        self.assertEqual(cards[2].card.countdown, "")
        argv = (self.t / "argv").read_text()
        self.assertNotIn(KEY, argv)
        self.assertNotIn("--location", argv)
        self.assertTrue(argv.startswith("-q\n"))
        self.assertIn("Bearer " + KEY, (self.t / "stdin").read_text())
        self.assertIn(oc.URL, (self.t / "stdin").read_text())
        self.assertNotIn(KEY, "".join(self.logs))

    def test_without_key_there_is_no_request_and_no_card(self):
        self.security = self.script("security", "exit 44")
        self.assertEqual(self.polled().card(), ())
        self.assertFalse((self.t / "argv").exists())
        self.assertEqual(self.logs, [oc.OpenCodeUsage.LABEL + oc.NOTE_NO_KEY])

    def test_unsafe_key_is_never_written_into_the_curl_config(self):
        self.security = self.script("security", "echo 'abcdefgh\" url=http://example.invalid'")
        self.assertEqual(self.polled().card(), ())
        self.assertFalse((self.t / "stdin").exists())

    def test_refused_key_drops_the_sample_and_server_error_keeps_it(self):
        w = self.polled()
        self.reply(b"{}", 500)
        w.poll(threading.Event())
        self.assertEqual(len(w.card()), 3)
        for status, note in ((401, oc.NOTE_DENIED), (403, oc.NOTE_NO_PLAN)):
            self.reply(b"{}", status)
            w.poll(threading.Event())
            self.assertEqual(w.card(), (ea.AgyCard("OpenCode", "OpenCode", eg.UNAVAILABLE),))
            self.assertIn(note, self.logs[-1])

    def test_first_failure_with_key_is_a_neutral_card(self):
        for data, status in ((b"nope", 200), (b'{"usage":{}}', 200), (b"{}", 500)):
            self.reply(data, status)
            self.assertEqual(self.polled().card(), (ea.AgyCard("OpenCode", "OpenCode", eg.UNAVAILABLE),))

    def test_missing_or_invalid_window_is_omitted(self):
        self.reply(body(weekly=None, monthly={"status": "ok", "percent": 101, "resetsAt": RESET}), 200)
        self.assertEqual([c.slot for c in self.polled().card()], ["OpenCode 5h"])

    def test_old_sample_shows_no_percentage(self):
        now = [1000.0]
        w = self.polled(clock=lambda: now[0])
        now[0] += eg.TTL_S
        self.assertEqual(w.card(), (ea.AgyCard("OpenCode", "OpenCode", eg.STALE),))

    def test_stop_cancels_a_hanging_request_and_timeout_is_bounded(self):
        self.curl = self.script("curl", "exec sleep 30")
        started = time.monotonic()
        self.assertEqual(self.polled(timeout=0.5).card()[0].card, eg.UNAVAILABLE)
        self.assertLess(time.monotonic() - started, 4)
        w = self.worker()
        w.start()
        time.sleep(0.3)
        started = time.monotonic()
        w.stop()
        self.assertLess(time.monotonic() - started, 3)
        self.assertFalse(w._thread.is_alive())

    def test_frame_replaces_the_generic_opencode_card(self):
        import echo_demo as ed
        import echo_provider_usage as pu
        usage = ea.Usages(None, None, None, self.polled()).card()
        view = ed.build_view("Echo", None, [], {}, None, providers=("OpenCode",), usage=usage)
        cards = pu.cards_for(view)
        self.assertEqual([c.name for c in cards], ["OpenCode"])
        self.assertEqual((cards[0].group, [w.label for w in cards[0].windows]), ("Go", ["5H", "7D", "MÊS"]))


if __name__ == "__main__":
    unittest.main()
