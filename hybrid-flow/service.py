"""Unattended worker and interactive enrollment for a dedicated Telegram bot."""
import argparse
from contextlib import suppress
from datetime import date
import fcntl
import getpass
import http.client
import json
import healthguard
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time
import warnings
import tempfile
import yaml

import coding
import deploy
import flow
import issues
import providers
import pulls
import tasks
import studio
import iterations
from dataclasses import replace
import metering
import sessions
import workers
from deploy import BASE, PROVIDERS, SETTINGS, load_settings, save_json, atomic
from providers import Config, doctor, NAMES
from projects import Project, git

SECURITY = "/usr/bin/security"
BUDGET = BASE/"usage.json"


def keychain_read(service):
    for args in (["-a", "hybrid-ai", "-s", service, "-w"], ["-s", service, "-w"]):
        result = subprocess.run([SECURITY, "find-generic-password", *args],
                                capture_output=True, timeout=20)
        if result.returncode == 0:
            return result.stdout.decode().strip()
    raise ValueError("Không đọc được Keychain. Mở khóa tài khoản và ghép lại nếu cần.")


def keychain_write(service, value):
    # Use stdin, never command line arguments, files, or shell expansion.
    if not re.fullmatch(r"hybrid-ai\.[a-z0-9.-]+", service) or not re.fullmatch(r"[A-Za-z0-9:_=.\-+/]+", value):
        raise ValueError("Tên mục hoặc định dạng secret không hợp lệ.")
    command = f"add-generic-password -U -a hybrid-ai -s {service} -w {value}\n"
    result = subprocess.run([SECURITY, "-i"], input=command.encode(), capture_output=True, timeout=30)
    if result.returncode or keychain_read(service) != value:
        raise ValueError("Không lưu được vào Keychain.")


def keychain_delete(service):
    if not re.fullmatch(r"hybrid-ai\.[a-z0-9.-]+", service) or not Path(SECURITY).exists():
        return
    with suppress(OSError, subprocess.SubprocessError):
        subprocess.run([SECURITY, "delete-generic-password", "-a", "hybrid-ai", "-s", service],
                       capture_output=True, timeout=15)


