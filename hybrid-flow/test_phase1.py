"""Offline checks for the Telegram transport, approval boundary and report storage."""
import io
import json
from pathlib import Path
import stat
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import flow


class PhaseOneTest(unittest.TestCase):
    def setUp(self):
        self.config = flow.Config(allow="codex")
        self.args = flow.argparse.Namespace(owner=42, file=None, remote=False, live=True)
        self.token = "123:" + "x"*30
        self.requests = []
        self.replies = []
        for target, value in [
            ("flow.print", None), ("flow.sys.stdin.isatty", True),
            ("flow.getpass.getpass", self.token), ("flow.doctor", {"codex": "fake-cli"})
        ]:
            ctx = patch(target, return_value=value)
            ctx.start()
            self.addCleanup(ctx.stop)
        network = patch("flow.http.client.HTTPSConnection", side_effect=self.connect)
        self.connection = network.start()
        self.addCleanup(network.stop)

    def connect(self, host, timeout):
        self.assertEqual(host, "api.telegram.org")
        client = Mock()
        def respond():
            method, uri, body, headers = client.request.call_args.args
            self.assertEqual(method, "POST")
            self.assertEqual(headers["Content-Type"], "application/json")
            prefix = "/bot" + self.token + "/"
            self.assertTrue(uri.startswith(prefix))
            payload = json.loads(body)
            self.assertNotIn(self.token, str(payload))
            self.requests.append((uri[len(prefix):], payload))
            if not self.replies:
                raise KeyboardInterrupt
            code, data = self.replies.pop(0)
            result = io.BytesIO(json.dumps({"ok": code == 200, "result": data}).encode())
            result.status = code
            return result
        client.getresponse.side_effect = respond
        return client

    def test_transport_to_private_file(self):
        chat = {"id": 42, "type": "private"}
        def update(i, text):
            msg = {"chat": chat, "from": {"id": 42}, "date": int(time.time()), "text": text}
            return {"update_id": i, "message": msg}
        def button(i, data):
            return {"update_id": i, "callback_query": {"id": str(i), "from": {"id": 42},
                    "message": {"chat": chat}, "data": data}}
        stream = [update(100, "/start abc"), update(101, "/task check"),
                  button(102, "/choose abc1 codex"), button(103, "/approve abc2"),
                  button(103, "/approve abc2")]
        self.replies = [(200, {"username": "test"}), (200, {}), (200, stream)] + [(200, True)]*6
        with tempfile.TemporaryDirectory() as folder, patch("flow.Path.home", return_value=Path(folder)), \
                patch("flow.secrets.token_hex", side_effect=["abc","abc1","abc2"]), \
                patch("builtins.input", side_effect=["LIVE","abc2"]), \
                patch("flow.review", return_value="PRIVATE REPORT") as review:
            with self.assertRaises(KeyboardInterrupt):
                flow.listen(self.args, self.config)
            review.assert_called_once_with("codex", "fake-cli", "", "check", flow.snapshot(flow.SAMPLE), None)
            reports = list(Path(folder).rglob("review-*.txt"))
            self.assertEqual(len(reports), 1)
            self.assertEqual(stat.S_IMODE(reports[0].stat().st_mode), 0o600)
            self.assertIn("PRIVATE REPORT", reports[0].read_text())
        self.assertEqual([p["offset"] for m,p in self.requests if m == "getUpdates"], [0,104])
        sent = [p for m,p in self.requests if m == "sendMessage"]
        self.assertEqual(len(sent), 4)
        self.assertTrue(all(p["chat_id"] == 42 for p in sent))
        self.assertNotIn("PRIVATE REPORT", str(sent))
        self.assertNotIn("def average", str(sent))
        self.assertIn("/choose abc1 codex", str(sent[1]))
        self.assertIn("/approve abc2", str(sent[2]))
        self.assertIn("Codex ✓", sent[-1]["text"])

    def test_desktop_reply_to_menu_and_approval(self):
        chat = {"id":42,"type":"private"}
        def msg(i, text, reply_id=None):
            message = {"chat": chat, "from": {"id":42}, "date":int(time.time()), "text":text}
            if reply_id is not None:
                message["reply_to_message"] = {"message_id":reply_id, "text": "/approve_abc2"}
            return {"update_id":i, "message":message}
        stream = [msg(100,"/start abc"), msg(101,"/task check"),
                  msg(102,"Claude",12), msg(103,"Duyệt",12), msg(104,"Duyệt",12)]
        self.replies = [(200,stream)] + [(200,{"message_id":n}) for n in (11,12,12,12,13)]
        config=flow.Config(allow="claude")
        session=flow.Session(config, ["claude"], remote=True, owner=42)
        session.pair="abc"
        run=Mock(return_value="done")
        with patch("flow.secrets.token_hex",side_effect=["abc1","abc2"]), self.assertRaises(KeyboardInterrupt):
            flow.poll(flow.Telegram(self.token),session,"test",Mock(),run)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0].plan.names, ("claude",))
        sent=[p for m,p in self.requests if m in ("sendMessage","editMessageText")]
        self.assertIn("Claude",sent[2]["text"])
        self.assertIn("/approve_",sent[2]["text"])
        self.assertIn("done",sent[3]["text"])
        self.assertNotIn("done",sent[4]["text"])

    def test_repeated_clicks_only_edit_one_message(self):
        config = flow.Config(allow="claude")
        session = flow.Session(config, ["claude"], remote=True, owner=42)
        session.pair = None
        api = Mock()
        run = Mock(return_value="done")
        chat = {"id":42,"type":"private"}
        stream = [{"update_id":1,"message":{"date":int(time.time()), "from":{"id":42},
                                            "chat":chat,"text":"/task test"}}]
        for cmd, count, menu in [("/choose abc1 claude",8,65), ("/approve abc2",7,67),
                                 ("/approve abc2",4,68), ("/approve abc2",3,66)]:
            for _ in range(count):
                i = len(stream)+1
                stream.append({"update_id":i, "callback_query":{"data":cmd,"id":str(i),
                              "from":{"id":42},"message":{"chat":chat,"message_id":menu}}})
        def reply(method, **kwargs):
            if method == "getUpdates":
                if kwargs["offset"]:
                    raise KeyboardInterrupt
                return stream
            if method == "answerCallbackQuery":
                raise TimeoutError()
            return {"message_id":65}
        api.call.side_effect = reply
        with patch("flow.secrets.token_hex",side_effect=["abc1","abc2"]), self.assertRaises(KeyboardInterrupt):
            flow.poll(api,session,"test",Mock(),run)
        run.assert_called_once()
        calls = api.call.call_args_list
        self.assertEqual(sum(c.args[0]=="sendMessage" for c in calls),1)
        self.assertEqual(sum(c.args[0]=="answerCallbackQuery" for c in calls),2)
        edits = [c.kwargs for c in calls if c.args[0]=="editMessageText"]
        self.assertEqual([e["message_id"] for e in edits],[65,65])
        self.assertEqual(edits[-1]["reply_markup"],{"inline_keyboard":[]})
        self.assertIn("done",edits[-1]["text"])

    def test_webhook_not_overwritten(self):
        self.replies = [(200, {"username": "test"}), (200, {"url":"https://example.invalid/"})]
        with patch("builtins.input", return_value="LIVE"), self.assertRaisesRegex(ValueError, "webhook"):
            flow.listen(self.args, self.config)
        self.assertEqual([m for m,_ in self.requests], ["getMe", "getWebhookInfo"])

    def test_telegram_http_errors_hide_token(self):
        for code in (401, 409, 429):
            self.replies = [(code, self.token)]
            with self.subTest(status=code), self.assertRaisesRegex(RuntimeError, str(code)) as err:
                flow.Telegram(self.token).call("getUpdates")
            self.assertNotIn(self.token, str(err.exception))

    def test_no_live_without_owner(self):
        self.args.owner = None
        with self.assertRaisesRegex(ValueError, "owner"):
            flow.listen(self.args, self.config)
        self.connection.assert_not_called()

    def test_live_declined(self):
        with patch("builtins.input",return_value="no"):
            flow.listen(self.args,self.config)
        self.connection.assert_not_called()

    def test_expiry_while_confirming_locally(self):
        s = flow.Session(self.config, ["codex"], owner=42)
        run = Mock()
        def send(text, confirm):
            return s.receive({"date":int(time.time()), "from":{"id":42},
                              "chat":{"type":"private","id":42}, "text":text}, confirm, run)
        send("/start " + s.pair, None)
        send("/review codex test", None)
        with patch("flow.time.monotonic", side_effect=[s.pending.deadline-1, s.pending.deadline+1]):
            self.assertIn("Hết thời gian", send("/approve "+s.pending.key, lambda item: True))
        run.assert_not_called()

    def test_storage_error_and_budget(self):
        worker = flow.Worker(self.config, {"codex":"fake-cli"}, "sample", True)
        item = flow.Pending("123", "test", time.monotonic()+300, flow.Plan("codex", ("codex",)))
        with patch("flow.save_report", side_effect=OSError("storage")), patch("flow.review",return_value="secret") as review:
            for _ in range(5):
                status = worker.run(item)
                self.assertIn("Lưu báo cáo thất bại",status)
                self.assertNotIn("secret",status)
            self.assertIn("Còn 0",worker.run(item))
            self.assertEqual(review.call_count,5)

    def test_sample_file_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            f = Path(folder) / "file.txt"
            f.write_bytes(b"a"*48000)
            self.assertEqual(len(flow.snapshot(f)),48000)
            for invalid in [b"", b"a"*48001, b"ab\0", b"\xff"]:
                f.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    flow.snapshot(f)


if __name__ == "__main__":
    unittest.main()
