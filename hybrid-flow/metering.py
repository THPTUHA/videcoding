"""Atomic per-worker reservations, provider telemetry and bounded run policy."""
from contextvars import ContextVar
from datetime import date
import fcntl
import json
import re
import time

import deploy

AI=("codex","claude","deepseek","gemini","ollama")
DEFAULTS=dict(review=180,plan=180,code=600,test=90,pause=900,monthly=0,task=0,
              day_vnd=0,month_vnd=0,task_vnd=0,rates={},recover=False,docker=False,vpn=False)
BOUNDS=dict(review=(30,3600),plan=(30,3600),code=(30,3600),test=(30,900),pause=(0,3600),
            monthly=(0,100000),task=(0,100),day_vnd=(0,10**12),month_vnd=(0,10**12),task_vnd=(0,10**12))
CURRENT=ContextVar("meter",default=None)


class BudgetError(ValueError):
    """A reservation was refused before any provider contact."""


NOTICES={"blocked":"Đã chặn một lượt AI. Kiểm tra hạn mức và dự toán trên worker.",
         "cooldown":"AI tạm ngừng. Kiểm tra hạn mức và xác thực trên worker.",
         **{str(n):f"Ngân sách đã đạt {n}%" for n in (80,90,100)}}


def notice(alerts):
    if any(x.startswith(("Chưa có dự toán","Đã hết lượt","Vượt ngân sách")) for x in alerts):
        return "blocked"
    if any(not x.startswith("Ngân sách ") for x in alerts):
        return "cooldown"
    return next((str(n) for n in (100,90,80) if any(x.endswith(str(n)+"%") for x in alerts)),"")


def validate(data):
    if not isinstance(data,dict) or data.keys()-DEFAULTS.keys():
        raise ValueError("Sai cấu hình vận hành.")
    cfg={**DEFAULTS,**data}
    for k,(lo,hi) in BOUNDS.items():
        if type(cfg[k]) is not int or not lo<=cfg[k]<=hi:
            raise ValueError(f"{k} cần số nguyên từ {lo} đến {hi}.")
    for k in ("recover","docker","vpn"):
        if type(cfg[k]) is not bool:
            raise ValueError("Cần bật hoặc tắt "+k)
    rates=cfg["rates"]
    if not isinstance(rates,dict) or any(k not in AI or type(v) is not int or not 0<=v<=10**10
                                         for k,v in rates.items()):
        raise ValueError("Dự toán AI không hợp lệ.")
    if any(cfg[k] for k in ("day_vnd","month_vnd","task_vnd")) and not rates:
        raise ValueError("Cần đặt dự toán VND/lượt trước khi bật ngân sách tiền.")
    cfg["rates"]=dict(rates)
    return cfg


def policy(base=None):
    path=(base or deploy.BASE)/"ops.json"
    return validate(json.loads(path.read_text()) if path.exists() else {})


def timeout(default="review"):
    entry=CURRENT.get()
    return entry.get("policy",DEFAULTS)[entry["kind"]] if entry else DEFAULTS[default]


def usage(path):
    today=date.today().isoformat()
    data=json.loads(path.read_text()) if path.exists() else {}
    if data.get("date","")[:7]!=today[:7]:
        data={}
    if data.get("date")!=today:
        data.update(date=today,calls=0,day_vnd=0)
    data.setdefault("month_calls",data["calls"])
    data.setdefault("day_vnd",0)
    data.setdefault("month_vnd",0)
    for key in ("providers","projects","tasks","cooldown"):
        data.setdefault(key,{})
    return data


def limits(data,cfg,daily,key=None):
    pairs=[("ngày",data["calls"],daily,1),("tháng",data["month_calls"],cfg["monthly"],1),
           ("VND/ngày",data["day_vnd"],cfg["day_vnd"],0),
           ("VND/tháng",data["month_vnd"],cfg["month_vnd"],0)]
    if key:
        t=data["tasks"].get(key,{})
        pairs.extend([("task",t.get("calls",0),cfg["task"],1),("VND/task",t.get("vnd",0),cfg["task_vnd"],0)])
    return [p for p in pairs if p[2]]


