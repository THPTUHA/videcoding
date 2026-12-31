"""A private, per-session browser console for the installed Mac worker."""
import argparse
from contextlib import contextmanager
from datetime import date
import fcntl
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser

import coding
import studio
import deploy
import flow
import providers
import pulls
import service
import tasks
from projects import Project, Snapshot, git

HERE = Path(__file__).resolve().parent
ASSETS = {"/": ("dashboard.html", "text/html"), "/dashboard.js": ("dashboard.js", "text/javascript"),
          "/dashboard.css": ("dashboard.css", "text/css")}


@contextmanager
def exclusive(name):
    with (deploy.BASE / name).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Đang có phiên khác hoạt động. Hãy thử lại sau.") from None
        yield


def recent(ledger, source):
    with ledger.connect() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM tasks ORDER BY ({tasks.ACTIVE}) DESC, rowid DESC LIMIT 40")
        return [dict(row, source=source, label=tasks.LABELS[row["state"]]) for row in rows]


def read_job(folder, key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{16}", key):
        raise ValueError("Mã bản sửa không hợp lệ.")
    path = folder/key/"job.json"
    if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Không tìm thấy bản sửa.")
    job = json.loads(path.read_text())
    return dict(id=key, project=job["project"], state=job["state"], base=job["base"],
                digest=job["digest"], updated=int(path.stat().st_mtime))


class Dashboard:
    def __init__(self, queue, sample, temp):
        self.queue, self.sample, self.temp = queue, sample, temp
        self.lock = threading.Lock()
        self.pending = None
        self.reviewed = None
        self.results = {}
        self.alerts = []
        self.alert_seq = 0

    def history(self, settings):
        rows = recent(self.queue.ledger, "Mac")
        if settings.get("owner") and settings.get("bot_id"):
            rows += recent(service.ledger(settings), "Telegram")
        return sorted(rows, key=lambda x: (x["finished"] is None, x["created"]), reverse=True)

    def state(self):
        settings = deploy.load_settings()
        worker = self.queue.worker
        projects = [dict(name=name, root=entry["root"], coding=bool(entry.get("coding")),
                         scope="Repo" if entry.get("repo") else "File đã chọn")
                    for name, entry in settings["projects"].items()]
        jobs = []
        for folder in [coding.JOBS, self.temp]:
            for path in folder.glob("*/job.json"):
                if re.fullmatch("[0-9a-f]{16}", path.parent.name):
                    jobs.append(read_job(folder, path.parent.name))
        usage = json.loads(service.BUDGET.read_text()) if service.BUDGET.exists() else {}
        used = usage.get("calls",0) if usage.get("date") == date.today().isoformat() else 0
        messages, _ = self.queue.drain()
        for message in messages:
            if message.startswith("/job_") and len(message) >= 17:
                self.results[message[5:17]] = message.partition("\n")[2]
            elif message.strip():
                self.alerts.append(message.strip())
                self.alerts = self.alerts[-10:]
                self.alert_seq += 1
        while len(self.results) > 50:
            del self.results[next(iter(self.results))]
        rows = self.history(settings)
        for row in rows:
            if row["source"] == "Mac":
                row["result"] = self.results.get(row["id"], "")
        for job in jobs:
            del job["digest"]
        return dict(projects=projects, jobs=sorted(jobs,key=lambda j:-j["updated"]),
                    tasks=rows, alerts=list(self.alerts), alert_seq=self.alert_seq, used=used, daily=service.daily_limit(), live=worker.live, workers=self.queue.pool.snapshot(),
                    bot=("Đang chạy" if deploy.active() else "Đã dừng") if settings.get("owner") else "Chưa ghép",
                    models={k:providers.NAMES[k] for k in worker.ready})

    def entry(self, name):
        if name == "sample":
            return self.sample
        entry = deploy.load_settings()["projects"].get(name)
        if not entry:
            raise ValueError("Không tìm thấy dự án.")
        return entry

    def preview(self, data):
        self.pending = None
        project, names, provider = data["project"], data["files"], data["provider"]
        task = data["task"].strip()
        kind = data["kind"]
        if (kind not in ("review","code") or not 1 <= len(task) <= 1200 or
                not isinstance(names,list) or not 1 <= len(names) <= 12 or
                not all(isinstance(name,str) for name in names)):
            raise ValueError("Chọn 1–12 file và nhập yêu cầu từ 1–1.200 ký tự.")
        worker = self.queue.worker
        if provider not in worker.ready:
            raise ValueError("AI chưa sẵn sàng.")
        entry = self.entry(project)
        repo = Project(entry)
        if not set(names) <= set(repo.names):
            raise ValueError("Danh sách file đã đổi. Chọn lại dự án.")
        selected = repo.pick(",".join(str(repo.names.index(n)+1) for n in names))
        if kind == "code":
            if project == "sample":
                raise ValueError("Dùng Thử Git diff cho dự án mẫu.")
            item = service.code_item(worker.config,worker.ready,project,entry,selected.files,provider,task)
        else:
            plan = worker.config.plan(provider,task,worker.ready)
            item = flow.Pending(secrets.token_hex(6),task,time.monotonic()+flow.TTL,plan)
        self.pending = (item,project,entry,selected)
        return dict(key=item.key, files=list(selected.files), size=selected.size, hash=selected.fingerprint,
                    provider=item.plan.describe(worker.config)+" "+studio.describe(studio.public(entry.get("studio")),kind), task=task, project=project,
                    commit=item.coding.base[:12] if item.coding else "", live=worker.live)

    def pull(self, data, review=False):
        key = data["id"]
        if not isinstance(key,str) or not re.fullmatch("[0-9a-f]{16}",key):
            raise ValueError("Mã bản sửa không hợp lệ.")
        demo = (self.temp/key).is_dir()
        registry = {"sample":self.sample} if demo else deploy.load_settings()["projects"]
        folder = self.temp if demo else coding.JOBS
        plan,patch = pulls.prepare(key,registry,folder)
        if not review:
            path = folder/key/"publication.json"
            link = ""
            if path.is_file():
                receipt = json.loads(path.read_text())
                if receipt["commit"]==plan.commit:
                    link = receipt["url"]
            return dict(summary=plan.describe(),title=plan.payload()["title"],files=plan.files,
                        digest=plan.digest,commit=plan.commit,demo=demo,link=link)
        worker = self.queue.worker
        if (data["digest"]!=plan.digest or data["commit"]!=plan.commit
                or data["provider"] not in worker.ready):
            raise ValueError("Bản sửa hoặc AI đã thay đổi. Mở lại bản xem trước.")
        route = worker.config.plan(data["provider"],pulls.REVIEW,worker.ready)
        snap = Snapshot(pulls.review_input(plan,patch),len(patch),plan.digest[:12])
        item = flow.Pending(secrets.token_hex(6),pulls.REVIEW,time.monotonic()+flow.TTL,route)
        self.pending = (item,plan.project,registry[plan.project],snap)
        return dict(key=item.key, files=list(snap.files), size=snap.size, hash=snap.fingerprint,
                    provider=route.describe(worker.config), task=item.task, project=plan.project,
                    commit=plan.commit[:12], live=worker.live)

    def submit(self, data):
        if not self.pending or self.pending[0].key != data["key"]:
            raise ValueError("Yêu cầu đã xử lý hoặc bị thay thế. Hãy xem lại.")
        item, project, entry, selected = self.pending
        self.pending = None
        worker = self.queue.worker
        if time.monotonic() >= item.deadline or self.entry(project) != entry:
            raise ValueError("Phiên duyệt hết hạn hoặc cấu hình đã đổi.")
        if worker.live:
            cfg = providers.Config(deploy.PROVIDERS,deploy.load_settings()["allow"])
            if cfg.models != worker.config.models or data.get("confirm") != "LIVE":
                raise ValueError("Kiểm tra quyền AI và xác nhận LIVE trước khi gửi.")
        worker.scope = selected.describe(project)
        worker.studio = entry.get("studio",{})
        worker.content = selected.files
        try:
            message = self.queue.submit(item)
        finally:
            worker.content = None
            worker.studio = {}
        return dict(message=message)

    def configure(self, action, data):
        name = data["name"]
        if not re.fullmatch("[a-z][a-z0-9_-]{0,30}", name) or name=="sample":
            raise ValueError("Tên dự án cần bắt đầu bằng chữ thường, tối đa 31 ký tự, khác sample.")
        if any(row["finished"] is None for row in self.history(deploy.load_settings())):
            raise ValueError("Đợi các tác vụ kết thúc trước khi thay đổi dự án.")
        if action == "add":
            if name in deploy.load_settings()["projects"]:
                raise ValueError("Tên này đã được đăng ký.")
            root = Path(data["root"]).expanduser()
            if not root.is_absolute():
                raise ValueError("Dùng đường dẫn tuyệt đối tới thư mục gốc Git.")
            root = root.resolve()
            files = data.get("files","").splitlines()
            files = list(dict.fromkeys(f.strip() for f in files if f.strip()))
            if len(files)>12:
                raise ValueError("Đăng ký tối đa 12 file hoặc chọn cả repo.")
            entry = dict(root=str(root), files=files, repo=not files)
            repo = Project(entry)
            if files:
                repo.pick("all")
            args = ["add", name, str(root)] + (["--file="+f for f in files] or ["--repo"])
            deploy.configure("project",args)
        else:
            entry = self.entry(name)
            if entry["root"] != data["root"]:
                raise ValueError("Đường dẫn đã thay đổi. Hãy tải lại.")
            if action == "enable":
                coding.docker(runtime=entry.get("studio",{}).get("runtime"))
                coding.head(Project(entry).root)
            deploy.configure("project" if action=="remove" else "code",[action,name])
        self.pending = None
        return dict(message="Đã cập nhật dự án " + name + ".")

    def change(self, action, data):
        key = data["id"]
        if not isinstance(key,str) or not re.fullmatch("[0-9a-f]{16}",key):
            raise ValueError("Mã bản sửa không hợp lệ.")
        demo = (self.temp/key).is_dir()
        folder = self.temp if demo else coding.JOBS
        registry = {"sample":self.sample} if demo else deploy.load_settings()["projects"]
        record = read_job(folder,key)
        if action == "diff":
            detail = coding.inspect_job(key,"diff",registry,jobs=folder)
            ticket = secrets.token_urlsafe(24)
            self.reviewed = (ticket,key,record["digest"],record["base"],time.monotonic()+flow.TTL)
            return dict(record, detail=detail, demo=demo, ticket=ticket)
        if (not self.reviewed or self.reviewed[-1] <= time.monotonic()
                or self.reviewed[:4] != (data.get("ticket"),key,record["digest"],record["base"])
                or data["digest"] != record["digest"] or data["base"] != record["base"]):
            raise ValueError("Bản sửa đã thay đổi. Hãy mở lại Git diff.")
        self.reviewed = None
        return dict(message=coding.inspect_job(key,action,registry,jobs=folder))

    def api(self, action, data):
        with self.lock:
            if self.pending and time.monotonic() >= self.pending[0].deadline:
                self.pending = None
            if action == "state":
                return self.state()
            if action == "workers":
                self.queue.pool.resize(data["limit"])
                return dict(message=self.queue.pool.describe())
            if action == "files":
                repo = Project(self.entry(data["project"]))
                return dict(names=repo.names, commit=repo.commit, branch=repo.branch)
            if action == "preview":
                return self.preview(data)
            if action == "drop":
                if not re.fullmatch("[0-9a-f]{12}",data["id"]):
                    raise ValueError("Sai mã tác vụ.")
                return dict(message=self.queue.command("/drop "+data["id"]))
            if action == "report":
                name = data["name"]
                if not re.fullmatch(r"review-[a-zA-Z0-9_-]+\.txt",name) or not any(
                        r["artifact"]==name for r in self.history(deploy.load_settings())):
                    raise ValueError("Báo cáo không thuộc lịch sử.")
                path = deploy.BASE/"reports"/name
                if path.is_symlink() or not path.is_file():
                    raise ValueError("Báo cáo không còn trên Mac.")
                return dict(text=path.read_text()[:150000])
            if action == "demo":
                job,_ = coding.demo_patch(self.sample,self.temp)
                return self.change("diff",{"id":job.name})
            with exclusive("deploy.lock"):
                if action in ("pr","prreview"):
                    return self.pull(data,review=action=="prreview")
                if action == "submit":
                    return self.submit(data)
                if action in ("add","remove","enable","disable"):
                    return self.configure(action,data)
                if action in ("diff","approve","reject"):
                    return self.change(action,data)
            raise ValueError("Lệnh không hợp lệ.")


class BoundedDashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, limit=16):
        self._slots = threading.BoundedSemaphore(limit)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(timeout=5):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *args):
        pass

    def reply(self, status, obj, mime="application/json"):
        body = obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/favicon.ico" and self.headers.get("Host") == self.server.host:
            return self.reply(204,b"","image/x-icon")
        if self.headers.get("Host") != self.server.host or self.path not in ASSETS:
            return self.reply(404,{})
        filename,mime = ASSETS[self.path]
        self.reply(200,(HERE/filename).read_bytes(),mime)

    def do_POST(self):
        key = self.headers.get("Authorization","")
        if (self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://"+self.server.host
                or self.headers.get_content_type() != "application/json"
                or not hmac.compare_digest(key.encode(), ("Bearer "+self.server.token).encode())):
            return self.reply(403,{"error":"Phiên không hợp lệ. Mở lại dashboard từ Terminal."})
        try:
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 32768 or not re.fullmatch("/api/[a-z]+",self.path):
                raise ValueError("Yêu cầu không hợp lệ.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError("Sai định dạng.")
            result = self.server.app.api(self.path[5:],data)
        except ValueError as exc:
            return self.reply(400,{"error":str(exc) if type(exc) is ValueError else "Dữ liệu không hợp lệ."})
        except (TypeError, KeyError, AttributeError, RecursionError):
            return self.reply(400,{"error":"Kiểm tra giá trị đã nhập."})
        except (OSError, subprocess.SubprocessError, sqlite3.Error, RuntimeError):
            return self.reply(409,{"error":"Không thể thực hiện. Xem Terminal và kiểm tra quyền truy cập."})
        self.reply(200,result)


def server(app):
    httpd = BoundedDashboardServer(("127.0.0.1",0),Handler)
    httpd.host = "127.0.0.1:" + str(httpd.server_port)
    httpd.token = secrets.token_urlsafe(32)
    httpd.app = app
    return httpd


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    settings = deploy.load_settings()
    cfg = providers.Config(deploy.PROVIDERS, settings["allow"] if args.live else None)
    ready = providers.doctor(cfg) if args.live else dict.fromkeys(cfg.models)
    if not ready:
        raise ValueError("Chưa có AI sẵn sàng. Chạy doctor hoặc dùng dashboard mô phỏng.")
    worker = service.DailyWorker(cfg,ready,None,args.live)
    with exclusive("dashboard.lock"), tempfile.TemporaryDirectory(prefix="hybrid-web-") as tmp:
        folder = Path(tmp).resolve()
        sample = coding.demo_repo(folder)
        git(folder,"branch","-m","main")
        git(folder,"config","remote.origin.url","https://github.com/example/sample.git")
        ledger = tasks.Ledger(deploy.BASE/"tasks-web.sqlite3")
        with tasks.TaskQueue(ledger,worker) as queue, server(Dashboard(queue,sample,folder/"jobs")) as httpd:
            previous = signal.getsignal(signal.SIGTERM)
            def handle_term(*_):
                threading.Thread(target=httpd.shutdown,daemon=True).start()
            signal.signal(signal.SIGTERM,handle_term)
            url = "http://" + httpd.host + "/#" + httpd.token
            print("Dashboard ·", "AI THẬT" if args.live else "MÔ PHỎNG", "· Ctrl+C để dừng",flush=True)
            print("Liên kết riêng cho phiên này, không chia sẻ:",url,flush=True)
            if not args.no_open:
                webbrowser.open(url)
            try:
                httpd.serve_forever()
            finally:
                signal.signal(signal.SIGTERM,previous)


if __name__=="__main__":
    os.umask(0o077)
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (ValueError,OSError) as exc:
        sys.exit(str(exc))
