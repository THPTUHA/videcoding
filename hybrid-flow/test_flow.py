import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import flow


class SessionTest(unittest.TestCase):
    def setUp(self):
        log = patch("flow.print")
        log.start()
        self.addCleanup(log.stop)
        self.config = flow.Config()
        self.s = flow.Session(self.config, self.config.models, owner=42)
        self.confirm = Mock(return_value=True)
        self.run_task = Mock(return_value="done")

    def send(self, text, uid=42, kind="private", chat=42, **kwargs):
        msg = {"text": text, "date": int(time.time()), "from": {"id": uid},
               "chat": {"id": chat, "type": kind}, **kwargs}
        return self.s.receive(msg, self.confirm, self.run_task)

    def task(self):
        self.send("/start " + self.s.pair)
        self.send("/review codex Kiểm tra code")
        return self.s.pending[0]

    def test_pairing(self):
        pair = "/start " + self.s.pair
        self.assertIsNone(self.send("/task x"))
        self.assertIsNone(self.send("/start bad"))
        self.assertIsNone(self.send(pair, uid=13, chat=13))
        self.assertIsNone(self.send(pair, kind="group"))
        self.assertIsNone(self.send(pair, chat=13))
        self.assertIsNone(self.send(pair, forward_origin={}))
        self.assertIsNone(self.send(pair, date=1))
        self.s.pair_until = 0
        self.assertIsNone(self.send(pair))
        self.assertTrue(self.s.pair)

    def test_approve_once(self):
        key = self.task()
        approval = "/approve " + key
        self.send("/task another")
        self.send(approval, uid=13, chat=13)
        self.send(approval, kind="group")
        self.send(approval + "00")
        self.run_task.assert_not_called()
        self.assertEqual(self.send(approval), "done")
        self.send(approval)
        self.run_task.assert_called_once()
        item = self.run_task.call_args.args[0]
        self.assertEqual((item.task, item.plan.names), ("Kiểm tra code", ("codex",)))
        self.confirm.assert_called_once()

    def test_telegram_reply_buttons(self):
        self.send("/start " + self.s.pair)
        self.send("/task check")
        self.s.menu_message = (self.s.pending.key, 123)
        self.send("Claude", reply_to_message={"message_id": 123})
        self.assertEqual(self.s.pending.plan.names, ("claude",))
        self.s.menu_message = (self.s.pending.key, 124)
        self.send("Duyệt")
        self.send("Duyệt", reply_to_message={"message_id": 123})
        self.run_task.assert_not_called()
        self.send("Duyệt", reply_to_message={"message_id": 124, "text": self.s.status()})
        self.run_task.assert_called_once()

    def test_clickable_commands(self):
        self.send("/start " + self.s.pair)
        self.send("/task check")
        self.send("/claude")
        key = self.s.pending.key
        self.assertEqual(self.s.pending.plan.names, ("claude",))
        self.send("/approve_deadbeef")
        self.run_task.assert_not_called()
        self.send("/approve_" + key)
        self.send("/approve_" + key)
        self.run_task.assert_called_once()

    def test_selector_names(self):
        self.send("/start " + self.s.pair)
        for name, mode in [("Claude", "claude"), ("Review độc lập", "all"), ("Kiểm tra chéo", "pipeline")]:
            self.send("/task review")
            self.send(name)
            self.assertEqual(self.s.pending.plan.mode, mode)
            self.send("/cancel_" + self.s.pending.key)
            self.assertIsNone(self.s.pending)
        self.run_task.assert_not_called()

    def test_cancel(self):
        key = self.task()
        self.send("/cancel " + key)
        self.send("/approve " + key)
        self.run_task.assert_not_called()

    def test_local_denial(self):
        key = self.task()
        self.confirm.return_value = False
        self.send("/approve " + key)
        self.run_task.assert_not_called()

    def test_expired(self):
        key = self.task()
        with patch.object(time, "monotonic", return_value=self.s.pending[2] + 1):
            self.send("/approve " + key)
        self.run_task.assert_not_called()

    def test_remote(self):
        self.s.remote = True
        self.assertEqual(self.send("/approve " + self.task()), "done")
        self.confirm.assert_not_called()