def secret(prompt):
    if not sys.stdin.isatty():
        raise ValueError("Chạy trong Terminal để nhập khóa ẩn.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt).strip()


def identity(api):
    bot = api.call("getMe")
    if not bot.get("is_bot") or not bot.get("username"):
        raise ValueError("Không xác minh được bot.")
    blocked = {
        name.strip().lstrip("@").casefold()
        for name in os.environ.get("HYBRIDAI_BLOCKED_BOTS", "").split(",")
        if name.strip()
    }
    if bot["username"].casefold() in blocked:
        raise ValueError("Bot này thuộc danh sách chặn. Dùng bot AI riêng từ @BotFather.")
    if api.call("getWebhookInfo").get("url"):
        raise ValueError("Bot đang dùng webhook. Giữ nguyên webhook, hãy chọn bot riêng.")
    return bot


def pair(api, bot, owner):
    code = secrets.token_hex(12)
    print(f"Mở https://t.me/{bot['username']}?start={code} rồi bấm Start trong 5 phút.", flush=True)
    deadline = time.monotonic()+300
    offset = 0
    while time.monotonic() < deadline:
        updates = api.call("getUpdates", offset=offset, timeout=10,
                           allowed_updates=["message", "callback_query"])
        for update in updates:
            offset = update["update_id"]+1
            msg = update.get("message", {})
            sender = msg.get("from", {})
            uid = sender.get("id")
            chat = msg.get("chat", {})
            if (uid and uid == chat.get("id") and chat.get("type") == "private"
                    and (not owner or uid == owner) and not sender.get("is_bot")
                    and "forward_origin" not in msg and "via_bot" not in msg
                    and msg.get("text", "").strip() == "/start "+code and time.monotonic()<deadline):
                return uid
    raise ValueError("Hết thời gian ghép. Chạy lại setup.")


def connect(settings, owner):
    print("Dùng bot riêng tạo bằng /newbot trong @BotFather. Không dùng bot sản xuất.")
    token = secret("Bot Token (ẩn): ")
    api = flow.Telegram(token)
    bot = identity(api)
    uid = pair(api, bot, owner or settings.get("owner"))
    service = "hybrid-ai.telegram." + str(bot["id"])
    keychain_write(service, token)
    for entry in settings["projects"].values():
        entry.pop("issues", None)
    settings.pop("wizard_scope",None)
    settings.update(owner=uid, bot_id=bot["id"], username=bot["username"], keychain=service,
                    live=False, send_results=False)
    save_json(SETTINGS, settings)
    print(f"Đã ghép @{bot['username']} với chủ sở hữu {uid}. Bắt đầu ở chế độ mô phỏng.")


def project_file(entry):
    return Project(entry).pick("all").files[entry["file"]]


def provider(settings,args):
    data = yaml.safe_load(PROVIDERS.read_text(encoding="utf-8"))
    spec = data["providers"][args.name]
    spec["enabled"] = args.state=="on"
    if args.model:
        spec["model"]=args.model
    encoded=yaml.safe_dump(data,allow_unicode=True,sort_keys=False).encode()
    with tempfile.NamedTemporaryFile(dir=BASE) as tmp:
        tmp.write(encoded)
        tmp.flush()
        Config(tmp.name,settings["allow"] if settings["live"] else None)
    atomic(PROVIDERS,encoded)
    print("Đã cập nhật",args.name)


def preview(settings, args, entry):
    repo = Project(entry)
    print(repo.summary())
    if args.operation=="preview" and not args.select:
        print(repo.page(args.page))
        return
    chosen = repo.pick(args.select or "all")
    label = chosen.describe(args.name)
    print(label)
    if args.operation=="preview":
        return
    task = (args.task or "").strip()
    if not 1 <= len(task) <= 1200:
        raise ValueError("Cần --task với 1–1.200 ký tự.")
    config = Config(PROVIDERS, settings["allow"] if args.live else None)
    plan = config.plan(args.mode, task, config.models)
    print(plan.describe(config), "·", flow.printable(task))
    if entry.get("studio"):
        print(studio.describe(studio.public(entry["studio"]),"review"))
    if args.live:
        if not sys.stdin.isatty() or input("Gõ LIVE để gửi nội dung các file trên cho AI: ")!="LIVE":
            raise ValueError("Đã hủy.")
        config = Config(PROVIDERS, ",".join(plan.names))
        ready = doctor(config)
        if set(ready)!=set(plan.names):
            raise ValueError("Có AI chưa sẵn sàng. Chạy doctor.")
    else:
        ready = dict.fromkeys(config.models)
    worker = DailyWorker(config,ready,chosen.files,args.live)
    worker.scope = label
    worker.studio = entry.get("studio",{})
    item = flow.Pending(secrets.token_hex(6),task,time.monotonic()+flow.TTL,plan)
    result = workers.Pool(BASE).direct(worker,item) if worker.live else worker.run(item)
    print(result)
    if args.live and not worker.report_path:
        raise SystemExit(1)


def project(settings, args):
    projects = settings["projects"]
    if args.operation=="demo":
        with tempfile.TemporaryDirectory(prefix="hybrid-sample-") as tmp:
            root = Path(tmp).resolve()
            git(root, "init", "-q", "--template=")
            (root/"stats.py").write_text("def average(values):\n    return sum(values) / len(values)\n")
            (root/"report.py").write_text("from stats import average\n\ndef report(rows):\n    return average([r for r in rows if r > 0])\n")
            git(root, "add", "stats.py", "report.py")
            args.name = "sample"
            args.task = args.task or "Khi mọi giá trị đều âm, report gọi average ra sao? Nêu lỗi và cách sửa."
            return preview(settings,args,{"root":str(root),"repo":True})
    if args.operation=="list":
        for name, entry in projects.items():
            scope = "repo" if entry.get("repo") else entry.get("files", entry.get("file"))
            print(name, "→", repr(entry["root"]), repr(scope),
                  "· sửa mã" if entry.get("coding") else "· review")
        if not projects:
            print("Chưa đăng ký project. Có sẵn sample.")
        return
    if not args.name or not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", args.name) or args.name=="sample":
        raise ValueError("Dùng tên ngắn chữ thường, số, dấu gạch, khác sample.")
    if args.operation!="add" and args.name not in projects:
        raise ValueError("Chưa đăng ký project.")
    if args.operation in ("preview","review"):
        return preview(settings,args,projects[args.name])
    if args.operation=="remove":
        del projects[args.name]
    else:
        if not args.root or not (args.repo or args.file):
            raise ValueError("Cần project add TEN THU_MUC_GIT kèm --repo hoặc --file FILE.")
        if args.name not in projects and len(projects)>=30:
            raise ValueError("Đạt 30 project trong danh sách.")
        entry = {"root":str(args.root.expanduser().resolve())}
        if args.repo:
            entry["repo"]=True
        elif len(args.file)==1:
            entry["file"]=args.file[0]
        else:
            entry["files"]=list(dict.fromkeys(args.file))
        repo = Project(entry)
        if not args.repo:
            repo.pick("all")
        print(repo.summary())
        projects[args.name]=entry
    save_json(SETTINGS,settings)
    print("Đã cập nhật danh sách. Không thay đổi repo.")


def code_item(config, ready, name, entry, files, mode, task,planning=False):
    if mode not in NAMES or not 1 <= len(task) <= 1200 or len(flow.printable(task)) > 1500:
        raise ValueError("Dùng /code <tên một AI> <yêu cầu 1–1.200 ký tự>.")
    plan = config.plan(mode, task, ready)
    req = coding.request(name, entry, files)
    cfg=studio.validate(req.studio or {},config.models)
    roles=cfg.get("roles")
    if roles and mode!=roles["planner" if planning else "coder"]:
        raise ValueError("AI đã cấu hình cho bước này · "+roles["planner" if planning else "coder"])
    return flow.Pending(secrets.token_hex(6), task, time.monotonic()+flow.TTL, plan, replace(req,planning=planning))


def code(settings, args):
    op, name = args.operation, args.name
    registry = settings["projects"]
    if op == "prepare":
        coding.docker(pull=True)
        print("Docker đã sẵn sàng cho unittest Python 3.12.")
        return
    if op == "demo":
        return coding.demo()
    if op == "list":
        paths = sorted(coding.JOBS.glob("*/job.json"), key=lambda f: f.stat().st_mtime, reverse=True)
        if not paths:
            print("Chưa có bản sửa.")
        for path in paths:
            data = json.loads(path.read_text())
            print(path.parent.name, data["project"], data["base"][:12], data["state"])
        return
    if op in ("diff", "approve", "reject"):
        print(coding.inspect_job(name, op, registry))
        return
    if name not in registry:
        raise ValueError("Chọn dự án đã đăng ký bằng project add.")
    entry = registry[name]
    if op in ("enable", "disable"):
        if op == "enable":
            coding.docker(runtime=entry.get("studio",{}).get("runtime"))
            coding.head(Project(entry).root)
        entry["coding"] = op == "enable"
        if not entry["coding"]:
            entry.pop("issues", None)
        save_json(SETTINGS, settings)
        print(name, "·", "Đã bật đề xuất sửa mã." if entry["coding"] else "Đã tắt đề xuất sửa.")
        return
    if not args.select:
        raise ValueError("Xem project preview rồi dùng --select kèm số file.")
    scope = Project(entry).pick(args.select)
    cfg = Config(PROVIDERS, settings["allow"] if args.live else None)
    item = code_item(cfg, cfg.models, name, entry, scope.files, args.mode, (args.task or "").strip())
    print(scope.describe(name))
    print(studio.describe(studio.public(item.coding.studio)))
    print(item.plan.describe(cfg), "·", item.coding.base[:12], "·", flow.printable(item.task))
    if not args.live:
        print("Xem trước. Thêm --live và xác nhận để gọi AI và chạy test trong Docker.")
        return
    if not sys.stdin.isatty() or input("Gõ LIVE để gửi các file trên cho AI và chạy test: ") != "LIVE":
        raise ValueError("Đã hủy.")
    ready = doctor(Config(PROVIDERS, ",".join(sorted({args.mode,*entry.get("studio",{}).get("roles",{}).values()}))))
    if args.mode not in ready:
        raise ValueError("AI chưa sẵn sàng.")
    worker = DailyWorker(cfg, ready, scope.files, True)
    worker.local_sessions=sessions.Manager()
    print(workers.Pool(BASE).direct(worker,item))
    if not worker.job:
        raise SystemExit(1)
    print(coding.inspect_job(worker.job.name, "diff", registry))
    if not worker.passed:
        raise SystemExit(1)


def publication(settings, args):
    if args.operation=="demo":
        return pulls.demo()
    plan, patch = pulls.prepare(args.id,settings["projects"])
    print(plan.describe())
    print(coding.display(patch))
    if args.operation=="preview":
        return
    if args.operation=="review":
        files = pulls.review_input(plan,patch)
        cfg = Config(PROVIDERS,settings["allow"] if args.live else None)
        route = cfg.plan(args.mode,pulls.REVIEW,cfg.models)
        print(route.describe(cfg), "·", len(patch), "byte")
        if not args.live:
            print("Mô phỏng. Thêm --live để review diff thật.")
            return
        if not sys.stdin.isatty() or input("Gõ LIVE để gửi diff trên cho AI: ")!="LIVE":
            raise ValueError("Đã hủy.")
        ready = doctor(Config(PROVIDERS,args.mode))
        if args.mode not in ready:
            raise ValueError("AI chưa sẵn sàng.")
        worker = DailyWorker(cfg,ready,files,True)
        worker.scope = plan.describe()
        item = flow.Pending(secrets.token_hex(6),pulls.REVIEW,time.monotonic()+flow.TTL,route)
        print(workers.Pool(BASE).direct(worker,item))
        if not worker.report_path:
            raise SystemExit(1)
        print(coding.display(Path(worker.report_path).read_bytes()))
        return
    if not args.live:
        print("Xem trước. Cần --live và xác nhận riêng để push.")
        return
    if args.telegram and (not settings.get("live") or not settings.get("owner") or not deploy.active()):
        raise ValueError("Cần bot riêng đã ghép, bật live và đang chạy.")
    confirm = "PUBLISH "+plan.key
    print("Thao tác này đẩy commit lên máy chủ, có thể kích hoạt CI và thông báo.")
    if not sys.stdin.isatty() or input(f"Gõ {confirm} để đăng nháp: ")!=confirm:
        raise ValueError("Đã hủy.")
    token = keychain_read("hybrid-ai."+plan.provider)
    if args.telegram:
        api = flow.Telegram(keychain_read(settings["keychain"]))
        if identity(api)["id"]!=settings["bot_id"]:
            raise ValueError("Bot không khớp.")
        pulls.telegram_gate(plan,settings,api)
    with tempfile.TemporaryDirectory(prefix="hybrid-publish-") as tmp:
        remote = pulls.Remote(plan,Path(tmp))
        link = pulls.publish(plan,load_settings()["projects"],pulls.Forge(plan,token),remote)
    print("PR/MR",link)


def daily_limit():
    path=BUDGET.with_name("daily-limit.json")
    if not path.exists():
        return 5
    limit=json.loads(path.read_text())["limit"]
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("Hạn mức AI không hợp lệ.")
    return limit


class DailyWorker(flow.Worker):
    def run_code(self, item):
        self.outcome = "failed"
        self.job = None
        if not self.live:
            self.outcome = "simulated"
            return "MÔ PHỎNG · Chưa gọi AI hoặc chạy test. Thử code demo trên Mac."
        name, = item.plan.names
        req = item.coding
        if name not in self.config.models or name not in self.ready:
            return "AI chưa sẵn sàng."
        try:
            if req.planning:
                return iterations.plan(self,item)
            self.progress("Kiểm tra Docker và Git")
            coding.docker(runtime=(req.studio or {}).get("runtime"))
            if (coding.head(req.root) != req.base or
                    any(coding.read_file(req.root, n) != s for n,s in req.files.items())):
                return "HEAD hoặc file đã thay đổi. Hãy chọn lại."
            if item.issue:
                self.progress("Kiểm tra lại issue")
                issues.revalidate(item, load_settings(), self.config, keychain_read)
            self.progress("Đợi " + NAMES[name] + " đề xuất sửa")
            try:
                if hasattr(self,"local_sessions"):
                    self.tmux=self.local_sessions if sessions.enabled(deploy.BASE) else None
                if (req.studio or {}).get("roles"):
                    return iterations.run(self,item)
                with sessions.bind(self,item.key,name):
                    response = metering.invoke(self,item.key,name,"code",providers.propose,name,self.ready[name],
                                               self.config.models[name],studio.context(req.studio,name,item.task),req.files,project=req.project)
            except metering.BudgetError as exc:
                return str(exc)
            except sessions.Stopped:
                self.outcome="cancelled"
                return "Đã dừng phiên. Không áp dụng kết quả CLI."
            except ValueError as exc:
                if req.studio and type(exc) is ValueError and str(exc).startswith(("Review ","HEAD ","Diff ","Cần chọn ","AI trả")):
                    return str(exc)
                return "Không hoàn tất được lượt AI. Kiểm tra cấu hình, kết quả và ngân sách."
            except Exception as exc:
                print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "code AI error", type(exc).__name__, flush=True)
                return "AI không trả được bản sửa. Kiểm tra kết nối và tài khoản."
            self.progress("Tạo worktree và Git diff")
            self.job, self.passed = coding.execute(req, response, progress=self.progress)
            self.outcome = "done" if self.passed else "failed"
            key = self.job.name
            state = "Test đạt" if self.passed else "Test lỗi hoặc không chạy được. Đã khóa duyệt"
            reply = f"{state} · Còn {self.budget} lượt.\nTrên Mac xem code diff {key}"
            if self.passed:
                reply += f"\nTạo nhánh riêng bằng code approve {key}"
            reply += f"\nTừ chối bằng code reject {key}"
            if self.include_results:
                reply += "\n" + coding.display((self.job/"change.patch").read_bytes())[:1600]
            return reply
        except ValueError as exc:
            return str(exc) if type(exc) is ValueError else "Dữ liệu không hợp lệ."
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "code exec error", type(exc).__name__, flush=True)
            return "Không hoàn tất được bản sửa. Kiểm tra Git, Docker và quyền ghi trên Mac."

    def refresh(self):
        if self.live:
            today = date.today().isoformat()
            usage = json.loads(BUDGET.read_text()) if BUDGET.exists() else {}
            self.limit = daily_limit()
            self.budget = max(0,self.limit-usage["calls"]) if usage.get("date")==today else self.limit

    def charge(self, reserve=0):
        with BUDGET.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.limit=daily_limit()
            self.budget=metering.reserve(BUDGET,self.limit,reserve)

    def run(self,item):
        self.refresh()
        if item.coding:
            return self.run_code(item)
        if not self.live:
            self.budget=5
        return super().run(item)


