"""Interactive setup for Mac and Linux. Checkpoints contain only non-secret decisions."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import cloud
import deploy
import dependencies
import ops
import studio
import sessions
import provision
import vpn

MAC=sys.platform=="darwin"
MODES={"1":"Local","2":"Cloud","3":"Hybrid","4":"Demo"}
PROGRESS=deploy.BASE/"wizard.json"
BACKUPS=deploy.BASE/"config-backups"
LIMIT=deploy.BASE/"daily-limit.json"
NODE=deploy.BASE/"node.json"
POOL=deploy.BASE/"workers/limit.json"
PUBLIC={"mode","target","name","owner","bot_id","username","allow","live","models","fallback",
        "projects","rights","coding","daily","parallel","auto","done","release","send_results","docker_demo","tmux","ops"}


class Pause(Exception):
    pass


def ask(prompt,default="",pattern=None):
    while True:
        value=input(prompt+(" ["+str(default)+"]" if default!="" else "")+" · ").strip()
        if value==":q":
            raise Pause()
        value=value or str(default)
        if value.isprintable() and (pattern is None or re.fullmatch(pattern,value)):
            return value
        print("Giá trị không hợp lệ, vui lòng nhập lại.")


def yes(prompt,default=False):
    return ask(prompt+" (y/n)","y" if default else "n","[YyNn]").lower()=="y"


def confirm(word):
    if ask("Gõ "+word+" để xác nhận")!=word:
        raise Pause()


def number(prompt,default,maximum):
    while True:
        n=int(ask(prompt,default,"[1-9][0-9]{0,4}"))
        if n<=maximum:
            return n
        print("Giá trị tối đa",maximum)


def choose(title,values,default=""):
    print("\n"+title)
    for key,label in values.items():
        print(" ",key,"·",label)
    return ask("Lựa chọn",default,"|".join(map(re.escape,values)))


def checkpoint(state):
    if set(state)-PUBLIC or re.search(r"\b(?:sk-[\w-]{20,}|gh[pousr]_[a-zA-Z0-9]{25,}|\d{6,12}:[\w-]{30,})\b",json.dumps(state)):
        raise ValueError("Không thể lưu trường ngoài danh sách tiến độ.")
    deploy.save_json(PROGRESS,state)


def step(state,name,fn):
    if name in state["done"]:
        print("✓ Đã hoàn tất",name)
        return
    print("\n──",name,"──")
    staged=deepcopy(state)
    fn(staged)
    staged["done"].append(name)
    checkpoint(staged)
    state.update(staged)


def cli(*args):
    subprocess.run([sys.executable,"-B",deploy.SOURCE/"deploy.py",*args],check=True)


def bootstrap(s):
    if sys.version_info<(3,9) or os.getuid()==0:
        raise ValueError("Dùng tài khoản thường với Python 3.9 trở lên.")
    print("Python",sys.version.split()[0],"·",sys.platform,"· phiên bản",deploy.version())
    host=dependencies.detect()
    if s["mode"]=="Demo":
        s["docker_demo"]=yes("Thử thêm Cloud Hub và PostgreSQL trong Docker tạm?")
    names=dependencies.required(host,s["mode"].lower(),docker_demo=s.get("docker_demo",False))
    if deploy.CURRENT.is_dir():
        names.append("runtime")
    dependencies.ensure(names,yes)
    if (not deploy.CURRENT.is_dir() or deploy.CURRENT.resolve().name!=deploy.version()
            or not (deploy.CURRENT/"env/bin/python3").exists()):
        if MAC:
            cli("update")
        else:
            cloud.linux_install()
    if deploy.version(deploy.CURRENT.resolve())!=deploy.version():
        raise ValueError("Mã bản cài không khớp. Chọn Cập nhật để kiểm tra lại.")
    s["release"]=deploy.version()


def server_info(s):
    if not MAC:
        s["target"]={"host":"local"}
        return
    saved=saved_target()
    if saved and yes("Dùng lại "+saved["host"]+" qua "+vpn.label(saved)+"?",True):
        print("Sẽ cài hoặc cập nhật Hub trên VPS này.")
        confirm("VPS")
        s["target"]=saved
        return
    host=ask("SSH alias hoặc user@host của VPS Linux","",provision.HOST)
    if host=="local":
        raise ValueError("Dùng địa chỉ SSH của VPS.")
    port=ask("Cổng SSH, Enter dùng cấu hình SSH hiện tại","","[0-9]{0,5}")
    auth=choose("Xác thực SSH",{"1":"SSH config hoặc agent hiện có","2":"Chọn private key",
        "3":"Mật khẩu VPS để đăng ký khóa riêng mới","4":"Tạo khóa riêng bằng phiên SSH hiện có"},"1")
    identity=ask("Đường dẫn private key","",r".+") if auth=="2" else ""
    options={}
    if port:
        options["port"]=int(port)
        if not options["port"]:
            raise ValueError("Cổng SSH không hợp lệ.")
    if identity:
        options["identity"]=str(Path(identity).expanduser().resolve())
    provision.ssh_flags(options)
    print("Máy đích",host,"· triển khai Hub riêng với Docker và PostgreSQL.")
    print("Chỉ tiếp tục với máy bạn quản lý. Kiểm tra fingerprint nếu SSH hỏi lần đầu.")
    confirm("VPS")
    target={"host":host,"ssh":options}
    if auth in ("3","4"):
        print("Chỉ public key được thêm vào authorized_keys. Nhập mật khẩu khi OpenSSH hỏi.")
        confirm("KEY")
        vpn.setup_key(target,password=auth=="3")
    else:
        server=provision.Remote(target)
        server.ssh("true",first=True)
        if server.ssh("true",batch=True,check=False):
            raise ValueError("Chưa đăng nhập SSH không tương tác được. Dùng SSH agent hoặc tùy chọn tạo khóa mới.")
    s["target"]=target


def server_install(s):
    if not MAC:
        cloud.install(cloud.HOME)
        return
    server=provision.Remote(s["target"])
    server.ssh("true",batch=True)
    import shlex
    # Prepare a minimal OS before the Python release can be unpacked.
    bootstrap=dependencies.BOOT.read_text()+"\nset -eu\nhybrid_bootstrap remote\n"
    server.ssh(shlex.join(["/bin/bash","-c",bootstrap]),tty=True)
    server.upload()
    args=("deploy.py","deps","--mode","hub")
    rc=server.call(*args,"--apply",tty=True,check=False)
    if rc==75:
        print("Kiểm tra lại quyền Docker trong phiên SSH mới.")
        server.call(*args,tty=True)
    elif rc:
        raise ValueError("Môi trường VPS chưa đạt. Kiểm tra thông báo rồi chọn Tiếp tục.")
    server.call("cloud.py","up",tty=True)


def saved_target():
    path=deploy.BASE/"wizard-last.json"
    if path.exists():
        target=json.loads(path.read_text()).get("target")
        if target and target.get("host")!="local":
            return target
    if NODE.is_file():
        cfg=json.loads(NODE.read_text())
        if cfg.get("host")!="local":
            return {k:cfg[k] for k in ("host","ssh","vpn") if k in cfg}


def network_choice(s):
    current=s["target"]
    modes=list(vpn.TYPES)
    default=current.get("vpn",{}).get("mode","ssh")
    options={str(i):vpn.TYPES[mode] for i,mode in enumerate(modes,1)}
    print("SSH Tunnel giữ hành vi trước đây. Với VPN, khuyến nghị Tailscale + SSH.")
    print("Không thay đổi firewall, không tự chuyển về SSH công khai khi VPN lỗi.")
    choice=choose("Kết nối Mac với VPS",options,str(modes.index(default)+1))
    mode=modes[int(choice)-1]
    if mode=="ssh" and current.get("vpn"):
        print("Dùng lại đích SSH ban đầu",current["host"])
        confirm("SSH")
    elif mode!="ssh":
        print("Kiểm tra hoặc cài",vpn.TYPES[mode],"cho",current["host"])
        confirm("VPN")
    candidate=vpn.setup(current,mode,sys.modules[__name__])
    if s.get("mode")=="Hybrid" and NODE.is_file():
        cfg=json.loads(NODE.read_text())
        if cfg.get("host")==candidate["host"] and cfg.get("vpn")!=candidate.get("vpn"):
            change_worker_route(cfg,candidate)
    s["target"]=candidate


def change_worker_route(cfg,candidate):
    if cfg["host"]!=candidate["host"] or cfg.get("ssh",{})!=candidate.get("ssh",{}):
        raise ValueError("Khác đích SSH đã ghép. Giữ nguyên worker.")
    updated={k:v for k,v in cfg.items() if k!="vpn"}
    updated.update(candidate)
    provision.verify_node(updated)
    print("Đã kiểm tra khóa worker. Áp dụng kết nối mới sau tác vụ đang chạy.")
    confirm("ROUTE")
    with transaction(False,False):
        if json.loads(NODE.read_text())!=cfg:
            raise ValueError("Cấu hình vừa thay đổi. Kiểm tra lại worker.")
        deploy.save_json(NODE,updated)


def manage_network():
    vpn.local_status()
    target=saved_target()
    if target:
        print("VPS",target["host"],"·",vpn.label(target))
    options={"1":"Kết nối Tailscale trên Mac","0":"Quay lại"}
    if target:
        options.update({"2":"Kiểm tra kết nối Hub","3":"Đổi kiểu kết nối VPN / SSH",
                        "4":"Tắt Tailscale Serve của Hub trên VPS"})
    profile=deploy.BASE/"wireguard/hybridai.conf"
    if profile.is_file():
        options["5"]="Bật lại profile WireGuard HybridAI"
    cmd=choose("VPN và SSH",options,"0")
    if cmd=="1":
        confirm("VPN")
        vpn.connect_mac(sys.modules[__name__])
    if cmd=="2":
        vpn.health(target)
        print("✓ Hub đang trả lời qua",vpn.label(target))
        if NODE.is_file():
            worker=json.loads(NODE.read_text())
            if worker["host"]==target["host"]:
                provision.verify_node(worker)
                print("✓ Xác thực và danh sách dự án của worker",worker["name"])
    if cmd=="3":
        last=deploy.BASE/"wizard-last.json"
        mode=json.loads(last.read_text()).get("mode","Hybrid") if last.exists() else "Hybrid"
        s=dict(mode=mode,target=target)
        if NODE.is_file() and json.loads(NODE.read_text()).get("host")==target["host"]:
            s["mode"]="Hybrid"
        network_choice(s)
        deploy.save_json(last,dict(mode=mode,target=s["target"]))
        if target.get("vpn",{}).get("mode")=="tailscale" and s["target"].get("vpn",{}).get("mode")!="tailscale":
            print("Serve có thể vẫn đang bật. Dùng mục 4 nếu không còn cần kết nối HTTPS.")
    if cmd=="4":
        if target.get("vpn",{}).get("mode")=="tailscale":
            raise ValueError("Đổi đường kết nối trước khi tắt Serve đang dùng.")
        print("Kiểm tra các worker khác trước khi tắt HTTPS 18443.")
        confirm("OFF")
        vpn.serve(provision.Remote(target),False)
    if cmd=="5":
        confirm("WG")
        vpn.start_profile(profile)


def server_bot(s):
    if MAC:
        exclude=deploy.load_settings().get("bot_id") or 0
        provision.Remote(s["target"]).call("provision.py","bot",str(exclude),tty=True)
    else:
        provision.bot_setup(0)


def local_bot(s):
    import flow
    import service
    settings=deploy.load_settings()
    if settings.get("owner") and yes(f"Giữ @{settings['username']} đã ghép với {settings['owner']}?",True):
        check=service.identity(flow.Telegram(service.keychain_read(settings["keychain"])))
        if check["id"]!=settings["bot_id"]:
            raise ValueError("Bot không khớp cấu hình.")
        s.update({k:settings[k] for k in ("owner","username","bot_id")})
        return
    print("Dùng bot AI riêng từ @BotFather. Không dùng bot cảnh báo hoặc bot đã ghép Cloud.")
    uid=ask("Telegram ID, Enter để ghép bằng liên kết riêng","","(?:[1-9][0-9]{0,17})?")
    token=service.secret("Bot Token (ẩn) · ")
    api=flow.Telegram(token)
    bot=service.identity(api)
    if settings.get("bot_id")==bot["id"] and deploy.loaded():
        raise ValueError("Bot đang chạy. Giữ bot đã ghép hoặc dừng nó trong menu trước.")
    owner=service.pair(api,bot,int(uid or 0))
    if yes("Gửi một tin thử nút xác nhận cho chủ bot vừa ghép?"):
        provision.telegram_test(api,owner)
    service.keychain_write("hybrid-ai.telegram."+str(bot["id"]),token)
    s.update(owner=owner,username=bot["username"],bot_id=bot["id"])


def worker_info(s):
    previous=json.loads(NODE.read_text()) if NODE.is_file() else {}
    s["name"]=ask("Tên worker",previous.get("name","mac" if MAC else "linux"),provision.NAME)
    print("Worker chỉ nhận tác vụ của máy này. Hub được phép điều phối các dự án bạn chọn.")
    confirm("JOIN")
    provision.enroll(s["target"],s["name"])


def ai_selection(s):
    import providers
    import yaml
    current=yaml.safe_load(deploy.PROVIDERS.read_text())
    print("AI khả dụng ·",", ".join(providers.NAMES))
    while True:
        names=list(dict.fromkeys(v.strip().lower() for v in ask(
            "Chọn theo thứ tự ưu tiên, cách nhau bằng dấu phẩy","codex").split(",")))
        if names and set(names)<=providers.NAMES.keys():
            break
        print("Hãy chọn tên AI trong danh sách.")
    models={}
    for name in names:
        default=current["providers"].get(name,{}).get("model","")
        pattern=r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,95}"
        models[name]=ask("Model "+name+(" (Enter dùng mặc định CLI)" if name=="codex" else ""),
                         default,"(?:"+pattern+")?" if name=="codex" else pattern)
    fallback=[]
    if s["mode"]=="Local" and len(names)>1:
        print("Có thể chọn review độc lập hoặc kiểm tra chéo từ Telegram.")
        if yes("Dùng thứ tự trên cho chế độ dự phòng?",True):
            fallback=names
    live=yes("Bật AI thật, gửi file đã duyệt và có thể phát sinh phí?")
    send=live and s["mode"]=="Local" and yes("Gửi cả trích đoạn kết quả có thể chứa code về Telegram?")
    s.update(allow=names,models=models,live=live,fallback=fallback,send_results=send)


def provider_bytes(s):
    import providers
    import yaml
    data=yaml.safe_load(deploy.PROVIDERS.read_text())
    for name,model in s["models"].items():
        data["providers"][name]=dict(enabled=True,model=model)
    if s["mode"]=="Local":
        route=data["routing"]
        names=s["allow"]
        route.update(default=names[0],pipeline=names if len(names)>1 else [],fallback=s["fallback"])
        route["auto"]={k:v for k,v in route.get("auto",{}).items() if k in names}
    encoded=yaml.safe_dump(data,allow_unicode=True,sort_keys=False).encode()
    with tempfile.NamedTemporaryFile(dir=deploy.BASE) as candidate:
        candidate.write(encoded)
        candidate.flush()
        providers.Config(candidate.name,",".join(s["allow"]))
    return encoded


def authenticate(s):
    import providers
    import service
    provider_bytes(s)
    if not s["live"]:
        print("Mô phỏng · bỏ qua đăng nhập và gọi AI.")
        return
    for name,model in s["models"].items():
        if name in ("codex","claude"):
            try:
                providers.check_cli(name,model)
            except ValueError:
                if not yes("Mở đăng nhập "+name+"?",True):
                    raise Pause()
                subprocess.run([name]+(["login"] if name=="codex" else ["auth","login"]),check=True)
                providers.check_cli(name,model)
        elif name=="ollama":
            try:
                providers.local_model(model)
            except Exception:
                dependencies.local_ollama(yes)
                if not yes("Tải model "+model+" vào Ollama?"):
                    raise Pause()
                subprocess.run(["ollama","pull",model],check=True,env=dict(os.environ,OLLAMA_HOST="127.0.0.1:11434"))
                providers.local_model(model)
        else:
            key="hybrid-ai."+name
            try:
                existing=service.keychain_read(key) if MAC else (deploy.BASE/key).read_text()
            except (ValueError,OSError):
                existing=None
            if not existing or yes("Thay khóa "+name+" đang lưu?"):
                value=service.secret("API key "+name+" (ẩn) · ")
                if not re.fullmatch(r"[A-Za-z0-9:_=.\-+/]+",value):
                    raise ValueError("Khóa không hợp lệ.")
                if MAC:
                    service.keychain_write(key,value)
                else:
                    deploy.atomic(deploy.BASE/key,value.encode())
            providers.api_key(name)
            print(name,"· đã có khóa, chưa gọi API tính phí.")


def select_files(repo):
    page=1
    while True:
        print(repo.page(page))
        value=ask("Số file (1,3), all hoặc p2 để xem trang 2","1")
        try:
            if re.fullmatch("p[1-9][0-9]{0,6}",value):
                requested=int(value[1:])
                repo.page(requested)
                page=requested
                continue
            return list(repo.pick(value).files)
        except ValueError as exc:
            print(exc)


def project_selection(s):
    from projects import Project
    existing=deploy.load_settings()["projects"]
    items={}
    while True:
        if existing:
            print("Dự án đã đăng ký ·",", ".join(existing))
        name=ask("Tên dự án (chữ thường, không dấu)","",provision.NAME)
        if name=="sample":
            print("Tên sample dành cho ví dụ.")
            continue
        if name in existing:
            entry=existing[name]
            print("Thư mục",repr(entry["root"]))
            repo=Project(entry)
        else:
            path=Path(ask("Thư mục gốc Git","",r".+")).expanduser().resolve(strict=True)
            repo=Project({"root":str(path),"repo":True})
        print(repo.summary())
        print("Môi trường ·",", ".join(studio.runtimes.detect(repo.root)) or "chỉ review")
        paths=select_files(repo)
        print("Phạm vi",name,"·",", ".join(paths))
        if not yes("Chọn nhóm file này?",True):
            continue
        items[name]=dict(root=str(repo.root),files=paths)
        if existing.get(name,{}).get("studio"):
            items[name]["studio"]=deepcopy(existing[name]["studio"])
        if not yes("Thêm dự án khác?"):
            break
    if len(items.keys()|existing.keys())>30:
        raise ValueError("Tối đa 30 dự án trên máy.")
    s["projects"]=items


def workflow(s):
    from projects import Project
    import coding
    code=s["coding"] if "coding" in s else select_workflow()
    for name,entry in s["projects"].items():
        print("Dự án",name)
        if code or s["live"] or entry.get("studio"):
            studio.interview(sys.modules[__name__],entry,s["allow"],code,s["live"])
        if code:
            coding.request(name,dict(entry,coding=True),Project(entry).pick("all").files)
    s["coding"]=code
    print("Mỗi yêu cầu phải được duyệt. Tạo nhánh và đăng PR/MR luôn là bước riêng.")


def cloud_rights(s):
    import issues
    import guard
    import service
    from projects import Project
    rights={}
    for name,entry in s["projects"].items():
        print("Quyền Cloud ·",name)
        entry.pop("cloud_models",None)
        entry["cloud_code"]=s["coding"] and (len(s["projects"])==1 or yes("Cho phép tạo bản sửa trên dự án này?"))
        if len(s["models"])>1:
            print("AI có sẵn",", ".join(s["models"]))
            models=ask("AI cho dự án, cách nhau bằng dấu phẩy",",".join(s["models"])).split(",")
            if not all(m.strip() in s["models"] for m in models):
                raise ValueError("AI chưa được cấp quyền.")
            entry["cloud_models"]=[m.strip() for m in models]
        studio.validate(entry.get("studio",{}),entry.get("cloud_models",s["models"]))
        if not s["live"]:
            continue
        opts=dict(results=yes("Cho gửi trích đoạn review, kế hoạch và diff ngắn qua Hub và Telegram?"))
        if entry["cloud_code"] and opts["results"]:
            print("Kế hoạch đã duyệt sẽ gửi qua Hub để bạn duyệt bước sửa.")
            opts["issues"]=yes("Cho phép nhận issue có nhãn từ origin?")
            opts["branch"]=opts["results"] and yes("Cho phép duyệt tạo nhánh Git trên worker?")
            opts["publish"]=opts["branch"] and yes("Cho phép duyệt push và mở PR/MR nháp, có thể chạy CI?")
            if opts["issues"] or opts["publish"]:
                remote=issues.origin(Project(entry).root)
                opts["origin"]=remote.host+"/"+remote.repo
                print("Giới hạn origin",opts["origin"])
                if opts["issues"]:
                    print("Sau khi áp dụng, bạn sẽ nhập nhãn và token đọc trên Hub.")
                if opts["publish"]:
                    token=service.secret("Token ghi "+remote.provider+" dùng chung trên worker, Enter giữ khóa cũ · ")
                    if token:
                        key="hybrid-ai."+remote.provider
                        if MAC:
                            service.keychain_write(key,token)
                        else:
                            deploy.atomic(deploy.BASE/key,token.encode())
                    if not guard.credential(remote.provider):
                        raise ValueError("Thiếu khóa đăng nháp.")
        guard.permissions(dict(rights=opts,live=s["live"],code=entry["cloud_code"]))
        rights[name]=opts
    s["rights"]=rights


def limits(s):
    import service
    import workers
    if s["mode"]!="Local" and s.get("coding"):
        print("Chia việc theo dự án · tối đa 6 task. Chọn 2 hoặc 3 để chạy song song.")
        print("Dự trù 1 lượt lập kế hoạch, 1 lượt mỗi task và 1 lượt review.")
    s["daily"]=number("Lượt AI thật mỗi ngày trên máy",service.daily_limit(),100)
    s["parallel"]=number("Tổng tác vụ song song trên máy",workers.Pool(deploy.BASE).limit(),3)
    if s["live"] and yes("Đặt timeout, ngân sách, checkpoint và tự phục hồi trên máy này?"):
        s["ops"]=ops.configure(sys.modules[__name__])
    else:
        s.pop("ops",None)
    s["auto"]=yes("Khởi động dịch vụ và tự chạy sau khi đăng nhập?",True)


def preview(s):
    print("\n══ Kiểm tra trước khi áp dụng ══")
    print(s["mode"],"·","AI THẬT" if s["live"] else "MÔ PHỎNG")
    if s["mode"]=="Local":
        print("@"+s["username"],"· chủ bot",s["owner"])
    else:
        print(s["name"],"→",s["target"]["host"],"·",vpn.label(s["target"]) if MAC else "loopback")
    print("AI",", ".join(n+" "+m for n,m in s["models"].items()))
    if "ops" in s:
        ops.show(s["ops"])
    if "tmux" in s:
        print("tmux cho các lượt coding trên máy này","bật" if s["tmux"] else "tắt")
    print("Quyền","review và đề xuất sửa mã" if s["coding"] else "chỉ review")
    for name,e in s["projects"].items():
        print(" ",name,repr(e["root"]),*e["files"])
        if e.get("studio"):
            print(studio.describe(studio.public(e["studio"]),"code" if s["coding"] else "review"))
            print("Cấm sửa ·",", ".join(e["studio"].get("protected",[])) or "—")
        if s["mode"]!="Local":
            print("  Sửa",e.get("cloud_code",s["coding"]),"· AI",", ".join(e.get("cloud_models",s["models"])),"·",s.get("rights",{}).get(name,{}))
    print(s["daily"],"lượt AI/ngày ·",s["parallel"],"tác vụ song song")
    print("Dịch vụ","tự chạy" if s["auto"] else "dừng, có thể bật lại trong menu")
    if s["mode"]=="Local":
        print("Bot chỉ truy cập danh sách trên và ví dụ mẫu. Giữ các đăng ký khác trên máy.")
        print("Trích đoạn kết quả trên Telegram", "bật" if s["send_results"] else "tắt")
        if any(p.get("issues") for p in deploy.load_settings()["projects"].values()):
            print("Chuyển sang mô phỏng hoặc đổi bot sẽ tắt theo dõi issue cũ.")
            print("Nếu giữ bot thật, các nhãn đã cấp quyền trong phạm vi này có thể tự gọi AI.")
    else:
        print("Thay danh sách chia sẻ của worker. Hub nhận tên file, model, HEAD và mã băm.")
    if s["live"]:
        print("Sau khi duyệt, AI nhận nội dung các file. Giới hạn dùng chung trên máy.")
    confirm("LIVE" if s["live"] else "APPLY")


def config_files():
    return [deploy.SETTINGS,deploy.PROVIDERS,NODE,LIMIT,POOL,deploy.BASE/"tmux.json",deploy.BASE/"ops.json"]


def backup():
    folder=BACKUPS/datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(mode=0o700,parents=True)
    for path in config_files():
        if path.is_file():
            deploy.atomic(folder/path.name,path.read_bytes())
    print("Đã sao lưu cấu hình tại",folder)
    return folder


def restore_files(folder):
    for path in config_files():
        source=folder/path.name
        if source.is_file():
            path.parent.mkdir(parents=True,exist_ok=True)
            deploy.atomic(path,source.read_bytes())
        else:
            path.unlink(missing_ok=True)


def node_running():
    if MAC:
        return deploy.ctl("print",deploy.DOMAIN+"/"+cloud.NODE,check=False).returncode==0
    return bool(shutil.which("systemctl") and subprocess.run(
        ["systemctl","--user","is-active","--quiet","hybridai-node.service"],capture_output=True).returncode==0)


@contextmanager
def transaction(local,worker):
    with (deploy.BASE/"deploy.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        previous=backup()
        bot_on=local and MAC and deploy.loaded()
        node_on=worker and node_running()
        if bot_on:
            deploy.stop()
        try:
            if node_on:
                cloud.node_service("stop")
            yield
        except BaseException:
            print("Đang khôi phục cấu hình trước bước áp dụng.")
            try:
                if local and MAC and deploy.loaded():
                    deploy.stop()
                if worker and node_running():
                    cloud.node_service("stop")
            finally:
                restore_files(previous)
            if bot_on:
                deploy.start()
            if node_on:
                cloud.node_service("start")
            raise


def apply_settings(s):
    import coding
    import providers
    import service
    import workers
    from projects import Project
    local=s["mode"]=="Local"
    preview(s)
    with transaction(local,not local):
        settings=deploy.load_settings()
        registry=settings["projects"]
        selected={}
        for name,entry in s["projects"].items():
            original=registry.setdefault(name,dict(entry))
            if original["root"]!=entry["root"] or not set(entry["files"])<=set(Project(original).names):
                raise ValueError("Thư mục hoặc file đã thay đổi. Chọn lại dự án.")
            files=Project(entry).pick("all").files
            if "studio" in entry:
                original["studio"]=studio.validate(entry["studio"],s["allow"])
            else:
                original.pop("studio",None)
            if s["coding"]:
                original["coding"]=True
                coding.request(name,original,files)
            selected[name]=dict(entry,coding=s["coding"])
        if local:
            if settings.get("bot_id")!=s["bot_id"] or settings.get("owner")!=s["owner"] or not s["live"]:
                for project in registry.values():
                    project.pop("issues",None)
            settings.update(owner=s["owner"],bot_id=s["bot_id"],username=s["username"],
                keychain="hybrid-ai.telegram."+str(s["bot_id"]),live=s["live"],wizard_scope=selected,
                allow=",".join(s["allow"]),send_results=s["send_results"])
        deploy.atomic(deploy.PROVIDERS,provider_bytes(s))
        deploy.save_json(deploy.SETTINGS,settings)
        if "tmux" in s:
            deploy.save_json(deploy.BASE/"tmux.json",dict(enabled=s["tmux"]))
        with service.BUDGET.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            deploy.save_json(LIMIT,{"limit":s["daily"]})
        if "ops" in s:
            ops.save(s["ops"])
        workers.Pool(deploy.BASE).resize(s["parallel"])
        if service.daily_limit()!=s["daily"]:
            raise ValueError("Sai hạn mức.")
        if local:
            if service.bot_registry(settings).keys()!=selected.keys():
                raise ValueError("Phạm vi Telegram không khớp.")
            service.prepare(settings)
            if s["auto"]:
                deploy.start()
        else:
            import node
            cfg=node.load()
            if cfg["name"]!=s["name"] or cfg["host"]!=s["target"]["host"]:
                raise ValueError("Worker đã đổi máy chủ.")
            cfg["shares"]={name:dict(root=e["root"],paths=e["files"],
                models={m:s["models"][m] for m in e.get("cloud_models",s["models"])},
                live=s["live"],code=e.get("cloud_code",s["coding"]),rights=s.get("rights",{}).get(name,{})) for name,e in selected.items()}
            if s["live"]:
                config=providers.Config(deploy.PROVIDERS,",".join(s["allow"]))
                if set(providers.doctor(config))!=set(s["allow"]):
                    raise ValueError("AI không còn sẵn sàng.")
            provision.verify_node(cfg)
            deploy.save_json(NODE,cfg)
            if s["auto"]:
                cloud.node_service("start")
                if not node_running():
                    raise ValueError("Worker chưa nạp được dịch vụ.")
    print("Đã kiểm tra cấu hình và quyền truy cập.")
    if not s["auto"]:
        print("Đã lưu, dịch vụ đang dừng theo lựa chọn của bạn.")
    elif local:
        print("Chat riêng · /projects rồi /task Kiểm tra logic")
    else:
        print("Chat riêng · /workers rồi /task Kiểm tra logic")
        if any(x["code"] and (not x["live"] or x["rights"].get("results")) for x in cfg["shares"].values()):
            print("Chọn Chia yêu cầu thành task trong /task để lập và duyệt kế hoạch.")


def demo(s):
    import flow
    import issues
    import tasks
    print("Demo trên dữ liệu mẫu · không gọi Telegram hoặc AI thật.")
    flow.demo(flow.Config(),"codex")
    tasks.demo()
    issues.demo()
    if s["docker_demo"]:
        cloud.demo()


def select_workflow():
    return choose("Quyền cho nhóm dự án",{"1":"Review",
        "2":"Review và đề xuất sửa mã, kiểm thử trong Docker"},"1")=="2"


def worker_tools(s):
    if not s["live"]:
        return
    names=[n for n in s["allow"] if n in dependencies.AI]
    if s["coding"]:
        names.extend(("docker","engine"))
    if s.get("tmux"):
        names.append("tmux")
    if names:
        dependencies.ensure(names,yes)


def run_worker(s):
    step(s,"Chọn AI",ai_selection)
    if s["live"]:
        step(s,"Quyền workflow",lambda state:state.update(coding=select_workflow()))
    if s["live"] and s.get("coding") and set(s["allow"])&{"claude","codex"}:
        step(s,"Phiên tmux",lambda state:state.update(tmux=yes(
            "Dùng tmux cho các lượt coding Codex và Claude trên máy này?",sessions.enabled(deploy.BASE))))
    else:
        s.pop("tmux",None)
    step(s,"Công cụ worker",worker_tools)
    if s["mode"]=="Local":
        step(s,"Telegram",local_bot)
    else:
        step(s,"Ghép worker",worker_info)
    step(s,"Xác thực",authenticate)
    step(s,"Dự án Git",project_selection)
    step(s,"Workflow",workflow)
    if s["mode"]!="Local":
        step(s,"Quyền Cloud",cloud_rights)
    step(s,"Hạn mức và khởi động",limits)
    step(s,"Áp dụng và xác minh",apply_settings)
    if s["mode"]!="Local":
        for name,opts in s.get("rights",{}).items():
            if opts.get("issues"):
                def setup_watch(state):
                    models=state["projects"][name].get("cloud_models",list(state["models"]))
                    ai=state["projects"][name].get("studio",{}).get("roles",{}).get("planner")
                    if not ai:
                        ai=choose("AI lập kế hoạch và sửa "+name,{m:m for m in models},models[0])
                    args=(state["name"]+"/"+name,opts["origin"],ai)
                    if MAC:
                        provision.Remote(state["target"]).call("cloud.py","watch","--source",*args,tty=True)
                    else:
                        cloud.watch(cloud.HOME,args)
                step(s,"Theo dõi issue "+name,setup_watch)


def run(s):
    if s.get("release") and (s["release"]!=deploy.version() or deploy.CURRENT.resolve().name!=s["release"]):
        s["done"]=[k for k in s["done"] if k not in ("Môi trường","Cài Hub","Công cụ worker","Áp dụng và xác minh")]
    if s.get("release") and "Môi trường" in s["done"] and not dependencies.runtime_ok(deploy.CURRENT/"env/bin/python3"):
        if deploy.CURRENT.exists():
            dependencies.ensure(["runtime"],yes)
        else:
            s["done"].remove("Môi trường")
    step(s,"Môi trường",bootstrap)
    python=deploy.CURRENT/"env/bin/python3"
    if Path(sys.prefix).resolve()!=(deploy.CURRENT/"env").resolve():
        # Bootstrap with system Python, then continue in the verified release environment.
        if os.environ.get("_HYBRID_REEXEC")=="1":
            raise RuntimeError("Không khởi động được môi trường Python đã cài.")
        os.environ["_HYBRID_REEXEC"]="1"
        os.execv(python,[str(python),"-B",str(deploy.SOURCE/"wizard.py"),"--resume"])
    if s["mode"]=="Demo":
        step(s,"Kiểm thử",demo)
    else:
        if s["mode"] in ("Cloud","Hybrid"):
            step(s,"Máy chủ",server_info)
            step(s,"Cài Hub",server_install)
            if MAC:
                step(s,"VPN và SSH",network_choice)
            step(s,"Telegram Cloud",server_bot)
        if s["mode"]=="Cloud" and MAC:
            remote=provision.Remote(s["target"])
            print("Tiếp tục chọn AI và dự án trên VPS. Dùng đường dẫn Git của VPS.")
            remote.call("wizard.py","--linux-worker",tty=True)
        else:
            run_worker(s)
    if s.get("target"):
        deploy.save_json(deploy.BASE/"wizard-last.json",dict(mode=s["mode"],target=s["target"]))
    PROGRESS.unlink(missing_ok=True)
    print("\n✓ Hoàn tất",s["mode"])


def status():
    if MAC:
        cli("status")
    if NODE.is_file():
        cfg=json.loads(NODE.read_text())
        print("Worker",cfg["name"],"·",cfg["host"],"·",vpn.label(cfg) if MAC else "loopback","·",", ".join(cfg["shares"]))
        print("Đã nạp" if node_running() else "Đã dừng")
    if deploy.CURRENT.exists():
        import service
        import workers
        print("Hạn mức",service.daily_limit(),"lượt AI/ngày")
        print(workers.Pool(deploy.BASE).describe())
    if PROGRESS.is_file():
        print("Đang thiết lập",json.loads(PROGRESS.read_text())["mode"])


def restore():
    import providers
    folders=sorted((p for p in BACKUPS.glob("*") if p.is_dir() and not p.is_symlink()),reverse=True)
    if not folders:
        print("Chưa có bản sao lưu.")
        return
    index=choose("Khôi phục cấu hình cục bộ",{str(i):p.name for i,p in enumerate(folders[:10],1)})
    folder=folders[int(index)-1]
    settings=json.loads((folder/deploy.SETTINGS.name).read_text())
    providers.Config(folder/deploy.PROVIDERS.name,settings["allow"] if settings["live"] else None)
    print("Chế độ bot sau khôi phục","THẬT" if settings["live"] else "MÔ PHỎNG")
    print("Khôi phục cả quyền worker. Dừng dịch vụ để bạn kiểm tra trước khi bật lại.")
    confirm("RESTORE")
    with transaction(True,True):
        restore_files(folder)


def manage_services():
    commands={"1":"Trạng thái","2":"Bật worker","3":"Dừng worker","4":"Ngắt ghép worker cục bộ"}
    if MAC:
        commands.update({"5":"Bật bot Mac","6":"Dừng bot Mac"})
    commands["7"]="Đổi khóa worker đã dừng"
    commands["0"]="Quay lại"
    cmd=choose("Dịch vụ",commands,"0")
    if cmd=="1":
        status()
    if cmd=="2":
        if not NODE.is_file():
            raise ValueError("Chưa ghép worker.")
        provision.verify_node(json.loads(NODE.read_text()))
        cloud.node_service("start")
    if cmd=="3":
        cloud.node_service("stop")
    if cmd=="4" and NODE.is_file():
        print("Khóa trên VPS cần thu hồi riêng. Các tác vụ đang chạy có thể bị gián đoạn.")
        confirm("UNLINK")
        with transaction(False,True):
            NODE.unlink()
    if cmd=="7":
        import node
        confirm("ROTATE")
        node.rotate()
    if cmd in ("5","6"):
        cli("start" if cmd=="5" else "stop")


def manage_hub():
    last=deploy.BASE/"wizard-last.json"
    target=json.loads(last.read_text()).get("target") if last.exists() else None
    if not target:
        print("Chưa lưu thông tin Hub. Chọn thiết lập Cloud hoặc Hybrid.")
        return
    cmd=choose("Hub · "+target["host"],{"1":"Trạng thái","2":"Cập nhật và khởi động Hub",
        "3":"Dừng Hub, giữ database","4":"Thu hồi worker","5":"Ghép bot khác",
        "6":"Theo dõi issue","7":"Sao lưu ngay","8":"Khôi phục thử vào database tạm",
        "9":"Khôi phục dữ liệu và khóa Hub","10":"Kiểm tra kết nối và Docker","11":"Dừng khẩn cấp","0":"Quay lại"},"0")
    if cmd=="0":
        return
    if cmd=="2":
        confirm("VPS")
        return server_install({"target":target})
    if cmd=="5":
        return server_bot({"target":target})
    if cmd=="10" and MAC:
        vpn.health(target)
        print("Kết nối Hub đạt ·",vpn.label(target))
    args=[{"1":"status","3":"down","4":"revoke","6":"watch","7":"backup","8":"verify-backup",
           "9":"restore","10":"security","11":"emergency"}[cmd]]
    if cmd=="4":
        args.append(ask("Tên worker","",provision.NAME))
    if cmd in ("3","4","11"):
        confirm("CONFIRM")
    if MAC:
        provision.Remote(target).call("cloud.py",*args,tty=True)
    else:
        cli("cloud",*args)


def edit_progress():
    state=json.loads(PROGRESS.read_text())
    options={str(i):name for i,name in enumerate(state["done"],1) if name not in ("Môi trường","Cài Hub")}
    if not options:
        print("Chưa có bước có thể sửa. Chọn tiếp tục hoặc thiết lập lại.")
        return
    options["0"]="Quay lại"
    selected=choose("Làm lại từ bước nào? Các bước sau đó cũng sẽ được hỏi lại.",options,"0")
    if selected=="0":
        return
    state["done"]=state["done"][:int(selected)-1]
    checkpoint(state)
    run(state)


def manage_tools():
    host=dependencies.detect()
    choices={"1":"Công cụ nền","2":"Hub, PostgreSQL và Docker","3":"Worker và AI",
             "4":"Tailscale","5":"WireGuard","0":"Quay lại"}
    step_id=choose("Kiểm tra môi trường",choices,"1")
    if step_id=="0":
        return
    names=["git"]
    if step_id=="2":
        names=dependencies.required(host,"hub")
    elif step_id=="3":
        value=ask("CLI cần kiểm tra, cách nhau bằng dấu phẩy","codex")
        ai=[n.strip() for n in value.split(",")]
        if not set(ai)<=set(dependencies.AI+dependencies.API):
            raise ValueError("Chọn codex, claude, ollama, deepseek hoặc gemini.")
        names=dependencies.required(host,"worker",ai,yes("Kiểm tra Docker để sửa code?"))
        if yes("Kiểm tra cả tmux?",sessions.enabled(deploy.BASE)):
            names.append("tmux")
    elif step_id in ("4","5"):
        names=dependencies.required(host,"worker",vpn="tailscale" if step_id=="4" else "wireguard")
    if deploy.CURRENT.exists():
        names.append("runtime")
    choice=choose("Thao tác",{"1":"Chỉ kiểm tra","2":"Cài phần thiếu hoặc sửa lỗi",
                            "3":"Nâng cấp gói đã chọn"},"1")
    if choice=="1":
        dependencies.inspect(host,names)
    else:
        dependencies.ensure(names,yes,repair=choice=="2",upgrade=choice=="3")


def edit_studio():
    import workers
    import coding
    from projects import Project
    settings=deploy.load_settings()
    entries=settings["projects"]
    if not entries:
        print("Chưa đăng ký dự án. Chọn 1 để thiết lập.")
        return
    name=choose("Chỉnh dự án trên máy này",{n:n for n in entries})
    entry=deepcopy(entries[name])
    bot=settings.get("wizard_scope",{}).get(name)
    shares=json.loads(NODE.read_text())["shares"] if NODE.is_file() else {}
    share=shares.get(name)
    names=list(share["models"]) if share else settings["allow"].split(",")
    if bot and share:
        names=[n for n in names if n in settings["allow"].split(",")]
    live=bool(settings.get("live") or (share and share.get("live")))
    studio.interview(sys.modules[__name__],entry,names,entry.get("coding",False),live)
    for spec in (bot,share):
        if spec and spec.get("coding",spec.get("code")):
            selected=dict(root=entry["root"],files=spec.get("files",spec.get("paths")))
            coding.request(name,entry,Project(selected).pick("all").files)
    cfg=entry.get("studio",{})
    print(studio.describe(studio.public(cfg)))
    print("Cấm sửa ·",", ".join(cfg.get("protected",[])) or "—")
    if entry==entries[name]:
        print("Cấu hình không đổi.")
        return
    if workers.Pool(deploy.BASE).snapshot()["active"]:
        raise ValueError("Cần chờ task hiện tại hoàn tất trước khi đổi cấu hình.")
    local=MAC and deploy.loaded()
    remote=bool(share and node_running())
    if local or remote:
        print("Dịch vụ đang chạy sẽ khởi động lại. Các yêu cầu chưa duyệt có thể hết hiệu lực.")
    confirm("SAVE")
    with transaction(local,remote):
        if deploy.load_settings()!=settings:
            raise ValueError("Cấu hình vừa thay đổi. Chọn lại.")
        entries[name]=entry
        if bot:
            if cfg:
                bot["studio"]=cfg
            else:
                bot.pop("studio",None)
        deploy.save_json(deploy.SETTINGS,settings)
        if local:
            deploy.start()
        if remote:
            cloud.node_service("start")
    print("Đã cập nhật dự án",name)


def manage():
    while True:
        options={"1":"Thiết lập hoặc đổi AI, dự án, workflow","2":"Tiếp tục lần thiết lập đang dở",
                 "3":"Xem trạng thái","4":"Bot và worker","5":"Quản lý VPS","6":"Kiểm tra và sửa bản cài",
                 "7":"Cập nhật","8":"Sao lưu cấu hình","9":"Khôi phục cấu hình",
                 "10":"Quay lại phiên bản trước","11":"Gỡ cài đặt cục bộ, lưu dữ liệu","0":"Thoát"}
        options["14"]="Kiểm tra, cài hoặc sửa công cụ"
        options["15"]="Quản lý phiên tmux"
        options["16"]="Phục hồi, ngân sách và giám sát"
        options["17"]="Môi trường build, phân vai AI và bộ nhớ"
        if not PROGRESS.exists():
            del options["2"]
        else:
            options["12"]="Sửa lựa chọn trong lần cài đang dở"
        if not MAC:
            del options["10"]
        else:
            options["13"]="VPN và SSH"
        cmd=choose("HybridAI · Quản lý",options,"2" if PROGRESS.exists() else "1")
        if cmd=="0":
            return
        if cmd=="1":
            return new()
        if cmd=="2":
            return resume()
        if cmd=="17":
            choice=choose("Dự án",{"1":"Trạng thái","2":"Nhận diện repo Git","3":"Thiết lập qua wizard",
                                  "4":"Demo tự sửa và review trong Docker","5":"Lịch sử vòng sửa","6":"Sửa cấu hình và ghi chú dự án","0":"Quay lại"},"1")
            if choice=="6":
                edit_studio()
            if choice=="3":
                return new()
            if choice=="2":
                cli("studio","scan",ask("Thư mục Git","",r".+"))
            if choice=="5":
                cli("studio","history",ask("Tên dự án","",provision.NAME))
            if choice in ("1","4"):
                cli("studio","status" if choice=="1" else "demo")
        if cmd=="16":
            choice=choose("Vận hành máy này",{"1":"Trạng thái và checkpoint","2":"Ngân sách AI",
                "3":"Cấu hình","4":"Kiểm tra dịch vụ","5":"Chạy thử cục bộ","0":"Quay lại"},"1")
            if choice=="3":
                cfg=ops.configure(sys.modules[__name__])
                ops.show(cfg)
                if yes("Lưu thay đổi?"):
                    ops.save(cfg)
            elif choice!="0":
                cli("ops",{"1":"status","2":"budget","4":"check","5":"demo"}[choice])
        if cmd=="15":
            sessions.main([])
            selection=choose("tmux trên worker này",{"1":"Bật cho coding","2":"Tắt","3":"Xem phiên","4":"Thử tmux không cần AI","0":"Quay lại"},"0")
            if selection in ("1","2"):
                sessions.main(["on" if selection=="1" else "off"])
            if selection=="3":
                sessions.main(["attach",ask("Mã phiên")])
            if selection=="4":
                dependencies.ensure(["tmux"],yes)
                sessions.demo()
        if cmd=="14":
            manage_tools()
        if cmd=="13":
            manage_network()
        if cmd=="12":
            return edit_progress()
        if cmd=="3":
            status()
        if cmd=="4":
            manage_services()
        if cmd=="5":
            manage_hub()
        if cmd=="6":
            if MAC:
                try:
                    cli("verify")
                except subprocess.CalledProcessError:
                    if yes("Thử cập nhật và xác minh lại?"):
                        cli("update")
                        cli("verify")
            else:
                subprocess.run([sys.executable,"-B","-m","unittest","test_cloud","test_wizard","test_phases","test_multitask","test_dependencies","test_sessions","test_ops","test_studio"],
                               cwd=deploy.SOURCE,check=True)
            if NODE.exists():
                provision.verify_node(json.loads(NODE.read_text()))
        if cmd=="7":
            if MAC:
                cli("update")
            else:
                cloud.linux_install()
            return
        if cmd=="8":
            backup()
        if cmd=="9":
            restore()
        if cmd=="10":
            if not deploy.PREVIOUS.exists():
                raise ValueError("Chưa có phiên bản trước.")
            print("Phiên bản đích",deploy.PREVIOUS.resolve().name)
            confirm("ROLLBACK")
            cli("rollback")
            return
        if cmd=="11":
            print("Dừng dịch vụ, di chuyển dữ liệu cục bộ sang thư mục lưu trữ. Giữ Hub và Keychain.")
            confirm("ARCHIVE")
            if MAC and (deploy.loaded() or deploy.PLIST.exists()):
                deploy.stop()
            if node_running() or (MAC and cloud.PLIST.exists()):
                cloud.node_service("stop")
            archive=deploy.BASE.with_name("HybridAI-archive-"+datetime.now().strftime("%Y%m%d-%H%M%S"))
            deploy.BASE.rename(archive)
            print("Đã lưu tại",archive)
            return


def resume():
    if not PROGRESS.is_file():
        raise ValueError("Chưa có tiến độ để tiếp tục.")
    s=json.loads(PROGRESS.read_text())
    print("Tiếp tục",s["mode"])
    run(s)


def new():
    if PROGRESS.exists() and not yes("Bỏ tiến độ cũ để thiết lập lại? Giữ cấu hình đã áp dụng."):
        raise Pause()
    options={"1":"Local · chạy bot trên Mac","2":"Cloud · Hub và worker trên Linux",
             "3":"Hybrid · Hub trên VPS, worker trên Mac","4":"Demo · không cần tài khoản","0":"Thoát"}
    if not MAC:
        options={k:v for k,v in options.items() if k in ("2","4","0")}
    choice=choose("Chọn kiến trúc",options,"4")
    if choice=="0":
        return
    s={"mode":MODES[choice],"done":[]}
    checkpoint(s)
    run(s)


def main():
    dependencies.add_paths()
    if not sys.stdin.isatty():
        raise ValueError("Mở Terminal để chạy wizard. Dùng --help để xem các lệnh riêng.")
    if sys.platform not in ("darwin","linux") or os.getuid()==0:
        raise ValueError("Cần tài khoản thường trên macOS hoặc Linux.")
    print("\nHybridAI · Thiết lập từng bước\nGõ :q hoặc Ctrl+C để tạm dừng. Không nhập khóa vào ô văn bản.")
    deploy.BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (deploy.BASE/"wizard.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if sys.argv[1:]==["--linux-worker"] and not MAC:
            if PROGRESS.is_file():
                if json.loads(PROGRESS.read_text())["mode"]!="LinuxWorker":
                    raise ValueError("Có lần thiết lập khác trên máy chủ.")
                return resume()
            s={"mode":"LinuxWorker","target":{"host":"local"},"done":[]}
            checkpoint(s)
            return run(s)
        if sys.argv[1:] in (["--resume"],["resume"]):
            return resume()
        if sys.argv[1:]==["new"]:
            return new()
        if sys.argv[1:]:
            raise ValueError("Dùng wizard, wizard new hoặc wizard resume.")
        if deploy.CURRENT.exists() or PROGRESS.exists():
            return manage()
        return new()


if __name__=="__main__":
    os.umask(0o077)
    try:
        main()
    except (Pause,KeyboardInterrupt,EOFError):
        sys.exit("\nĐã tạm dừng. Chạy lại script để tiếp tục.")
    except Exception as exc:
        message=str(exc) if type(exc) in (ValueError,RuntimeError) else type(exc).__name__
        if isinstance(exc,subprocess.CalledProcessError):
            message="Lệnh chưa thành công, mã "+str(exc.returncode)
        print("Chưa hoàn tất ·",message,file=sys.stderr)
        if PROGRESS.is_file():
            print("Đã giữ các bước hoàn tất. Chạy lại script để tiếp tục.",file=sys.stderr)
        sys.exit(1)
