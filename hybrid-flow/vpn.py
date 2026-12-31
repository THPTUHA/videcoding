"""Optional VPN routes for Mac workers. The original SSH address remains a separate recovery path."""
import hashlib
import http.client
import ipaddress
import json
from pathlib import Path
import re
import shlex
import shutil
import socket
import ssl
import subprocess

import deploy
import provision

TAIL_NET=ipaddress.ip_network("100.64.0.0/10")
PRIVATE=tuple(map(ipaddress.ip_network,("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")))
SERVE_PORT=18443
TYPES={"ssh":"SSH Tunnel","tailscale":"Tailscale HTTPS","tailscale-ssh":"Tailscale + SSH",
       "wireguard":"WireGuard + SSH"}


def address(raw,networks):
    ip=ipaddress.IPv4Address(raw)
    if not any(ip in network for network in networks):
        raise ValueError("Địa chỉ không thuộc mạng VPN đã chọn.")
    return str(ip)


def resolved(target):
    args=["/usr/bin/ssh","-G","-T",*provision.ssh_flags(target.get("ssh",{})),target["host"]]
    values={}
    for line in subprocess.check_output(args,text=True,timeout=10).splitlines():
        k,_,v=line.partition(" ")
        values[k]=v.strip()
    host=values["hostname"]
    port=int(values["port"])
    alias=values.get("hostkeyalias") or (host if port==22 else f"[{host}]:{port}")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+|\[[A-Za-z0-9_.:-]+\]:[0-9]+",alias):
        raise ValueError("Tên nhận diện SSH không hợp lệ.")
    return host,alias


def route_flags(network):
    if network is None:
        return []
    mode=network.get("mode")
    if mode not in ("tailscale-ssh","tailscale","wireguard"):
        raise ValueError("Kiểu VPN không hợp lệ.")
    ip=address(network["ip"],PRIVATE if mode=="wireguard" else (TAIL_NET,))
    alias=network["alias"]
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+|\[[A-Za-z0-9_.:-]+\]:[0-9]+",alias):
        raise ValueError("Tên nhận diện SSH không hợp lệ.")
    return ["-oHostName="+ip,"-oHostKeyAlias="+alias,"-oProxyCommand=none",
            "-oCanonicalizeHostname=no","-oCheckHostIP=no","-oUpdateHostKeys=no"]


def cli_path():
    exe=shutil.which("tailscale")
    if exe:
        return exe
    app=Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    return str(app) if app.is_file() else None


def ts_status():
    exe=cli_path()
    if not exe:
        raise ValueError("Chưa có Tailscale trên Mac.")
    proc=subprocess.run([exe,"status","--json"],capture_output=True,timeout=12)
    if not proc.stdout:
        raise ValueError("Mở Tailscale rồi thử lại.")
    return json.loads(proc.stdout)


def verify_peer(network):
    route_flags(network)
    ip=network["ip"]
    if network["mode"]=="wireguard":
        route=subprocess.check_output(["/sbin/route","-n","get",ip],text=True,timeout=8)
        if not re.search(r"^\s*interface:\s*utun\d+\s*$",route,re.M):
            raise ValueError("Chưa có đường VPN tới IP WireGuard. Bật lại tunnel.")
        return
    status=ts_status()
    if status.get("BackendState")!="Running":
        raise ValueError("Tailscale trên Mac đang ngắt kết nối.")
    for peer in (status.get("Peer") or {}).values():
        if (peer.get("ID") and peer["ID"]==network["peer"] and ip in (peer.get("TailscaleIPs") or [])
                and peer.get("Online") and not peer.get("Expired") and
                peer.get("DNSName","").rstrip(".").lower()==network["dns"]):
            return
    raise ValueError("Không tìm thấy đúng VPS đang online trong tailnet. Kiểm tra tài khoản, ACL và IP.")


