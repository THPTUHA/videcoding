"""Phase 10. Temporary configuration, real Git, mocked Telegram, AI and service manager."""
from contextlib import ExitStack
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock,patch

import coding
import deploy
import node
import providers
import provision
import service
import wizard
import workers


class WizardTests(unittest.TestCase):
    def setUp(self):
        stack=self.stack=ExitStack()
        self.addCleanup(stack.close)
        d=self.root=Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        settings=d/"settings.json"
        config=d/"providers.yaml"
        config.write_bytes(providers.CONFIG.read_bytes())
        stack.enter_context(patch.multiple(deploy,BASE=d,SETTINGS=settings,PROVIDERS=config,
            loaded=Mock(return_value=False),start=Mock(),stop=Mock()))
        stack.enter_context(patch.multiple(wizard,MAC=True,NODE=d/"node.json",PROGRESS=d/"wizard.json",
            LIMIT=d/"daily-limit.json",BACKUPS=d/"backups",POOL=d/"workers/limit.json",
            node_running=Mock(return_value=False)))
        stack.enter_context(patch.multiple(service,BASE=d,SETTINGS=settings,PROVIDERS=config,
            BUDGET=d/"usage.json",prepare=Mock()))
        stack.enter_context(patch.object(node,"CONFIG",wizard.NODE))
        stack.enter_context(patch("builtins.print"))
        deploy.save_json(settings,deploy.load_settings())
        self.state=dict(mode="Local",done=[],owner=42,bot_id=82,username="testbot",
            coding=False,parallel=2,daily=7,auto=False,allow=["codex","claude"],live=False,
            models={"codex":"","claude":"sonnet"},fallback=["codex","claude"],send_results=False)
        self.state["projects"]={"app":dict(root=str(d),files=["stats.py"])}

    def test_default_launch_and_cli(self):
        with patch("subprocess.run") as run,patch.object(sys,"argv",["installer"]):
            deploy.main()
            self.assertEqual(run.call_args.args[0][2].name,"wizard.py")
        with patch("subprocess.run") as run,patch.object(sys,"argv",["installer","cloud","demo"]):
            deploy.main()
            self.assertEqual(run.call_args.args[0][2].name,"cloud.py")

    def test_local_interview(self):
        coding.demo_repo(self.root)
        def pair(s):
            s.update(owner=42,bot_id=82,username="ai")
        s=dict(mode="Local",done=[])
        answers=["codex,claude","","","y","n","app",str(self.root),"1","y","n","1","7","2","n","APPLY"]
        with patch("wizard.local_bot",side_effect=pair),patch("builtins.input",side_effect=answers),\
                patch("providers.doctor") as auth:
            wizard.run_worker(s)
        auth.assert_not_called()
        service.prepare.assert_called_once()
        deploy.start.assert_not_called()
        self.assertEqual(service.daily_limit(),7)
        self.assertEqual(workers.Pool(self.root).limit(),2)
        settings=deploy.load_settings()
        self.assertEqual(settings["allow"],"codex,claude")
        self.assertFalse(settings["live"])
        self.assertEqual(service.bot_registry(settings)["app"]["files"],["stats.py"])
        self.assertEqual(providers.Config(deploy.PROVIDERS).routing["fallback"],["codex","claude"])
        self.assertNotIn("sum(xs)",wizard.PROGRESS.read_text())

    def test_hybrid_worker(self):
        coding.demo_repo(self.root)
        cfg=dict(name="mac",host="server",key="hybrid-ai.node.abc",shares={})
        deploy.save_json(wizard.NODE,cfg)
        self.state.update(mode="Hybrid",name="mac",target={"host":"server"},coding=True)
        with patch("builtins.input",return_value="APPLY"),patch("provision.verify_node") as ping:
            wizard.apply_settings(self.state)
        ping.assert_called_once()
        self.assertIn("app",node.catalog(node.load()))
        self.assertTrue(node.load()["shares"]["app"]["code"])
        self.assertFalse(deploy.load_settings().get("owner"))

    def test_resume_is_atomic(self):
        s={"mode":"Local","done":[]}
        wizard.step(s,"A",lambda state:state.update(allow=["claude"]))
        def interrupt(state):
            state["allow"].append("codex")
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            wizard.step(s,"B",interrupt)
        state=json.loads(wizard.PROGRESS.read_text())
        action=Mock()
        wizard.step(state,"A",action)
        action.assert_not_called()
        self.assertEqual(state["allow"],["claude"])
        self.assertEqual(state["done"],["A"])
        self.assertEqual(wizard.PROGRESS.stat().st_mode & 0o777,0o600)
        with self.assertRaises(ValueError):
            wizard.checkpoint(dict(state,token="not allowed"))
        with self.assertRaises(ValueError):
            wizard.checkpoint(dict(state,models={"codex":"sk-"+"a"*30}))

    def test_rollback_after_failed_verify(self):
        coding.demo_repo(self.root)
        before={p:p.read_bytes() for p in wizard.config_files() if p.exists()}
        service.prepare.side_effect=ValueError("offline")
        with patch("builtins.input",return_value="APPLY"),self.assertRaises(ValueError):
            wizard.apply_settings(self.state)
        self.assertEqual(before,{p:p.read_bytes() for p in wizard.config_files() if p.exists()})

    def test_cancel_no_mutation(self):
        before=deploy.SETTINGS.read_bytes()
        with patch("builtins.input",return_value=""),self.assertRaises(wizard.Pause):
            wizard.apply_settings(dict(self.state,live=True))
        self.assertEqual(before,deploy.SETTINGS.read_bytes())
        service.prepare.assert_not_called()

    def test_does_not_broaden_project_scope(self):
        frozen=dict(self.state["projects"]["app"],coding=False)
        settings=dict(projects={"app":dict(frozen,repo=True,coding=True),"outside":{}},
                      wizard_scope={"app":frozen})
        self.assertEqual(service.bot_registry(settings),{"app":frozen})
        settings["projects"]["app"]["root"]="/tmp"
        self.assertEqual(service.bot_registry(settings),{})

    def test_quota_preserves_real_usage(self):
        worker=service.DailyWorker(providers.Config(),{},None,True)
        deploy.save_json(wizard.LIMIT,{"limit":1})
        worker.charge()
        with self.assertRaises(ValueError):
            worker.charge()
        deploy.save_json(wizard.LIMIT,{"limit":7})
        worker.refresh()
        self.assertEqual(worker.budget,6)
        worker.charge()
        self.assertEqual(json.loads(service.BUDGET.read_text())["calls"],2)

    def test_remote_whitelist_no_secret_in_command(self):
        for host in ["-R","user@a;id","a/xx","local","a\nb"]:
            with self.assertRaises(ValueError):
                provision.Remote(dict(host=host))
        with self.assertRaises(ValueError):
            provision.ssh_flags({"port":65537})
        remote=provision.Remote(dict(host="user@example.org",ssh={"port":2200}))
        with patch("subprocess.run") as call:
            remote.call("provision.py","register",payload=b"test-secret")
        self.assertNotIn("test-secret",str(call.call_args.args))
        self.assertIn("2200",call.call_args.args[0])
        self.assertEqual(call.call_args.kwargs["input"],b"test-secret")
        with tarfile.open(fileobj=io.BytesIO(provision.archive()),mode="r:gz") as archive:
            self.assertEqual(set(archive.getnames()),set(deploy.FILES))
            self.assertNotIn("settings.json",archive.getnames())

    def test_enroll_retry(self):
        keys={}
        remote=Mock()
        remote.call.side_effect=[subprocess.CalledProcessError(1,["ssh"]),0]
        with patch("sys.platform","darwin"),patch("provision.Remote",return_value=remote),\
                patch("service.keychain_write",side_effect=keys.__setitem__) as write,\
                patch("service.keychain_read",side_effect=keys.__getitem__),patch("node.channel"),\
                patch("node.Client.call",return_value={"ok":True}):
            with self.assertRaises(subprocess.CalledProcessError):
                provision.enroll({"host":"example"},"mac")
            provision.enroll({"host":"example"},"mac")
        write.assert_called_once()
        self.assertEqual(remote.call.call_args_list[0].kwargs,remote.call.call_args_list[1].kwargs)
        self.assertNotIn(next(iter(keys.values())),wizard.NODE.read_text())

    def test_private_confirmation(self):
        api=Mock()
        def cb(user,message,update):
            return {"update_id":update,"callback_query":{"id":str(update),"data":"/check_test",
                "from":{"id":user},"message":{"message_id":message,"chat":{"id":42,"type":"private"}}}}
        api.call.side_effect=[{"message_id":7},[cb(123,7,1),cb(42,8,2),cb(42,7,3)],True,True]
        with patch("provision.secrets.token_hex",return_value="test"):
            provision.telegram_test(api,42)
        self.assertEqual(api.call.call_args_list[2].kwargs["callback_query_id"],"3")

    def test_cloud_linux_and_hybrid_sequence(self):
        for mode in ("Cloud","Hybrid"):
            state={"mode":mode,"done":["Môi trường"],"target":{"host":"server"}}
            with patch("wizard.network_choice"),patch("wizard.server_info"),patch("wizard.server_install"),patch("wizard.server_bot"),\
                    patch("wizard.run_worker") as local,patch("provision.Remote") as remote,\
                    patch("sys.prefix",str(deploy.CURRENT/"env")):
                wizard.run(state)
            self.assertEqual(local.called,mode=="Hybrid")
            self.assertEqual(remote.called,mode=="Cloud")
