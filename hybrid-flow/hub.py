"""Private Cloud scheduler. PostgreSQL is accessible only to the coordinator."""
import base64
import hashlib
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import signal
import threading
import time

import flow
import guard
import sessionhub
import operations
import metering
import studio
import orchestrate
import multitask
from providers import NAMES

PRIVATE = Path("/run/hybrid")
NAME = r"[a-z][a-z0-9_-]{0,30}"
ID = r"[0-9a-f]{16}"
SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
  name text PRIMARY KEY, credential text NOT NULL, seen timestamptz,
  catalog jsonb NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS jobs (
  id text PRIMARY KEY, bot bigint NOT NULL, owner_id bigint NOT NULL, node text NOT NULL,
  project text NOT NULL, provider text NOT NULL, kind text NOT NULL,
  task text NOT NULL, scope jsonb NOT NULL, state text NOT NULL DEFAULT 'approval',
  created timestamptz NOT NULL DEFAULT now(), deadline timestamptz NOT NULL DEFAULT now()+interval '5 minutes',
  message bigint, ticket text, artifact text, notified boolean NOT NULL DEFAULT false);
CREATE INDEX IF NOT EXISTS dispatch ON jobs(node,state,created);
CREATE INDEX IF NOT EXISTS jobs_owner_recent ON jobs(bot,owner_id,created DESC);
CREATE INDEX IF NOT EXISTS jobs_owner_notify ON jobs(bot,owner_id,created) WHERE NOT notified;
CREATE INDEX IF NOT EXISTS jobs_state_deadline ON jobs(state,deadline);
CREATE TABLE IF NOT EXISTS offsets (bot bigint PRIMARY KEY, pos bigint NOT NULL);
"""
FINAL = ("done","failed","simulated","uncertain","stale","expired","cancelled")
SCHEMA+=(guard.SCHEMA+sessionhub.SCHEMA
         +"CREATE INDEX IF NOT EXISTS jobs_state_updated ON jobs(state,updated);\n"
         +"CREATE INDEX IF NOT EXISTS audit_at ON audit(at);\n")
HELP=orchestrate.HELP
STOP=threading.Event()
_POOL_LOCK=threading.Lock()
_POOL=None


class _PooledConn:
    """Wrap a pooled psycopg connection so both `with connect()` and `db = connect()` work."""
    def __init__(self,pool):
        self._pool=pool
        self._conn=pool.getconn()
        self._returned=False

    def __getattr__(self,name):
        return getattr(self._conn,name)

    def __enter__(self):
        return self

    def __exit__(self,exc_type,exc,tb):
        try:
            if not self._conn.closed:
                if exc_type is None:
                    self._conn.commit()
                else:
                    self._conn.rollback()
        finally:
            self.close()

    def close(self):
        if not self._returned:
            self._returned=True
            self._pool.putconn(self._conn)

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def _get_pool():
    global _POOL
    if _POOL is not None:
        return _POOL
    with _POOL_LOCK:
        if _POOL is None:
            from psycopg.conninfo import make_conninfo  # type: ignore[import-not-found]
            from psycopg.rows import dict_row  # type: ignore[import-not-found]
            from psycopg_pool import ConnectionPool  # type: ignore[import-not-found]
            conninfo=make_conninfo(host="db",dbname="hybrid",user="scheduler",
                                   password=(PRIVATE/"db").read_text().strip(),
                                   connect_timeout=5,options="-c statement_timeout=10000 -c lock_timeout=5000")
            _POOL=ConnectionPool(conninfo,min_size=1,max_size=16,open=True,
                                 kwargs={"row_factory":dict_row})
        return _POOL


def close_pool():
    global _POOL
    with _POOL_LOCK:
        if _POOL is not None:
            _POOL.close()
            _POOL=None


def connect():
    try:
        return _PooledConn(_get_pool())
    except ImportError:
        import psycopg  # type: ignore[import-not-found]
        from psycopg.rows import dict_row  # type: ignore[import-not-found]
        return psycopg.connect(host="db", dbname="hybrid", user="scheduler",
            password=(PRIVATE/"db").read_text().strip(), row_factory=dict_row, connect_timeout=5,
            options="-c statement_timeout=10000 -c lock_timeout=5000")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def expire(db):
    db.execute("""UPDATE jobs SET state=CASE WHEN state='running' THEN 'uncertain'
        WHEN state='leased' AND created > now()-interval '24 hours' THEN 'queued'
        ELSE 'expired' END, ticket=CASE WHEN state='running' THEN ticket END
        WHERE state IN ('selecting','paused','approval','queued','leased','running') AND deadline<=now()""")
    db.execute("""UPDATE jobs SET deadline=created+interval '24 hours'
                  WHERE state='queued' AND deadline<=now()""")
    db.execute("UPDATE jobs SET task='' WHERE state=ANY(%s) AND task<>''", (list(FINAL),))


def register(db, node, token=None):
    if not re.fullmatch(NAME, node):
        raise ValueError("Sai tên worker.")
    guard.record(db,'admin','register' if token else 'revoke',node)
    if token:
        db.execute("INSERT INTO nodes(name,credential) VALUES(%s,%s)",(node,digest(token)))
    else:
        db.execute("DELETE FROM nodes WHERE name=%s",(node,))
        db.execute("""UPDATE jobs SET state=CASE WHEN state='running' THEN 'uncertain' ELSE 'cancelled' END,task='',ticket=NULL WHERE node=%s
                      AND state IN ('approval','queued','paused','leased','running')""",(node,))


def catalog_ok(catalog):
    if not isinstance(catalog,dict) or len(catalog)>30:
        return False
    for key, entry in catalog.items():
        if (not re.fullmatch(NAME,key) or not isinstance(entry,dict)
                or set(entry)-{"rights","repository","studio"}!={"models","paths","base","digest","live","code"}
                or type(entry["live"]) is not bool or type(entry["code"]) is not bool
                or not isinstance(entry["models"],dict) or not entry["models"]
                or not entry["models"].keys() <= NAMES.keys()
                or not all(isinstance(v,str) and not guard.unsafe(v) and re.fullmatch(r"[\w.:-]{0,96}",v)
                           for v in entry["models"].values())
                or not isinstance(entry["paths"],list) or not 1<=len(entry["paths"])<=12
                or not all(isinstance(p,str) and p.isprintable() and 0<len(p)<=220 for p in entry["paths"])
                or len(" ".join(entry["paths"]).encode())>1100
                or not re.fullmatch("[a-f0-9]{40,64}",entry["base"])
                or not re.fullmatch("[a-f0-9]{64}",entry["digest"])):
            return False
        try:
            guard.permissions(entry)
            if "studio" in entry:
                studio.check_public(entry["studio"],entry["models"])
            if "repository" in entry and not re.fullmatch("[0-9a-f]{64}",entry["repository"]):
                return False
            if any(guard.unsafe(p) for p in entry["paths"]):
                return False
        except (ValueError,KeyError,TypeError):
            return False
    return True


WRITES={"code","branch","publish","batch","sync"}


def repo_match(a,b):
    if a.get("node")==b.get("node") and a["project"]==b["project"]:
        return True
    for field in ("repository","base"):
        if a["scope"].get(field) and a["scope"][field]==b["scope"].get(field):
            return True
    origin=a["scope"].get("rights",{}).get("origin")
    return bool(origin and origin==b["scope"].get("rights",{}).get("origin"))


def dispatch(db,node,catalog,capacity):
    if type(capacity) is not int or not 1<=capacity<=3:
        raise ValueError("Sai giới hạn đồng thời.")
    # Serialize short allocation transactions across replicas, never the AI call.
    db.execute("SELECT pg_advisory_xact_lock(8701614)")
    active=db.execute("""SELECT node,project,scope,kind FROM jobs
        WHERE state IN ('leased','running')""").fetchall()
    if sum(r["node"]==node for r in active)>=capacity:
        return {}
    pending=db.execute("""SELECT id,project,provider,kind,task,scope,meta,parent FROM jobs
            WHERE node=%s AND state='queued' AND created>now()-interval '24 hours'
            ORDER BY created,id FOR UPDATE SKIP LOCKED""",(node,)).fetchall()
    for job in pending:
        if (catalog.get(job["project"])!=job["scope"]
                or not orchestrate.permitted(job["scope"],job["kind"],job["provider"])):
            db.execute("UPDATE jobs SET state='stale',task='' WHERE id=%s",(job["id"],))
            if job["kind"] in ("branch","publish") and not job["meta"].get("issue"):
                orig=db.execute("SELECT * FROM jobs WHERE id=%s",(job["parent"],)).fetchone()
                if orig:
                    multitask.refresh(db,orig)
            continue
        if job["kind"] in WRITES and any(r["kind"] in WRITES and repo_match(r,job) for r in active):
            continue
        job["ticket"]=secrets.token_hex(24)
        db.execute("""UPDATE jobs SET state='leased',ticket=%s,deadline=now()+interval '60 seconds'
                      WHERE id=%s""",(job["ticket"],job["id"]))
        return job
    return {}


def rpc(db, token, data):
    node = data.get("node","")
    rec = db.execute("SELECT * FROM nodes WHERE name=%s AND expires>now() FOR UPDATE",(node,)).fetchone()
    if not rec or not token or not hmac.compare_digest(digest(token),rec["credential"]):
        raise PermissionError()
    op = data["op"]
    expire(db)
    if op == "ping":
        return {"ok":True}
    guard.actor(db,"worker:"+node)
    if op=="heartbeat":
        metrics=operations.validate_metrics(data["metrics"])
        db.execute("UPDATE nodes SET seen=now(),metrics=%s WHERE name=%s",(json.dumps(metrics),node))
        return {"ok":True}
    if op=="rotate":
        new=data["replacement"]
        if not re.fullmatch("[a-f0-9]{64}",new) or new==token:
            raise ValueError()
        db.execute("UPDATE nodes SET credential=%s,expires=now()+interval '90 days' WHERE name=%s",(digest(new),node))
        guard.record(db,"worker:"+node,"rotate",node)
        return {"ok":True}
    if guard.stopped(db,True):
        return {} if op=="claim" else {"ok":False}
    if op == "claim":
        catalog = data["catalog"]
        if not catalog_ok(catalog):
            raise ValueError()
        db.execute("UPDATE nodes SET seen=now(),catalog=%s WHERE name=%s",(json.dumps(catalog),node))
        return dispatch(db,node,catalog,data.get("capacity",1))
    where = " WHERE node=%s AND id=%s AND ticket=%s AND deadline>clock_timestamp()"
    args = (node,data["id"],data["ticket"])
    if op=="recover":
        row=db.execute("SELECT id,project,provider,kind,task,scope,meta,parent FROM jobs"+where+
                       " AND state='running' FOR UPDATE",args).fetchone()
        return {"ok":bool(row),"job":row}
    if op=="uncertain":
        changed=db.execute("UPDATE jobs SET state='uncertain',task='',ticket=NULL"+where+
                           " AND state='running'",args).rowcount
        return {"ok":bool(changed)}
    if op=="session":
        return sessionhub.pulse(db,data,where,args)
    if op=="gate":
        stage=data["stage"]
        if not guard.clean(stage,120):
            raise ValueError()
        row=db.execute("SELECT suspended,kind,meta FROM jobs"+where+" AND state='running' FOR UPDATE",args).fetchone()
        if not row or row["suspended"]:
            return {"ok":bool(row),"paused":bool(row)}
        extra={}
        if "steps" in data:
            steps=data["steps"]
            if (row["kind"]!="batch" or not isinstance(steps,list)
                    or len(steps)!=len(row["meta"]["tasks"]) or any(x not in
                    ("waiting","running","done","failed","blocked","simulated") for x in steps)):
                raise ValueError("Sai tiến độ.")
            extra["progress"]=steps
        changed=db.execute("UPDATE jobs SET stage=%s,meta=meta||%s::jsonb,updated=now()"+where+
                           " AND state='running'",(stage,json.dumps(extra),*args)).rowcount
    elif op=="begin":
        row=db.execute("SELECT * FROM jobs"+where+" AND state='leased' FOR UPDATE",args).fetchone()
        if not row:
            return {"ok":False}
        try:
            issue=orchestrate.issue_payload(PRIVATE,row)
        except ValueError:
            db.execute("UPDATE jobs SET state='stale',task='' WHERE id=%s",(row["id"],))
            return {"ok":False}
        baseline=3600 if row["kind"]=="batch" else 900
        seconds=data.get("seconds",baseline)
        if type(seconds) is not int or not baseline<=seconds<=86400:
            raise ValueError("Thời hạn không hợp lệ.")
        changed=db.execute("UPDATE jobs SET state='running',deadline=now()+%s*interval '1 second'"+where+
                           " AND state='leased'",(seconds,*args)).rowcount
        return {"ok":bool(changed),"issue":issue}
    elif op == "finish":
        state,artifact=data["state"],data.get("artifact","")
        if state not in ("done","simulated","failed","stale") or not re.fullmatch(r"(?:[a-f0-9]{16})?",artifact):
            raise ValueError()
        notice=data.get("notice","")
        if not isinstance(notice,str) or (notice and notice not in metering.NOTICES):
            raise ValueError("Sai mã cảnh báo.")
        result=data.get("result","")
        if not guard.clean(result,2150,True) or len(result.encode("utf-16-le"))>6900:
            result=""
        changed=db.execute("""UPDATE jobs SET state=%s,artifact=%s,task='',
            result=CASE WHEN scope->'rights'->>'results'='true' THEN %s ELSE '' END
            """+where+" AND state='running' RETURNING *",(state,artifact,result,*args)).fetchone()
        if changed:
            if notice:
                db.execute("UPDATE jobs SET meta=meta||%s::jsonb WHERE id=%s",
                           (json.dumps({"budget_notice":notice}),changed["id"]))
            summary=data.get("summary")
            if (changed["kind"] in ("sync","batch","code") and changed["scope"].get("rights",{}).get("results")
                    and guard.clean(summary,600,True)):
                db.execute("UPDATE jobs SET meta=meta||%s::jsonb WHERE id=%s",
                           (json.dumps({"review":summary}),changed["id"]))
            orchestrate.followup(db,changed,dict(data,result=changed["result"]))
        if not changed:
            changed = db.execute("""SELECT 1 FROM jobs WHERE node=%s AND id=%s AND ticket=%s
                                    AND state=%s AND artifact=%s""",(*args,state,artifact)).fetchone()
    else:
        raise ValueError()
    return {"ok":bool(changed)}


def describe(row):
    return f"{row['id']} · {row['node']}/{row['project']} · {row['kind']} {row['provider']} · {row['state']}"


def incoming(db, update, bot, owner):
    """Return API calls only after the database transaction commits."""
    cb = update.get("callback_query")
    msg = cb.get("message",{}) if cb else update.get("message",{})
    sender, chat = (cb or msg).get("from",{}), msg.get("chat",{})
    if (sender.get("id")!=owner or sender.get("is_bot") or chat.get("id")!=owner
            or chat.get("type")!="private" or "forward_origin" in msg or "via_bot" in msg):
        return []
    text = cb.get("data","") if cb else msg.get("text","").strip()
    guard.actor(db,"owner:"+str(owner))
    calls=orchestrate.control(db,text,bot,owner,cb,msg)
    if calls is not None:
        return calls
    match = re.fullmatch(r"/(approve|cancel)_("+ID+r")",text)
    args = {"chat_id":owner, "link_preview_options":{"is_disabled":True}}
    if match:
        key = match[2]
        row = db.execute("""SELECT *,deadline>now() AS valid FROM jobs WHERE id=%s AND bot=%s
                          AND owner_id=%s FOR UPDATE""",(key,bot,owner)).fetchone()
        result = "Đã xử lý hoặc hết hạn."
        calls = []
        if (row and row["valid"] and row["message"] and
                ((cb and msg.get("message_id")==row["message"]) or
                 (not cb and msg.get("date",0)>=int(row["created"].timestamp()))) and
                (row["state"]=="approval" or (row["state"] in ("queued","paused") and match[1]=="cancel"))):
            state = "queued" if match[1]=="approve" else "cancelled"
            db.execute("""UPDATE jobs SET state=%s,deadline=created+interval '24 hours',
                task=CASE WHEN %s='cancelled' THEN '' ELSE task END WHERE id=%s""",(state,state,key))
            result = "Đã xếp hàng · "+key if state=="queued" else "Đã hủy · "+key
            buttons=[]
            if state=="queued" and row["kind"]=="batch":
                buttons=[[dict(text=t,callback_data=f"/{op}_{key}") for t,op in group]
                         for group in ((("Tiến độ","group"),("Hủy","cancelrun")),
                                       (("Tạm dừng","pause"),("Tiếp tục","resume")))]
            calls.append(("editMessageText",dict(args,message_id=row["message"],text=result,
                                                   reply_markup={"inline_keyboard":buttons}),None))
        if cb:
            calls.insert(0,("answerCallbackQuery",dict(callback_query_id=cb["id"],text=result),None))
        elif not calls:
            calls.append(("sendMessage",dict(args,text=result),None))
        return calls
    if cb:
        return []
    key = None
    reply = HELP
    parts = text.split(maxsplit=4)
    if text=="/workers":
        rows = db.execute("SELECT name,catalog,seen>now()-interval '45 seconds' AS online FROM nodes ORDER BY name")
        reply = "\n".join(f"{r['name']} · {'online' if r['online'] else 'offline'} · "+
            ", ".join(n+" ("+", ".join(s["models"])+")" for n,s in r["catalog"].items())
            for r in rows)[:1900] or "Chưa đăng ký worker."
    elif text=="/queue":
        rows=db.execute("SELECT * FROM jobs WHERE bot=%s AND owner_id=%s AND kind<>'menu' ORDER BY created DESC LIMIT 10",(bot,owner))
        reply = "\n".join(map(describe,rows)) or "Hàng đợi trống."
    elif len(parts)==5 and parts[0] in ("/review","/plan","/code","/project"):
        kind,node,project,provider,task=parts
        return orchestrate.create(db,bot,owner,node,project,provider,kind[1:],task)
    return [("sendMessage",dict(args,text=reply),key)]


def handle(api, update, bot, owner):
    with connect() as db:
        if not db.execute("""INSERT INTO offsets VALUES (%s,%s) ON CONFLICT(bot)
                DO UPDATE SET pos=excluded.pos WHERE offsets.pos<excluded.pos RETURNING pos""",
                (bot,update["update_id"]+1)).fetchone():
            return
        calls=incoming(db,update,bot,owner)
    deliver(api,calls)


def deliver(api,calls):
    for method,args,key in calls:
        try:
            sent=api.call(method,**args)
            if key:
                with connect() as db:
                    db.execute("UPDATE jobs SET message=%s WHERE id=%s",(sent["message_id"],key))
        except Exception as exc:
            print("Telegram",method,type(exc).__name__,flush=True)


def poll():
    import service
    session=None
    while not STOP.is_set():
        try:
            with connect() as db:
                expire(db)
            path=PRIVATE/"bot.json"
            if not path.is_file():
                session=None
                STOP.wait(5)
                continue
            cfg=json.loads(path.read_text())
            if session!=cfg:
                api=flow.Telegram(cfg["token"])
                bot=service.identity(api)["id"]
                owner=cfg["owner"]
                with connect() as db:
                    db.execute("""UPDATE jobs SET state=CASE WHEN state='running' THEN 'uncertain' ELSE 'cancelled' END,
                        task='',ticket=NULL WHERE (bot<>%s OR owner_id<>%s)
                        AND state IN ('selecting','approval','queued','paused','leased','running')""",(bot,owner))
                session=cfg
            with connect() as db:
                pos=db.execute("SELECT pos FROM offsets WHERE bot=%s",(bot,)).fetchone()
                prompts=db.execute("""SELECT * FROM jobs WHERE bot=%s AND owner_id=%s AND state='approval'
                    AND message IS NULL AND deadline>now() ORDER BY created LIMIT 10""",(bot,owner)).fetchall()
                messages=db.execute("""SELECT * FROM jobs WHERE bot=%s AND owner_id=%s
                    AND NOT notified AND state=ANY(%s) ORDER BY created LIMIT 10""",
                    (bot,owner,list(FINAL))).fetchall()
            for row in prompts:
                deliver(api,orchestrate.approval(row))
            for row in messages:
                text=describe(row)
                if row["kind"]=="batch":
                    text+="\n/group_"+row["id"]
                    if row["state"] in ("failed","expired","stale","cancelled"):
                        text+=" · /replan_"+row["id"]
                if isinstance(row["meta"],dict) and row["meta"].get("review"):
                    text+="\nReview · "+row["meta"]["review"]
                notice=metering.NOTICES.get(row["meta"].get("budget_notice"))
                if notice:
                    text+="\n"+notice
                if row["artifact"]:
                    text+="\nDiff · "+row["artifact"]
                if row["result"]:
                    text+="\n"+row["result"]
                if len(text.encode("utf-16-le"))>8100:
                    text=describe(row)+"\nXem /job_"+row["id"]
                try:
                    api.call("sendMessage",chat_id=owner,text=text,link_preview_options={"is_disabled":True})
                except Exception as exc:
                    print("Telegram result",type(exc).__name__,flush=True)
                    continue
                with connect() as db:
                    db.execute("UPDATE jobs SET notified=true WHERE id=%s",(row["id"],))
            for update in api.call("getUpdates",offset=pos["pos"] if pos else 0,timeout=8,
                                   allowed_updates=["message","callback_query"]):
                handle(api,update,bot,owner)
            operations.FAILURES.discard("API Telegram")
        except Exception as exc:
            operations.FAILURES.add("API Telegram")
            print("Scheduler",type(exc).__name__,flush=True)
            STOP.wait(5)


def dashboard(db):
    rows=db.execute("SELECT name,seen,catalog,seen>now()-interval '45 seconds' AS online FROM nodes ORDER BY name")
    workers=[(r["name"],"Online" if r["online"] else "Offline",", ".join(r["catalog"]),str(r["seen"] or "—"))
             for r in rows]
    jobs=db.execute("""SELECT id,node,project,kind,provider,state,artifact FROM jobs ORDER BY created DESC LIMIT 50""")
    def table(labels,rows):
        head="".join("<th>"+l+"</th>" for l in labels)
        body="".join("<tr>"+"".join("<td>"+html.escape(str(v or "—"))+"</td>" for v in row)+"</tr>" for row in rows)
        return "<div><table><tr>"+head+"</tr>"+(body or '<tr><td colspan="7">Chưa có dữ liệu</td></tr>')+"</table></div>"
    return ("""<!doctype html><html lang="vi"><meta charset="utf-8"><meta http-equiv="refresh" content="15">
    <meta name="viewport" content="width=device-width, initial-scale=1"><title>HybridAI · Điều phối</title>
    <style>body{background:#f3f6f9;color:#162d3a;font:15px system-ui;max-width:1120px;margin:5vh auto;padding:0 4%}
    h1{font-size:28px}h2{font-size:18px;margin-top:36px}div{overflow:auto;border-radius:12px;border:1px solid #dce5eb}
    table{border-collapse:collapse;width:100%;white-space:nowrap;background:white}td,th{padding:14px;text-align:left}
    th{background:#153e47;color:white}td{border-top:1px solid #e1e8ec}small{color:#4c6372}</style>
    <h1>HybridAI · Điều phối</h1><small>Tự cập nhật mỗi 15 giây · Duyệt tác vụ trong Telegram</small><h2>Worker</h2>"""
    +table(["Máy","Kết nối","Dự án","Liên lạc gần nhất"],workers)+"<h2>50 tác vụ gần nhất</h2>"
    +table(["Mã","Máy","Dự án","Loại","AI","Trạng thái","Diff"],[r.values() for r in jobs])+"</html>").encode()


AUTH_LOCK=threading.Lock()
AUTH_FAILS={}
WORKER_AUTH_FAILS={}


def _rate_limited(bucket,client_ip,limit):
    now=time.monotonic()
    with AUTH_LOCK:
        hits=[t for t in bucket.get(client_ip,()) if now-t<60]
        if hits:
            bucket[client_ip]=hits
        else:
            bucket.pop(client_ip,None)
        return len(hits)>=limit


def _rate_failed(bucket,client_ip,cap):
    now=time.monotonic()
    with AUTH_LOCK:
        hits=[t for t in bucket.get(client_ip,()) if now-t<60]+[now]
        bucket[client_ip]=hits[-cap:]
        if len(bucket)>256:
            del bucket[next(iter(bucket))]


def auth_limited(client_ip):
    return _rate_limited(AUTH_FAILS,client_ip,10)


def auth_failed(client_ip):
    _rate_failed(AUTH_FAILS,client_ip,12)


def worker_auth_limited(client_ip):
    return _rate_limited(WORKER_AUTH_FAILS,client_ip,20)


def worker_auth_failed(client_ip):
    _rate_failed(WORKER_AUTH_FAILS,client_ip,24)


class BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads=True

    def __init__(self,address,handler,limit=32):
        self._slots=threading.BoundedSemaphore(limit)
        super().__init__(address,handler)

    def process_request(self,request,client_address):
        if not self._slots.acquire(timeout=5):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self,request,client_address):
        try:
            super().process_request_thread(request,client_address)
        finally:
            self._slots.release()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self,*args):
        pass

    def respond(self,status,body=b"",mime="application/json"):
        self.send_response(status)
        if status==401 and self.command=="GET":
            self.send_header("WWW-Authenticate",'Basic realm="HybridAI"')
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path=="/health":
            try:
                with connect() as db:
                    db.execute("SELECT 1 FROM nodes LIMIT 1")
                return self.respond(200,b'{"ok":true}')
            except Exception:
                return self.respond(503,b'{"ok":false}')
        client_ip=self.client_address[0]
        if auth_limited(client_ip):
            return self.respond(429,b'{"error":"too many attempts"}')
        auth=base64.b64encode(b"admin:"+(PRIVATE/"dashboard").read_bytes().strip()).decode()
        if not hmac.compare_digest(self.headers.get("Authorization",""),"Basic "+auth):
            auth_failed(client_ip)
            return self.respond(401)
        try:
            with connect() as db:
                page=dashboard(db)
        except Exception as exc:
            print(time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"Dashboard error",type(exc).__name__,flush=True)
            return self.respond(503,b'{"error":"unavailable"}')
        self.respond(200,page,"text/html; charset=utf-8")

    def do_POST(self):
        client_ip=self.client_address[0]
        if worker_auth_limited(client_ip):
            return self.respond(429,b'{"error":"too many attempts"}')
        auth=self.headers.get("Authorization","")
        if self.path!="/worker" or not auth.startswith("Bearer "):
            worker_auth_failed(client_ip)
            return self.respond(401)
        try:
            self.connection.settimeout(10)
            size=int(self.headers.get("Content-Length") or "0")
            if not 1<=size<=65536:
                return self.respond(413)
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                return self.respond(400)
            with connect() as db:
                result=rpc(db,auth[7:],data)
        except PermissionError:
            worker_auth_failed(client_ip)
            return self.respond(403)
        except (ValueError,KeyError,TypeError,json.JSONDecodeError):
            return self.respond(400)
        except Exception as exc:
            print(time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"Worker RPC error",type(exc).__name__,flush=True)
            return self.respond(503,b'{"error":"unavailable"}')
        self.respond(200,json.dumps(result).encode())


if __name__=="__main__":
    with connect() as db:
        db.execute(SCHEMA)
    for fn in (operations.monitor,operations.issues_loop):
        threading.Thread(target=fn,args=(connect,PRIVATE,STOP),daemon=True).start()
    threading.Thread(target=poll,daemon=True).start()
    httpd=BoundedHTTPServer(("0.0.0.0",8080),Handler)
    def shutdown(*_):
        STOP.set()
        threading.Thread(target=httpd.shutdown,daemon=True).start()
    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    try:
        httpd.serve_forever()
    finally:
        STOP.set()
        httpd.server_close()
        close_pool()
