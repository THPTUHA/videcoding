"""Phase 9 packaging and service lifecycle. Server setup needs only Python and Docker Compose."""
import argparse
import json
import healthguard
import os
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import deploy
import operations

HOME=Path.home()/".hybridai-hub"
SOURCE=Path(__file__).resolve().parent
NODE="local.hybridai.node"
PLIST=Path.home()/"Library/LaunchAgents"/(NODE+".plist")
DOCKERFILE="""FROM python:3.12-alpine
RUN pip install --no-cache-dir --disable-pip-version-check 'psycopg[binary]==3.2.10' 'PyYAML==6.0.3'
WORKDIR /app
COPY *.py providers.yaml ./
CMD ["python","-Bu","hub.py"]
"""
COMPOSE="""services:
  db:
    image: postgres:16-alpine
    entrypoint: ["/bin/sh","/maintain.sh","start"]
    restart: unless-stopped
    environment:
      POSTGRES_DB: hybrid
      POSTGRES_PASSWORD: ADMIN_PASSWORD
      APP_PASSWORD: APP_SECRET
    volumes:
      - ./maintain.sh:/maintain.sh:ro
      - archives:/archive
      - database:/var/lib/postgresql/data
      - ./init.sh:/docker-entrypoint-initdb.d/init.sh:ro
    networks: [backend]
    healthcheck:
      test: ["CMD", "pg_isready", "-U", "postgres", "-d", "hybrid", "-h", "127.0.0.1"]
      interval: 2s
      timeout: 3s
      retries: 30
  hub:
    build: ./app
    user: "NODE_USER"
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    depends_on:
      db:
        condition: service_healthy
    networks: [backend, default]
    volumes:
      - archives:/archive:ro
      - ./private:/run/hybrid:ro
    ports:
      - "127.0.0.1:HUB_PORT:8080"
    healthcheck:
      test: ["CMD","python","-Bc","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=3)"]
      interval: 3s
      timeout: 5s
      retries: 20
networks:
  backend:
    internal: true
volumes:
  database:
  archives:
"""
INIT=r"""#!/bin/sh
set -eu
psql -v ON_ERROR_STOP=1 --username postgres --dbname hybrid <<'SQL'
\getenv pass APP_PASSWORD
CREATE ROLE scheduler LOGIN PASSWORD :'pass';
GRANT USAGE, CREATE ON SCHEMA public TO scheduler;
SQL
"""


def compose(root,*args,**kwargs):
    return subprocess.run(["docker","compose","--project-name",root.name.lstrip("."),
                           "-f",root/"compose.yaml",*args],cwd=root,check=True,**kwargs)


def install(root,demo=False):
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    private=root/"private"
    private.mkdir(mode=0o700,exist_ok=True)
    for path in (private/"db",private/"dashboard",root/"admin"):
        if not path.exists():
            deploy.atomic(path,secrets.token_hex(32).encode())
    app=root/"app"
    app.mkdir(exist_ok=True)
    for name in deploy.FILES:
        if name.startswith("test_") and not (demo and name in ("test_cloud.py","test_phases.py","test_multitask.py")):
            continue
        if name.endswith(".py") or name=="providers.yaml":
            shutil.copyfile(SOURCE/name,app/name)
            (app/name).chmod(0o644)
    deploy.atomic(app/"Dockerfile",DOCKERFILE.encode())
    deploy.atomic(root/"maintain.sh",operations.MAINTAIN.encode())
    deploy.atomic(root/"init.sh",INIT.encode())
    (root/"init.sh").chmod(0o755)
    uid=os.getuid() or 65534
    if not os.getuid():
        os.chown(private,uid,uid)
        for path in private.iterdir():
            os.chown(path,uid,uid)
    yaml=(COMPOSE.replace("ADMIN_PASSWORD",(root/"admin").read_text())
          .replace("APP_SECRET",(private/"db").read_text()).replace("NODE_USER",f"{uid}:{uid}")
          .replace("HUB_PORT","" if demo else "18763"))
    deploy.atomic(root/"compose.yaml",yaml.encode())
    snapshot(root)
    compose(root,"up","--build","--detach","--wait","--wait-timeout","120")
    security(root)


