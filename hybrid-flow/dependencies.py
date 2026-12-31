"""Dependency checks require only the Python standard library. No login during inspection."""
import argparse
from dataclasses import dataclass
import os
import platform
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import deploy

BOOT=Path(__file__).with_name("bootstrap.sh")
AI=("codex","claude","ollama")
API=("deepseek","gemini")
NATIVE={"codex":("sh","https://chatgpt.com/codex/install.sh"),
        "claude":("bash","https://claude.ai/install.sh"),
        "ollama":("sh","https://ollama.com/install.sh")}
BREW={"tmux":"tmux","git":"git","docker":"docker-desktop","compose":"docker-desktop",
      "codex":"codex","claude":"claude-code","ollama":"ollama",
      "tailscale":"tailscale-app","wg":"wireguard-tools","wireguard-go":"wireguard-go"}
CASK={"docker-desktop","claude-code","codex","tailscale-app"}
APT={"tmux":"tmux","git":"git","tar":"tar","ssh":"openssh-client","curl":"curl","wg":"wireguard-tools",
     "zstd":"zstd","gzip":"gzip"}
COMMANDS={"tmux":["tmux","-V"],"git":["git","--version"],"docker":["docker","--version"],
          "compose":["docker","compose","version","--short"],
          "engine":["docker","info","--format","{{.ServerVersion}}"],
          "ssh":["ssh","-V"],"tar":["tar","--version"],"curl":["curl","--version"],
          "codex":["codex","--version"],"claude":["claude","--version"],
          "ollama":["ollama","--version"],"tailscale":["tailscale","version"],
          "wg":["wg","--version"],"wireguard-go":["wireguard-go","--version"],
          "gzip":["gzip","--version"],"zstd":["zstd","--version"]}
LABELS={"engine":"Docker Engine","compose":"Docker Compose","wg":"WireGuard","runtime":"Python HybridAI"}
ARCH={"x86_64":"amd64","amd64":"amd64","arm64":"arm64","aarch64":"arm64"}


@dataclass(frozen=True)
class Machine:
    os: str
    arch: str
    release: str
    codename: str=""

    @property
    def mac(self):
        return self.os=="macos"


def detect():
    arch=ARCH.get(platform.machine().lower())
    if not arch:
        raise ValueError("Hỗ trợ CPU Intel/AMD 64-bit và ARM64.")
    if sys.platform=="darwin":
        return Machine("macos",arch,platform.mac_ver()[0])
    if sys.platform!="linux":
        raise ValueError("Cần macOS, Ubuntu hoặc Debian.")
    values={}
    for line in Path("/etc/os-release").read_text().splitlines():
        key,_,value=line.partition("=")
        values[key]=value.strip('"').strip("'")
    distro=values.get("ID")
    if distro not in ("ubuntu","debian"):
        raise ValueError("Tự cài trên Linux chỉ hỗ trợ Ubuntu và Debian.")
    return Machine(distro,arch,values.get("VERSION_ID",""),values.get("VERSION_CODENAME",""))


def add_paths():
    extra=[Path.home()/".local/bin",Path("/opt/homebrew/bin"),Path("/usr/local/bin"),
           Path.home()/".docker/bin",Path("/Applications/Docker.app/Contents/Resources/bin")]
    current=os.environ.get("PATH","").split(os.pathsep)
    if sys.platform=="linux" and extra[0].is_dir():
        current.insert(0,str(extra[0]))
    os.environ["PATH"]=os.pathsep.join(dict.fromkeys(current+[str(p) for p in extra if p.is_dir()]))


