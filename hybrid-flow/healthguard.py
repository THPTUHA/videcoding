"""Bounded recovery inside managed services. Never enable a stopped service."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import deploy
import metering


def permit(base,name,maximum=3,window=600,spacing=0):
    path=base/("attempts-"+name+".json")
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        now=time.time()
        history=json.loads(path.read_text()) if path.exists() else []
        history=[t for t in history if now-window<t<=now]
        if len(history)>=maximum or (history and now-history[-1]<spacing):
            return False
        deploy.save_json(path,history+[now])
        return True


def reset(role):
    (deploy.BASE/("attempts-"+role+".json")).unlink(missing_ok=True)


def run_tool(*args):
    subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                   check=True,timeout=25)


def engine(base,repair):
    import dependencies
    if not dependencies.local_engine():
        return "Docker cần context cục bộ"
    if dependencies.check("engine").ok:
        return ""
    if not repair or not permit(base,"docker",spacing=90):
        return "Docker chưa hoạt động hoặc thiếu quyền"
    if sys.platform=="darwin":
        run_tool("/usr/bin/open","-a","Docker")
    else:
        run_tool("systemctl","--no-ask-password","start","docker")
    return "Đã yêu cầu khởi động Docker"


def network(base,net,repair):
    import vpn
    try:
        vpn.verify_peer(net)
        return ""
    except (ValueError,OSError,subprocess.SubprocessError):
        if not repair or not permit(base,"vpn",spacing=90):
            return "VPN cần kiểm tra"
    if net["mode"]=="wireguard":
        path=base/"wireguard/hybridai.conf"
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file() or (
                "AllowedIPs = "+net["ip"]+"/32") not in path.read_text().splitlines():
            return "Cần bật đúng tunnel WireGuard"
        vpn.start_profile(path,interactive=False)
    elif net["mode"] in ("tailscale","tailscale-ssh"):
        if vpn.ts_status().get("BackendState")!="Stopped":
            return "Cần kiểm tra đăng nhập Tailscale hoặc VPS"
        run_tool(vpn.cli_path(),"up")
    else:
        return "Chưa xác minh VPN"
    vpn.verify_peer(net)
    return ""


def config(role):
    if role=="node":
        cfg=json.loads((deploy.BASE/"node.json").read_text())
        specs=[s for s in cfg["shares"].values() if s.get("live")]
        models={k:v for spec in specs for k,v in spec["models"].items()}
        return models,any(s["code"] for s in specs),cfg.get("vpn")
    settings=deploy.load_settings()
    if not settings.get("live"):
        return {},False,None
    import providers
    return providers.Config(deploy.PROVIDERS,settings["allow"]).models,any(
        entry.get("coding") for entry in settings["projects"].values()),None


def inspect(role,repair=False):
    import providers
    cfg=metering.policy()
    models,code,net=config(role)
    warnings=[]
    if code:
        try:
            problem=engine(deploy.BASE,repair and cfg["docker"])
            if problem:
                warnings.append(problem)
        except (OSError,subprocess.SubprocessError,ValueError):
            warnings.append("Cần khởi động Docker thủ công")
    if net:
        try:
            problem=network(deploy.BASE,net,repair and cfg["vpn"])
            if problem:
                warnings.append(problem)
        except (OSError,subprocess.SubprocessError,ValueError,RuntimeError):
            warnings.append("VPN chưa xác minh được")
    for ai,model in models.items():
        try:
            if ai in ("codex","claude"):
                providers.check_cli(ai,model)
            elif ai=="ollama":
                providers.local_model(model)
            else:
                providers.api_key(ai)
        except Exception:
            warnings.append(ai+" · kiểm tra CLI, model hoặc đăng nhập")
    return warnings


def snapshot(base,role):
    path=base/("health-"+role+".json")
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def status(base,role):
    data=snapshot(base,role)
    if not data:
        return role+" · chưa có dữ liệu giám sát"
    elapsed=max(0,int(time.time()-data["time"]))
    return (role+f" · lần kiểm tra cách đây {elapsed}s · "+
            ("dữ liệu cũ · " if elapsed>240 else "")+(" | ".join(data["warnings"]) or "đạt"))


@contextmanager
def supervise(role,notify=None):
    base=deploy.BASE
    path=base/("health-"+role+".json")
    if not permit(base,role,maximum=4):
        deploy.save_json(path,dict(time=time.time(),warnings=["Đã chặn vòng lặp restart. Kiểm tra rồi bật lại."]))
        print("Dừng tự khởi động lại do lỗi lặp trong 10 phút.",flush=True)
        raise SystemExit(0)
    stop=threading.Event()
    def monitor():
        last=None
        while not stop.is_set():
            try:
                issues=inspect(role,True)
            except Exception:
                issues=["Không đọc được cấu hình giám sát"]
            try:
                deploy.save_json(path,dict(time=time.time(),warnings=issues))
                if issues!=last and (last or issues):
                    message=role+" · "+(" | ".join(issues) or "đã phục hồi")
                    print(message,flush=True)
                    if notify:
                        notify(message)
                last=issues
            except Exception:
                print("Chưa ghi được trạng thái giám sát.",flush=True)
            stop.wait(90)
    thread=threading.Thread(target=monitor,daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(2)