def demo():
    docker=os.environ.get("DOCKER_HOST") or subprocess.check_output(
        ["docker","context","inspect","--format","{{.Endpoints.docker.Host}}"], text=True).strip()
    if not docker.startswith("unix:///"):
        raise ValueError("Chỉ chạy demo với Docker cục bộ.")
    root=Path(tempfile.mkdtemp(prefix="hybridtest")).resolve()
    try:
        install(root,True)
        compose(root,"exec","-T","hub","python","-B","test_cloud.py","postgres")
        compose(root,"restart","hub")
        compose(root,"up","-d","--wait","--wait-timeout","60")
        compose(root,"exec","-T","hub","python","-B","test_cloud.py","restart")
        if sys.platform=="darwin":
            python=deploy.CURRENT/"env/bin/python3"
            for test in ("test_cloud.py","test_phases.py","test_multitask.py"):
                subprocess.run([python if python.exists() else sys.executable,"-B",SOURCE/test,
                                "host",root],check=True)
        compose(root,"exec","-T","hub","python","-B","test_phases.py","postgres")
        compose(root,"exec","-T","hub","python","-B","test_multitask.py","postgres")
        name=backup(root)
        maintenance(root,"verify",name)
        compose(root,"exec","-T","hub","python","-B","test_phases.py","before_restore")
        recover(root,name)
        compose(root,"exec","-T","hub","python","-B","test_phases.py","restored")
        print("Đạt kiểm thử PostgreSQL và Docker. Không kết nối Telegram hoặc AI thật.")
    except subprocess.CalledProcessError:
        if (root/"compose.yaml").exists():
            compose(root,"logs","--tail","25")
        raise
    finally:
        if (root/"compose.yaml").exists():
            compose(root,"down","-v","--rmi","local")
        shutil.rmtree(root)


def snapshot(root):
    base=root/"snapshots"
    base.mkdir(mode=0o700,exist_ok=True)
    target=base/str(time.time_ns())
    target.mkdir(mode=0o700)
    for name in ("compose.yaml","admin","private/db","private/dashboard","private/bot.json",
                 "private/watch.json","private/hybrid-ai.github","private/hybrid-ai.gitlab"):
        src=root/name
        if src.is_file() and not src.is_symlink():
            deploy.atomic(target/src.name,src.read_bytes())
    for old in sorted(base.glob("[0-9]*"))[:-10]:
        if old.is_dir() and old.name.isdigit() and not old.is_symlink():
            shutil.rmtree(old)


def maintenance(root,op,*args):
    for name in args:
        if not re.fullmatch(r"hybrid-[0-9]{8}T[0-9]{6}Z-[0-9]+\.dump",name):
            raise ValueError("Sai tên bản sao lưu.")
    return compose(root,"exec","-T","db","sh","/maintain.sh",op,*args,
                   stdout=subprocess.PIPE,text=True).stdout.strip()


def backup(root):
    snapshot(root)
    return maintenance(root,"backup")


def recover(root,name):
    maintenance(root,"verify",name)
    compose(root,"stop","hub")
    try:
        print("Bản an toàn",backup(root))
        maintenance(root,"restore",name)
    finally:
        compose(root,"up","-d","--wait","--wait-timeout","60","hub")
    print("Hub đã khóa. Kiểm tra trước khi mở lại bằng /unlock CONFIRM.")