class TailHTTPS(http.client.HTTPSConnection):
    """Use the authenticated peer IP for routing and MagicDNS name for certificate verification."""
    def __init__(self,network):
        name=network["dns"]
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,240}\.ts\.net",name):
            raise ValueError("Tên HTTPS Tailscale không hợp lệ.")
        self.ip=address(network["ip"],(TAIL_NET,))
        super().__init__(name,SERVE_PORT,timeout=15,context=ssl.create_default_context())

    def connect(self):
        sock=socket.create_connection((self.ip,self.port),self.timeout)
        try:
            self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def health(target):
    import node
    with node.channel(target["host"],ssh=target.get("ssh"),network=target.get("vpn")) as transport:
        conn=transport()
        try:
            conn.request("GET","/health")
            reply=conn.getresponse()
            if reply.status!=200 or json.loads(reply.read(1024)).get("ok") is not True:
                raise ValueError("Hub chưa sẵn sàng.")
        finally:
            conn.close()


def setup_key(target,password=False):
    """OpenSSH owns password and passphrase prompts. Transfer only the public half."""
    label=hashlib.sha256(json.dumps(target,sort_keys=True).encode()).hexdigest()[:16]
    root=Path.home()/".ssh"
    root.mkdir(mode=0o700,exist_ok=True)
    path=root/("hybridai_"+label)
    pub=path.with_suffix(".pub")
    if path.is_symlink() or pub.is_symlink():
        raise ValueError("Không dùng symlink cho khóa SSH riêng.")
    if not path.exists() and not pub.exists():
        print("Tạo khóa SSH cho HybridAI. Dùng SSH agent để mở khóa khi chạy nền.")
        subprocess.run(["/usr/bin/ssh-keygen","-t","ed25519","-f",path,"-C","HybridAI-"+label],check=True)
    if not path.is_file() or not pub.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("Kiểm tra cặp khóa SSH và quyền file.")
    public=pub.read_text().strip()
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+=* HybridAI-[0-9a-f]{16}",public):
        raise ValueError("Khóa công khai không hợp lệ.")
    options=provision.ssh_flags(target["ssh"])
    if password:
        options+=["-oPubkeyAuthentication=no","-oPreferredAuthentications=keyboard-interactive,password"]
    cmd="""set -eu
umask 077
mkdir -p "$HOME/.ssh"
file="$HOME/.ssh/authorized_keys"
test ! -L "$file"
IFS= read -r line
touch "$file"
if ! grep -Fxq -- "$line" "$file"; then printf '\\n%s\\n' "$line" >> "$file"; fi"""
    subprocess.run(["/usr/bin/ssh",*options,"-T","-oStrictHostKeyChecking=ask","-oControlPath=none",
                    "-oForwardAgent=no","-oClearAllForwardings=yes","-oConnectTimeout=12",target["host"],cmd],
                   input=(public+"\n").encode(),check=True)
    target["ssh"]["identity"]=str(path)
    remote=provision.Remote(target)
    if remote.ssh("true",batch=True,check=False):
        print("Mở khóa riêng trong SSH agent để kiểm tra lại.")
        subprocess.run(["/usr/bin/ssh-add",str(path)],check=True)
        remote.ssh("true",batch=True)


TS_INSTALL="""set -eu
. /etc/os-release
case "$ID" in ubuntu|debian) ;; *) echo 'Cần cài Tailscale cho hệ điều hành này'; exit 1;; esac
case "$VERSION_CODENAME" in *[!a-z0-9-]*|'') exit 1;; esac
if ! command -v curl >/dev/null; then sudo apt-get update && sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove curl ca-certificates; fi
tmp=$(mktemp -d)
trap 'rm -- "$tmp/key" "$tmp/list" 2>/dev/null || true; rmdir "$tmp"' EXIT
url="https://pkgs.tailscale.com/stable/$ID/$VERSION_CODENAME"
curl -q --proto =https -fsS "$url.noarmor.gpg" -o "$tmp/key"
curl -q --proto =https -fsS "$url.tailscale-keyring.list" -o "$tmp/list"
sudo install -m 0644 "$tmp/key" /usr/share/keyrings/tailscale-archive-keyring.gpg
sudo install -m 0644 "$tmp/list" /etc/apt/sources.list.d/tailscale.list
sudo apt-get update
sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove tailscale
sudo systemctl enable --now tailscaled
"""


