"""Runtime policy and local diagnostics. No production contacts in status or demo."""
import argparse
import json
from pathlib import Path
import re
import tempfile

import deploy
import healthguard
import metering
import recovery


def daily():
    path=deploy.BASE/"daily-limit.json"
    return json.loads(path.read_text())["limit"] if path.exists() else 5


def show(cfg):
    print("Giới hạn giây · review",cfg["review"],"· lập kế hoạch",cfg["plan"],
          "· coding",cfg["code"],"· test",cfg["test"],"· tạm dừng thêm",cfg["pause"])
    print("Giới hạn lượt · ngày",daily(),"· tháng",cfg["monthly"] or "—","· task",cfg["task"] or "—")
    print("Ngân sách VND · ngày",cfg["day_vnd"] or "—","· tháng",cfg["month_vnd"] or "—",
          "· task",cfg["task_vnd"] or "—")
    print("Dự toán VND/lượt ·",", ".join(k+" "+str(v) for k,v in cfg["rates"].items()) or "chưa đặt")
    print(" · ".join(label+(" bật" if cfg[k] else " tắt")
          for k,label in (("recover","Checkpoint"),("docker","Tự mở Docker"),("vpn","Tự nối VPN"))))


def configure(ui):
    cfg=metering.policy()
    show(cfg)
    def value(k,title):
        lo,hi=metering.BOUNDS[k]
        while True:
            n=int(ui.ask(title+f" ({lo}–{hi})",str(cfg[k]),"[0-9]{1,13}"))
            if lo<=n<=hi:
                cfg[k]=n
                break
    if ui.yes("Đổi thời gian chờ?"):
        for k,title in (("review","Review"),("plan","Lập kế hoạch"),("code","Coding"),
                        ("test","Test Docker"),("pause","Số giây tạm dừng được cộng thêm")):
            value(k,title)
    if ui.yes("Đặt hạn mức và dự toán AI?"):
        print("0 tắt giới hạn tương ứng. Dự toán là giá quy ước mỗi lượt, không phải hóa đơn.")
        for k,label in (("monthly","Lượt mỗi tháng"),("task","Lượt mỗi task"),
                        ("day_vnd","VND/ngày"),("month_vnd","VND/tháng"),("task_vnd","VND/task")):
            value(k,label)
        print("Khi có giới hạn VND, AI chưa đặt giá sẽ bị chặn. Dùng 0 nếu đã bao phí.")
        for ai in metering.AI:
            rate=ui.ask("VND/lượt "+ai+" hoặc dấu - để bỏ",str(cfg["rates"].get(ai,"-")),r"-|[0-9]{1,10}")
            if rate=="-":
                cfg["rates"].pop(ai,None)
            else:
                cfg["rates"][ai]=int(rate)
    print("Checkpoint có thể lưu yêu cầu, câu trả lời AI và phiếu Cloud trên máy với quyền 0600.")
    cfg["recover"]=ui.yes("Tự tiếp tục việc đủ điều kiện sau khi worker khởi động lại?",cfg["recover"])
    cfg["docker"]=ui.yes("Tự mở lại Docker khi worker cần kiểm thử?",cfg["docker"])
    cfg["vpn"]=ui.yes("Tự nối lại Tailscale hoặc profile WireGuard HybridAI đã cấu hình?",cfg["vpn"])
    return metering.validate(cfg)


def save(cfg):
    deploy.BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
    cfg=metering.validate(cfg)
    deploy.save_json(deploy.BASE/"ops.json",cfg)
    show(cfg)


def status():
    show(metering.policy())
    for role in ("bot","node"):
        print(healthguard.status(deploy.BASE,role))
    for j in recovery.pending(deploy.BASE,prune=False):
        d=j.data
        state="chờ gửi kết quả" if "finish" in d else ("cần đối soát" if d["inflight"] else "đã lưu")
        print(d["channel"],d["key"],state,"·",len(d["answers"]),"lượt có kết quả")