def commands(registry, worker, queue=None):
    active = None
    project_name = None

    def set_scope(session, content, label):
        worker.content = content
        session.label = worker.scope = label
        worker.studio=session.studio=registry.get(project_name,{}).get("studio",{})

    def handle(session, text):
        nonlocal active, project_name
        if text=="/health":
            return healthguard.status(BASE,"bot")
        if re.fullmatch(r"/budget(?: [a-f0-9]{12})?",text):
            return metering.report(BUDGET,daily_limit(),text.partition(" ")[2] or None)
        if hasattr(worker,"local_sessions"):
            result=worker.local_sessions.command(text)
            if result is not None:
                return result
        if queue:
            result = queue.command(text)
            if result is not None:
                return result
        if text in ("/start", "/help", "/menu"):
            return ("Gửi /task <yêu cầu> để chọn AI.\n/review codex <yêu cầu> để chọn nhanh."
                    "\n/plan <yêu cầu> · /memory · /related <từ khóa>"
                    "\n/code codex <yêu cầu> để đề xuất sửa mã cho project đã bật."
                    "\n/queue · /workers · /budget · /health · /history · /job ID · /drop ID để hủy việc đang chờ."
                    "\n"+sessions.HELP+
                    "\n/projects · /files · /providers · /status\nPhạm vi hiện tại: "+session.label)
        if text=="/projects":
            return "Chọn bản chụp để review:\n/project_sample"+"".join(
                ("\n/project_" if "-" not in name else "\n/project ")+name for name in registry)
        if text.startswith("/project_"):
            text="/project "+text[9:]
        if text.startswith("/project "):
            if session.pending:
                return "Hãy duyệt hoặc hủy yêu cầu hiện tại trước khi đổi project."
            name = text.partition(" ")[2].strip()
            active = project_name = None
            set_scope(session, None, "Chưa chọn file. Xem /projects.")
            if name=="sample":
                set_scope(session,flow.snapshot(flow.SAMPLE),"sample · example.py")
            elif name in registry:
                entry=registry[name]
                try:
                    if "file" in entry:
                        set_scope(session,project_file(entry),name+" · "+flow.printable(entry["file"]))
                        project_name = name
                    else:
                        repo = Project(entry)
                        chosen = None if repo.whole else repo.pick("all")
                        active, project_name = repo, name
                        if chosen is None:
                            set_scope(session,None,name+" · Chưa chọn file.")
                            return (name+" · "+repo.summary()+"\n"+repo.page()+
                                    "\nChọn /select 1,3 hoặc /select changed hoặc /select all.")
                        set_scope(session,chosen.files,chosen.describe(name))
                except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                    detail = str(exc) if type(exc) is ValueError else "Không đọc được project."
                    return detail+" Chọn lại từ /projects."
            else:
                return "Tên chưa đăng ký. Xem /projects."
            return "Đã chọn "+session.label+"\nGửi /task <yêu cầu>."
        if text=="/files" or text.startswith(("/files ", "/files_")):
            if not active:
                return session.label
            page = text[6:].lstrip("_ ") or "1"
            if not re.fullmatch("[1-9][0-9]{0,7}",page):
                return "Dùng /files hoặc /files 2."
            try:
                return active.page(int(page))+"\nChọn /select 1,3 hoặc /select changed hoặc /select all."
            except ValueError as exc:
                return str(exc)
        if text=="/select" or text.startswith("/select "):
            if session.pending:
                return "Duyệt hoặc hủy yêu cầu trước khi đổi file."
            if not active:
                return "Chọn project nhiều file từ /projects."
            set_scope(session,None,project_name+" · Chưa chọn file.")
            try:
                chosen = active.pick(text.partition(" ")[2].strip().lower())
            except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                detail = str(exc) if type(exc) is ValueError else "Không đọc được file."
                return detail+" Chọn lại từ /files."
            set_scope(session,chosen.files,chosen.describe(project_name))
            return "Đã chụp "+session.label+"\nGửi /task <yêu cầu>."
        if text=="/memory":
            if not project_name:
                return "Chọn /projects trước."
            cfg=worker.studio
            req=coding.Request(project_name,Path(registry[project_name]["root"]),"",{})
            return (studio.describe(studio.public(cfg))+"\n"+studio.summary(req)+"\nMục đã ghi · "+
                    ", ".join(studio.CATEGORIES[k] for k in cfg.get("notes",{}))+
                    "\nCấm sửa · "+", ".join(cfg.get("protected",[]))) if cfg else "Chưa đặt bộ nhớ."
        if text.startswith("/related "):
            if not active:
                return "Chọn dự án nhiều file trước."
            paths=studio.related(active.names,text[9:])
            return ("\n".join(f"{active.names.index(p)+1}. {p}" for p in paths)+"\nDùng /select để chọn.") if paths else "Chưa tìm thấy file phù hợp."
        prior=None
        planning=text.startswith("/plan ")
        if planning or text.startswith("/implement_"):
            if session.pending or not project_name or not worker.content:
                return "Cần chọn dự án, file và xử lý yêu cầu đang chờ trước."
            roles=worker.studio.get("roles")
            if not roles:
                return "Bật phân vai trong wizard trước."
            if planning:
                text="/code "+roles["planner"]+" "+text[6:]
            else:
                plan_key=text[11:]
                with worker.plan_lock:
                    record=worker.plans.get(plan_key)
                    if record and record[0]<=time.monotonic():
                        worker.plans.pop(plan_key,None)
                        record=None
                if not record:
                    return "Không có kế hoạch còn hiệu lực."
                _,prior,task=record
                if prior.project!=project_name or prior.files!=(worker.content if active else {registry[project_name]["file"]:worker.content}):
                    return "Dự án hoặc phạm vi đã đổi."
                with worker.plan_lock:
                    if worker.plans.pop(plan_key,None) is None:
                        return "Không có kế hoạch còn hiệu lực."
                text="/code "+roles["coder"]+" "+task
        parts = text.split(maxsplit=2)
        if parts[:1] == ["/code"]:
            if session.pending:
                return "Đang có yêu cầu chờ duyệt. Dùng /status."
            if len(parts) != 3:
                return "Dùng /code codex <yêu cầu>."
            if not project_name or worker.content is None:
                return "Chọn dự án và file nguồn từ /projects."
            entry = registry[project_name]
            files = worker.content if active else {entry["file"]: worker.content}
            try:
                session.pending = code_item(session.config, session.ready, project_name,
                                            entry, files, parts[1].lower(), parts[2],planning)
                if prior and replace(prior,planning=False)!=session.pending.coding:
                    session.pending=None
                    return "Commit hoặc chính sách đã thay đổi. Hãy lập lại kế hoạch."
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                return str(exc) if type(exc) is ValueError else "Không đọc được project."
            return session.status()
        if worker.content is None and text.split()[:1] in (["/task"],["/review"]):
            return session.label+" Chọn phạm vi trước khi review."
        if text=="/status" and not session.pending:
            worker.refresh()
            status = session.label+" · "+(f"Còn {worker.budget}/{worker.limit} lượt hôm nay." if worker.live else "Mô phỏng.")
            return status + ("\n"+queue.command("/queue") if queue else "")
        return None
    return handle


