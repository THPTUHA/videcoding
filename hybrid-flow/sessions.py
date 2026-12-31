"""Per-invocation tmux supervisor. Only small, typed status events reach Telegram."""
from contextlib import contextmanager, suppress
from contextvars import ContextVar
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

KEY=r"(?:[a-f0-9]{12}|[a-f0-9]{16})(?:_[0-7])?"
COMMAND=re.compile(r"/(logs|status|pause|resume|stop) ("+KEY+r")")
LABEL={"starting":"Đang mở","running":"Đang chạy","paused":"Tạm dừng",
       "done":"Hoàn tất","failed":"Lỗi","stopped":"Đã dừng","lost":"Mất kết nối"}
ACTIVE={"starting","running","paused"}
ACTIONS={"pause":"pause","resume":"run","stop":"stop"}
HELP="/sessions · /status ID · /logs ID · /pause ID · /resume ID · /stop ID"
CURRENT=ContextVar("hybrid_tmux",default=None)
PREFIX="hybridai-"+str(os.getuid())+"-"
TIMEOUT=180


class Stopped(RuntimeError):
    pass


@contextmanager
def bind(worker,key,ai):
    manager=getattr(worker,"tmux",None)
    if not isinstance(manager,Manager) or ai not in ("codex","claude"):
        yield
        return
    token=CURRENT.set((manager,key,ai))
    try:
        yield
    finally:
        CURRENT.reset(token)


def transition(record,state):
    if state==record.get("state"):
        return
    record["state"]=state
    record["events"]=(record.get("events",[])+[time.strftime("%H:%M:%S",time.gmtime())+" "+LABEL[state]])[-8:]


def describe(key,row,logs=False):
    text=f"{key} · {row['ai']} · {LABEL[row['state']]}"
    if row["state"] in ACTIVE:
        action=row["action"]
        if action=="stop":
            text+=" · đang yêu cầu dừng"
        elif action=="pause" and row["state"]!="paused":
            text+=" · chờ tạm dừng"
        elif action=="run" and row["state"]=="paused":
            text+=" · chờ tiếp tục"
    if logs:
        text+="\nNhật ký UTC\n"+"\n".join(row["events"])
    return text


def control(row,op):
    if row["state"] not in ACTIVE or row["action"]=="stop":
        return "Phiên đã đóng hoặc đang dừng."
    row["action"]=ACTIONS[op]
    return {"pause":"Đã yêu cầu tạm dừng. Phiên có giới hạn thời gian tạm dừng.",
            "resume":"Đã yêu cầu tiếp tục.","stop":"Đã yêu cầu dừng và bỏ kết quả CLI."}[op]


class Manager:
    """One local bot owner, or one authenticated Cloud job with its own ticket."""
    def __init__(self,remote=None):
        self.remote=remote
        self.lock=threading.Lock()
        self.rows={}

    def command(self,text):
        with self.lock:
            if text=="/sessions":
                lines=[describe(k,r) for k,r in self.rows.items() if r["state"] in ACTIVE]
                return "\n".join(lines) or "Không có phiên tmux đang chạy."
            match=COMMAND.fullmatch(text)
            if not match:
                return None
            op,key=match.groups()
            row=self.rows.get(key)
            if not row:
                return "Không tìm thấy phiên tmux."
            if op in ACTIONS:
                return control(row,op)
            return describe(key,row,op=="logs")

    def update(self,key,ai,state):
        if self.remote:
            action=self.remote(key,ai,state)
            if action not in ("pause","run","stop"):
                raise RuntimeError("Mất quyền điều khiển phiên.")
            return action
        with self.lock:
            if state=="starting":
                if key in self.rows:
                    raise ValueError("Mã phiên đã tồn tại.")
                if len(self.rows)>=32:
                    old=next(k for k,v in self.rows.items() if v["state"] not in ACTIVE)
                    del self.rows[old]
                self.rows[key]=dict(ai=ai,action="run")
            return update(self.rows[key],state)


def update(row,state,group_pause=False):
    action=row["action"]
    if action!="stop" and group_pause:
        action="pause"
    if state=="done" and action!="run":
        return action
    transition(row,state)
    return action


def packet(stream,data):
    stream.write(json.dumps(data,ensure_ascii=False).encode()+b"\n")
    stream.flush()


def receive(stream):
    line=stream.readline(16*1024*1024)
    if not line.endswith(b"\n"):
        raise RuntimeError("Mất kết nối phiên tmux.")
    return json.loads(line)


