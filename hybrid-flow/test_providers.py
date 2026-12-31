from pathlib import Path
import json
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import flow
import providers as p


class RoutingTest(unittest.TestCase):
    def setUp(self):
        log = patch("flow.print")
        log.start()
        self.addCleanup(log.stop)
        self.config = p.Config()
        self.ready = dict.fromkeys(self.config.models, "secret")
        self.worker = flow.Worker(self.config, self.ready, "sample", True)

    def task(self, mode):
        return flow.Pending("abc", "review", time.monotonic()+300,
                            self.config.plan(mode, "review", self.ready))

    def test_rules(self):
        plan = self.config.plan
        self.assertEqual(plan("auto", "xem KIẾN TRÚC", self.ready).names, ("claude",))
        self.assertEqual(plan("auto", "hiệu năng", self.ready).names, ("deepseek",))
        self.assertEqual(plan("auto", "review", self.ready).names, ("codex",))
        self.assertEqual(plan("economy", "review", self.ready).names, ("deepseek",))
        self.assertEqual(plan("all", "", self.ready).names, ("codex", "claude", "deepseek"))

    def test_allowlist(self):
        restricted = p.Config(allow="codex")
        for mode in ("claude", "economy", "auto", "private", "fallback", "pipeline", "any"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                restricted.plan(mode, "design", self.ready)
        self.assertEqual(restricted.plan("all", "", self.ready).names, ("codex",))
        with self.assertRaises(ValueError):
            p.Config(allow="gemini")
        with self.assertRaises(ValueError):
            self.config.plan("deepseek", "", ["codex"])

    def test_invalid_model_or_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "test.yaml"
            for change in ("--bad", "x/other", "x\n    endpoint: bad"):
                cfg.write_text(p.CONFIG.read_text().replace("sonnet", change))
                with self.assertRaises(ValueError):
                    p.Config(cfg)

    def test_local_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "test.yaml"
            cfg.write_text(p.CONFIG.read_text().replace("enabled: false", "enabled: true"))
            private = p.Config(cfg, "ollama")
            self.assertEqual(private.plan("private", "", ["ollama"]).names, ("ollama",))
            cfg.write_text(cfg.read_text().replace("qwen2.5-coder:7b", "test:cloud"))
            with self.assertRaises(ValueError):
                p.Config(cfg)

    @patch("flow.save_report")
    @patch("flow.review", side_effect=["first", RuntimeError("secret"), "third"])
    def test_independent_partial(self, review, save):
        result = self.worker.run(self.task("all"))
        self.assertEqual(self.worker.budget, 2)
        self.assertIn("Claude ✗", result)
        for word in ("first", "third", "secret"):
            self.assertNotIn(word, result)
        self.assertTrue(all(c.args[-1] is None for c in review.call_args_list))
        self.assertNotIn("secret", save.call_args.args[0])
        self.assertIn("third", save.call_args.args[0])
        self.worker.run(self.task("all"))
        self.assertEqual(review.call_count, 3)

    @patch("flow.save_report")
    @patch("flow.review", side_effect=["first", "second"])
    def test_pipeline(self, review, save):
        self.worker.run(self.task("pipeline"))
        self.assertEqual(review.call_args.args[-1], "first")
        save.assert_called_once()

    @patch("flow.save_report")
    @patch("flow.review", side_effect=[RuntimeError(), "ok", "ok"])
    def test_fallback(self, review, save):
        self.worker.run(self.task("fallback"))
        self.worker.run(self.task("fallback"))
        self.assertEqual([c.args[0] for c in review.call_args_list], ["codex", "claude", "codex"])
        self.assertEqual(self.worker.budget, 2)

    @patch("flow.save_report")
    @patch("flow.review", side_effect=RuntimeError())
    def test_no_implicit_fallback(self, review, save):
        self.worker.run(self.task("codex"))
        self.worker.run(self.task("pipeline"))
        self.assertEqual([c.args[0] for c in review.call_args_list], ["codex", "codex"])
        save.assert_not_called()

    def test_telegram_buttons(self):
        api, run = Mock(), Mock(return_value="done")
        session = flow.Session(self.config, self.ready, remote=True, owner=42)
        chat = {"type": "private", "id": 42}
        sent = []
        def message(text):
            return {"message": {"text": text, "chat": chat, "from": {"id": 42}, "date": int(time.time())}}
        def callback(data, uid=42):
            return {"callback_query": {"id": "cb", "message": {"chat": chat}, "from": {"id": uid}, "data": data}}
        updates = [message("/start " + session.pair), message("/task review"),
                   callback("/choose abc claude", 10), callback("/approve abc"),
                   callback("/choose abc deepseek"), callback("/choose abc claude"),
                   callback("/approve abc"), callback("/approve def", 10),
                   callback("/approve def"), callback("/approve def")]
        def call(method, **kw):
            if method == "getUpdates":
                if kw["offset"]:
                    raise KeyboardInterrupt
                return [dict(u, update_id=i) for i, u in enumerate(updates, 1)]
            if method == "sendMessage":
                sent.append(kw)
        api.call.side_effect = call
        with patch("flow.secrets.token_hex", side_effect=["abc", "def"]), self.assertRaises(KeyboardInterrupt):
            flow.poll(api, session, "demo", Mock(), run)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0].plan.names, ("deepseek",))
        self.assertIn("/choose abc deepseek", str(sent[1]["reply_markup"]))
        self.assertTrue(any("DeepSeek" in m["text"] and "/approve_def" in m["text"] for m in sent))


