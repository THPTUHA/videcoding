"""macOS per-user installer. All commands use the same stable release pointer."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).resolve().parent
BASE = Path.home().resolve() / ("Library/Application Support/HybridAI" if sys.platform=="darwin" else ".local/share/HybridAI")
CURRENT = BASE / "current"
PREVIOUS = BASE / "previous"
RELEASES = BASE / "releases"
SETTINGS = BASE / "settings.json"
PROVIDERS = BASE / "providers.yaml"
LABEL = "local.hybridai.review"
DOMAIN = f"gui/{os.getuid()}"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
LOG = BASE / "service.log"
PHASE1_FILES = ["deploy.py", "flow.py", "providers.py", "service.py", "example.py", "providers.yaml",
                "requirements.txt", "test_flow.py", "test_providers.py", "test_phase1.py", "test_deploy.py"]
PHASE2_FILES = PHASE1_FILES + ["projects.py", "test_projects.py"]
PHASE3_FILES = PHASE2_FILES + ["coding.py", "test_coding.py"]
PHASE4_FILES = PHASE3_FILES + ["tasks.py", "test_tasks.py"]
PHASE5_FILES = PHASE4_FILES + ["dashboard.py", "dashboard.html", "dashboard.css", "dashboard.js", "test_dashboard.py"]
PHASE6_FILES = PHASE5_FILES + ["workers.py", "test_workers.py"]
PHASE7_FILES = PHASE6_FILES + ["pulls.py", "test_pulls.py"]
PHASE8_FILES = PHASE7_FILES + ["issues.py", "test_issues.py"]
PHASE9_FILES = PHASE8_FILES + ["cloud.py","hub.py","node.py","test_cloud.py"]
PHASE10_FILES = PHASE9_FILES + ["wizard.py","provision.py","test_wizard.py"]
PHASE101_FILES = PHASE10_FILES + ["vpn.py","test_vpn.py"]
PHASE13_FILES = PHASE101_FILES + ["orchestrate.py","guard.py","operations.py","test_phases.py"]

PHASE16_FILES = PHASE13_FILES + ["multitask.py","batchworker.py","test_multitask.py"]

PHASE17_FILES = PHASE16_FILES + ["bootstrap.sh","dependencies.py","test_dependencies.py"]
PHASE18_FILES = PHASE17_FILES + ["sessions.py","sessionhub.py","test_sessions.py"]
PHASE21_FILES = PHASE18_FILES + ["ops.py","recovery.py","metering.py","healthguard.py","test_ops.py"]


FILES = PHASE21_FILES + ["runtimes.py","studio.py","iterations.py","test_studio.py"]


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
    os.replace(out.name, path)


def save_json(path, data):
    atomic(path, (json.dumps(data, indent=2, ensure_ascii=False)+"\n").encode())


def trim_log(path, limit=5*1024*1024, keep=1024*1024):
    """Bound local daemon logs at startup without touching symlinks."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size <= limit:
            return
        with path.open("rb") as src:
            src.seek(-keep, os.SEEK_END)
            tail = src.read()
        atomic(path, tail)
    except OSError:
        pass


def load_settings():
    if not SETTINGS.exists():
        return {"projects": {}, "allow": "codex", "live": False, "send_results": False}
    return json.loads(SETTINGS.read_text(encoding="utf-8"))


