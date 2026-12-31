"""Offline worker tests and Docker-only integration tests on a disposable database."""
import base64
from concurrent.futures import ThreadPoolExecutor
import http.client
import secrets
import subprocess
import cloud
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import coding
import deploy
import hub
import node
import providers

TOKEN="a"*64
SCOPE=dict(paths=["stats.py"],models={"codex":""},base="a"*40,digest="b"*64,live=False,code=False)
CAT={"app":SCOPE}


class CloudTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.entry=coding.demo_repo(self.base)
        self.cfg={"shares":{"app":dict(root=str(self.base),models={"codex":""},paths=["stats.py"],
                                        code=True,live=False)}}
        p=patch.multiple(deploy,PROVIDERS=providers.CONFIG,
                         load_settings=Mock(return_value={"projects":{"app":self.entry}}))
        p.start()
        self.addCleanup(p.stop)
        self.scope=node.catalog(self.cfg)["app"]
        self.job=dict(id="1"*16,ticket="2"*48,kind="review",project="app",provider="codex",
                      scope=self.scope,task="check average")

    def test_catalog_has_no_source_or_path(self):
        self.assertTrue(hub.catalog_ok({"app":self.scope}))
        self.assertNotIn(str(self.base),str(self.scope))
        self.assertNotIn("sum(xs)",str(self.scope))
        for extra in [{"code":1},{"root":"/tmp"},{"models":{"other":""}},{"paths":[]},{"digest":"x"}]:
            self.assertFalse(hub.catalog_ok({"app":dict(self.scope,**extra)}))

    def test_refuse_changed_file_and_unapproved_scope(self):
        for update in (dict(kind="shell"),dict(project="other"),dict(provider="claude"),
                       dict(scope=dict(self.scope,live=True))):
            with self.assertRaises((ValueError,KeyError)):
                node.prepare(self.cfg,dict(self.job,**update))
        (self.base/"stats.py").write_text("x=1")
        self.assertEqual(node.catalog(self.cfg),{})
        with self.assertRaises(ValueError):
            node.prepare(self.cfg,self.job)

    def test_lost_begin_does_not_run(self):
        client=Mock()
        client.call.side_effect=[self.job,{"ok":False}]
        with patch("service.DailyWorker.run") as run:
            self.assertEqual(node.step(client,self.cfg,self.base),"lost")
            run.assert_not_called()

    def test_simulation_review_and_code(self):
        for kind in ("review","code"):
            client=Mock()
            client.call.side_effect=[dict(self.job,kind=kind),{"ok":True},{"ok":True}]
            with patch("providers.complete") as ai:
                self.assertEqual(node.step(client,self.cfg,self.base),"simulated")
                ai.assert_not_called()
            self.assertEqual([c.args[0] for c in client.call.call_args_list],["claim","begin","finish"])
            self.assertNotIn("stats.py",str(client.call.call_args))

    def test_invalid_ssh_destination(self):
        for host in ["-oProxyCommand=x","bad host","id;pwd"]:
            with self.assertRaises(ValueError),node.channel(host):
                self.fail("invalid host")

    def test_private_chat(self):
        db=Mock()
        for uid,kind in [(15,"private"),(42,"group")]:
            update={"message":{"from":{"id":uid},"chat":{"type":kind,"id":uid},"text":"/queue"}}
            self.assertFalse(hub.incoming(db,update,7,42))
        db.execute.assert_not_called()

    def test_compose_secrets_hub_guards_and_channel_port(self):
        self.assertIn("POSTGRES_PASSWORD_FILE: /run/secrets/admin", cloud.COMPOSE)
        self.assertNotIn("ADMIN_PASSWORD", cloud.COMPOSE)
        self.assertNotIn("APP_SECRET", cloud.COMPOSE)
        a = dict(node="mac", project="app", scope=dict(repository="1"*64, base="a"*40))
        b = dict(node="linux", project="app", scope=dict(repository="2"*64, base="b"*40))
        c = dict(node="linux", project="other", scope=dict(repository="1"*64, base="c"*40))
        self.assertFalse(hub.repo_match(a, b))
        self.assertTrue(hub.repo_match(a, c))
        self.assertTrue(hub.repo_match(a, dict(a)))
        ip = "198.51.100.9"
        hub.AUTH_FAILS.pop(ip, None)
        for _ in range(10):
            self.assertFalse(hub.auth_limited(ip))
            hub.auth_failed(ip)
        self.assertTrue(hub.auth_limited(ip))
        hub.AUTH_FAILS.pop(ip, None)
        with patch("node.subprocess.Popen") as popen:
            popen.return_value.poll.return_value = 1
            with self.assertRaises(RuntimeError), node.channel("user@example.org", port=19999):
                pass
            cmd = popen.call_args.args[0]
            self.assertTrue(any(arg.endswith(":127.0.0.1:19999") for arg in cmd))

    def test_hub_error_codes_worker_rate_limit_and_production_hardening(self):
        import io
        import operations
        self.assertIn("mem_limit:", cloud.COMPOSE)
        self.assertIn("pids_limit:", cloud.COMPOSE)
        self.assertIn("max-size:", cloud.COMPOSE)
        self.assertIn("psycopg[binary,pool]==", cloud.DOCKERFILE)
        self.assertIn("CREATE INDEX IF NOT EXISTS jobs_owner_recent", hub.SCHEMA)
        self.assertGreater(
            hub.SCHEMA.index("CREATE INDEX IF NOT EXISTS jobs_state_updated"),
            hub.SCHEMA.index("ADD COLUMN IF NOT EXISTS updated"),
        )
        ip = "198.51.100.11"
        hub.WORKER_AUTH_FAILS.pop(ip, None)
        def post(body=b'{"op":"ping"}', auth="Bearer " + TOKEN, rpc_effect=None):
            handler = object.__new__(hub.Handler)
            handler.path = "/worker"
            handler.command = "POST"
            handler.client_address = (ip, 12345)
            handler.connection = Mock()
            handler.headers = {"Authorization": auth, "Content-Length": str(len(body))}
            handler.rfile = io.BytesIO(body)
            statuses = []
            handler.respond = lambda status, b=b"", m="application/json": statuses.append((status, b))
            ctx = Mock()
            ctx.__enter__ = Mock(return_value=Mock())
            ctx.__exit__ = Mock(return_value=False)
            with patch("hub.connect", return_value=ctx), patch("hub.rpc", side_effect=rpc_effect), patch("hub.print"):
                handler.do_POST()
            return statuses[-1][0]
        self.assertEqual(post(rpc_effect=ValueError("bad")), 400)
        self.assertEqual(post(rpc_effect=PermissionError()), 403)
        self.assertEqual(post(rpc_effect=OSError("db down")), 503)
        for _ in range(19):
            self.assertEqual(post(auth=""), 401)
        self.assertEqual(post(rpc_effect=lambda *a: {"ok": True}), 429)
        hub.WORKER_AUTH_FAILS.pop(ip, None)
        # Watchdog URL validation
        self.assertEqual(operations.validate_watchdog_url("https://hc-ping.com/abc-123"), "https://hc-ping.com/abc-123")
        for bad in ("http://hc-ping.com/abc", "https://user:pass@hc-ping.com/abc", "not-a-url", ""):
            with self.assertRaises(ValueError):
                operations.validate_watchdog_url(bad)
        # Linux key rotation removes old credential file
        old = "hybrid-ai.node." + "a" * 24
        new = "hybrid-ai.node." + "b" * 24
        deploy.atomic(self.base / old, ("c" * 64).encode())
        deploy.atomic(self.base / new, ("d" * 64).encode())
        deploy.atomic(self.base / (old + ".rotating"), new.encode())
        deploy.save_json(self.base / "node.json", dict(key=old, host="local", name="linux"))
        with patch.object(deploy, "BASE", self.base), patch.object(node, "CONFIG", self.base / "node.json"), \
                patch.object(node, "Client"), patch.object(node.sys, "platform", "linux"), patch("builtins.print"):
            node.rotate()
        self.assertFalse((self.base / old).exists())
        self.assertTrue((self.base / new).exists())