def watch(root,source=None):
    import getpass
    private=root/"private"
    path=private/"watch.json"
    watches=json.loads(path.read_text()) if path.exists() else {}
    print("Đang theo dõi",", ".join(watches) or "chưa có")
    key=source[0] if source else input("Worker/dự án · ").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}/[a-z][a-z0-9_-]{0,30}",key):
        raise ValueError("Sai worker/dự án.")
    origin=source[1] if source else input("Origin như github.com/owner/repo, gõ REMOVE để tắt · ").strip()
    if origin=="REMOVE":
        watches.pop(key,None)
    else:
        provider=source[2] if source else input("AI đã cấp quyền · ").strip()
        label=input("Nhãn issue [hybrid-ai] · ").strip() or "hybrid-ai"
        spec=dict(origin=origin,provider=provider,label=label)
        code="""import sys,json,pulls,issues,re,providers
s=json.load(sys.stdin)
host,repo=pulls.destination('https://'+s['origin'])
if (host+'/'+repo!=s['origin'] or not re.fullmatch(issues.LABEL,s['label'])
    or s['provider'] not in providers.NAMES): sys.exit('Sai nguồn hoặc AI')
"""
        compose(root,"exec","-T","hub","python","-Bc",code,input=json.dumps(spec).encode())
        name="hybrid-ai."+origin.split(".")[0]
        token=getpass.getpass("Token đọc issue dùng chung trên Hub cho dịch vụ này, Enter giữ khóa cũ · ").strip()
        if token:
            deploy.atomic(private/name,token.encode())
            if not os.getuid():
                os.chown(private/name,65534,65534)
        elif not (private/name).is_file():
            raise ValueError("Thiếu khóa đọc issue.")
        watches[key]=spec
    deploy.save_json(path,watches)
    if not os.getuid():
        os.chown(path,65534,65534)
    snapshot(root)
    print("Đã lưu. Hub kiểm tra mỗi 120 giây khi worker cho phép và đã ghép bot.")


def security(root):
    port=compose(root,"port","hub","8080",stdout=subprocess.PIPE,text=True).stdout.strip()
    if not port.startswith("127.0.0.1:"):
        raise ValueError("Cổng Hub không giới hạn ở loopback.")
    for path in [root,root/"compose.yaml",root/"admin",root/"private",*(root/"private").iterdir()]:
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError("Kiểm tra quyền "+path.name)
    for role in ("hub","db"):
        cid=compose(root,"ps","-q",role,stdout=subprocess.PIPE,text=True).stdout.strip()
        data=json.loads(subprocess.check_output(["docker","inspect",cid]))[0]
        cfg=data["HostConfig"]
        if cfg["Privileged"] or (role=="db" and cfg["PortBindings"]) or any(
                m["Destination"].endswith("docker.sock") for m in data["Mounts"]):
            raise ValueError("Kiểm tra cấu hình Docker "+role)
        if role=="hub" and (not cfg["ReadonlyRootfs"] or "ALL" not in cfg["CapDrop"]
                            or data["Config"]["User"].split(":")[0] in ("","0","root")):
            raise ValueError("Kiểm tra quyền Hub.")
    print("OK · loopback, quyền file, Docker Hub và database")