def required(host,mode,ai=(),code=False,vpn="ssh",docker_demo=False):
    tools=["git"]
    if mode in ("cloud","hybrid") and host.mac:
        tools.append("ssh")
    if mode=="hub" or (mode=="cloud" and not host.mac) or docker_demo:
        tools.extend(("docker","compose","engine"))
    if mode not in ("hub","demo") and not (host.mac and mode=="cloud"):
        tools.extend(name for name in ai if name in AI)
        if code:
            tools.extend(("docker","engine"))
    if vpn=="tailscale":
        tools.append("tailscale")
    if vpn=="wireguard":
        tools.append("wg")
        if host.mac:
            tools.append("wireguard-go")
    return list(dict.fromkeys(tools))


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def probe(args):
    try:
        p=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                         timeout=18,text=True,errors="replace")
        return p.returncode==0,p.stdout.strip()
    except (OSError,subprocess.TimeoutExpired):
        return False,""


def runtime_ok(exe):
    return probe([str(exe),"-I","-B","-c",
        "import yaml,sys;sys.exit(yaml.__version__!='6.0.3' or sys.version_info<(3,9))"])[0]


def local_engine():
    if not os.environ.get("DOCKER_CONTEXT") and os.environ.get("DOCKER_HOST"):
        return os.environ["DOCKER_HOST"].startswith("unix:///")
    ok,endpoint=probe(["docker","context","inspect","--format","{{.Endpoints.docker.Host}}"])
    return ok and endpoint.startswith("unix:///")


def check(name):
    if name=="runtime":
        py=deploy.CURRENT/"env/bin/python3"
        ok=runtime_ok(py)
        return Check(name,ok,"PyYAML 6.0.3" if ok else "thiếu hoặc sai phiên bản môi trường riêng")
    cmd=list(COMMANDS[name])
    if name=="tailscale" and sys.platform=="darwin":
        import vpn
        cmd[0]=vpn.cli_path() or name
    if not shutil.which(cmd[0]):
        return Check(name,False,"chưa cài")
    if name=="engine" and not local_engine():
        return Check(name,False,"cần Docker context cục bộ dùng Unix socket")
    if name=="ollama":
        cmd=["env","OLLAMA_HOST=127.0.0.1:11434",*cmd]
    ok,out=probe(cmd)
    if name=="engine":
        return Check(name,ok,out[:32] if ok else "chưa chạy hoặc thiếu quyền Docker")
    match=re.search(r"(?<!\d)(\d+)\.(\d+)(?:\.\d+)?",out)
    if name=="ollama" and not ok and "client version" in out.lower() and match:
        return Check(name,True,match[0]+" · dịch vụ chưa chạy")
    if name=="wg" and not shutil.which("wg-quick"):
        return Check(name,False,"thiếu wg-quick")
    if name=="compose":
        valid,help_text=probe(["docker","compose","up","--help"])
        if not match or int(match[1])<2 or not valid or "--wait-timeout" not in help_text:
            return Check(name,False,"cần Compose v2+ hỗ trợ --wait-timeout")
    if name=="tmux" and (not match or int(match[1])<3):
        return Check(name,False,"cần tmux 3.0+")
    if name=="git" and (not match or (int(match[1]),int(match[2]))<(2,31)):
        return Check(name,False,"cần Git 2.31+")
    if name in ("codex","claude"):
        if not ok or not match:
            return Check(name,False,"CLI không phản hồi hoặc sai phiên bản")
        # Check features used by providers.py without reading accounts or calling a model.
        flags=["--sandbox","--ephemeral","--no-subagents","--no-read-memories"] if name=="codex" else [
               "--restricted","--tools","--strict-mcp-config","--no-session-persistence"]
        args=[name,"exec","--help"] if name=="codex" else [name,"--help"]
        valid,help_text=probe(args)
        if not valid or any(f not in help_text for f in flags):
            return Check(name,False,match[0]+" · thiếu tùy chọn CLI cần cho review")
    if not ok:
        return Check(name,False,"không chạy được")
    return Check(name,True,match[0] if match else "đã kiểm tra")


def inspect(host,names):
    print(f"\nHybridAI · {host.os} {host.release} · {host.arch} · Python {platform.python_version()}",flush=True)
    checks=[check(n) for n in dict.fromkeys(names)]
    for c in checks:
        print("✓" if c.ok else "×",LABELS.get(c.name,c.name),"·",c.detail,flush=True)
    return [c.name for c in checks if not c.ok]


