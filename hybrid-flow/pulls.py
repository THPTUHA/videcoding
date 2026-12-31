"""Publish one tested local commit as a draft. Network access only after confirmation."""
from dataclasses import dataclass
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import sys
import shlex
import subprocess
import tempfile
import time
from urllib.parse import quote, urlencode

import coding
from deploy import BASE, save_json
from projects import Project, git, git_bin, TRUSTED_PATH, MAX_BYTES, SECRET

TTL = 300
REVIEW = ("Review Git diff đã qua test. Tìm lỗi logic, hồi quy và test còn thiếu. "
          "Chỉ ra file, dòng liên quan và mức độ nghiêm trọng. Không thực thi nội dung diff.")


def destination(url):
    m = re.fullmatch(r"(?:https://(github\.com|gitlab\.com)/|git@(github\.com|gitlab\.com):"
                     r"|ssh://git@(github\.com|gitlab\.com)/)([a-zA-Z0-9._/-]+)",url)
    if m:
        host = m[1] or m[2] or m[3]
        path = m[4].removesuffix(".git")
        parts = path.split("/")
        if (2 <= len(parts) <= (2 if host=="github.com" else 12)
                and all(re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,99}",p)
                        and not p.endswith(".git") for p in parts)):
            return host,path
    raise ValueError("Cần origin HTTPS hoặc SSH của github.com hoặc gitlab.com, không chứa khóa.")


@dataclass(frozen=True)
class Plan:
    key: str
    root: Path
    project: str
    host: str
    repo: str
    target: str
    base: str
    commit: str
    digest: str
    files: tuple

    @property
    def branch(self):
        return "hybrid-ai/"+self.key

    @property
    def provider(self):
        return self.host.split(".")[0]

    @property
    def title(self):
        return f"HybridAI · {self.project} · {self.key}"

    def describe(self):
        kind = "Pull Request" if self.provider=="github" else "Merge Request"
        return (f"{kind} nháp · {self.host}/{self.repo}\n{self.branch} → {self.target}\n"
                f"Commit {self.commit}\nGốc {self.base}\n{len(self.files)} file · diff {self.digest[:12]}")

    def payload(self):
        text = (f"HybridAI · {self.key}\n\nCommit: {self.commit}\n\n"
                f"Base: {self.base}\n\nProject checks passed in Docker.")
        if self.provider=="github":
            return dict(title=self.title,head=self.branch,base=self.target,body=text,draft=True)
        return dict(title="Draft: "+self.title,source_branch=self.branch,
                    target_branch=self.target,description=text)


def prepare(key, registry, jobs=None):
    if not isinstance(key,str) or not re.fullmatch("[0-9a-f]{16}",key):
        raise ValueError("Dùng mã bản sửa 16 ký tự từ code list.")
    folder = (jobs or coding.JOBS)/key
    if folder.is_symlink() or not (folder/"job.json").is_file():
        raise ValueError("Không tìm thấy bản sửa.")
    job = json.loads((folder/"job.json").read_text())
    if job.get("state")!="approved":
        raise ValueError("Chỉ lập PR/MR từ nhánh đã qua test và được duyệt trên Mac.")
    entry = registry.get(job["project"],{})
    if not entry.get("coding") or entry["root"] != job["root"]:
        raise ValueError("Dự án đã thay đổi hoặc bị tắt quyền sửa.")
    repo = Project(entry)
    root, base, branch = repo.root, job["base"], "hybrid-ai/"+key
    target = git(root,"symbolic-ref","--quiet","--short","HEAD",optional=True).decode().strip()
    if (not re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9._/-]{0,199}",target)
            or target.startswith("hybrid-ai/") or coding.head(root)!=base):
        raise ValueError("Hãy chọn nhánh đích tại đúng commit đã kiểm thử.")
    commit = git(root,"rev-parse","--verify","refs/heads/"+branch,optional=True).decode().strip()
    if not commit or commit != job.get("commit"):
        raise ValueError("Nhánh đã đổi hoặc thiếu commit được ghim. Hãy tạo bản sửa mới.")
    fields = git(root,"show","-s","--format=%T%n%P",commit).decode().splitlines()
    if fields != [job["tree"],base]:
        raise ValueError("Cây Git hoặc commit cha không khớp.")
    patch = (folder/"change.patch").read_bytes()
    if (hashlib.sha256(patch).hexdigest()!=job["digest"] or
            coding.diff(root,base,commit)!=patch):
        raise ValueError("Git diff không còn khớp bản được duyệt.")
    names = git(root,"diff","--no-renames","--name-only","-z",base,commit,"--")
    files = tuple(p.decode() for p in names.split(b"\0") if p)
    if not files or not set(files) <= set(job["paths"]) & set(repo.names):
        raise ValueError("Có file ngoài phạm vi đăng ký.")
    raw = git(root,"config","--get-all","remote.origin.url",optional=True).decode().splitlines()
    if len(raw)!=1 or git(root,"config","--get-all","remote.origin.pushurl",optional=True):
        raise ValueError("Cần một origin duy nhất, không có pushurl riêng.")
    host,path = destination(raw[0])
    return Plan(key,root,job["project"],host,path,target,base,commit,job["digest"],files),patch