class WorkerTest(unittest.TestCase):
    def setUp(self):
        log = patch("flow.print")
        log.start()
        self.addCleanup(log.stop)

    def test_worker(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp, BOT_TOKEN="dummy"):
            cli = Path(tmp) / "mock-codex"
            cli.write_text("""#!/usr/bin/env python3
import json, os, sys
assert 'BOT_TOKEN' not in os.environ
assert sys.argv[-1] == '-' and 'read-only' in sys.argv
sys.stdin.readline()
assert json.load(sys.stdin)['file_content'] == 'def hello(): pass'
print('Sample review')
""")
            cli.chmod(0o700)
            result = flow.review("codex", str(cli), "", "Kiểm tra", "def hello(): pass")
            path = Path(flow.save_report(result))
            self.assertEqual(path.read_text(), "Sample review\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(RuntimeError):
                flow.review("codex", "/usr/bin/false" if Path("/usr/bin/false").exists() else "/bin/false", "", "test", "test")

    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            unsafe = Path(tmp) / ".env"
            unsafe.write_text("example")
            link = Path(tmp) / "source"
            link.symlink_to(unsafe)
            leaked = Path(tmp) / "code.py"
            leaked.write_text("key = 'AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz'")
            for f in (link, unsafe, leaked):
                with self.assertRaises(ValueError):
                    flow.snapshot(f)
            self.assertIn("average", flow.snapshot(flow.SAMPLE))

    def test_telegram_malformed_and_oversized_response(self):
        api = flow.Telegram("123456:" + "A" * 30)
        with patch("flow.http.client.HTTPSConnection") as conn:
            resp = conn.return_value.getresponse.return_value
            resp.status = 200
            resp.read.return_value = b"not-json"
            with self.assertRaisesRegex(RuntimeError, "dữ liệu không hợp lệ"):
                api.call("getMe")
            resp.read.return_value = b"x" * 4_000_001
            with self.assertRaisesRegex(RuntimeError, "quá lớn"):
                api.call("getMe")

    def test_telegram_to_report(self):
        # Exercise polling, offset, private replies and CLI approval without HTTP or inference.
        args = flow.argparse.Namespace(live=True, file=None, remote=False, owner=42)
        offsets, replies = [], []
        def api(method, **kw):
            if method == "getMe":
                return {"username": "testbot"}
            if method == "getWebhookInfo":
                return {}
            if method == "sendMessage":
                self.assertEqual(kw["chat_id"], 42)
                replies.append(kw["text"])
                return {}
            self.assertEqual(method, "getUpdates")
            offsets.append(kw["offset"])
            if len(offsets) > 1:
                raise KeyboardInterrupt()
            messages = ["/start pair", "/review codex review", "/approve 1234", "/approve 1234"]
            return [{"update_id": i, "message": {"date": int(time.time()), "from": {"id": 42},
                     "chat": {"type": "private", "id": 42}, "text": text}}
                    for i, text in enumerate(messages, 100)]
        with patch("flow.Telegram.call", side_effect=api), patch("flow.doctor", return_value={"codex": "mock"}), \
             patch("flow.sys.stdin.isatty", return_value=True), patch("builtins.input", side_effect=["LIVE","1234"]), \
             patch("flow.getpass.getpass", return_value="123:" + "x"*30), patch("builtins.print"), \
             patch("flow.secrets.token_hex", side_effect=["pair", "1234"]), \
             patch("flow.review", return_value="private result") as review, patch("flow.save_report") as save:
            with self.assertRaises(KeyboardInterrupt):
                flow.listen(args, flow.Config())
        review.assert_called_once_with("codex", "mock", "", "review", flow.snapshot(flow.SAMPLE), None)
        save.assert_called_once()
        self.assertIn("private result", save.call_args.args[0])
        self.assertEqual(offsets, [0, 104])
        self.assertEqual(len(replies), 4)
        self.assertNotIn("private result", str(replies))

    def test_demo_is_local(self):
        with patch("flow.subprocess.Popen", side_effect=AssertionError), patch("flow.Telegram", side_effect=AssertionError):
            with patch("builtins.print"):
                flow.demo(flow.Config(), "all")


if __name__ == "__main__":
    unittest.main()