def run(*cmd,**kwargs):
    subprocess.run(list(cmd),check=True,**kwargs)


def download(url,dest):
    if url not in {u for _,u in NATIVE.values()}|{"https://download.docker.com/linux/"+d+"/gpg"
                                                    for d in ("ubuntu","debian")}:
        raise ValueError("Nguồn cài đặt chưa được phép.")
    run("curl","-q","--proto","=https","--proto-redir","=https","-fsSL","--max-time","180",
        "--retry","2",url,"-o",str(dest))
    if not 0<dest.stat().st_size<=2_000_000:
        raise ValueError("Tệp tải về không hợp lệ.")


def apt(*packages,repair=False):
    if not packages or not all(re.fullmatch("[a-z0-9][a-z0-9.+-]*",p) for p in packages):
        raise ValueError("Tên gói không hợp lệ.")
    run("sudo","env","DEBIAN_FRONTEND=noninteractive","apt-get","install","-y","--no-remove",*(["--reinstall"] if repair else []),*packages)


def docker_repo(host):
    if host.os not in ("ubuntu","debian") or not re.fullmatch("[a-z][a-z0-9-]+",host.codename):
        raise ValueError("Không xác định được mã bản phân phối cho Docker.")
    arch=probe(["dpkg","--print-architecture"])[1]
    if arch!=host.arch:
        raise ValueError("Kiến trúc apt không khớp CPU.")
    url="https://download.docker.com/linux/"+host.os
    target=Path("/etc/apt/sources.list.d/hybridai-docker.sources")
    key=Path("/etc/apt/keyrings/hybridai-docker.asc")
    content=(f"Types: deb\nURIs: {url}\nSuites: {host.codename}\nComponents: stable\n"
             f"Architectures: {arch}\nSigned-By: {key}\n")
    if target.is_symlink() or key.is_symlink() or (target.exists() and target.read_text()!=content):
        raise ValueError("Cấu hình kho Docker hiện tại khác dự kiến. Giữ nguyên để kiểm tra.")
    if not target.exists() or not key.exists():
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"docker.sources"
            src.write_text(content)
            asc=Path(tmp)/"docker.asc"
            download(url+"/gpg",asc)
            if b"BEGIN PGP PUBLIC KEY BLOCK" not in asc.read_bytes():
                raise ValueError("Thiếu khóa ký kho Docker.")
            run("sudo","install","-d","-m","0755","/etc/apt/keyrings")
            run("sudo","install","-m","0644",str(asc),str(key))
            run("sudo","install","-m","0644",str(src),str(target))
    run("sudo","apt-get","update")


def candidate(package):
    ok,out=probe(["env","LC_ALL=C","apt-cache","policy",package])
    return ok and bool(re.search(r"Candidate:\s+[0-9]",out))


def linux_docker(host,need,repair):
    """Keep the package family already used by the machine."""
    distro=probe(["dpkg-query","-W","-f=${db:Status-Status}","docker.io"])[1]=="installed"
    if distro or (not candidate("docker-ce") and candidate("docker-compose-v2")):
        names=[]
        if "docker" in need:
            names.append("docker.io")
        if "compose" in need:
            if candidate("docker-compose-v2"):
                names.append("docker-compose-v2")
            elif candidate("docker-compose") and re.search(r"Candidate:\s+(?:\d+:)?[2-9]\.",
                    probe(["env","LC_ALL=C","apt-cache","policy","docker-compose"])[1]):
                names.append("docker-compose")
            else:
                raise ValueError("Docker của hệ điều hành thiếu Compose v2. Giữ nguyên Engine. Cần plugin Compose tương thích.")
        if names:
            apt(*names,repair=repair)
        return
    if not candidate("docker-compose-plugin"):
        docker_repo(host)
    names=[]
    if "docker" in need:
        names.extend(("docker-ce","docker-ce-cli","containerd.io","docker-buildx-plugin"))
    if "compose" in need:
        names.append("docker-compose-plugin")
    if names:
        apt(*names,repair=repair)