def make_client(name="mac",token=TOKEN):
    return node.Client(lambda:http.client.HTTPConnection("127.0.0.1",8080,timeout=10),name,token)


def create(index,approve=True,kind="review"):
    api=Mock()
    api.call.return_value={"message_id":index}
    chat={"id":42,"type":"private"}
    msg={"from":{"id":42},"chat":chat,"date":int(time.time()),"text":"/"+kind+" mac app codex Check average"}
    update={"message":msg,"update_id":index}
    hub.handle(api,update,7,42)
    hub.handle(api,update,7,42)
    api.call.assert_called_once()
    data=api.call.call_args.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    key=data.split("_")[-1]
    cb={"id":"q","from":{"id":42},"data":data,"message":{"chat":chat,"message_id":index}}
    if approve:
        hub.handle(api,{"update_id":index+1,"callback_query":dict(cb,**{"from":{"id":41}})},7,42)
        assert state(key)=="approval"
        hub.handle(api,{"update_id":index+2,"callback_query":cb},7,42)
        hub.handle(api,{"update_id":index+3,"callback_query":cb},7,42)
        assert state(key)=="queued"
        assert sum(c.args[0]=="editMessageText" for c in api.call.call_args_list)==1
    return key


def state(key):
    with hub.connect() as db:
        return db.execute("SELECT state FROM jobs WHERE id=%s",(key,)).fetchone()["state"]


def timeout(key):
    with hub.connect() as db:
        db.execute("UPDATE jobs SET deadline=now()-interval '1 second' WHERE id=%s",(key,))
        hub.expire(db)


