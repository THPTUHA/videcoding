"""One outbound worker. The hub cannot supply repository paths, shell commands or model settings."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
import fcntl
import hashlib
import http.client
import json
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

import coding
import deploy
import flow
import hub
import guard
import operations
import orchestrate
import multitask
import issues
import threading
import secrets
import providers
import service
import sessions
import metering
import studio
import recovery
import workers
from projects import Project,git

CONFIG = deploy.BASE/"node.json"
PORT = 18763


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.host)


@contextmanager
def channel(host, port=PORT, ssh=None, network=None):
    import vpn
    if network is not None:
        if host=="local":
            raise ValueError("Không dùng VPN cho worker cùng máy với Hub.")
        vpn.verify_peer(network)
        if network["mode"]=="tailscale":
            yield lambda: vpn.TailHTTPS(network)
            return
    if host=="local":
        yield lambda: http.client.HTTPConnection("127.0.0.1",port,timeout=15)
        return
    if not re.fullmatch(r"(?:[a-zA-Z0-9_][\w.-]*@)?[a-zA-Z0-9][a-zA-Z0-9_.-]{0,200}",host):
        raise ValueError("Dùng SSH alias hoặc user@host.")
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        path=Path(tmp)/"rpc"
        from provision import ssh_flags
        cmd=["/usr/bin/ssh",*ssh_flags(ssh or {}),*vpn.route_flags(network),"-NT","-oForwardAgent=no","-oBatchMode=yes","-oStrictHostKeyChecking=yes",
             "-oExitOnForwardFailure=yes","-oServerAliveInterval=15","-oServerAliveCountMax=3",
             "-oConnectTimeout=10","-oControlMaster=no","-oControlPath=none",
             "-L",str(path)+":127.0.0.1:"+str(port),host]
        proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    break
                if path.exists():
                    yield lambda: UnixHTTP(str(path),timeout=15)
                    return
                time.sleep(.1)
            raise RuntimeError("Không mở được đường hầm SSH. Kiểm tra SSH key và known_hosts.")
        finally:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


class Client:
    def __init__(self,transport,name,token):
        self.transport,self.name,self.token=transport,name,token

    def call(self,op,**data):
        conn=self.transport()
        try:
            payload=json.dumps(dict(data,node=self.name,op=op)).encode()
            conn.request("POST","/worker",payload,{"Authorization":"Bearer "+self.token,
                                                    "Content-Type":"application/json"})
            reply=conn.getresponse()
            if reply.status!=200:
                raise RuntimeError("Cloud HTTP "+str(reply.status))
            return json.loads(reply.read(65536))
        finally:
            conn.close()


def snapshot(name,spec,settings,config):
    entry=settings["projects"][name]
    if entry["root"]!=spec["root"]:
        raise ValueError("Đã đổi repo.")
    repo=Project(entry)
    pick=repo.pick(",".join(str(repo.names.index(p)+1) for p in spec["paths"]))
    if spec["code"]:
        coding.request(name,entry,pick.files)
    if spec["models"]!={m:config.models[m] for m in spec["models"]}:
        raise ValueError("Đã đổi model.")
    if any(guard.unsafe(p) or guard.unsafe(content) for p,content in pick.files.items()):
        raise ValueError("Phạm vi có dữ liệu nhạy cảm.")
    rights=guard.permissions(spec)
    if rights.get("origin"):
        remote=issues.origin(repo.root)
        if remote.host+"/"+remote.repo!=rights["origin"]:
            raise ValueError("Origin đã đổi.")
    identity={}
    if entry.get("studio"):
        identity["studio"]=studio.public(studio.validate(entry["studio"],spec["models"]))
    if spec["code"]:
        try:
            target=issues.origin(repo.root)
            canonical=(target.host+"/"+target.repo).casefold()
        except ValueError:
            canonical=sorted(git(repo.root,"rev-list","--max-parents=0","HEAD").decode().splitlines())
        identity["repository"]=guard.fingerprint(canonical)
    return dict(models=spec["models"],paths=list(pick.files),base=coding.head(repo.root),
        digest=hashlib.sha256(json.dumps(pick.files,sort_keys=True).encode()).hexdigest(),
        live=spec["live"],code=spec["code"],**identity,**({"rights":rights} if rights else {})),pick.files


def catalog(cfg):
    entries={}
    settings=deploy.load_settings()
    config=providers.Config(deploy.PROVIDERS)
    for name,spec in cfg["shares"].items():
        try:
            entries[name]=snapshot(name,spec,settings,config)[0]
        except (KeyError,ValueError,OSError,subprocess.SubprocessError):
            print("Tạm ngừng chia sẻ",name,flush=True)
    return entries


def prepare(cfg,job):
    name=job["project"]
    spec=cfg["shares"][name]
    config=providers.Config(deploy.PROVIDERS,",".join(spec["models"]))
    settings=deploy.load_settings()
    scope,files=snapshot(name,spec,settings,config)
    mode,task,kind=job["provider"],job["task"],job["kind"]
    git_action=kind in ("branch","publish")
    valid=guard.clean(task,2150,True) if git_action else guard.valid_task(task)
    if (scope!=job["scope"] or not orchestrate.permitted(scope,kind,mode)
            or not valid or not re.fullmatch(hub.ID,job["id"])):
        raise ValueError("Tác vụ ngoài quyền đã cấp.")
    selected={mode}
    if kind=="code":
        selected.update(scope.get("studio",{}).get("roles",{}).values())
    if kind=="batch":
        items=multitask.plan(job["meta"]["tasks"],scope)
        if items!=job["meta"]["tasks"]:
            raise ValueError("Phụ thuộc chưa được duyệt.")
        selected.update(t["ai"] for t in items)
    config=providers.Config(deploy.PROVIDERS,",".join(sorted(selected)))
    if config.models[mode]!=spec["models"][mode]:
        raise ValueError("Đã đổi model.")
    ready=providers.doctor(config) if spec["live"] and not git_action else dict.fromkeys(config.models)
    if not selected<=ready.keys():
        raise ValueError("AI chưa sẵn sàng.")
    plan=None if git_action else config.plan(mode,task,ready)
    req=coding.request(name,settings["projects"][name],files) if kind in ("code","batch","sync") or git_action else None
    worker=service.DailyWorker(config,ready,files,spec["live"])
    worker.studio=settings["projects"][name].get("studio",{})
    worker.scope=name+" · "+scope["base"][:12]
    return worker,flow.Pending(job["id"],task,time.monotonic()+300,plan,req)


def deadline(job,limits):
    kind=job["kind"]
    if kind=="batch":
        count=len(job["meta"]["tasks"])
        return max(3600,count*(limits["code"]+limits["test"]+limits["pause"])+
                   limits["review"]+limits["test"]+limits["pause"]+300)
    if kind=="code":
        data=job.get("scope",{}).get("studio",{})
        if data.get("roles"):
            per_round=(limits["code"]+limits["pause"])*(1+int("backup" in data["roles"]))
            return min(86400,max(900,(data["rounds"]+1)*(per_round+limits["test"]+limits["review"])+300))
    if kind in ("code","sync"):
        return max(900,limits["code"]+limits["test"]+limits["pause"]+180+
                   (limits["review"]+limits["pause"] if kind=="sync" else 0))
    if kind in ("review","project","plan"):
        return max(900,limits["review" if kind=="review" else "plan"]+180)
    return 900


def reconcile(client,cfg,base,verify):
    for journal in recovery.pending(base,"cloud"):
        d=journal.data
        if d["worker"]!=recovery.cloud_identity(cfg) or verify()!=cfg:
            continue
        args=dict(id=d["key"],ticket=d["ticket"])
        if not metering.policy(base)["recover"]:
            client.call("uncertain",**args)
            journal.clear()
            continue
        if "finish" in d:
            # Re-delivery has no external side effects. Never re-run Git or an AI call.
            if d["configuration"]==recovery.digest(cfg):
                client.call("finish",**args,**d["finish"])
            else:
                client.call("uncertain",**args)
            journal.clear()
            continue
        reply=client.call("recover",**args)
        if not reply["ok"]:
            journal.clear()
            continue
        job=dict(reply["job"],ticket=d["ticket"])
        if (job["kind"] in ("publish","branch") or job["meta"].get("issue")
                or not journal.safe(recovery.cloud_context(cfg,job))):
            client.call("uncertain",**args)
            journal.clear()
            continue
        result=step(client,cfg,base,verify,job,journal)
        if result in ("busy","uncertain"):
            raise RuntimeError("Chưa thể đối soát checkpoint.")


def step(client,cfg,base,verify=None,job=None,journal=None):
    if job is None:
        job=client.call("claim",catalog=catalog(cfg),capacity=workers.Pool(base).limit())
    if not job:
        return "idle"
    args=dict(id=job["id"],ticket=job["ticket"])
    try:
        worker,item=prepare(cfg,job)
    except (KeyError,OSError,ValueError,TypeError,subprocess.SubprocessError):
        if journal or client.call("begin",**args)["ok"]:
            client.call("finish",state="stale",**args)
        if journal:
            journal.clear()
        return "stale"
    lease=workers.Pool(base).claim([item],"Cloud")
    if not lease:
        return "busy"  # No begin acknowledgement. The lease can safely expire.
    with lease[2]:
        if verify and verify()!=cfg:
            return "lost"
        cfg_ops=metering.policy(base)
        if journal is None:
            if cfg_ops["recover"] and worker.live:
                journal=recovery.cloud_start(base,cfg,job)
            begin=client.call("begin",seconds=deadline(job,cfg_ops),**args)
            if not begin["ok"]:
                if journal:
                    journal.clear()
                return "lost"
        else:
            begin={"ok":True,"issue":{}}
        if journal:
            worker.journal=journal
        state,artifact,extra="failed","",{}
        interrupted=threading.Event()
        def control(op,**fields):
            try:
                return client.call(op,**fields)
            except (OSError,http.client.HTTPException,RuntimeError) as exc:
                if not str(exc).startswith("Cloud HTTP 4"):
                    interrupted.set()
                raise
        def progress(stage,steps=None):
            while True:
                if verify and verify()!=cfg:
                    raise RuntimeError("Quyền đã đổi.")
                reply=control("gate",stage=stage,**args,**({"steps":steps} if steps else {}))
                if not reply.get("ok"):
                    raise RuntimeError("Đã thu hồi quyền.")
                if not reply.get("paused"):
                    if journal:
                        journal.mark(stage)
                    return
                time.sleep(3)
        worker.progress=progress
        worker.report_steps=progress
        worker.cloud_base=base
        def pulse(key,ai,state):
            if verify and verify()!=cfg:
                raise RuntimeError("Quyền worker đã đổi.")
            reply=control("session",session=key,ai=ai,state=state,**args)
            if not reply.get("ok"):
                raise RuntimeError("Phiên không còn được cấp quyền.")
            return reply["action"]
        try:
            if journal:
                progress("Đối soát checkpoint")
            if worker.live and item.coding and sessions.enabled(base):
                worker.tmux=sessions.Manager(pulse)
            state,artifact,extra=orchestrate.execute(worker,item,job,begin)
        except Exception as exc:
            print("Lỗi thực thi",type(exc).__name__,flush=True)
        if journal and interrupted.is_set() and state=="failed":
            return "uncertain"
        notice=metering.notice(worker.alerts)
        if notice:
            extra["notice"]=notice
        if extra and verify and verify()!=cfg:
            state,extra="stale",{}
        if journal:
            journal.outgoing(dict(state=state,artifact=artifact,**extra))
        # Never re-run a started job, including after a lost HTTP response.
        for attempt in range(3):
            try:
                ok=client.call("finish",state=state,artifact=artifact,**extra,**args)["ok"]
                if journal:
                    journal.clear()
                return state if ok else "uncertain"
            except (OSError,RuntimeError,http.client.HTTPException):
                time.sleep(attempt+1)
        return "uncertain"


def load():
    if not CONFIG.is_file():
        raise ValueError("Cần cloud join HOST WORKER trước.")
    return json.loads(CONFIG.read_text())


def serve_jobs(client,cfg,base,verify):
    pool=workers.Pool(base)
    with ThreadPoolExecutor(max_workers=workers.MAX_WORKERS) as executor:
        active=set()
        while cfg==verify():
            for task in list(active):
                if task.done():
                    active.remove(task)
                    result=task.result()
                    if result!="idle":
                        print("Cloud",result,flush=True)
                    if result=="uncertain":
                        raise RuntimeError("Đối soát lại với Hub.")
            slots=pool.limit()
            if len(active)<slots and len(pool.snapshot()["active"])<slots:
                active.add(executor.submit(step,client,cfg,base,verify))
            if active:
                done,_=wait(active,timeout=1,return_when=FIRST_COMPLETED)
                if done and all(t.result() in ("idle","busy") for t in done):
                    time.sleep(4)
            else:
                time.sleep(2)


def run():
    deploy.trim_log(deploy.BASE/"node.log")
    previous=signal.getsignal(signal.SIGTERM)
    def handle_term(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM,handle_term)
    try:
        with (deploy.BASE/"node.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            delay=2
            while True:
                started=time.monotonic()
                try:
                    cfg=load()
                    token=(service.keychain_read(cfg["key"]) if sys.platform=="darwin"
                           else (deploy.BASE/cfg["key"]).read_text())
                    with channel(cfg["host"],ssh=cfg.get("ssh"),network=cfg.get("vpn")) as transport:
                        client=Client(transport,cfg["name"],token)
                        stop=threading.Event()
                        thread=threading.Thread(target=operations.heartbeat,args=(client,stop),daemon=True)
                        thread.start()
                        try:
                            reconcile(client,cfg,deploy.BASE,load)
                            serve_jobs(client,cfg,deploy.BASE,load)
                        finally:
                            stop.set()
                            thread.join(2)
                except Exception as exc:
                    print("Cloud mất kết nối",type(exc).__name__,flush=True)
                    if time.monotonic()-started>120:
                        delay=2
                    time.sleep(delay)
                    delay=min(60,delay*2)
    finally:
        signal.signal(signal.SIGTERM,previous)


def configure(args):
    if args.op=="join":
        if not re.fullmatch(hub.NAME,args.worker):
            raise ValueError("Tên worker không hợp lệ.")
        token=service.secret("Khóa riêng worker (ẩn): ")
        if not re.fullmatch("[a-f0-9]{64}",token):
            raise ValueError("Sai định dạng khóa worker.")
        with channel(args.host) as transport:
            if not Client(transport,args.worker,token).call("ping")["ok"]:
                raise ValueError("Chưa xác thực worker.")
        key="hybrid-ai.node."+hashlib.sha256(token.encode()).hexdigest()[:16]
        if sys.platform=="darwin":
            service.keychain_write(key,token)
        else:
            deploy.atomic(deploy.BASE/key,token.encode())
        deploy.save_json(CONFIG,dict(name=args.worker,host=args.host,key=key,shares={}))
        print("Đã kết nối. Cấp quyền từng dự án bằng cloud share.")
        return
    cfg=load()
    if args.op=="unshare":
        cfg["shares"].pop(args.project,None)
    else:
        settings=deploy.load_settings()
        if args.project not in settings["projects"]:
            raise ValueError("Chưa đăng ký dự án bằng project add.")
        entry=settings["projects"][args.project]
        paths=list(Project(entry).pick(args.select).files)
        config=providers.Config(deploy.PROVIDERS,args.allow)
        spec=dict(models=config.models,root=entry["root"],paths=paths,live=args.live,code=args.code)
        scope,_=snapshot(args.project,spec,settings,config)
        print(args.project,scope)
        print("Hub nhận tên file, model, mã băm, HEAD. Lệnh Telegram đã duyệt được thực thi trên máy này.")
        if args.live:
            print("LIVE cho phép gửi nội dung các file này đến AI đã chọn, kể cả khi bot cục bộ mô phỏng.")
            if set(providers.doctor(config))!=set(config.models):
                raise ValueError("AI chưa sẵn sàng.")
        if not sys.stdin.isatty() or input("Gõ SHARE "+args.project+" để cấp quyền: ")!="SHARE "+args.project:
            raise ValueError("Đã hủy.")
        cfg["shares"][args.project]=spec
    deploy.save_json(CONFIG,cfg)
    print("Đã cập nhật quyền. Worker sẽ đọc lại sau tác vụ hiện tại.")


def rotate():
    """Recover a lost rotation response by probing the staged credential first."""
    with (deploy.BASE/"node.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Dừng worker trước khi đổi khóa.") from None
        cfg=load()
        old=cfg["key"]
        if not re.fullmatch(r"hybrid-ai\.node\.[0-9a-f]+",old):
            raise ValueError("Sai tên khóa.")
        marker=deploy.BASE/(old+".rotating")
        def read(key):
            return service.keychain_read(key) if sys.platform=="darwin" else (deploy.BASE/key).read_text()
        if marker.exists():
            key=marker.read_text()
            if not re.fullmatch(r"hybrid-ai\.node\.[0-9a-f]{24}",key):
                raise ValueError("Sai dấu đổi khóa.")
        else:
            key="hybrid-ai.node."+secrets.token_hex(12)
            value=secrets.token_hex(32)
            if sys.platform=="darwin":
                service.keychain_write(key,value)
            else:
                deploy.atomic(deploy.BASE/key,value.encode())
            deploy.atomic(marker,key.encode())
        value=read(key)
        with channel(cfg["host"],ssh=cfg.get("ssh"),network=cfg.get("vpn")) as transport:
            new=Client(transport,cfg["name"],value)
            try:
                new.call("ping")
            except RuntimeError as exc:
                if str(exc)!="Cloud HTTP 403":
                    raise
                client=Client(transport,cfg["name"],read(old))
                if not client.call("rotate",replacement=value)["ok"] or not new.call("ping")["ok"]:
                    raise ValueError("Không xác nhận được khóa mới.")
            deploy.save_json(CONFIG,dict(cfg,key=key))
            marker.unlink()
            if old!=key:
                if sys.platform=="darwin":
                    service.keychain_delete(old)
                else:
                    (deploy.BASE/old).unlink(missing_ok=True)
        print("Đã đổi khóa worker. Khóa mới có hiệu lực 90 ngày.")
