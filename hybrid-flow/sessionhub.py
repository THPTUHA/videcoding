"""Cloud-side tmux control. The Hub stores a bounded state log and no terminal data."""
import json
import time

import guard
import sessions

SCHEMA="ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cli_sessions jsonb NOT NULL DEFAULT '{}';"


def allowed(job):
    if not job["scope"]["live"] or not job["scope"]["code"]:
        return {}
    key=job["id"]
    if job["kind"]=="code":
        data=job["scope"].get("studio",{})
        roles=data.get("roles")
        if roles:
            out={}
            for i in range(data["rounds"]+1):
                out[key+"_"+str(2*i)]=roles["fixer" if i else "coder"]
                if roles.get("backup"):
                    out[key+"_"+str(2*i+1)]=roles["backup"]
            return out
        return {key:job["provider"]}
    if job["kind"]=="sync":
        return {key+"_7":job["provider"],key+"_0":job["provider"]}
    if job["kind"]=="batch":
        out={key+"_"+str(i):task["ai"] for i,task in enumerate(job["meta"]["tasks"],1)}
        out[key+"_0"]=job["provider"]
        return out
    return {}


def save(db,job):
    db.execute("UPDATE jobs SET cli_sessions=%s WHERE id=%s",(json.dumps(job["cli_sessions"]),job["id"]))


def pulse(db,data,where,args):
    job=db.execute("SELECT * FROM jobs"+where+" AND state='running' FOR UPDATE",args).fetchone()
    key,ai,state=data["session"],data["ai"],data["state"]
    if (not job or ai not in ("codex","claude") or allowed(job).get(key)!=ai
            or state not in sessions.LABEL or state=="lost"):
        return {"ok":False}
    rows=job["cli_sessions"]
    if state=="starting" and key not in rows:
        rows[key]=dict(ai=ai,action="run")
    elif key not in rows or rows[key]["state"] not in sessions.ACTIVE or state=="starting":
        return {"ok":False}
    row=rows[key]
    row["seen"]=int(time.time())
    action=sessions.update(row,state,job["suspended"])
    save(db,job)
    return {"ok":True,"action":action}


def command(db,text,bot,owner):
    if text=="/sessions":
        jobs=db.execute("""SELECT node,cli_sessions FROM jobs WHERE bot=%s AND owner_id=%s
                AND state='running' AND deadline>now() ORDER BY created DESC""",(bot,owner))
        lines=[job["node"]+" · "+sessions.describe(key,row) for job in jobs
               for key,row in job["cli_sessions"].items()
               if row["state"] in sessions.ACTIVE and time.time()-row["seen"]<35]
        return "\n".join(lines)[:3600] or "Không có phiên tmux đang chạy."
    match=sessions.COMMAND.fullmatch(text)
    if not match:
        return None
    op,key=match.groups()
    job=db.execute("""SELECT *,deadline>now() AS valid FROM jobs WHERE id=%s AND bot=%s
            AND owner_id=%s FOR UPDATE""",(key.split("_")[0],bot,owner)).fetchone()
    if not job or key not in job["cli_sessions"]:
        return "Không tìm thấy phiên tmux."
    row=job["cli_sessions"][key]
    if row["state"] in sessions.ACTIVE and (job["state"]!="running" or not job["valid"]
                                           or time.time()-row["seen"]>=35):
        sessions.transition(row,"lost")
    if op not in sessions.ACTIONS:
        return sessions.describe(key,row,op=="logs")
    if row["state"] not in sessions.ACTIVE or row["action"]=="stop":
        return "Phiên đã đóng hoặc không còn kết nối."
    result=sessions.control(row,op)
    save(db,job)
    guard.record(db,"owner:"+str(owner),"tmux."+op+"."+key,job["node"])
    if op=="resume" and job["suspended"]:
        return result+" Nhóm vẫn tạm dừng. Dùng /resume_"+job["id"]
    return result