def connect_mac(ui):
    if not cli_path():
        import dependencies
        dependencies.ensure(["tailscale"],ui.yes)
        subprocess.run(["open","-a","Tailscale"],check=True)
        ui.ask("Cho phép VPN trong macOS, đăng nhập Tailscale rồi Enter")
    try:
        running=ts_status().get("BackendState")=="Running"
    except ValueError:
        running=False
    if not running:
        if not ui.yes("Kết nối Tailscale trên Mac?"):
            raise ValueError("Chưa kết nối Tailscale.")
        subprocess.run([cli_path(),"up"],check=True)
    if ts_status().get("BackendState")!="Running":
        raise ValueError("Đăng nhập Tailscale trên Mac rồi chọn tiếp tục.")
    print("✓ Tailscale đang kết nối trên Mac")


def tail_setup(remote,ui):
    connect_mac(ui)
    if remote.ssh("command -v tailscale >/dev/null",check=False,batch=True):
        if not ui.yes("Cài Tailscale trên VPS Ubuntu/Debian bằng apt và sudo?"):
            raise ValueError("VPS chưa cài Tailscale.")
        remote.ssh(TS_INSTALL,tty=True)
    print("Đăng nhập VPS vào cùng tailnet nếu Tailscale yêu cầu.")
    remote.ssh("sudo tailscale up",tty=True)
    cmd="""import json,sys
s=json.load(sys.stdin)
p=s.get('Self') or {}
print(json.dumps([s.get('BackendState'),p.get('ID'),p.get('DNSName'),p.get('TailscaleIPs')]))"""
    state,peer,dns,ips=json.loads(remote.ssh("tailscale status --json | python3 -c "+shlex.quote(cmd),
                                             capture=True,batch=True))
    if state!="Running" or not peer or not dns:
        raise ValueError("VPS chưa kết nối Tailscale.")
    ip=next((v for v in ips or [] if ":" not in v),None)
    if not ip:
        raise ValueError("VPS chưa có IPv4 Tailscale.")
    return dict(peer=peer,dns=dns.rstrip(".").lower(),ip=address(ip,(TAIL_NET,)))


def serve(remote,enable=True):
    # Reject collisions, including a Funnel listener. No reset of unrelated routes.
    script="""set -eu
cfg=$(sudo tailscale serve status --json)
result=$(printf '%s' "$cfg" | python3 -c 'import json,sys
s=json.load(sys.stdin) or {}
ports=[k for k in (s.get("Web") or {}) if k.endswith(":18443")]
funnel=any(v for k,v in (s.get("AllowFunnel") or {}).items() if k.endswith(":18443"))
tcp=(s.get("TCP") or {}).get("18443")
if funnel or (tcp and (not tcp.get("HTTPS") or not ports)) or len(ports)>1:
    sys.exit("Cổng Tailscale Serve đang được dùng")
if ports and s["Web"][ports[0]].get("Handlers")!={"/":{"Proxy":"http://127.0.0.1:18763"}}:
    sys.exit("Đã có dịch vụ khác trên cổng này")
print("on" if ports else "off")')
"""
    if enable:
        script+='if [ "$result" = off ]; then sudo tailscale serve --bg --https=18443 http://127.0.0.1:18763; fi'
    else:
        script+='if [ "$result" = on ]; then sudo tailscale serve --https=18443 off; fi'
    remote.ssh(script,tty=True)


def wireguard_profile(host,port,server,client,public):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}",host) or not 1<=port<=65535:
        raise ValueError("Cần hostname hoặc IPv4 và cổng UDP hợp lệ.")
    if not re.fullmatch("[a-zA-Z0-9+/]{43}=",public):
        raise ValueError("Sai public key WireGuard.")
    server=address(server,PRIVATE)
    client=address(client,PRIVATE)
    if client==server:
        raise ValueError("Hai máy cần IP WireGuard khác nhau.")
    return (f"[Interface]\nAddress = {client}/32\nPrivateKey = {{key}}\n\n[Peer]\n"
            f"PublicKey = {public}\nEndpoint = {host}:{port}\n"
            f"AllowedIPs = {server}/32\nPersistentKeepalive = 25\n")


