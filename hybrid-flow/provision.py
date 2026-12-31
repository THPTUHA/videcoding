"""Transport and enrollment for the wizard. Only the release manifest leaves the Mac."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import tarfile
import time

import deploy

HOST=r"(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9_.-]{0,200}"
NAME=r"[a-z][a-z0-9_-]{0,30}"


def ssh_flags(options):
    flags=[]
    if options.get("port"):
        port=options["port"]
        if type(port) is not int or not 1<=port<=65535:
            raise ValueError("Cổng SSH không hợp lệ.")
        flags+=["-p",str(port)]
    if options.get("identity"):
        key=Path(options["identity"])
        if not key.is_absolute() or not key.is_file() or not str(key).isprintable():
            raise ValueError("Không tìm thấy file SSH key.")
        flags+=["-i",str(key),"-oIdentitiesOnly=yes"]
    return flags


def archive():
    data=io.BytesIO()
    with tarfile.open(fileobj=data,mode="w:gz") as tar:
        for name in deploy.FILES:
            path=deploy.SOURCE/name
            if path.is_symlink() or not path.is_file():
                raise ValueError("Bản cài thiếu file hoặc chứa liên kết.")
            tar.add(path,arcname=name,recursive=False)
    return data.getvalue()


class Remote:
    def __init__(self,target):
        self.host=target["host"]
        if not re.fullmatch(HOST,self.host) or self.host=="local":
            raise ValueError("Nhập user@host hoặc SSH alias.")
        self.options=target.get("ssh",{})
        self.vpn=target.get("vpn")
        self.folder=".hybridai-setup/"+deploy.version()

    def ssh(self,cmd,*,tty=False,payload=None,check=True,first=False,capture=False,batch=False):
        if tty and (payload is not None or capture):
            raise ValueError("Không gửi dữ liệu riêng qua PTY.")
        from vpn import route_flags
        options=ssh_flags(self.options)+route_flags(self.vpn)
        if batch:
            options.append("-oBatchMode=yes")
        args=["/usr/bin/ssh",*options,"-oConnectTimeout=12","-oForwardAgent=no",
              "-oClearAllForwardings=yes","-oControlPath=none","-oServerAliveInterval=20",
              "-oStrictHostKeyChecking="+("ask" if first else "yes"),
              "-tt" if tty else "-T",self.host,cmd]
        result=subprocess.run(args,input=payload,check=check,stdout=subprocess.PIPE if capture else None)
        return result.stdout.decode().strip() if capture else result.returncode

    def upload(self):
        self.ssh('test "$(uname -s)" = Linux && test "$(id -u)" != 0 && command -v tar && '
                 'python3 -c "import sys; assert sys.version_info >= (3,9)"',first=True)
        self.ssh("umask 077 && mkdir -p "+self.folder+" && cd "+self.folder+
                 " && tar -xzf - && python3 -c "+shlex.quote(
                 "import deploy; assert deploy.version()=='"+deploy.version()+"'"),payload=archive())

    def call(self,*args,**kwargs):
        return self.ssh("cd "+self.folder+" && "+shlex.join(["python3","-B",*args]),**kwargs)


def telegram_test(api,owner,ttl=90):
    nonce="/check_"+secrets.token_hex(10)
    sent=api.call("sendMessage",chat_id=owner,text="Kiểm tra nút Telegram · Không chạy AI",
                  reply_markup={"inline_keyboard":[[{"text":"Xác nhận kết nối","callback_data":nonce}]]})
    print("Bấm Xác nhận kết nối trong chat riêng trong 90 giây.",flush=True)
    until=time.monotonic()+ttl
    offset=0
    while time.monotonic()<until:
        updates=api.call("getUpdates",offset=offset,timeout=5,allowed_updates=["message","callback_query"])
        for update in updates:
            offset=update["update_id"]+1
            cb=update.get("callback_query",{})
            msg=cb.get("message",{})
            sender=cb.get("from",{})
            chat=msg.get("chat",{})
            if (cb.get("data")==nonce and sender.get("id")==owner and not sender.get("is_bot")
                    and chat.get("id")==owner and chat.get("type")=="private"
                    and msg.get("message_id")==sent["message_id"] and time.monotonic()<until):
                api.call("answerCallbackQuery",callback_query_id=cb["id"],text="Kết nối thành công")
                api.call("editMessageText",chat_id=owner,message_id=sent["message_id"],
                         text="Đã kiểm tra nút Telegram.",reply_markup={"inline_keyboard":[]})
                return
    raise ValueError("Chưa nhận được xác nhận đúng hạn.")


def register(data):
    """Server side, idempotent after a lost enrollment response."""
    import cloud
    if not re.fullmatch(NAME,data["name"]) or not re.fullmatch("[a-f0-9]{64}",data["token"]):
        raise ValueError("Sai dữ liệu ghép worker.")
    code="""import sys,hub,json,hmac