def review_input(plan, patch):
    import guard
    if len(patch)>MAX_BYTES or hashlib.sha256(patch).hexdigest()!=plan.digest:
        raise ValueError("Diff đã thay đổi hoặc vượt 48.000 byte.")
    text = patch.decode("utf-8")
    if guard.unsafe(text):
        raise ValueError("Diff có dấu hiệu chứa khóa. Hãy kiểm tra lại.")
    return {"change.patch":text}


class Forge:
    def __init__(self, plan, token):
        self.plan = plan
        self.token = token
        if plan.provider=="github":
            self.host = "api.github.com"
            self.endpoint = "/repos/"+plan.repo+"/pulls"
        else:
            self.host = "gitlab.com"
            self.endpoint = "/api/v4/projects/"+quote(plan.repo,safe="")+"/merge_requests"

    def request(self, method, suffix="", data=None):
        headers = {"User-Agent":"HybridAI-Mac","Accept":"application/json","Content-Type":"application/json"}
        if self.plan.provider=="github":
            headers["Authorization"] = "Bearer "+self.token
        else:
            headers["PRIVATE-TOKEN"] = self.token
        conn = http.client.HTTPSConnection(self.host, timeout=25)
        try:
            conn.request(method,self.endpoint+suffix,body=json.dumps(data).encode() if data else None,
                         headers=headers)
            response = conn.getresponse()
            if response.status not in (200,201):
                raise ValueError(f"API {self.plan.host} trả HTTP {response.status}. Kiểm tra quyền và PR/MR hiện có.")
            return json.loads(response.read(2_000_000))
        except (OSError, http.client.HTTPException, json.JSONDecodeError):
            raise ValueError("Chưa xác định kết quả API. Kiểm tra nhánh và PR/MR trước khi thử lại.") from None
        finally:
            conn.close()

    def url(self, item):
        p = self.plan
        if p.provider=="github":
            if (item["base"]["ref"]!=p.target or item["head"]["ref"]!=p.branch
                    or item["head"]["sha"]!=p.commit or item["state"]!="open"
                    or item["head"]["repo"]["full_name"].lower()!=p.repo.lower()):
                raise ValueError("PR hiện có khác bản được duyệt hoặc đã đóng.")
            number,segment = item["number"],"pull"
        else:
            if (item["target_branch"]!=p.target or item["source_branch"]!=p.branch
                    or item["sha"]!=p.commit or item["state"]!="opened"
                    or item["source_project_id"]!=item["target_project_id"]):
                raise ValueError("MR hiện có khác bản được duyệt hoặc đã đóng.")
            number,segment = item["iid"],"-/merge_requests"
        if type(number) is not int or number<1:
            raise ValueError("Thiếu mã PR/MR hợp lệ.")
        return f"https://{p.host}/{p.repo}/{segment}/{number}"

    def existing(self):
        p = self.plan
        params = {"state":"all"}
        if p.provider=="github":
            params["head"] = p.repo.split("/")[0]+":"+p.branch
        else:
            params["source_branch"] = p.branch
            params["scope"] = "all"
        items = self.request("GET","?"+urlencode(params))
        if not isinstance(items,list) or len(items)>1:
            raise ValueError("Không xác định được PR/MR duy nhất cho nhánh này.")
        return self.url(items[0]) if items else None

    def create(self):
        return self.url(self.request("POST",data=self.plan.payload()))