def pane(path):
    # This process owns the CLI process group. Only it can signal that group.
    def interrupted(*_):
        raise SystemExit(1)
    signal.signal(signal.SIGHUP,interrupted)
    signal.signal(signal.SIGTERM,interrupted)
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(25)
        peer.connect(path)
        with peer.makefile("rwb") as stream:
            req=receive(stream)
            print("HybridAI",req["id"],req["ai"],"· chỉ xem tiến độ",flush=True)
            with tempfile.TemporaryFile() as prompt_file, tempfile.TemporaryFile() as err_file:
                prompt_file.write(req["prompt"].encode())
                prompt_file.flush()
                prompt_file.seek(0)
                proc=subprocess.Popen(req["argv"],stdin=prompt_file,stdout=subprocess.PIPE,
                                      stderr=err_file,start_new_session=True,env=req["env"])
                try:
                    paused=False
                    last=None
                    started=time.monotonic()
                    while time.monotonic()-started<req["wall"]:
                        command=receive(stream)
                        if command=="stop":
                            with suppress(ProcessLookupError):
                                os.killpg(proc.pid,signal.SIGKILL)
                            proc.wait()
                            packet(stream,dict(state="stopped"))
                            return
                        if command not in ("run","pause"):
                            raise ValueError()
                        if paused!=(command=="pause"):
                            paused=not paused
                            os.killpg(proc.pid,signal.SIGSTOP if paused else signal.SIGCONT)
                        state="paused" if paused else "running"
                        elapsed=int(time.monotonic()-started)
                        if last!=(state,elapsed):
                            print(f"{elapsed:3}s · {LABEL[state]}",flush=True)
                            last=(state,elapsed)
                        try:
                            output,_=proc.communicate(timeout=.25)
                        except subprocess.TimeoutExpired:
                            packet(stream,dict(state=state))
                            continue
                        if proc.returncode or not output.strip() or len(output)>2_000_000:
                            err_file.seek(0,os.SEEK_END)
                            err_file.seek(max(0,err_file.tell()-2048))
                            tail=err_file.read(2048).decode("utf-8","replace")
                            packet(stream,dict(state="failed",code=proc.returncode,err=tail))
                        else:
                            packet(stream,dict(state="done",output=output.decode("utf-8","replace")))
                        return
                finally:
                    if proc.returncode is None:
                        with suppress(ProcessLookupError):
                            os.killpg(proc.pid,signal.SIGKILL)
                        proc.wait()


class Timer:
    def __init__(self,limit,allowance):
        self.limit=limit
        self.allowance=allowance
        self.start=self.last=time.monotonic()
        self.paused=0

    def alive(self,paused):
        now=time.monotonic()
        if paused:
            self.paused=min(self.allowance,self.paused+now-self.last)
        self.last=now
        return now-self.start-self.paused<self.limit