def version(source=SOURCE):
    digest = hashlib.sha256()
    # Verify prior release manifests when rolling back.
    manifest = FILES
    if source != SOURCE and not (source/"studio.py").exists():
        manifest = PHASE21_FILES
    if source != SOURCE and not (source/"ops.py").exists():
        manifest = PHASE18_FILES
    if source != SOURCE and not (source/"sessions.py").exists():
        manifest = PHASE17_FILES
    if source != SOURCE and not (source/"dependencies.py").exists():
        manifest = PHASE16_FILES
    if source != SOURCE and not (source/"multitask.py").exists():
        manifest = PHASE13_FILES
    if source != SOURCE and not (source/"guard.py").exists():
        manifest = PHASE101_FILES
    if source != SOURCE and not (source/"vpn.py").exists():
        manifest = PHASE10_FILES
    if source != SOURCE and not (source/"wizard.py").exists():
        manifest = PHASE9_FILES
    if source != SOURCE and not (source/"cloud.py").exists():
        manifest = PHASE8_FILES
    if source != SOURCE and not (source/"issues.py").exists():
        manifest = PHASE7_FILES
    if source != SOURCE and not (source/"pulls.py").exists():
        manifest = PHASE6_FILES
    if source != SOURCE and not (source/"workers.py").exists():
        manifest = PHASE5_FILES
    if source != SOURCE and not (source/"dashboard.py").exists():
        manifest = PHASE4_FILES
    if source != SOURCE and not (source/"tasks.py").exists():
        manifest = PHASE3_FILES if (source/"coding.py").exists() else (
            PHASE2_FILES if (source/"projects.py").exists() else PHASE1_FILES)
    for name in manifest:
        digest.update(name.encode()+b"\0"+(source/name).read_bytes())
    return digest.hexdigest()[:16]


def environment():
    # launchd does not load shell startup files. Only collect trusted absolute tool directories.
    paths = []
    for command in ["codex", "claude", "node", "git", "docker", "tmux"]:
        exe = shutil.which(command)
        if exe and os.path.isabs(exe):
            paths.append(str(Path(exe).parent))
    paths += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    env = {"PATH": ":".join(dict.fromkeys(paths)), "LANG": "en_US.UTF-8"}
    blocked = os.environ.get("HYBRIDAI_BLOCKED_BOTS", "").strip()
    if blocked and re.fullmatch(r"[A-Za-z0-9_@., -]{1,200}", blocked):
        env["HYBRIDAI_BLOCKED_BOTS"] = blocked
    return env


def plist():
    return {"Label": LABEL, "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
            "ThrottleInterval": 60, "WorkingDirectory": str(BASE), "Umask": 0o077,
            "ProgramArguments": [str(CURRENT/"env/bin/python3"), "-B", "-u", str(CURRENT/"service.py"), "serve"],
            "EnvironmentVariables": environment(), "StandardOutPath": str(LOG), "StandardErrorPath": str(LOG)}