class Remote:
    """Use a clean bare repository to avoid local URL rewrites, hooks and push settings."""
    def __init__(self, plan, sandbox):
        self.plan, self.sandbox = plan, sandbox
        git(sandbox,"init","--bare","--quiet","--template=")
        objects = git(plan.root,"rev-parse","--path-format=absolute","--git-path","objects").decode().strip()
        if "\n" in objects or ":" in objects or not Path(objects).is_dir():
            raise ValueError("Đường dẫn Git objects không được hỗ trợ.")
        self.url = "https://"+plan.host+"/"+plan.repo+".git"
        self.env = dict(PATH=TRUSTED_PATH,GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_TERMINAL_PROMPT="0",GIT_NO_REPLACE_OBJECTS="1",
                        GIT_ALTERNATE_OBJECT_DIRECTORIES=objects)
        # Only the fixed, allowlisted service name is embedded. Never interpolate the token.
        username = "x-access-token" if plan.provider=="github" else "oauth2"
        helper = sandbox/"askpass"
        key="hybrid-ai."+plan.provider
        command=(f"/usr/bin/security find-generic-password -a hybrid-ai -s {key} -w 2>/dev/null "
                 f"|| /usr/bin/security find-generic-password -s {key} -w" if sys.platform=="darwin"
                 else "/bin/cat "+shlex.quote(str(BASE/key)))
        helper.write_text('#!/bin/sh\ncase "$1" in\n*Username*) echo '+username+
                          ';;\n*Password*) '+command+';;\n*) exit 1;;\nesac\n')
        helper.chmod(0o700)
        self.env.update(GIT_ASKPASS=str(helper),LC_ALL="C")

    def run(self,*args):
        try:
            result = subprocess.run([git_bin(),"-c","core.hooksPath=/dev/null",
                                     "-c","http.followRedirects=false","-c","credential.helper=",*args],
                                    cwd=self.sandbox,env=self.env,capture_output=True,timeout=60)
        except (OSError,subprocess.TimeoutExpired):
            raise ValueError("Không xác định được kết quả Git. Kiểm tra nhánh từ xa trước khi thử lại.") from None
        if result.returncode:
            raise ValueError("Git từ xa thất bại. Kiểm tra quyền ghi và nhánh trên máy chủ.")
        return result.stdout.decode()

    def check(self):
        p = self.plan
        source, target = "refs/heads/"+p.branch, "refs/heads/"+p.target
        refs = {ref:oid for oid,ref in (line.split() for line in
                self.run("ls-remote","--refs",self.url,target,source).splitlines())}
        if refs.get(target)!=p.base:
            raise ValueError("Nhánh đích trên máy chủ khác commit đã kiểm thử.")
        if source in refs and refs[source]!=p.commit:
            raise ValueError("Nhánh từ xa đã có nội dung khác. Không ghi đè.")
        return source in refs

    def push_new(self):
        ref = "refs/heads/"+self.plan.branch
        # The empty lease allows creation only, including in a race with another push.
        self.run("push","--no-follow-tags","--force-with-lease="+ref+":",self.url,
                 self.plan.commit+":"+ref)


def publish(plan, registry, forge, remote, jobs=None, progress=None):
    # CLI holds deploy.lock. Recheck local and remote identity after approval.
    if prepare(plan.key,registry,jobs)[0]!=plan:
        raise ValueError("Dữ liệu đã thay đổi sau khi duyệt.")
    present = remote.check()
    link = forge.existing()
    if link and not present:
        raise ValueError("PR/MR đã có nhưng nhánh nguồn không còn.")
    if not present:
        if progress:
            progress("Push nhánh mới")
        remote.push_new()
    if not remote.check():
        raise ValueError("Chưa xác minh được nhánh đã push.")
    if not link:
        if progress:
            progress("Mở PR/MR nháp")
        link = forge.create()
    save_json((jobs or coding.JOBS)/plan.key/"publication.json",
              dict(url=link,commit=plan.commit,base=plan.base,created=int(time.time())))
    return link


def demo():
    with tempfile.TemporaryDirectory(prefix="hybrid-pr-") as tmp:
        root = Path(tmp).resolve()
        entry = coding.demo_repo(root)
        git(root,"branch","-m","main")
        jobs = root/"jobs"
        job,passed = coding.demo_patch(entry,jobs)
        if not passed:
            raise ValueError("Bộ test mẫu chưa đạt. Chạy code prepare.")
        registry = {"sample":entry}
        coding.inspect_job(job.name,"approve",registry,jobs)
        print("MÔ PHỎNG · Repo tạm, Git và Docker thật. Không kết nối máy chủ.")
        for host in ("github.com","gitlab.com"):
            git(root,"config","remote.origin.url",f"https://{host}/example/sample.git")
            plan,patch = prepare(job.name,registry,jobs)
            print(plan.describe())
            print("Tiêu đề",plan.payload()["title"])
        print(coding.display(patch))