def server(args):
    if args.op=="watch":
        return watch(HOME,args.source)
    if args.op=="security":
        return security(HOME)
    if args.op=="emergency":
        code="import hub,guard\nwith hub.connect() as db: guard.emergency(db,'admin',True)"
        return compose(HOME,"exec","-T","hub","python","-Bc",code)
    if args.op=="backup":
        return print("Đã kiểm chứng",backup(HOME))
    if args.op in ("verify-backup","restore"):
        names=maintenance(HOME,"list").splitlines()
        print("\n".join(names))
        name=input("Tên bản sao lưu [mới nhất] · ").strip() or names[0]
        if name not in names:
            raise ValueError("Sai tên bản sao lưu.")
        if args.op=="verify-backup":
            maintenance(HOME,"verify",name)
            return print("Đã khôi phục thử thành công.")
        if input("Gõ RESTORE để thay dữ liệu và khóa Hub · ")!="RESTORE":
            raise ValueError("Đã hủy.")
        return recover(HOME,name)

    if args.op=="up":
        install(HOME)
        print("Hub đã chạy tại 127.0.0.1:18763. Dùng cloud bot và cloud add để cấu hình.")
    elif args.op=="down":
        compose(HOME,"down")
    elif args.op=="status":
        compose(HOME,"ps")
    elif args.op=="dashboard":
        if not sys.stdout.isatty():
            raise ValueError("Chỉ hiện khóa trong Terminal riêng.")
        print("http://127.0.0.1:18763 · admin ·",(HOME/"private/dashboard").read_text())
    elif args.op=="bot":
        import getpass
        if not sys.stdin.isatty() or args.owner<=0:
            raise ValueError("Cần Telegram ID cá nhân và Terminal riêng.")
        token=getpass.getpass("Token bot AI riêng (ẩn): ").strip()
        check="import flow,service,sys; print(service.identity(flow.Telegram(sys.stdin.read()))['username'])"
        compose(HOME,"exec","-T","hub","python","-Bc",check,input=token.encode())
        if input(f"Gõ BOT {args.owner} để cho phép tài khoản này: ")!="BOT "+str(args.owner):
            raise ValueError("Đã hủy.")
        path=HOME/"private/bot.json"
        deploy.save_json(path,dict(token=token,owner=args.owner))
        if not os.getuid():
            os.chown(path,65534,65534)
        snapshot(HOME)
        compose(HOME,"restart","hub")
    else:
        if not re.fullmatch("[a-z][a-z0-9_-]{0,30}",args.worker):
            raise ValueError("Sai tên worker.")
        if args.op=="add" and not sys.stdout.isatty():
            raise ValueError("Chỉ hiện khóa trong Terminal riêng.")
        token=secrets.token_hex(32) if args.op=="add" else ""
        code=("import sys,hub\nwith hub.connect() as db:\n"
              " hub.register(db,sys.argv[1],sys.stdin.read() or None)")
        compose(HOME,"exec","-T","hub","python","-Bc",code,args.worker,input=token.encode())
        print("Khóa riêng worker, lưu kín để ghép" if token else "Đã thu hồi",args.worker,token)


def node_service(op):
    if op=="start":
        healthguard.reset("node")
    target=deploy.CURRENT
    if sys.platform=="darwin":
        domain=deploy.DOMAIN
        if PLIST.exists() and (PLIST.is_symlink() or plistlib.loads(PLIST.read_bytes()).get("Label")!=NODE):
            raise ValueError("LaunchAgent không thuộc HybridAI.")
        if op=="node-status":
            print("Worker","đang nạp" if deploy.ctl("print",domain+"/"+NODE,check=False).returncode==0 else "đã dừng")
            return
        if PLIST.exists():
            deploy.ctl("bootout",domain,PLIST,check=False)
            PLIST.unlink()
        if op=="start":
            PLIST.parent.mkdir(parents=True,exist_ok=True)
            config=deploy.plist()
            config.update(Label=NODE,StandardOutPath=str(deploy.BASE/"node.log"),
                          StandardErrorPath=str(deploy.BASE/"node.log"),
                          ProgramArguments=[str(target/"env/bin/python3"),"-Bu",str(target/"cloud.py"),"run"])
            deploy.atomic(PLIST,plistlib.dumps(config))
            deploy.ctl("bootstrap",domain,PLIST)
    else:
        unit=Path.home()/".config/systemd/user/hybridai-node.service"
        if op=="start":
            unit.parent.mkdir(parents=True,exist_ok=True)
            deploy.atomic(unit,b"""[Unit]
Description=HybridAI worker
After=network-online.target
StartLimitIntervalSec=600
StartLimitBurst=4
[Service]
Environment="PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin"
ExecStart="%h/.local/share/HybridAI/current/env/bin/python3" -Bu "%h/.local/share/HybridAI/current/cloud.py" run
Restart=on-failure
RestartSec=10
UMask=0077
[Install]
WantedBy=default.target
""")
            subprocess.run(["systemctl","--user","daemon-reload"],check=True)
        action={"start":["enable","--now"],"stop":["disable","--now"],"node-status":["status"]}[op]
        subprocess.run(["systemctl","--user",*action,unit.name],check=True)