def server_profile(port,server,client,public):
    wireguard_profile("vps",port,server,client,public)
    # Generate the server private key in a root-only directory. Print only its public key.
    program="""set -eu
umask 077
mkdir -p /etc/wireguard
cd /etc/wireguard
file=hybridai.conf
test ! -L "$file"
if test -e "$file"; then
    grep -Fxq '# Managed by HybridAI' "$file" &&
    grep -Fxq "Address = $1/32" "$file" &&
    grep -Fxq "ListenPort = $2" "$file" &&
    grep -Fxq "PublicKey = $3" "$file" &&
    grep -Fxq "AllowedIPs = $4/32" "$file" ||
        { echo 'Đã có cấu hình WireGuard khác, giữ nguyên.' >&2; exit 1; }
else
    tmp=$(mktemp)
    trap 'unlink "$tmp"' EXIT
    {
        printf '# Managed by HybridAI\\n[Interface]\\nAddress = %s/32\\nListenPort = %s\\nPrivateKey = ' "$1" "$2"
        wg genkey
        printf '\\n[Peer]\\nPublicKey = %s\\nAllowedIPs = %s/32\\n' "$3" "$4"
    } > "$tmp"
    ln "$tmp" "$file"
fi
systemctl enable --now wg-quick@hybridai
wg show hybridai public-key
"""
    return ("set -eu; umask 077; mkdir -p .hybridai-setup; "+
            shlex.join(["sudo","sh","-c",program,"wireguard",server,str(port),public,client])+
            " > .hybridai-setup/wg-server.pub")


def local_wg():
    folder=deploy.BASE/"wireguard"
    folder.mkdir(mode=0o700,exist_ok=True)
    key=folder/"mac.key"
    if key.is_symlink() or folder.is_symlink():
        raise ValueError("Thư mục khóa không hợp lệ.")
    if not key.exists():
        deploy.atomic(key,subprocess.check_output(["wg","genkey"]))
    if key.stat().st_mode & 0o077:
        raise ValueError("Khóa WireGuard phải có quyền 0600.")
    public=subprocess.check_output(["wg","pubkey"],input=key.read_bytes()).decode().strip()
    return key,public