data=json.load(sys.stdin)
with hub.connect() as db:
    row=db.execute('SELECT credential FROM nodes WHERE name=%s',(data['name'],)).fetchone()
    if row:
        if not hmac.compare_digest(row['credential'],hub.digest(data['token'])):
            sys.exit('Tên worker đã có khóa khác. Đổi tên hoặc thu hồi khóa cũ.')
    else:
        hub.register(db,data['name'],data['token'])
"""
    cloud.compose(cloud.HOME,"exec","-T","hub","python","-Bc",code,input=json.dumps(data).encode())


def enroll(target,name):
    import node
    import service
    if not re.fullmatch(NAME,name):
        raise ValueError("Sai tên worker.")
    old=node.load() if node.CONFIG.exists() else {}
    same=all(old.get(k)==v for k,v in (("name",name),("host",target["host"]))) and (
        old.get("ssh",{})==target.get("ssh",{}))
    if old and old.get("vpn")!=target.get("vpn"):
        raise ValueError("Đổi đường kết nối worker trong menu VPN trước khi ghép lại.")
    if old and not same:
        raise ValueError("Máy đã ghép với worker khác. Dừng và ngắt ghép trong menu Worker trước.")
    identity=json.dumps([target,name],sort_keys=True).encode()
    key=old.get("key") or "hybrid-ai.node."+hashlib.sha256(identity).hexdigest()[:24]
    if not re.fullmatch(r"hybrid-ai\.node\.[a-f0-9]+",key):
        raise ValueError("Sai định danh khóa.")
    marker=deploy.BASE/(key+".enrolling")
    if old or marker.exists():
        token=service.keychain_read(key) if sys.platform=="darwin" else (deploy.BASE/key).read_text()
    else:
        token=secrets.token_hex(32)
        if sys.platform=="darwin":
            service.keychain_write(key,token)
        else:
            deploy.atomic(deploy.BASE/key,token.encode())
        deploy.atomic(marker,b"pending")
    payload={"name":name,"token":token}
    if target["host"]=="local":
        register(payload)
    else:
        Remote(target).call("provision.py","register",payload=json.dumps(payload).encode())
    with node.channel(target["host"],ssh=target.get("ssh"),network=target.get("vpn")) as transport:
        if not node.Client(transport,name,token).call("ping")["ok"]:
            raise ValueError("Không xác minh được worker.")
    deploy.save_json(node.CONFIG,dict(target,name=name,key=key,shares=old.get("shares",{})))
    marker.unlink(missing_ok=True)


def verify_node(cfg):
    import node
    import service
    key=cfg["key"]
    token=service.keychain_read(key) if sys.platform=="darwin" else (deploy.BASE/key).read_text()
    with node.channel(cfg["host"],ssh=cfg.get("ssh"),network=cfg.get("vpn")) as transport:
        if not node.Client(transport,cfg["name"],token).call("ping")["ok"]:
            raise ValueError("Lỗi kiểm tra worker.")
    actual=node.catalog(cfg)
    if not actual or actual.keys()!=cfg["shares"].keys():
        raise ValueError("Một dự án không còn khớp quyền đã cấp.")


def bot_setup(exclude):
    """Runs on the Linux host. The fresh bot can be paired without a local Python venv."""
    import cloud
    import getpass
    path=cloud.HOME/"private/bot.json"
    if path.is_file():
        cfg=json.loads(path.read_text())
        if int(cfg["token"].split(":")[0])==exclude:
            raise ValueError("Bot trùng với bot trên Mac.")
        if input(f"Giữ bot Cloud hiện có của chủ {cfg['owner']}? [Y/n] ").lower() in ("","y"):
            cloud.compose(cloud.HOME,"exec","-T","hub","python","-Bc",
                "import service,flow,sys; service.identity(flow.Telegram(sys.stdin.read()))",
                input=cfg["token"].encode())
            return
    if not sys.stdin.isatty():
        raise ValueError("Cần Terminal riêng.")
    owner=input("Telegram ID cá nhân, bỏ trống để ghép bằng liên kết riêng · ").strip()
    if owner and not re.fullmatch("[1-9][0-9]{0,17}",owner):
        raise ValueError("Sai Telegram ID.")
    token=getpass.getpass("Token bot AI riêng (ẩn) · ").strip()
    if not re.fullmatch(r"\d+:[a-zA-Z0-9_-]{20,}",token) or int(token.split(":")[0])==exclude:
        raise ValueError("Token sai hoặc trùng với bot trên Mac.")
    if path.exists() and cfg["token"].split(":")[0]==token.split(":")[0]:
        raise ValueError("Bot đang chạy. Giữ cấu hình cũ hoặc dùng bot riêng khác.")
    test=input("Gửi một tin thử nút cho chủ bot sau khi ghép? [y/N] ").lower()=="y"
    code="""import service,flow,sys,provision,json