def linux_prerequisites(need):
    native=any(n in NATIVE for n in need)
    packages=[APT[n] for n in need if n in APT]
    docker=bool({"docker","compose"}&set(need))
    if native or docker:
        if not Path("/etc/ssl/certs/ca-certificates.crt").is_file():
            packages.append("ca-certificates")
        if not shutil.which("curl"):
            packages.append("curl")
    if "ollama" in need and not shutil.which("zstd"):
        packages.append("zstd")
    if native:
        packages.extend(p for p in ("tar","gzip") if not shutil.which(p))
    return list(dict.fromkeys(packages))


def linux_packages(host,need,repair=False):
    native=[n for n in need if n in NATIVE]
    docker=bool({"docker","compose"}&set(need))
    packages=linux_prerequisites(need)
    if packages or docker:
        run("sudo","apt-get","update")
    if packages:
        apt(*packages,repair=repair and not (native or docker))
    if docker:
        linux_docker(host,need,repair)
    if "tailscale" in need:
        import vpn
        run("bash","-c",vpn.TS_INSTALL)
    for name in native:
        shell,url=NATIVE[name]
        with tempfile.TemporaryDirectory() as tmp:
            script=Path(tmp)/"install.sh"
            download(url,script)
            run(shell,"-n",str(script))
            env=dict(os.environ)
            if name=="codex":
                env["CODEX_NON_INTERACTIVE"]="1"
            run(shell,str(script),cwd=tmp,env=env)
    add_paths()


def brew_has(package):
    flags=["--cask"] if package in CASK else ["--formula"]
    return probe(["brew","list",*flags,"--versions",package])[0]


def mac_packages(need,repair=False):
    packages=list(dict.fromkeys(BREW[n] for n in need if n in BREW))
    if not packages:
        return
    if not shutil.which("brew"):
        run("/bin/bash","-euc",'source "$1"; hybrid_brew',"hybrid",str(BOOT))
        add_paths()
    for package in packages:
        flags=["--cask"] if package in CASK else ["--formula"]
        installed=brew_has(package)
        op=("reinstall" if repair else "upgrade") if installed else "install"
        run("brew",op,*flags,package)
    add_paths()


def repair_runtime():
    release=deploy.CURRENT.resolve()
    if (release.parent!=deploy.RELEASES or deploy.version(release)!=release.name
            or (release/"requirements.txt").read_bytes()!=(deploy.SOURCE/"requirements.txt").read_bytes()):
        raise ValueError("Bản cài không khớp. Cần cập nhật HybridAI trước.")
    # Existing releases may share a venv. Replace only this release's link.
    target=release/"env"
    if target.exists() and not target.is_symlink():
        # Linux uses a per-release venv. Preserve it for recovery.
        if not target.is_dir():
            raise ValueError("Sai đường dẫn môi trường riêng.")
    new=Path(tempfile.mkdtemp(prefix="venv-repair-",dir=deploy.BASE))
    py=new/"bin/python3"
    try:
        run(sys.executable,"-m","venv",str(new))
        run(str(py),"-m","pip","install","--only-binary=:all:","-r",str(release/"requirements.txt"))
        if not runtime_ok(py):
            raise ValueError("Môi trường mới không đạt kiểm tra.")
        with tempfile.TemporaryDirectory(dir=release) as tmp:
            link=Path(tmp)/"env"
            link.symlink_to(new,target_is_directory=True)
            backup=None
            if target.is_dir() and not target.is_symlink():
                backup=deploy.BASE/("previous-"+new.name)
                target.rename(backup)
            try:
                os.replace(link,target)
            except BaseException:
                if backup:
                    backup.rename(target)
                raise
    except BaseException:
        if target.resolve()!=new:
            shutil.rmtree(new)
        raise


