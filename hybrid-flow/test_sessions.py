"""Real tmux, fake CLI processes and owner-only Telegram messages. No external accounts."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import deploy
import dependencies
import flow
import providers
import service
import sessionhub
import sessions
import wizard


def wait_for(condition):
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        if condition():
            return
        time.sleep(.05)
    raise AssertionError("Session state did not converge")


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.key=secrets.token_hex(6)
        self.manager=sessions.Manager()
        self.worker=service.DailyWorker(flow.Config(),{"codex":"fixture"},None,True)
        self.worker.local_sessions=self.manager
        self.chat=flow.Session(self.worker.config,self.worker.ready,remote=True,owner=42)
        self.chat.pair=None
        self.chat.project_command=service.commands({},self.worker)

    def send(self,text,uid=42,kind="private",**options):
        msg={"date":int(time.time()),"text":text,"chat":{"id":uid,"type":kind},"from":{"id":uid},**options}
        return self.chat.receive(msg,None,None)

    def test_disabled_and_api_only(self):
        with sessions.bind(self.worker,self.key,"codex"):
            self.assertIsNone(sessions.CURRENT.get())
        self.worker.tmux=self.manager
        with sessions.bind(self.worker,self.key,"gemini"):
            self.assertIsNone(sessions.CURRENT.get())
        with sessions.bind(self.worker,self.key,"codex"):
            self.assertEqual(sessions.CURRENT.get(),(self.manager,self.key,"codex"))
        self.assertIsNone(sessions.CURRENT.get())

    def test_owner_and_private_only(self):
        key=self.key
        self.manager.update(key,"codex","starting")
        for options in (dict(uid=7),dict(kind="group"),dict(forward_origin={}),dict(date=0)):
            self.assertIsNone(self.send("/stop "+key,**options))
        self.assertEqual(self.manager.update(key,"codex","running"),"run")
        self.assertIn(key,self.send("/sessions"))
        with patch.object(self.worker,"live",False):
            self.assertIn("example.py",self.send("/status"))
        self.assertIn("tạm dừng",self.send("/pause "+key))
        self.assertEqual(self.manager.update(key,"codex","done"),"pause")
        self.send("/stop "+key)
        self.send("/resume "+key)
        self.assertEqual(self.manager.update(key,"codex","done"),"stop")
        self.manager.update(key,"codex","stopped")
        self.assertNotIn(key,self.send("/sessions"))
        self.assertIn("Đã dừng",self.send("/logs "+key))

    def test_untrusted_commands(self):
        for msg in ("/stop 7","/stop "+self.key+";ls","/pause ../x","/logs /tmp/abc","/send "+self.key+" run"):
            self.assertIsNone(self.manager.command(msg))
        with patch("subprocess.run") as run,self.assertRaises(ValueError):
            sessions.main(["attach","-t"])
        run.assert_not_called()

    def test_selective_install(self):
        with patch.object(dependencies,"ensure") as ensure:
            wizard.worker_tools(dict(live=True,allow=["codex","deepseek"],coding=True,tmux=True))
            ensure.assert_called_once_with(["codex","docker","engine","tmux"],wizard.yes)
        with tempfile.TemporaryDirectory() as d,patch.object(deploy,"BASE",Path(d)), \
                patch.object(dependencies,"ensure") as ensure,patch("builtins.print"):
            self.assertFalse(sessions.enabled(Path(d)))
            sessions.main(["on"])
            ensure.assert_called_once()
            self.assertTrue(sessions.enabled(Path(d)))
            self.assertEqual((Path(d)/"tmux.json").stat().st_mode&0o777,0o600)
            sessions.main(["off"])
            self.assertFalse(sessions.enabled(Path(d)))

    def test_approved_scope(self):
        key="a"*16
        row=dict(id=key,provider="claude",kind="batch",scope=dict(live=True,code=True),
                 meta=dict(tasks=[dict(ai="codex"),dict(ai="claude")]))
        self.assertEqual(sessionhub.allowed(row),{key+"_0":"claude",key+"_1":"codex",key+"_2":"claude"})
        self.assertEqual(sessionhub.allowed(dict(row,kind="review")),{})
        self.assertEqual(sessionhub.allowed(dict(row,kind="code")),{key:"claude"})
        row["scope"]["live"]=False
        self.assertEqual(sessionhub.allowed(row),{})

    def test_no_fallback_if_tmux_is_missing(self):
        with patch("shutil.which",return_value=None),patch("subprocess.Popen") as proc, \
                self.assertRaises(ValueError):
            sessions.run(self.manager,self.key,"codex",["false"],"",{})
        proc.assert_not_called()

    def test_refused_ticket_prevents_launch(self):
        remote=sessions.Manager(lambda *args:"stop")
        with patch("shutil.which",return_value="tmux"),patch("subprocess.run") as run, \
                self.assertRaises(sessions.Stopped):
            sessions.run(remote,self.key,"claude",["false"],"",{})
        run.assert_not_called()

    @unittest.skipUnless(shutil.which("tmux"),"tmux is optional")
    def test_real_parallel_sessions(self):
        key=self.key
        other=secrets.token_hex(6)
        self.worker.tmux=self.manager
        def start(sid,script,prompt):
            with sessions.bind(self.worker,sid,"codex"):
                return providers.run_cli(sys.executable,["-c",script],prompt)
        with tempfile.TemporaryDirectory() as tmp,ThreadPoolExecutor(2) as pool:
            counter=Path(tmp)/"ticks"
            script=("import sys,os,time,pathlib\n"
                    "s=sys.stdin.read()\n"
                    "print(s,file=sys.stderr)\n"
                    "p=pathlib.Path("+repr(str(counter))+")\n"
                    "p.write_text(str(os.getpid())+'\\n')\n"
                    "for i in range(400):\n"
                    " with p.open('a') as f: f.write('.')\n"
                    " time.sleep(.05)\n")
            first=pool.submit(start,key,script,"PRIVATE"+("x"*150000))
            try:
                wait_for(lambda:counter.exists() and counter.stat().st_size>10)
                pid=int(counter.read_text().splitlines()[0])
                self.send("/pause "+key)
                wait_for(lambda:"Tạm dừng" in self.send("/status "+key))
                size=counter.stat().st_size
                second=pool.submit(start,other,"import sys;print(sys.stdin.read())","SEPARATE")
                self.assertEqual(second.result(timeout=10).strip(),"SEPARATE")
                self.assertEqual(size,counter.stat().st_size)
                path=dict(sessions.sockets())[key]
                pane=subprocess.check_output(["tmux","-S",path,"capture-pane","-p"],text=True)
                self.assertIn(key,pane)
                self.assertNotIn("PRIVATE",pane+self.send("/logs "+key))
                self.assertNotIn("SEPARATE",self.send("/logs "+other))
                self.send("/resume "+key)
                wait_for(lambda:counter.stat().st_size>size)
            finally:
                self.send("/stop "+key)
            with self.assertRaises(sessions.Stopped):
                first.result(timeout=8)
            self.assertNotIn(key,dict(sessions.sockets()))
            def reaped():
                try:
                    os.kill(pid,0)
                except ProcessLookupError:
                    return True
                return False
            wait_for(reaped)

    def test_pane_large_prompt_slow_cli_no_deadlock(self):
        import socket
        prompt = "x" * 120_000
        script = "import sys, time; time.sleep(0.5); data = sys.stdin.read(); print(len(data))"
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as listener:
            endpoint = tmp + "/ipc"
            listener.bind(endpoint)
            listener.listen(1)
            listener.settimeout(5)
            with subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(sessions.__file__).resolve()), "pane", endpoint],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            ) as proc:
                try:
                    peer, _ = listener.accept()
                    with peer, peer.makefile("rwb") as stream:
                        peer.settimeout(5)
                        sessions.packet(stream, dict(
                            id=self.key, ai="codex", argv=[sys.executable, "-c", script],
                            prompt=prompt, env=providers.cli_env(), wall=15,
                        ))
                        report = None
                        for _ in range(40):
                            sessions.packet(stream, "run")
                            report = sessions.receive(stream)
                            if report["state"] in ("done", "failed"):
                                break
                    self.assertEqual(proc.wait(5), 0)
                    self.assertEqual(report["state"], "done")
                    self.assertEqual(report["output"].strip(), str(len(prompt)))
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()

    @unittest.skipUnless(shutil.which("tmux"),"tmux is optional")
    def test_cli_error_cleanup(self):
        with self.assertRaises(RuntimeError):
            sessions.run(self.manager,self.key,"claude",[sys.executable,"-c","raise SystemExit(3)"],
                         "private",providers.cli_env())
        self.assertNotIn(self.key,dict(sessions.sockets()))
        self.assertIn("Lỗi",self.send("/status "+self.key))