def percent(data,cfg,daily):
    return min(100,max(v*100//cap for _,v,cap,_ in limits(data,cfg,daily)))


def bins(data,entry):
    for key,name in (("providers","ai"),("projects","project"),("tasks","key")):
        yield data[key].setdefault(entry[name],dict(calls=0,vnd=0,tokens=0,measured=0,errors=0))


def reserve(path,daily,keep=0):
    entry=CURRENT.get()
    cfg=policy(path.parent)
    current=entry or dict(ai="unknown",project="other",key="manual")
    ai=current["ai"]
    data=usage(path)
    if data["cooldown"].get(ai,{}).get("until",0)>time.time():
        raise BudgetError("AI tạm ngừng do hạn mức hoặc lỗi xác thực · "+ai)
    cost=cfg["rates"].get(ai)
    if cost is None and any(cfg[k] for k in ("day_vnd","month_vnd","task_vnd")):
        raise BudgetError("Chưa có dự toán VND/lượt cho "+ai)
    cost=cost or 0
    messages=[]
    for label,used,cap,count in limits(data,cfg,daily,current["key"]):
        amount=1 if count else cost
        if used+amount*(1+keep)>cap:
            if label=="ngày":
                raise BudgetError("Đã hết lượt hôm nay.")
            raise BudgetError("Vượt ngân sách "+label)
        levels=[x for x in (80,90,100) if used*100<x*cap<=(used+amount)*100]
        if levels:
            messages.append(f"Ngân sách {label} đã đạt {max(levels)}%")
    for row in bins(data,current):
        row["calls"]+=1
        row["vnd"]+=cost
    data["calls"]+=1
    data["month_calls"]+=1
    data["day_vnd"]+=cost
    data["month_vnd"]+=cost
    deploy.save_json(path,data)
    if entry is not None:
        entry.update(path=path,date=data["date"],policy=cfg,alerts=messages)
    return max(0,daily-data["calls"])


def tokens(ai,response):
    entry=CURRENT.get()
    if entry is None or entry["ai"]!=ai or not isinstance(response,dict):
        return
    row=response.get("usageMetadata" if ai=="gemini" else "usage",{}) if ai!="ollama" else response
    if not isinstance(row,dict):
        return
    total=row.get("totalTokenCount" if ai=="gemini" else "total_tokens")
    keys={"gemini":("promptTokenCount","candidatesTokenCount"),
          "deepseek":("prompt_tokens","completion_tokens"),"ollama":("prompt_eval_count","eval_count")}
    valid=lambda v:type(v) is int and 0<=v<=10**10
    if not valid(total) and ai in keys and all(valid(row.get(k)) for k in keys[ai]):
        total=sum(row[k] for k in keys[ai])
    if valid(total):
        entry["tokens"]=total


def finish(entry,error):
    path=entry["path"]
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        data=json.loads(path.read_text())
        if data["date"][:7]!=entry["date"][:7]:
            return
        for row in bins(data,entry):
            if "tokens" in entry:
                row["tokens"]+=entry["tokens"]
                row["measured"]+=1
            if error:
                row["errors"]+=1
        reason={"HTTP 429":"giới hạn tần suất hoặc quota","HTTP 402":"hết số dư",
                "HTTP 401":"cần xác thực","HTTP 403":"thiếu quyền"}.get(str(error))
        if reason:
            ai=entry["ai"]
            data["cooldown"][ai]=dict(until=int(time.time())+(60 if str(error)=="HTTP 429" else 300),reason=reason)
            entry["alerts"].append(ai+" · "+reason)
        deploy.save_json(path,data)


def invoke(worker,key,ai,kind,fn,*args,unit="",project="",keep=0,kw=None):
    """One approved invocation. A saved response is never charged twice."""
    from recovery import Journal
    journal=getattr(worker,"journal",None)
    unit=unit or kind+"-"+ai
    if isinstance(journal,Journal):
        cached=journal.begin(unit,ai)
        if cached is not None:
            return cached
    project=project or getattr(worker,"scope","")
    project=project.partition(" · ")[0] if isinstance(project,str) else ""
    entry=dict(key=key,ai=ai,kind=kind,project=project if re.fullmatch("[a-z][a-z0-9_-]{0,30}",project) else "other")
    token=CURRENT.set(entry)
    error=None
    try:
        try:
            if keep:
                worker.charge(reserve=keep)
            else:
                worker.charge()
        except BudgetError as exc:
            worker.alerts.append(str(exc))
            raise
        result=fn(*args,**(kw or {}))
        if isinstance(journal,Journal):
            journal.complete(unit,result)
        return result
    except BaseException as exc:
        error=exc
        raise
    finally:
        CURRENT.reset(token)
        if "path" in entry:
            finish(entry,error)
            if entry["alerts"]:
                worker.alerts.extend(entry["alerts"])


def report(path,daily,key=None):
    data=usage(path)
    cfg=policy(path.parent)
    lines=["Tháng "+data["date"][:7]+" · dự toán trên worker",
           " · ".join(f"{label} {used}/{cap}" for label,used,cap,_ in limits(data,cfg,daily,key))]
    for bucket in ("providers","projects") if not key else ("tasks",):
        for name,row in sorted(data[bucket].items()):
            if key and key!=name:
                continue
            lines.append(f"{name} · {row['calls']} lượt · {row['errors']} lỗi · {row['vnd']} VND · "
                         f"{row['tokens']} token từ {row['measured']} lượt có số liệu")
    for name,item in data["cooldown"].items():
        if item["until"]>time.time():
            lines.append("Tạm dừng "+name+" · "+item["reason"])
    return "\n".join(lines)[:3200]