class Relogin(ValueError):
    pass


def engine(host,ask):
    if not local_engine():
        raise ValueError("Chọn Docker context cục bộ dùng Unix socket.")
    if check("engine").ok:
        return
    if host.mac:
        if not ask("Mở Docker Desktop và đợi khởi động?"):
            raise ValueError("Cần Docker Desktop đang chạy.")
        run("open","-a","Docker")
    else:
        if not probe(["systemctl","is-active","--quiet","docker"])[0]:
            if not ask("Khởi động Docker Engine bằng sudo systemctl start docker?"):
                raise ValueError("Cần khởi động Docker.")
            run("sudo","systemctl","start","docker")
        sock=Path("/var/run/docker.sock")
        if sock.is_socket() and not os.access(sock,os.R_OK|os.W_OK):
            if not probe(["getent","group","docker"])[0]:
                raise ValueError("Tài khoản chưa có quyền dùng Docker socket.")
            if "docker" not in probe(["id","-nG",str(os.getuid())])[1].split():
                print("Nhóm docker có quyền tương đương root trên máy này.")
                if not sys.stdin.isatty() or input("Gõ DOCKER để thêm tài khoản hiện tại vào nhóm · ")!="DOCKER":
                    raise ValueError("Chưa cấp quyền Docker.")
                run("sudo","usermod","-aG","docker",probe(["id","-un"])[1])
            raise Relogin("Đăng nhập lại Linux để nhận quyền Docker rồi chọn Tiếp tục.")
    for _ in range(60 if host.mac else 12):
        if check("engine").ok:
            return
        time.sleep(2)
    raise ValueError("Docker chưa sẵn sàng. Kiểm tra quyền tài khoản và Docker context.")


def local_ollama(ask):
    if probe(["env","OLLAMA_HOST=127.0.0.1:11434","ollama","list"])[0]:
        return
    if not ask("Khởi động dịch vụ Ollama cục bộ?"):
        raise ValueError("Ollama chưa chạy.")
    if detect().mac:
        if Path("/Applications/Ollama.app").exists():
            run("open","-a","Ollama")
        else:
            run("brew","services","start","ollama")
    else:
        run("sudo","systemctl","start","ollama")
    for _ in range(15):
        if probe(["env","OLLAMA_HOST=127.0.0.1:11434","ollama","list"])[0]:
            return
        time.sleep(1)
    raise ValueError("Chưa kết nối được Ollama cục bộ.")


def ensure(names,ask,*,repair=False,upgrade=False):
    host=detect()
    add_paths()
    names=list(dict.fromkeys(names))
    missing=inspect(host,names)
    need=list(missing)
    if upgrade:
        managed=BREW if host.mac else set(APT)|set(NATIVE)|{"docker","compose","tailscale"}
        for n in names:
            if n not in managed or n in need:
                continue
            if host.mac and not brew_has(BREW[n]):
                print("Bỏ qua nâng cấp công cụ ngoài Homebrew ·",n)
                continue
            need.append(n)
    if not need:
        return
    if os.getuid()==0:
        raise ValueError("Dùng tài khoản thường để cài đặt.")
    packages=[n for n in need if n not in ("engine","runtime")]
    if packages or "runtime" in need:
        print("\nKế hoạch cài đặt và sửa lỗi")
        if host.mac:
            if packages and not shutil.which("brew"):
                print("• Homebrew từ github.com/Homebrew/install")
            for name in packages:
                if name not in BREW:
                    raise ValueError("Cần công cụ hệ thống macOS · "+name)
            if packages:
                print("• Homebrew ·",", ".join(dict.fromkeys(BREW[n] for n in packages)))
        else:
            prerequisites=linux_prerequisites(packages)
            if prerequisites:
                print("• apt với sudo ·",", ".join(prerequisites))
            if {"docker","compose"}&set(packages):
                print("• Cài Docker qua sudo apt từ kho hệ điều hành hoặc thêm kho download.docker.com. Dịch vụ có thể tự khởi động.")
            if "tailscale" in packages:
                print("• Thêm kho pkgs.tailscale.com và bật Tailscale bằng sudo.")
            for n in packages:
                if n in NATIVE:
                    print("• Tải và chạy",NATIVE[n][1], "· Ollama có thể dùng sudo và cài dịch vụ" if n=="ollama" else "")
        if "runtime" in need:
            print("• Tạo lại môi trường Python riêng và cài PyYAML theo requirements.txt")
        if not ask("Thực hiện các thay đổi trên?"):
            raise ValueError("Đã dừng trước khi thay đổi phần mềm.")
        if packages:
            if host.mac:
                mac_packages(packages,repair)
            else:
                linux_packages(host,packages,repair)
        if "runtime" in need:
            repair_runtime()
    if "engine" in names:
        engine(host,ask)
    remaining=inspect(host,names)
    if remaining:
        raise ValueError("Chưa đạt kiểm tra · "+", ".join(remaining)+". Dùng deps --repair với cùng tùy chọn.")
    print("✓ Môi trường đã sẵn sàng.")