def demo():
    from unittest.mock import patch
    import service
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        deploy.save_json(root/"ops.json",dict(task=2,rates={"deepseek":100},day_vnd=200,recover=True))
        key="b"*12
        with patch.object(service,"BUDGET",root/"usage.json"):
            worker=service.DailyWorker(None,{},None,True)
            worker.journal=recovery.Journal.create(root,key,"local","demo")
            def fixture():
                metering.tokens("deepseek",{"usage":{"total_tokens":42}})
                return "ok"
            def call(unit):
                return metering.invoke(worker,key,"deepseek","code",fixture,unit=unit,project="demo")
            call("T1")
            worker.journal=next(recovery.pending(root))
            call("T1")
            if metering.usage(service.BUDGET)["calls"]!=1:
                raise RuntimeError("Checkpoint tính lượt trùng.")
            print("✓ Tải checkpoint và dùng lại T1, chỉ tính một lượt.")
            call("T2")
            try:
                call("T3")
            except ValueError:
                print("✓ Chặn T3 khi hết ngân sách giả lập.")
            else:
                raise RuntimeError("Thiếu kiểm soát ngân sách.")
            print(metering.report(service.BUDGET,5))
            if [healthguard.permit(root,"demo") for _ in range(4)]!=[True,True,True,False]:
                raise RuntimeError("Thiếu giới hạn khởi động.")
            print("✓ Chặn vòng lặp khởi động. Chỉ dùng dữ liệu tạm, không gọi AI hay Telegram.")


def main(args):
    p=argparse.ArgumentParser(prog="hybrid-ai-setup.sh ops")
    sub=p.add_subparsers(dest="action")
    for name in ("status","demo","check"):
        sub.add_parser(name)
    sub.add_parser("budget").add_argument("key",nargs="?")
    change=sub.add_parser("set",description="Cấu hình trên máy hiện tại. Ngân sách là dự toán, 0 tắt giới hạn.")
    for k,(lo,hi) in metering.BOUNDS.items():
        change.add_argument("--"+k.replace("_","-"),type=int,help=f"{lo}..{hi}")
    change.add_argument("--rate",action="append",help="AI=VND mỗi lượt, dùng AI=- để xóa")
    change.add_argument("--recover",choices=("on","off"),help="Lưu checkpoint riêng trên máy và tiếp tục việc an toàn")
    for key in ("docker","vpn"):
        change.add_argument("--"+key,choices=("on","off"),help="Tự khởi động lại khi cần")
    a=p.parse_args(args)
    if a.action=="set":
        cfg=metering.policy()
        for k in metering.BOUNDS:
            if getattr(a,k) is not None:
                cfg[k]=getattr(a,k)
        for k in ("recover","docker","vpn"):
            if getattr(a,k):
                cfg[k]=getattr(a,k)=="on"
        for text in a.rate or ():
            name,_,rate=text.partition("=")
            if name not in metering.AI or not re.fullmatch(r"-|[0-9]{1,11}",rate):
                p.error("Dùng --rate AI=VND")
            if rate=="-":
                cfg["rates"].pop(name,None)
            else:
                cfg["rates"][name]=int(rate)
        save(cfg)
    elif a.action=="budget":
        print(metering.report(deploy.BASE/"usage.json",daily(),a.key))
    elif a.action=="demo":
        demo()
    elif a.action=="check":
        problems=[]
        if deploy.load_settings().get("owner"):
            problems.extend(healthguard.inspect("bot"))
        if (deploy.BASE/"node.json").is_file():
            problems.extend(healthguard.inspect("node"))
        status()
        if problems:
            raise ValueError(" · ".join(problems))
        print("Đã kiểm tra công cụ cho các dịch vụ đã cấu hình.")
    else:
        status()


if __name__=="__main__":
    import sys
    try:
        main(sys.argv[1:])
    except (OSError,ValueError,RuntimeError) as exc:
        sys.exit(str(exc))