def ctl(*args, check=True):
    result = subprocess.run(["/bin/launchctl", *map(str, args)], capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError(f"launchctl {args[0]} thất bại ({result.returncode}): {result.stderr.strip()}")
    return result


def active():
    try:
        pid = int((BASE/"ready").read_text())
    except (FileNotFoundError,ValueError):
        return False
    result = ctl("print", DOMAIN+"/"+LABEL, check=False)
    return result.returncode == 0 and f"pid = {pid}" in {line.strip() for line in result.stdout.splitlines()} and "state = running" in result.stdout


def loaded():
    return ctl("print", DOMAIN+"/"+LABEL, check=False).returncode == 0


def owned_plist():
    if PLIST.is_symlink() or (PLIST.exists() and
            plistlib.loads(PLIST.read_bytes()).get("ProgramArguments", [])[:1] != [str(CURRENT/"env/bin/python3")]):
        raise ValueError("LaunchAgent trùng tên nhưng thuộc chương trình khác.")


def stop():
    owned_plist()
    if loaded():
        if not PLIST.exists():
            raise ValueError("LaunchAgent trùng tên, không xác định được chủ sở hữu.")
        ctl("bootout", DOMAIN+"/"+LABEL)
        for _ in range(100):
            if not loaded():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Dịch vụ chưa dừng hẳn. Kiểm tra status và logs.")
    PLIST.unlink(missing_ok=True)
    (BASE/"ready").unlink(missing_ok=True)


def run_app(*args, release=None, script="service.py"):
    release = release or CURRENT
    subprocess.run([release/"env/bin/python3", "-B", release/script, *args], check=True)


def start():
    if not load_settings().get("owner"):
        raise ValueError("Chưa ghép bot. Chạy setup.")
    run_app("check")
    stop()
    import healthguard
    healthguard.reset("bot")
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    atomic(PLIST, plistlib.dumps(plist()))
    try:
        ctl("bootstrap", DOMAIN, PLIST)
        for _ in range(60):
            if active():
                print("Bot đã sẵn sàng. Gửi /help trong chat riêng.")
                return
            time.sleep(0.5)
        raise RuntimeError("Không thấy bot sẵn sàng sau 30 giây. Xem logs.")
    except BaseException:
        stop()
        raise


def release_link(link, target):
    if link.exists() and not link.is_symlink():
        raise ValueError(f"Không ghi đè thư mục {link}")
    if target.parent != RELEASES or not target.is_dir():
        raise ValueError("Bản cài không hợp lệ.")
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        staging = Path(tmp)/"link"
        staging.symlink_to(target)
        os.replace(staging, link)


def activate(target):
    old = CURRENT.resolve() if CURRENT.exists() else None
    if old and old.parent != RELEASES:
        raise ValueError("Liên kết current không thuộc thư mục releases.")
    if old == target:
        print("Đã ở đúng phiên bản", target.name)
        return
    was_running = loaded()
    if was_running:
        stop()
    try:
        release_link(CURRENT, target)
        if was_running:
            start()
        if old:
            release_link(PREVIOUS, old)
    except BaseException:
        if old:
            release_link(CURRENT, old)
            if was_running:
                start()
        raise
    print(f"Đã kích hoạt {target.name}")


def test(release, *, staging=False):
    target=release.resolve()
    if target.parent!=RELEASES or (not staging and version(target)!=target.name):
        raise ValueError("Nội dung bản cài đã thay đổi hoặc đường dẫn không hợp lệ.")
    subprocess.run([release/"env/bin/python3", "-B", "-m", "unittest", "discover", "-q"], cwd=release, check=True)
    run_app("validate", release=release)


def install():
    tag = version()
    target = RELEASES/tag
    RELEASES.mkdir(mode=0o700, exist_ok=True)
    if target.is_symlink():
        raise ValueError("Không chấp nhận symlink thay cho thư mục phiên bản.")
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=RELEASES) as staging:
            stage = Path(staging)
            for name in FILES:
                shutil.copyfile(SOURCE/name, stage/name)
            requirement = (stage/"requirements.txt").read_bytes()
            key = hashlib.sha256(requirement + sys.version.encode()).hexdigest()[:12]
            venv = BASE/("venv-"+key)
            python = venv/"bin/python3"
            if not python.exists():
                subprocess.run([sys.executable, "-m", "venv", venv], check=True)
            if subprocess.run([python, "-c", "import yaml; assert yaml.__version__=='6.0.3'"],
                              capture_output=True).returncode:
                subprocess.run([python, "-m", "pip", "install", "--disable-pip-version-check",
                                "--only-binary=:all:", "-r", stage/"requirements.txt"], check=True)
            (stage/"env").symlink_to(venv, target_is_directory=True)
            test(stage, staging=True)
            stage.rename(target)
    else:
        test(target)
    if not PROVIDERS.exists():
        atomic(PROVIDERS,(target/"providers.yaml").read_bytes())
    if not SETTINGS.exists():
        save_json(SETTINGS,load_settings())
    activate(target)