class AdapterTest(unittest.TestCase):
    @patch("providers.run_cli", return_value="result")
    def test_claude(self, run):
        p.review("claude", "claude", "sonnet", "check", "source")
        _, flags, prompt = run.call_args.args
        self.assertEqual(flags[flags.index("--tools")+1], "")
        self.assertIn("--restricted", flags)
        self.assertIn("--strict-mcp-config", flags)
        self.assertIn("source", prompt)
        self.assertNotIn("source", flags)

    @patch("providers.http.client.HTTPSConnection")
    def test_deepseek(self, conn):
        client = conn.return_value
        client.getresponse.return_value.status = 200
        client.getresponse.return_value.read.return_value = json.dumps({
            "choices": [{"finish_reason": "stop","message":{"content":"OK","reasoning_content":"skip"}}]
        }).encode()
        self.assertEqual(p.review("deepseek", "secret", "deepseek-chat", "review", "source"), "OK")
        conn.assert_called_once_with("api.deepseek.com", timeout=180)
        method, path, body, headers = client.request.call_args.args
        self.assertEqual((method, path), ("POST", "/chat/completions"))
        self.assertNotIn(b"secret", body)
        self.assertEqual(headers["Authorization"], "Bearer secret")
        client.getresponse.return_value.status = 429
        with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
            p.review("deepseek", "secret", "deepseek-chat", "review", "source")

    @patch("providers.request_json")
    def test_gemini(self, request):
        request.return_value = {"candidates":[{"finishReason":"STOP", "content":{
            "parts":[{"thought":True,"text":"ignore"},{"text":"OK"}]}}]}
        self.assertEqual(p.review("gemini", "secret", "gemini-2.5-flash", "review", "source"), "OK")
        self.assertEqual(request.call_args.args[3], {"x-goog-api-key": "secret"})

    def test_default_models_and_sanitized_cli_error_log(self):
        import deploy
        cfg = p.Config()
        self.assertEqual(cfg.models["deepseek"], "deepseek-chat")
        with tempfile.TemporaryDirectory() as tmp, patch.object(deploy, "BASE", Path(tmp)):
            p.log_cli_error("codex", 1, b"Error: unknown flag --bad\n", "normal prompt text")
            p.log_cli_error("codex", 1, b"token=sk-1234567890abcdefghijklmno", "normal prompt")
            p.log_cli_error("codex", 2, b"echoed SUPER_SECRET_PROMPT_FRAGMENT_12345", "SUPER_SECRET_PROMPT_FRAGMENT_12345")
            log = Path(tmp) / "cli-errors.log"
            text = log.read_text()
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            self.assertIn("unknown flag --bad", text)
            self.assertNotIn("sk-1234567890", text)
            self.assertNotIn("SUPER_SECRET_PROMPT", text)
            self.assertEqual(text.count("(stderr redacted)"), 2)

    @patch("providers.request_json")
    def test_ollama(self, request):
        request.side_effect = [{"model_info":{"type":"qwen"}}, {"message":{"content":"OK"}, "done":True},
                               {"model_info":{"type":"x"}, "remote_host":"cloud"}]
        self.assertEqual(p.review("ollama", None, "qwen", "review", "source"), "OK")
        with self.assertRaises(ValueError):
            p.review("ollama", None, "x", "review", "source")
        self.assertEqual(request.call_count, 3)
        self.assertTrue(all(c.args[0].host == "127.0.0.1" for c in request.call_args_list))

    def test_private_env(self):
        with patch.dict("os.environ", DEEPSEEK_API_KEY="test", GEMINI_API_KEY="test"):
            self.assertEqual(p.api_key("deepseek"), "test")
            self.assertNotIn("DEEPSEEK_API_KEY", p.cli_env())
            self.assertNotIn("GEMINI_API_KEY", p.cli_env())

    def test_parse_json_and_json_mode(self):
        self.assertEqual(p.parse_json('{"ok":1}'), {"ok": 1})
        self.assertEqual(p.parse_json('```json\n{"ok":2}\n```'), {"ok": 2})
        self.assertEqual(p.parse_json('  ```\n{"ok":3}\n```  '), {"ok": 3})
        for bad in ('Here is JSON:\n```json\n{"ok":1}\n```', '```json\n{"a":1}\n```\n```json\n{"b":2}\n```', 'not json'):
            with self.assertRaises(ValueError):
                p.parse_json(bad)
        with patch("providers.request_json") as req:
            req.side_effect = [
                {"choices": [{"finish_reason": "stop", "message": {"content": '{"edits":[]}'}}]},
                {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"edits":[]}'}]}}]},
                {"model_info": {"type": "qwen"}},
                {"message": {"content": '{"edits":[]}'}, "done": True},
            ]
            p.propose("deepseek", "secret", "deepseek-chat", "fix", {"a.py": "x"})
            self.assertEqual(req.call_args_list[0].args[2]["response_format"], {"type": "json_object"})
            p.propose("gemini", "secret", "gemini-2.5-flash", "fix", {"a.py": "x"})
            self.assertEqual(req.call_args_list[1].args[2]["generationConfig"]["responseMimeType"], "application/json")
            p.propose("ollama", None, "qwen", "fix", {"a.py": "x"})
            self.assertEqual(req.call_args_list[3].args[2]["format"], "json")


if __name__ == "__main__":
    unittest.main()