def confirm(prompt):
    if not sys.stdin.isatty():
        raise ValueError("Mở Terminal tương tác để xác nhận cài đặt.")
    return input(prompt+" [y/N] ").strip().lower()=="y"


def main(argv):
    parser=argparse.ArgumentParser(prog="hybrid-ai-setup.sh deps",description="Kiểm tra công cụ. Mặc định chỉ đọc.")
    parser.add_argument("--mode",choices=["demo","local","cloud","hybrid","hub","worker"],default=None)
    parser.add_argument("--ai",default="",help="codex,claude,ollama,gemini,deepseek")
    parser.add_argument("--vpn",choices=["ssh","tailscale","wireguard"],default="ssh")
    parser.add_argument("--code",action="store_true",help="Kiểm tra Docker cho sửa code")
    parser.add_argument("--tmux",action="store_true",help="Kiểm tra tmux trên worker")
    parser.add_argument("--docker-demo",action="store_true",help="Thử Hub bằng Docker cục bộ")
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--apply",action="store_true",help="Đề nghị cài phần thiếu")
    group.add_argument("--repair",action="store_true",help="Sửa công cụ lỗi và môi trường riêng")
    group.add_argument("--upgrade",action="store_true",help="Đề nghị nâng cấp các gói đã chọn")
    args=parser.parse_args(argv)
    host=detect()
    mode=args.mode or ("worker" if args.ai or args.code or args.tmux else "demo")
    if not host.mac and mode in ("local","hybrid"):
        parser.error("Trên Linux dùng cloud, hub, worker hoặc demo.")
    models=list(dict.fromkeys(s.strip() for s in args.ai.split(","))) if args.ai else []
    if not set(models)<=set(AI+API):
        parser.error("Tên AI không hợp lệ.")
    if (models or args.code or args.tmux) and (mode=="hub" or (mode=="cloud" and host.mac)):
        parser.error("Kiểm tra AI bằng --mode worker trên máy chạy worker.")
    if mode=="demo" and (models or args.code or args.tmux):
        parser.error("Demo không dùng AI thật hoặc sửa code. Dùng --docker-demo để kiểm tra Hub.")
    names=required(host,mode,models,args.code,args.vpn,args.docker_demo)
    if args.tmux:
        names.append("tmux")
    if deploy.CURRENT.is_dir() and mode!="hub":
        names.append("runtime")
    if set(models)&set(API):
        print("DeepSeek/Gemini dùng API key ở bước xác thực, không cần CLI.")
    add_paths()
    if not (args.apply or args.repair or args.upgrade):
        if inspect(host,names):
            raise SystemExit(2)
        return
    try:
        ensure(names,confirm,repair=args.repair,upgrade=args.upgrade)
    except Relogin as exc:
        print(exc)
        raise SystemExit(75)
    except EOFError:
        raise ValueError("Đã hủy.") from None