def prepare(settings):
    if not settings.get("owner") or not settings.get("keychain"):
        raise ValueError("Chưa ghép Telegram.")
    api = flow.Telegram(keychain_read(settings["keychain"]))
    bot=identity(api)
    if bot["id"]!=settings["bot_id"]:
        raise ValueError("Bot khác với bot đã ghép.")
    config=Config(PROVIDERS, settings["allow"] if settings["live"] or settings.get("wizard_scope") else None)
    ready=doctor(config) if settings["live"] else dict.fromkeys(config.models)
    if set(ready)!=set(config.models):
        raise ValueError("Thiếu quyền truy cập AI. Chạy doctor hoặc chuyển sang simulate.")
    return api, config, ready


def ledger(settings):
    owner, bot = settings.get("owner"), settings.get("bot_id")
    if not isinstance(owner, int) or not isinstance(bot, int):
        raise ValueError("Chưa ghép bot riêng. Dùng queue demo để thử cục bộ.")
    return tasks.Ledger(BASE / f"tasks-{bot}-{owner}.sqlite3")


def bot_registry(settings):
    scope=settings.get("wizard_scope")
    if not isinstance(scope,dict):
        return settings["projects"]
    selected={}
    for name,spec in scope.items():
        entry=settings["projects"].get(name,{})
        if entry.get("root")!=spec["root"]:
            continue
        allowed=entry.get("files") or [entry.get("file")]
        if not entry.get("repo") and not set(spec["files"])<=set(allowed):
            continue
        if spec.get("studio")!=entry.get("studio"):
            continue
        selected[name]=dict(spec,coding=bool(spec["coding"] and entry.get("coding")))
        issue=entry.get("issues")
        if issue and selected[name]["coding"] and set(issue["paths"])<=set(spec["files"]):
            selected[name]["issues"]=issue
    return selected