def postgres_test():
    assert not (hub.PRIVATE/"bot.json").exists()
    with hub.connect() as db:
        assert not db.execute("SELECT 1 FROM nodes").fetchone()
        hub.register(db,"mac",TOKEN)
        hub.register(db,"linux","b"*64)
        assert not db.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()["rolsuper"]
    client=make_client()
    assert client.call("claim",catalog=CAT)=={}
    try:
        make_client("mac","b"*64).call("claim",catalog=CAT)
        raise AssertionError("Wrong worker accepted")
    except RuntimeError as exc:
        assert "403" in str(exc)
    key=create(10,False)
    timeout(key)
    assert state(key)=="expired"
    key=create(20)
    other=make_client("linux","b"*64)
    assert other.call("claim",catalog=CAT)=={}
    with ThreadPoolExecutor(2) as pool:
        claims=list(pool.map(lambda _:client.call("claim",catalog=CAT),range(2)))
    assert sum(bool(c) for c in claims)==1
    first=next(c for c in claims if c)
    timeout(key)
    job=client.call("claim",catalog=CAT)
    assert job["id"]==first["id"] and job["ticket"]!=first["ticket"]
    assert not client.call("begin",id=key,ticket=first["ticket"])["ok"]
    args=dict(id=key,ticket=job["ticket"])
    assert not other.call("begin",**args)["ok"]
    assert client.call("begin",**args)["ok"]
    assert not client.call("begin",**args)["ok"]
    assert not other.call("recover",**args)["ok"]
    assert not client.call("recover",id=key,ticket="bad")["ok"]
    assert client.call("recover",**args)["job"]["id"]==key
    timeout(key)
    assert not client.call("recover",**args)["ok"]
    assert state(key)=="uncertain" and not client.call("claim",catalog=CAT)
    key=create(30)
    assert not client.call("claim",catalog={"app":dict(SCOPE,digest="d"*64)})
    assert state(key)=="stale"
    assert not client.call("claim",catalog=CAT)
    with hub.connect() as db:
        db.execute("UPDATE nodes SET seen=now()-interval '1 hour'")
    key=create(40)
    assert state(key)=="queued"
    conn=http.client.HTTPConnection("127.0.0.1",8080)
    conn.request("GET","/")
    assert conn.getresponse().status==401
    auth=base64.b64encode(b"admin:"+(hub.PRIVATE/"dashboard").read_bytes()).decode()
    conn.request("GET","/",headers={"Authorization":"Basic "+auth})
    page=conn.getresponse().read()
    assert key.encode() in page and b"Check average" not in page and TOKEN.encode() not in page
    print("OK · owner, approval, TTL, concurrent claims, lease, stale, uncertain, dashboard, offline queue")


def restart_test():
    client=make_client()
    job=client.call("claim",catalog=CAT)
    assert job["task"]=="Check average"
    args=dict(id=job["id"],ticket=job["ticket"])
    assert client.call("begin",**args)["ok"]
    for _ in range(2):
        assert client.call("finish",state="simulated",**args)["ok"]
    assert state(job["id"])=="simulated" and not client.call("claim",catalog=CAT)
    with hub.connect() as db:
        assert db.execute("SELECT count(*) AS n FROM jobs WHERE task<>''").fetchone()["n"]==0
        hub.register(db,"mac")
    try:
        client.call("ping")
        raise AssertionError("Revoked worker accepted")
    except RuntimeError as exc:
        assert "403" in str(exc)
    print("OK · restart, reconnect, finish, replay protection, credential revocation")


def host_test(root):
    assert root.name.startswith("hybridtest")
    address=cloud.compose(root,"port","hub","8080",stdout=subprocess.PIPE,text=True).stdout.strip()
    assert address.startswith("127.0.0.1:")
    token=secrets.token_hex(32)
    def remote(src, data=""):
        cloud.compose(root,"exec","-T","hub","python","-B","-c",
                      "import sys,hub,test_cloud as t; "+src,input=data.encode())
    remote("db=hub.connect(); hub.register(db,'mac',sys.stdin.read()); db.commit()",token)
    case=CloudTests()
    try:
        case.setUp()
        with node.channel("local",int(address.split(":")[1])) as transport:
            client=node.Client(transport,"mac",token)
            assert node.step(client,case.cfg,case.base)=="idle"
            remote("t.create(50); t.create(60,True,'code')")
            assert node.step(client,case.cfg,case.base)=="simulated"
            assert node.step(client,case.cfg,case.base)=="simulated"
            remote("t.create(70)")
            (case.base/"stats.py").write_text("changed=1")
            assert node.step(client,case.cfg,case.base)=="idle"
            remote("db=hub.connect(); rows=db.execute('SELECT state FROM jobs ORDER BY created DESC LIMIT 3'); "
                   "assert [r['state'] for r in rows]==['stale','simulated','simulated']")
            print("OK · Mac ↔ Docker PostgreSQL · repo Git, review, code, kiểm tra lại file")
    finally:
        case.doCleanups()


if __name__=="__main__":
    if sys.argv[1:2]==["host"]:
        host_test(Path(sys.argv[2]))
    elif sys.argv[1:]==["postgres"]:
        postgres_test()
    elif sys.argv[1:]==["restart"]:
        restart_test()
    else:
        unittest.main()