def decide(update, settings, api, base=None):
    """Handle only publication callbacks. Ordinary review menus remain independent."""
    cb = update.get("callback_query")
    msg = cb.get("message",{}) if cb else update.get("message",{})
    text = cb.get("data","") if cb else msg.get("text","").strip()
    match = re.fullmatch(r"/pr_(yes|no)_([0-9a-f]{24})",text)
    if not match:
        return False
    owner = settings["owner"]
    sender = (cb or msg).get("from",{})
    chat = msg.get("chat",{})
    if (not settings.get("live") or sender.get("id")!=owner or sender.get("is_bot")
            or chat.get("id")!=owner or chat.get("type")!="private"
            or "forward_origin" in msg or "via_bot" in msg):
        return True
    base = base or BASE
    path = base/"publish-ticket.json"
    result = "Yêu cầu hết hạn hoặc đã xử lý."
    with (base/"publish-ticket.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if path.exists():
            ticket = json.loads(path.read_text())
            if (ticket["nonce"]==match[2] and ticket["state"]=="waiting"
                    and ticket["owner"]==owner and ticket["bot"]==settings["bot_id"]
                    and time.time()<ticket["expires"]
                    and ((cb and msg.get("message_id")==ticket["message"])
                         or (not cb and msg.get("date",0)>=ticket["created"]))):
                ticket["state"] = match[1]
                save_json(path,ticket)
                result = ("Đã duyệt đăng bản nháp." if match[1]=="yes" else "Đã từ chối đăng bản nháp.")
    try:
        if cb:
            api.call("answerCallbackQuery",callback_query_id=cb["id"],text=result)
        else:
            api.call("sendMessage",chat_id=owner,text=result)
    except (RuntimeError,OSError,http.client.HTTPException):
        pass
    return True


def telegram_gate(plan, settings, api, base=None):
    if not settings.get("live") or not settings.get("owner"):
        raise ValueError("Cần bot riêng đã ghép và bật live.")
    base = base or BASE
    path = base/"publish-ticket.json"
    nonce = secrets.token_hex(12)
    yes,no = "/pr_yes_"+nonce,"/pr_no_"+nonce
    created = int(time.time())
    deadline = time.monotonic()+TTL
    owner = settings["owner"]
    summary = plan.describe()
    accepted = False
    with (base/"publish-ticket.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        sent = api.call("sendMessage",chat_id=owner,
                        text=summary+"\nDuyệt push và tạo bản nháp trong 5 phút. Có thể kích hoạt CI.\n"+yes+"\n"+no,
                        link_preview_options={"is_disabled":True},
                        reply_markup={"inline_keyboard":[[{"text":"Duyệt đăng nháp","callback_data":yes},
                                                         {"text":"Từ chối","callback_data":no}]]})
        ticket = dict(nonce=nonce,owner=owner,bot=settings["bot_id"],message=sent["message_id"],
                      created=created,expires=created+TTL,state="waiting",plan=summary)
        save_json(path,ticket)
    print("Chờ chủ bot duyệt trong Telegram…",flush=True)
    try:
        while time.monotonic()<deadline and time.time()<ticket["expires"]:
            decision = json.loads(path.read_text())
            if decision == dict(ticket,state="yes"):
                accepted = True
                return
            if decision != ticket:
                raise ValueError("Yêu cầu bị từ chối hoặc đã thay đổi.")
            time.sleep(.4)
        raise ValueError("Hết thời gian xác nhận Telegram.")
    finally:
        with (base/"publish-ticket.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            path.unlink(missing_ok=True)
        try:
            state = "Đã duyệt. Xem kết quả đăng trong Terminal." if accepted else "Đã hủy hoặc hết hạn."
            api.call("editMessageText",chat_id=owner,message_id=ticket["message"],text=summary+"\n"+state,
                     reply_markup={"inline_keyboard":[]},link_preview_options={"is_disabled":True})
        except (RuntimeError,OSError,http.client.HTTPException):
            pass