def serve(settings):
    deploy.trim_log(deploy.LOG)
    previous = signal.getsignal(signal.SIGTERM)
    def handle_term(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, handle_term)
    try:
        with (BASE/"worker.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            api,config,ready=prepare(settings)
            settings=dict(settings,projects=bot_registry(settings))
            session=flow.Session(config,ready,remote=True,owner=settings["owner"],label="sample · example.py")
            session.pair=None  # Enrollment above already verified the private Telegram user.
            worker=DailyWorker(config,ready,flow.snapshot(flow.SAMPLE),settings["live"])
            worker.local_sessions=sessions.Manager()
            worker.resume_projects=settings["projects"]
            worker.include_results=settings["send_results"]
            worker.scope = session.label
            mode="THẬT" if settings["live"] else "MÔ PHỎNG"
            with tasks.TaskQueue(ledger(settings), worker, source="Telegram") as queue, \
                    issues.Monitor(settings, api, queue, keychain_read) as monitor:
                session.publication=lambda u: pulls.decide(u,settings,api) or monitor.decide(u)
                session.project_command=commands(settings["projects"],worker,queue)
                print("Đã khởi động", mode, flush=True)
                atomic(BASE/"ready",str(os.getpid()).encode())
                try:
                    flow.poll(api,session,mode,lambda _:False,queue.submit,tasks=queue)
                finally:
                    (BASE/"ready").unlink(missing_ok=True)
    finally:
        signal.signal(signal.SIGTERM, previous)


def main():
    parser=argparse.ArgumentParser()
    actions=parser.add_subparsers(dest="cmd",required=True)
    for op in ["validate","serve","check","simulate"]:
        actions.add_parser(op)
    actions.add_parser("connect").add_argument("--owner",type=int)
    live=actions.add_parser("live")
    live.add_argument("--allow",default="codex")
    live.add_argument("--send-results",action="store_true")
    actions.add_parser("key").add_argument("provider",choices=["deepseek","gemini","github","gitlab"])
    issues.parser(actions.add_parser("issues"))
    pr = actions.add_parser("pr").add_subparsers(dest="operation",required=True)
    pr.add_parser("demo")
    for op in ("preview","review","publish"):
        command = pr.add_parser(op)
        command.add_argument("id")
        if op!="preview":
            command.add_argument("--live",action="store_true")
        if op=="review":
            command.add_argument("--mode",choices=list(NAMES),default="codex")
        if op=="publish":
            command.add_argument("--telegram",action="store_true")
    provider_cmd=actions.add_parser("provider")
    provider_cmd.add_argument("name",choices=list(NAMES))
    provider_cmd.add_argument("state",choices=["on","off"])
    provider_cmd.add_argument("--model")
    proj=actions.add_parser("project")
    proj.add_argument("operation",choices=["add","remove","list","preview","review","demo"])
    proj.add_argument("name",nargs="?")
    proj.add_argument("root",nargs="?",type=Path)
    scope = proj.add_mutually_exclusive_group()
    scope.add_argument("--file",action="append")
    scope.add_argument("--repo",action="store_true")
    proj.add_argument("--page",type=int,default=1)
    proj.add_argument("--select")
    proj.add_argument("--task")
    proj.add_argument("--mode",default="codex")
    proj.add_argument("--live",action="store_true")
    coding_cmd = actions.add_parser("code")
    coding_cmd.add_argument("operation", choices=["prepare","demo","enable","disable","run",
                                                  "list","diff","approve","reject"])
    coding_cmd.add_argument("name", nargs="?")
    coding_cmd.add_argument("--select")
    coding_cmd.add_argument("--task")
    coding_cmd.add_argument("--mode", choices=list(NAMES), default="codex")
    coding_cmd.add_argument("--live", action="store_true")
    queue_cmd = actions.add_parser("queue")
    queue_cmd.add_argument("operation", choices=["demo","list","history","show"], nargs="?", default="list")
    queue_cmd.add_argument("id", nargs="?")
    actions.add_parser("workers").add_argument("option",nargs="?",default="status",
        choices=["status","demo"]+[str(i) for i in range(1,workers.MAX_WORKERS+1)])
    args=parser.parse_args()
    settings=load_settings()
    if args.cmd=="validate":
        Config(PROVIDERS if PROVIDERS.exists() else flow.CONFIG)
        flow.snapshot(flow.SAMPLE)
    elif args.cmd=="serve":
        def notify(message):
            if settings.get("owner") and settings.get("keychain"):
                api=flow.Telegram(keychain_read(settings["keychain"]))
                if identity(api)["id"]==settings["bot_id"]:
                    api.call("sendMessage",chat_id=settings["owner"],text=message)
        with healthguard.supervise("bot",notify):
            serve(settings)
    elif args.cmd=="connect":
        connect(settings,args.owner)
    elif args.cmd=="check":
        prepare(settings)
        print("Đã xác minh bot và cấu hình.")
    elif args.cmd=="provider":
        provider(settings,args)
    elif args.cmd=="project":
        project(settings,args)
    elif args.cmd=="code":
        code(settings,args)
    elif args.cmd=="issues":
        issues.command(settings, args, keychain_read)
    elif args.cmd=="pr":
        publication(settings,args)
    elif args.cmd=="workers":
        if args.option=="demo":
            workers.demo()
        else:
            pool = workers.Pool(BASE)
            if args.option!="status":
                pool.resize(int(args.option))
            print(pool.describe())
    elif args.cmd=="queue":
        if args.operation == "demo":
            tasks.demo()
        else:
            view = {"list":"queue", "history":"history", "show":"job"}[args.operation]
            print(ledger(settings).show(view, args.id))
    elif args.cmd=="key":
        keychain_write("hybrid-ai."+args.provider,secret("API key (ẩn): "))
        print("Đã lưu Keychain.")
    else:
        if args.cmd=="live":
            if not settings.get("owner"):
                raise ValueError("Ghép bot riêng bằng setup trước khi bật live.")
            config=Config(PROVIDERS,args.allow)
            if set(doctor(config))!=set(config.models):
                raise ValueError("Chưa đủ AI. Xem doctor.")
            print(f"Mỗi lần duyệt từ Telegram gửi bản chụp file cho AI đã chọn. Giới hạn {daily_limit()} lượt/ngày.")
            if args.send_results:
                print("Trích đoạn báo cáo có thể bao gồm source code sẽ gửi về Telegram.")
            if input("Gõ LIVE để bật: ")!="LIVE":
                raise ValueError("Giữ nguyên cấu hình cũ.")
            settings.update(live=True,allow=args.allow,send_results=args.send_results)
        else:
            settings.update(live=False,send_results=False)
            for entry in settings["projects"].values():
                entry.pop("issues", None)
        save_json(SETTINGS,settings)


if __name__=="__main__":
    os.umask(0o077)
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("Đã hủy.")
    except (ValueError,RuntimeError) as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit("Lỗi "+type(exc).__name__+". Kiểm tra tài khoản, kết nối và quyền file.")