def linux_install():
    if sys.platform!="linux" or os.getuid()==0 or sys.version_info<(3,9):
        raise ValueError("Dùng tài khoản Linux thường, Python 3.9+ có venv.")
    deploy.RELEASES.mkdir(mode=0o700,parents=True,exist_ok=True)
    dest=deploy.RELEASES/deploy.version()
    dest.mkdir(exist_ok=True)
    for name in deploy.FILES:
        shutil.copyfile(SOURCE/name,dest/name)
    py=dest/"env/bin/python3"
    subprocess.run([sys.executable,"-m","venv",dest/"env"],check=True)
    subprocess.run([py,"-m","pip","install","-r",dest/"requirements.txt"],check=True)
    subprocess.run([py,"-B","-m","unittest","test_cloud","test_phases","test_multitask","test_dependencies","test_sessions","test_ops","test_studio"],cwd=dest,check=True)
    if not deploy.PROVIDERS.exists():
        shutil.copyfile(dest/"providers.yaml",deploy.PROVIDERS)
    if not deploy.SETTINGS.exists():
        deploy.save_json(deploy.SETTINGS,deploy.load_settings())
    deploy.release_link(deploy.CURRENT,dest)


def main():
    p=argparse.ArgumentParser(prog="hybrid-ai-setup.sh cloud")
    sub=p.add_subparsers(dest="op",required=True)
    admin=("watch","backup","verify-backup","restore","security","emergency")
    for op in admin+("rotate","demo","up","down","status","dashboard","node-install","start","stop","node-status","run"):
        parser=sub.add_parser(op)
        if op=="watch":
            parser.add_argument("--source",nargs=3)
    sub.add_parser("bot").add_argument("--owner",required=True,type=int)
    for op in ("add","revoke","join"):
        a=sub.add_parser(op)
        if op=="join":
            a.add_argument("host")
        a.add_argument("worker")
    a=sub.add_parser("share")
    a.add_argument("project")
    a.add_argument("--select",required=True)
    a.add_argument("--allow",default="codex")
    a.add_argument("--live",action="store_true")
    a.add_argument("--code",action="store_true")
    sub.add_parser("unshare").add_argument("project")
    a=sub.add_parser("node")
    a.add_argument("command",choices=["project","code","provider"])
    a.add_argument("args",nargs=argparse.REMAINDER)
    args=p.parse_args()
    if args.op=="demo":
        return demo()
    if args.op in admin+("up","down","bot","add","revoke","dashboard","status"):
        return server(args)
    if args.op=="node-install":
        return linux_install()
    if not (deploy.CURRENT/"node.py").exists():
        raise ValueError("Cần update trên Mac hoặc cloud node-install trên Linux.")
    if SOURCE!=deploy.CURRENT.resolve():
        return deploy.run_app(*sys.argv[1:],script="cloud.py")
    if args.op=="node":
        return deploy.run_app(args.command,*args.args)
    if args.op in ("start","stop","node-status"):
        if args.op=="start" and not (deploy.BASE/"node.json").exists():
            raise ValueError("Chạy cloud join trước.")
        return node_service(args.op)
    import node
    if args.op=="run":
        with healthguard.supervise("node"):
            return node.run()
    if args.op=="rotate":
        return node.rotate()
    node.configure(args)


if __name__=="__main__":
    os.umask(0o077)
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except (ValueError,OSError,RuntimeError) as exc:
        sys.exit(str(exc))
    except (EOFError,KeyboardInterrupt):
        sys.exit("Đã hủy.")