def run(manager,key,ai,argv,prompt,env):
    if not re.fullmatch(KEY,key) or ai not in ("codex","claude"):
        raise ValueError("Sai mã phiên hoặc AI.")
    tmux=shutil.which("tmux")
    if not tmux:
        raise ValueError("Cần cài tmux trên worker.")
    import metering
    entry=metering.CURRENT.get()
    cfg=entry["policy"] if entry and "policy" in entry else metering.policy()
    timer=Timer(metering.timeout() if entry else TIMEOUT,cfg["pause"])
    action=manager.update(key,ai,"starting")
    try:
        while action=="pause":
            if not timer.alive(True):
                raise TimeoutError("Phiên tmux quá hạn.")
            time.sleep(1 if manager.remote else .2)
            action=manager.update(key,ai,"paused")
        if action=="stop":
            raise Stopped()
        with tempfile.TemporaryDirectory(prefix=PREFIX+key+"-",dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as listener:
            endpoint=tmp+"/ipc"
            listener.bind(endpoint)
            listener.listen(1)
            listener.settimeout(10)
            base=[tmux,"-f","/dev/null","-S",tmp+"/tmux"]
            try:
                subprocess.run(base+["new-session","-d","-s","hybrid-"+key,"-c",tmp,
                               sys.executable,"-I","-B",str(Path(__file__).resolve()),"pane",endpoint],
                               check=True,capture_output=True,timeout=10,env=dict(env,SHELL="/bin/sh"))
                peer,_=listener.accept()
                with peer,peer.makefile("rwb") as stream:
                    peer.settimeout(10)
                    packet(stream,dict(id=key,ai=ai,argv=argv,prompt=prompt,env=env,wall=timer.limit+timer.allowance))
                    sent=0
                    last=None
                    while timer.alive(last=="paused"):
                        packet(stream,action)
                        report=receive(stream)
                        if action=="stop":
                            raise Stopped()
                        state=report["state"]
                        if state=="failed":
                            import providers
                            providers.log_cli_error(ai,report.get("code"),report.get("err",""),prompt)
                            raise RuntimeError("CLI không trả kết quả.")
                        if state=="done":
                            while timer.alive(action=="pause"):
                                action=manager.update(key,ai,"done")
                                if action=="run":
                                    return report["output"]
                                if action=="stop":
                                    raise Stopped()
                                manager.update(key,ai,"paused")
                                time.sleep(1 if manager.remote else .2)
                            break
                        if not manager.remote or state!=last or time.monotonic()-sent>=1.5:
                            action=manager.update(key,ai,state)
                            sent=time.monotonic()
                            last=state
                    raise TimeoutError("Phiên tmux quá hạn.")
            finally:
                with suppress(OSError,subprocess.SubprocessError):
                    subprocess.run(base+["kill-server"],timeout=3,capture_output=True,env=env)
    except BaseException as exc:
        with suppress(Exception):
            manager.update(key,ai,"stopped" if isinstance(exc,Stopped) else "failed")
        raise


def sockets():
    for folder in Path("/tmp").glob(PREFIX+"*"):
        match=re.fullmatch(PREFIX+"("+KEY+r")-[\w-]+",folder.name)
        if not match or folder.is_symlink():
            continue
        with suppress(OSError):
            info=folder.stat()
            path=folder/"tmux"
            if info.st_uid==os.getuid() and not info.st_mode&0o077 and path.is_socket() and not path.is_symlink():
                yield match[1],str(path)


def enabled(base):
    file=base/"tmux.json"
    return file.is_file() and json.loads(file.read_text()).get("enabled") is True


def demo():
    """Exercise the same supervisor and control path without credentials or a real model."""
    from concurrent.futures import ThreadPoolExecutor
    import secrets
    manager=Manager()
    key=secrets.token_hex(6)
    env={k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
    print("Mô phỏng Codex bằng Python cục bộ ·",key,flush=True)
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(run,manager,key,"codex",[sys.executable,"-I","-c","import time;time.sleep(25)"],
                           "demo",env)
        try:
            for state,command in (("running","pause"),("paused","resume"),("running","stop")):
                deadline=time.monotonic()+10
                while LABEL[state] not in manager.command("/status "+key):
                    if future.done():
                        future.result()
                        raise RuntimeError("Phiên mô phỏng kết thúc sớm.")
                    if time.monotonic()>=deadline:
                        raise TimeoutError("Chờ phản hồi tmux quá lâu.")
                    time.sleep(.1)
                print(manager.command("/status "+key),flush=True)
                print(manager.command("/"+command+" "+key),flush=True)
            try:
                future.result(timeout=8)
            except Stopped:
                print(manager.command("/logs "+key))
                print("✓ Đã kiểm tra tạm dừng, tiếp tục và dừng phiên tmux.")
                return
            raise RuntimeError("Chưa xác minh được lệnh dừng.")
        finally:
            manager.command("/stop "+key)


def main(args):
    import deploy
    if args==["demo"]:
        return demo()
    if args in (["on"],["off"]):
        enable=args==["on"]
        if enable:
            import dependencies
            dependencies.ensure(["tmux"],dependencies.confirm)
        deploy.BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
        deploy.save_json(deploy.BASE/"tmux.json",dict(enabled=enable))
        print("Đã bật tmux cho lượt coding tiếp theo." if enable else "Đã tắt tmux cho lượt coding tiếp theo.")
        return
    if not args:
        print("tmux ·","bật" if enabled(deploy.BASE) else "tắt")
        print("\n".join(key for key,_ in sockets()) or "Không có phiên tmux đang chạy.")
        return
    if len(args)==2 and args[0]=="attach" and re.fullmatch(KEY,args[1]):
        for key,path in sockets():
            if key==args[1]:
                subprocess.run(["tmux","-S",path,"attach-session","-r","-t","=hybrid-"+key],
                               env={k:v for k,v in os.environ.items() if k not in ("TMUX","TMUX_PANE")},check=True)
                return
        raise ValueError("Không tìm thấy phiên trên worker này.")
    raise ValueError("Dùng sessions, sessions on, sessions off, sessions demo hoặc sessions attach ID.")


if __name__=="__main__" and len(sys.argv)==3 and sys.argv[1]=="pane":
    try:
        pane(sys.argv[2])
    except Exception:
        sys.exit(1)