d=json.load(sys.stdin)
api=flow.Telegram(d['token'])
bot=service.identity(api)
uid=service.pair(api,bot,d['owner'])
if d['test']:
    provision.telegram_test(api,uid)
print('OWNER',uid,flush=True)
"""
    proc=subprocess.Popen(["docker","compose","--project-name",cloud.HOME.name.lstrip("."),
        "-f",cloud.HOME/"compose.yaml","exec","-T","hub","python","-Bu","-c",code],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,cwd=cloud.HOME)
    with proc:
        json.dump(dict(token=token,owner=int(owner or 0),test=test),proc.stdin)
        proc.stdin.close()
        uid=None
        for line in proc.stdout:
            if re.fullmatch(r"OWNER \d+\s*",line):
                uid=int(line.split()[1])
            else:
                print(line,end="",flush=True)
        if proc.wait()!=0 or not uid:
            raise ValueError("Chưa xác nhận được Telegram.")
    if input(f"Gõ BOT {uid} để kích hoạt trên VPS · ")!="BOT "+str(uid):
        raise ValueError("Đã hủy.")
    deploy.save_json(path,dict(token=token,owner=uid))
    cloud.snapshot(cloud.HOME)
    try:
        cloud.compose(cloud.HOME,"up","-d","--wait","--force-recreate","--no-deps","hub")
    except BaseException:
        if 'cfg' in locals():
            deploy.save_json(path,cfg)
        else:
            path.unlink(missing_ok=True)
        raise


if __name__=="__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:] == ["register"]:
            register(json.load(sys.stdin))
        elif sys.argv[1]=="bot":
            bot_setup(int(sys.argv[2]))
        else:
            raise ValueError("Thao tác không hợp lệ.")
    except (ValueError,RuntimeError,OSError,subprocess.CalledProcessError,EOFError) as exc:
        sys.exit(str(exc) if type(exc) in (ValueError,RuntimeError) else "Không hoàn tất cấu hình máy chủ.")