def start_profile(path,interactive=True):
    tool=shutil.which("wg-quick")
    if not tool or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Kiểm tra quyền 0600 của profile và công cụ wg-quick.")
    values=path.read_text().splitlines()
    if (len(values)!=9 or not re.fullmatch(r"PrivateKey = [A-Za-z0-9+/]{43}=",values[2])
            or not re.fullmatch(r"Endpoint = [A-Za-z0-9.-]+:[0-9]+",values[6])):
        raise ValueError("Profile WireGuard không hợp lệ.")
    host,port=values[6].split(" = ")[1].split(":")
    template=wireguard_profile(host,int(port),values[7].split(" = ")[1].split("/")[0],
        values[1].split(" = ")[1].split("/")[0],values[5].split(" = ",1)[1])
    if path.read_text()!=template.format(key=values[2].split(" = ",1)[1]):
        raise ValueError("Profile WireGuard đã thay đổi.")
    if interactive:
        subprocess.run(["sudo",tool,"up",str(path)],check=True)
    else:
        subprocess.run(["sudo","-n",tool,"up",str(path)],check=True,timeout=20,
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def wireguard_setup(remote,host,ui):
    method=ui.choose("WireGuard",{"1":"Dùng tunnel đang bật","2":"Tạo cặp tunnel riêng cho Mac và VPS"},"1")
    if method=="1":
        return address(ui.ask("IPv4 WireGuard của VPS"),PRIVATE)
    server=address(ui.ask("IPv4 riêng của VPS","10.77.41.1"),PRIVATE)
    client=address(ui.ask("IPv4 riêng của Mac","10.77.41.2"),PRIVATE)
    endpoint=ui.ask("Hostname hoặc IPv4 công khai của VPS",host)
    port=ui.number("Cổng UDP",51820,65535)
    print("Chỉ định tuyến tới",server+"/32","· không đổi firewall. Cần cho phép UDP",port,"tới VPS.")
    print("Tạo profile hybridai, bật wg-quick trên Mac và systemd trên VPS. Cần sudo ở hai máy.")
    ui.confirm("WG")
    if not all(shutil.which(cmd) for cmd in ("wg","wg-quick","wireguard-go")):
        import dependencies
        dependencies.ensure(["wg","wireguard-go"],ui.yes)
    key,public=local_wg()
    wireguard_profile(endpoint,port,server,client,public)
    if remote.ssh("command -v wg && command -v wg-quick",batch=True,check=False):
        if not ui.yes("Cài wireguard-tools trên VPS bằng apt?"):
            raise ValueError("Thiếu WireGuard trên VPS.")
        remote.ssh("sudo apt-get update && sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove wireguard-tools",tty=True)
    remote.ssh(server_profile(port,server,client,public),tty=True)
    peer=remote.ssh("cat .hybridai-setup/wg-server.pub",batch=True,capture=True)
    template=wireguard_profile(endpoint,port,server,client,peer)
    path=key.parent/"hybridai.conf"
    expected=template.format(key=key.read_text().strip()).encode()
    if path.is_symlink() or (path.exists() and path.read_bytes()!=expected):
        raise ValueError("Đã có profile hybridai khác. Không ghi đè.")
    deploy.atomic(path,expected)
    try:
        verify_peer({"mode":"wireguard","ip":server,"alias":"test"})
    except (ValueError,subprocess.CalledProcessError):
        start_profile(path)
    return server


def setup(target,mode,ui):
    """Bootstrap with the current connection. Never select a public fallback on failure."""
    if mode not in TYPES or target["host"]=="local":
        raise ValueError("Cần một VPS Linux và chế độ kết nối hợp lệ.")
    base={k:v for k,v in target.items() if k in ("host","ssh")}
    remote=provision.Remote(target)
    if mode=="ssh":
        candidate=base
    else:
        host,alias=resolved(base)
        network={"mode":mode,"alias":alias}
        if mode=="wireguard":
            network["ip"]=wireguard_setup(remote,host,ui)
        else:
            network.update(tail_setup(remote,ui))
            verify_peer(network)
            subprocess.run([cli_path(),"ping","--c=1","--until-direct=false","--timeout=8s",network["ip"]],
                           check=True,timeout=16,stdout=subprocess.DEVNULL)
        candidate=dict(base,vpn=network)
        print("Đã tìm thấy",TYPES[mode],"·",network["ip"])
    # The SSH connection is for administration. Only the direct transport sends worker RPC via HTTPS.
    provision.Remote(candidate).ssh("true",batch=True)
    if mode=="tailscale":
        print("Tailscale Serve chia sẻ Hub và dashboard trong tailnet trên cổng HTTPS 18443.")
        print("Kiểm tra ACL trước khi bật. Tên máy có thể xuất hiện trong nhật ký chứng chỉ công khai.")
        ui.confirm("SERVE")
        serve(provision.Remote(candidate))
    health(candidate)
    print("✓ Kết nối tới Hub qua",TYPES[mode])
    return candidate


def local_status():
    try:
        state=ts_status().get("BackendState","Unknown") if cli_path() else "chưa cài"
    except (OSError,ValueError,subprocess.SubprocessError):
        state="không đọc được trạng thái"
    print("Tailscale trên Mac ·",state)
    print("WireGuard CLI ·","đã cài" if shutil.which("wg") else "chưa cài")
    print("Profile WireGuard HybridAI ·","đã tạo" if (deploy.BASE/"wireguard/hybridai.conf").exists()
          else "chưa tạo")


def label(target):
    net=target.get("vpn")
    return TYPES["ssh"] if not net else TYPES[net["mode"]]+" · "+net["ip"]
