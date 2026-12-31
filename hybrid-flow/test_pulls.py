"""Phase 7. Local bare remotes, stub HTTP and owner-scoped Telegram updates only."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs, urlsplit

import coding
import flow
from projects import git
import pulls
import service


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="hybrid publish ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home/"repo"
        self.root.mkdir()
        self.entry = coding.demo_repo(self.root)
        self.registry = {"sample":self.entry}
        git(self.root,"branch","-m","main")
        git(self.root,"remote","add","origin","git@github.com:example/sample.git")
        jobs = patch.object(coding,"JOBS",self.home/"jobs")
        jobs.start()
        self.addCleanup(jobs.stop)
        with patch("coding.test_tree",return_value=(True,b"ok")):
            self.job,_ = coding.demo_patch(self.entry,coding.JOBS)
        self.key = self.job.name
        coding.inspect_job(self.key,"approve",self.registry)
        self.plan,self.patch = pulls.prepare(self.key,self.registry)

    def remote(self):
        repo = self.home/"test-local.git"
        repo.mkdir()
        git(repo,"init","--bare","-q","--template=")
        git(self.root,"push","-q",str(repo),"refs/heads/main:refs/heads/main")
        sandbox = self.home/"clean"
        sandbox.mkdir()
        remote = pulls.Remote(self.plan,sandbox)
        self.assertEqual(remote.url,"https://github.com/example/sample.git")
        remote.url = str(repo)
        return remote,repo

    def test_real_local_push_and_retry_after_api_failure(self):
        remote,repo = self.remote()
        forge = Mock()
        forge.existing.side_effect = [None,None,"https://github.com/example/sample/pull/5"]
        forge.create.side_effect = [ValueError("network"),"https://github.com/example/sample/pull/5"]
        with patch.object(remote,"push_new",wraps=remote.push_new) as push:
            with self.assertRaisesRegex(ValueError,"network"):
                pulls.publish(self.plan,self.registry,forge,remote)
            self.assertTrue(remote.check())
            link = pulls.publish(self.plan,self.registry,forge,remote)
            self.assertEqual(pulls.publish(self.plan,self.registry,forge,remote),link)
            push.assert_called_once()
        self.assertEqual(forge.create.call_count,2)
        self.assertEqual(json.loads((self.job/"publication.json").read_text())["url"],link)
        self.assertEqual(git(repo,"rev-parse","refs/heads/main").decode().strip(),self.plan.base)
        self.assertEqual(git(repo,"rev-parse","refs/heads/"+self.plan.branch).decode().strip(),self.plan.commit)
        self.assertEqual(coding.head(self.root),self.plan.base)
        self.assertIn(b"if xs else 0",git(repo,"show",self.plan.commit+":stats.py"))

    def test_conflicting_branch_created_after_check_is_not_overwritten(self):
        remote,repo = self.remote()
        self.assertFalse(remote.check())
        ref = "refs/heads/"+self.plan.branch
        git(repo,"update-ref",ref,self.plan.base)
        with self.assertRaises(ValueError):
            remote.push_new()
        with self.assertRaises(ValueError):
            remote.check()
        self.assertEqual(git(repo,"rev-parse",ref).decode().strip(),self.plan.base)

    def test_remote_base_changed(self):
        remote,repo = self.remote()
        git(repo,"update-ref","-d","refs/heads/main")
        forge = Mock()
        with self.assertRaises(ValueError):
            pulls.publish(self.plan,self.registry,forge,remote)
        forge.existing.assert_not_called()

    def test_stale_local_identity(self):
        remote,forge = Mock(),Mock()
        git(self.root,"remote","set-url","origin","https://gitlab.com/team/app.git")
        with self.assertRaises(ValueError):
            pulls.publish(self.plan,self.registry,forge,remote)
        remote.check.assert_not_called()
        git(self.root,"branch","-f",self.plan.branch,self.plan.base)
        with self.assertRaises(ValueError):
            pulls.prepare(self.key,self.registry)

    def test_job_and_patch_validation(self):
        for bad in ("../other",self.key+"a",None):
            with self.assertRaises(ValueError):
                pulls.prepare(bad,self.registry)
        with self.assertRaises(ValueError):
            pulls.prepare(self.key,{"sample":dict(self.entry,coding=False)})
        (self.job/"change.patch").write_bytes(b"tamper")
        with self.assertRaises(ValueError):
            pulls.prepare(self.key,self.registry)

    def test_origin_restrictions(self):
        self.assertEqual(pulls.destination("ssh://git@gitlab.com/team/sub/app.git"),("gitlab.com","team/sub/app"))
        for url in ["git@github.com:team/sub/app", "https://github.com.evil.invalid/x/y",
                    "http://github.com/x/y", "https://token@github.com/x/y",
                    "https://gitlab.com/path/../app","https://github.com/owner/app?x=1","file:///tmp/foo"]:
            with self.subTest(url=url),self.assertRaises(ValueError):
                pulls.destination(url)
        git(self.root,"config","remote.origin.pushurl","https://github.com/example/elsewhere")
        with self.assertRaises(ValueError):
            pulls.prepare(self.key,self.registry)

    def test_github_and_gitlab_adapters(self):
        for github in (True,False):
            p = self.plan if github else replace(self.plan,host="gitlab.com",repo="team/sub/app")
            item = (dict(state="open",number=3,base=dict(ref="main"),
                         head=dict(ref=p.branch,sha=p.commit,repo=dict(full_name=p.repo)))
                    if github else dict(state="opened",iid=3,source_branch=p.branch,target_branch="main",
                                         source_project_id=1,target_project_id=1,sha=p.commit))
            adapter = pulls.Forge(p,"private-example")
            with patch("pulls.http.client.HTTPSConnection") as connection:
                client = connection.return_value
                response = client.getresponse.return_value
                response.status = 200
                response.read.side_effect = [b"[]",json.dumps(item).encode(),json.dumps([item]).encode()]
                self.assertIsNone(adapter.existing())
                link = adapter.create()
                self.assertEqual(link,adapter.existing())
                calls = client.request.call_args_list
                self.assertEqual([c.args[0] for c in calls],["GET","POST","GET"])
                path = calls[1].args[1]
                self.assertNotIn("private-example",path)
                data = json.loads(calls[1].kwargs["body"])
                self.assertNotIn("stats.py",str(data))
                query = parse_qs(urlsplit(calls[0].args[1]).query)
                if github:
                    self.assertEqual(path,"/repos/example/sample/pulls")
                    self.assertEqual(query["head"],["example:"+p.branch])
                    self.assertIs(data["draft"],True)
                    self.assertTrue(link.endswith("/pull/3"))
                else:
                    self.assertEqual(path,"/api/v4/projects/team%2Fsub%2Fapp/merge_requests")
                    self.assertEqual(query["source_branch"],[p.branch])
                    self.assertTrue(data["title"].startswith("Draft: "))
                    self.assertTrue(link.endswith("/-/merge_requests/3"))
            with self.assertRaises(ValueError):
                adapter.url(dict(item,state="closed"))

    def test_preview_and_decline_never_call_remote(self):
        settings = {"projects":self.registry,"allow":"codex"}
        args = argparse.Namespace(operation="publish",id=self.key,telegram=False,live=False)
        with patch("service.print"), patch("service.keychain_read") as key, \
                patch("pulls.publish") as publish,patch("service.sys.stdin.isatty",return_value=True), \
                patch("builtins.input",return_value="PUBLISH wrong"):
            service.publication(settings,args)
            args.live=True
            with self.assertRaises(ValueError):
                service.publication(settings,args)
            key.assert_not_called()
            publish.assert_not_called()

    def test_review_sends_only_diff(self):
        args = argparse.Namespace(operation="review",id=self.key,mode="codex",live=True)
        settings = {"projects":self.registry,"allow":"codex"}
        with patch("service.PROVIDERS",flow.CONFIG),patch("service.BASE",self.home), \
                patch("service.BUDGET",self.home/"usage.json"),patch("service.print"),patch("flow.print"), \
                patch("service.sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="LIVE"), \
                patch("service.doctor",return_value={"codex":"stub"}),patch("flow.review",return_value="ok") as ai, \
                patch("flow.save_report",return_value=self.job/"test.log"):
            service.publication(settings,args)
        ai.assert_called_once_with("codex","stub","",pulls.REVIEW,{"change.patch":self.patch.decode()},None)
        for bad in (b"password='exampleExample'",b"AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz",b"a"*48001):
            with self.assertRaises(ValueError):
                pulls.review_input(replace(self.plan,digest=pulls.hashlib.sha256(bad).hexdigest()),bad)
        sandbox = self.home/"askpass-check"
        sandbox.mkdir()
        with patch.object(pulls.sys,"platform","darwin"):
            pulls.Remote(self.plan,sandbox)
        askpass = (sandbox/"askpass").read_text()
        self.assertIn("-a hybrid-ai -s hybrid-ai.github -w", askpass)


class GateTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)
        self.api=Mock()
        self.api.call.return_value={"message_id":10}
        self.settings=dict(owner=42,bot_id=7,live=True)
        self.plan=Mock()
        self.plan.describe.return_value="draft example"
        self.path=self.base/"publish-ticket.json"

    def read(self):
        return json.loads(self.path.read_text())

    def decide(self, choice="yes",uid=42,message=10,chat="private",bot=7):
        cmd="/pr_"+choice+"_"+self.read()["nonce"]
        cb={"id":"x","data":cmd,"from":{"id":uid},
            "message":{"message_id":message,"chat":{"type":chat,"id":uid}}}
        self.assertTrue(pulls.decide({"callback_query":cb},dict(self.settings,bot_id=bot),self.api,self.base))

    def test_owner_message_and_one_time_callback(self):
        def click(delay):
            self.decide(uid=3)
            self.decide(message=11)
            self.decide(chat="group")
            self.decide(bot=8)
            self.assertEqual(self.read()["state"],"waiting")
            self.decide()
            self.decide("no")
            self.assertEqual(self.read()["state"],"yes")
        with patch("pulls.time.sleep",side_effect=click),patch("pulls.print"):
            pulls.telegram_gate(self.plan,self.settings,self.api,self.base)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.api.call.call_args_list[0].kwargs["chat_id"],42)

    def test_rejection_and_expiry(self):
        with patch("pulls.time.sleep",side_effect=lambda _:self.decide("no")), \
                patch("pulls.print"),self.assertRaises(ValueError):
            pulls.telegram_gate(self.plan,self.settings,self.api,self.base)
        self.assertFalse(self.path.exists())
        with patch("pulls.TTL",0),patch("pulls.print"),self.assertRaisesRegex(ValueError,"Hết thời gian"):
            pulls.telegram_gate(self.plan,self.settings,self.api,self.base)
        self.assertFalse(self.path.exists())

    def test_text_fallback_in_poll_does_not_consume_review(self):
        session=flow.Session(flow.Config(),["codex"],remote=True,owner=42)
        session.pair=None
        existing=flow.Pending("abc","review",time.monotonic()+60,flow.Plan("codex",("codex",)))
        session.pending=existing
        session.publication=lambda update: pulls.decide(update,self.settings,self.api,self.base)
        def reply(delay):
            text="/pr_yes_"+self.read()["nonce"]
            msg={"text":text,"date":int(time.time()),"chat":{"id":42,"type":"private"},"from":{"id":42}}
            api=Mock()
            api.call.side_effect=[[{"update_id":1,"message":msg}],KeyboardInterrupt()]
            run=Mock()
            with self.assertRaises(KeyboardInterrupt):
                flow.poll(api,session,"THẬT",None,run)
            run.assert_not_called()
            self.assertEqual(session.pending,existing)
        with patch("pulls.time.sleep",side_effect=reply),patch("pulls.print"):
            pulls.telegram_gate(self.plan,self.settings,self.api,self.base)


if __name__=="__main__":
    unittest.main()