def main():
    if sys.argv[1:2]==["studio"]:
        import studio
        if sys.argv[2:3]==["demo"] and (CURRENT/"env/bin/python3").is_file():
            return subprocess.run([CURRENT/"env/bin/python3","-B",SOURCE/"studio.py",*sys.argv[2:]],check=True)
        return studio.main(sys.argv[2:])
    if sys.argv[1:2]==["ops"]:
        import ops
        if sys.argv[2:3] in (["demo"],["check"]) and (CURRENT/"env/bin/python3").is_file():
            return subprocess.run([CURRENT/"env/bin/python3","-B",SOURCE/"ops.py",*sys.argv[2:]],check=True)
        return ops.main(sys.argv[2:])
    if sys.argv[1:2]==["sessions"]:
        import sessions
        return sessions.main(sys.argv[2:])
    if sys.argv[1:2]==["deps"]:
        import dependencies
        return dependencies.main(sys.argv[2:])
    if len(sys.argv)==1 or sys.argv[1]=="wizard":
        import dependencies
        python=CURRENT/"env/bin/python3"
        subprocess.run([python if python.is_file() and dependencies.runtime_ok(python) else sys.executable,"-B",
                        SOURCE/"wizard.py",*sys.argv[2:]],check=True)
        return
    if sys.argv[1:2]==["cloud"]:
        subprocess.run([sys.executable,"-B",SOURCE/"cloud.py",*sys.argv[2:]],check=True)
        return
    parser = argparse.ArgumentParser(prog="hybrid-ai-setup.sh",description="Hybrid AI · triển khai bot review trên macOS",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""wizard                   Cài từng bước, tiếp tục hoặc quản lý (mặc định)
studio [status|scan ROOT|history TEN|demo]    Build, phân vai và bộ nhớ dự án
ops [status|check|budget|set|demo]    Vận hành, phục hồi và ngân sách AI
sessions [on|off|demo|attach ID]     Quản lý phiên tmux trên worker
deps [--help]            Kiểm tra và cài công cụ theo kiến trúc
setup [--owner ID]       Cài, ghép bot riêng và tự chạy sau đăng nhập (mô phỏng)
install / update         Cài hoặc cập nhật, giữ cấu hình và trạng thái dịch vụ
connect [--owner ID]     Ghép lại, kể cả khi đổi token
live --allow codex       Bật review thật, thêm --send-results để gửi trích đoạn
simulate                 Quay về mô phỏng
project add TEN REPO --file FILE     Lặp --file để chọn nhiều file
project add TEN REPO --repo          Cho phép chọn file nguồn Git theo số
project demo                         Thử review hai file mẫu trong repo tạm
project preview TEN [--page 2]       Xem danh sách, dùng --select 1,3 để xem nhóm
project review TEN --select 1,3 --task "..." [--mode codex] [--live]
project list / project remove TEN    Liệt kê hoặc bỏ đăng ký
code prepare / code demo             Chuẩn bị Docker và thử sửa Python trong Git worktree
code enable TEN / code disable TEN   Bật hoặc tắt đề xuất sửa cho project
code run TEN --select 1 --task "..." [--mode codex] [--live]
code list / code diff ID / code approve ID / code reject ID
cloud demo / cloud --help             Kiểm thử VPS và worker qua Docker\nissues demo / issues list             Thử và xem trạng thái theo dõi issue
issues enable TEN --select 1 --mode codex [--label hybrid-ai]
issues disable TEN / issues retry TEN SO
pr demo / pr preview ID                Xem trước PR GitHub hoặc MR GitLab
pr review ID [--mode codex] [--live]  Review Git diff trên nhánh đã duyệt
pr publish ID --live [--telegram]     Xác nhận push và mở PR/MR nháp
key github / key gitlab               Lưu token riêng vào Keychain
queue demo / queue list / queue history / queue show ID
workers status / workers demo         Xem hoặc thử xử lý nhiều tác vụ trên Mac
workers 1 / workers 2 / workers 3     Chọn số tác vụ được phép chạy cùng lúc
dashboard [--live] [--no-open]        Mở dashboard riêng trên Mac, mặc định mô phỏng
key deepseek / key gemini             Lưu khóa API vào Keychain
provider NAME on|off [--model ID]     Quản lý AI không cần sửa YAML
status / start / stop / restart / logs / verify / rollback""")
    parser.add_argument("action", nargs="?", default="setup", choices=[
        "plan","install","update","setup","connect","doctor","verify","demo","start","stop","restart",
        "status","logs","rollback","project","code","pr","issues","queue","dashboard","workers","live","simulate","key","provider","test"])
    args, rest = parser.parse_known_args()
    action = args.action
    if sys.version_info < (3,9) or sys.platform != "darwin" or os.getuid()==0:
        raise ValueError("Chạy trên macOS bằng tài khoản thường với Python 3.9+.")
    if action not in ("project","code","pr","issues","queue","dashboard","workers","live","demo","key","provider","connect","setup","doctor") and rest:
        parser.error("Tham số không hỗ trợ: " + " ".join(rest))
    if action == "plan":
        print(f"Bản {version()} → {BASE}\nCài venv, kiểm thử, chuyển phiên bản. Giữ cấu hình và báo cáo.")
        print("setup ghép bot riêng, lưu Keychain và bật LaunchAgent. install chỉ cài mã.")
        return
    if action == "status":
        s = load_settings()
        print("Phiên bản", CURRENT.resolve().name if CURRENT.exists() else "chưa cài")
        print("Bot", "@"+s["username"] if s.get("username") else "chưa ghép")
        print("Chế độ", "THẬT" if s["live"] else "MÔ PHỎNG", "· Dự án",len(s["projects"]))
        print("LaunchAgent", "đang chạy" if active() else
              "đã nạp, chưa sẵn sàng" if loaded() else "đã dừng")
        return
    if action == "logs":
        if LOG.exists():
            subprocess.run(["/usr/bin/tail","-n","50",LOG],check=True)
        else:
            print("Chưa có log.")
        return
    if action == "test":
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-q"],cwd=SOURCE,check=True)
        return
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if action=="workers":
        if not (CURRENT/"workers.py").is_file():
            raise ValueError("Chạy update để dùng workers.")
        run_app(action,*rest)
        return
    if action == "dashboard":
        if not (CURRENT/"dashboard.py").is_file():
            raise ValueError("Chạy update trước khi mở dashboard.")
        run_app(*rest, script="dashboard.py")
        return
    with (BASE/"deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == "stop":
            stop()
            print("Đã dừng và tắt tự chạy khi đăng nhập.")
            return
        if action in ("install","update","setup"):
            install()
            if action!="setup":
                return
            owner = load_settings().get("owner")
            if owner and (not rest or rest == ["--owner", str(owner)]):
                if not active():
                    start()
                return
            action="connect"
        if not CURRENT.exists():
            if action in ("doctor","demo"):
                subprocess.run([sys.executable,"-B",SOURCE/"flow.py",action,*rest],check=True)
                return
            raise ValueError("Chạy install hoặc setup trước.")
        if action in ("start","restart"):
            start()
        elif action=="rollback":
            if not PREVIOUS.exists():
                raise ValueError("Chưa có phiên bản trước.")
            test(PREVIOUS)
            activate(PREVIOUS.resolve())
        elif action=="verify":
            test(CURRENT)
            if load_settings().get("owner"):
                run_app("check")
            else:
                print("Đạt kiểm tra cục bộ. Chưa có bot riêng để xác minh Telegram.")
        elif action in ("doctor","demo"):
            run_app(action, "--config", PROVIDERS, *rest,script="flow.py")
        else:
            configure(action, rest)


def configure(action, rest):
    """Caller holds deploy.lock for the full settings transaction."""
    old = SETTINGS.read_bytes()
    old_providers = PROVIDERS.read_bytes()
    running = loaded()
    if action=="connect" and running:
        stop()
    try:
        run_app(action,*rest)
        if action=="connect" or (running and (SETTINGS.read_bytes()!=old or PROVIDERS.read_bytes()!=old_providers or action=="key")):
            start()
    except BaseException:
        if SETTINGS.read_bytes()!=old:
            atomic(SETTINGS,old)
        if PROVIDERS.read_bytes()!=old_providers:
            atomic(PROVIDERS,old_providers)
        if running and not loaded():
            start()
        raise


if __name__=="__main__":
    os.umask(0o077)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Đã hủy.")
    except subprocess.CalledProcessError as err:
        sys.exit(err.returncode)
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))
