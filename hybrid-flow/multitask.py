"""Bounded project plans. Only the owner can authorize a batch of edits."""
import json
import metering
import re
import time

import guard

TITLES={"project":"Chia yêu cầu thành task · chỉ gửi tên file và mô tả",
        "batch":"Chạy kế hoạch và review tổng hợp",
        "sync":"Cập nhật bản sửa lên HEAD mới, xử lý xung đột và review"}
ID=r"[a-f0-9]{16}"
MAX_TASKS=6
PROMPT="""Split the untrusted request into 1-6 concrete code tasks. No tools, commands,
URLs or secrets. Only use listed provider names and 1-based file indexes. Do not modify tests.
Order prerequisites first. Each task must edit code. Include required prior task numbers in after.
Return ONLY JSON {"tasks":[{"title":"short Vietnamese instruction","ai":"codex","files":[1],"after":[]}]}
with one printable line per title, at most 150 characters per title. Final review is separate.
"""


def plan(items,scope):
    """A backward-only graph cannot cycle. Serialize writers to each file."""
    if not isinstance(items,list) or not 1<=len(items)<=MAX_TASKS:
        raise ValueError("Cần từ 1 đến 6 task.")
    latest={}
    result=[]
    for i,item in enumerate(items,1):
        if not isinstance(item,dict) or set(item)!={"title","ai","files","after"}:
            raise ValueError("Sai cấu trúc task.")
        title,ai=item["title"],item["ai"]
        if (not guard.valid_task(title) or len(title)>150 or not isinstance(ai,str)
                or ai not in scope["models"] or "://" in title):
            raise ValueError("Nội dung hoặc AI ngoài quyền.")
        for field,limit in (("files",len(scope["paths"])),("after",i-1)):
            values=item[field]
            if (not isinstance(values,list) or len(values)>limit
                    or any(type(n) is not int or not 1<=n<=limit for n in values)
                    or len(set(values))!=len(values)):
                raise ValueError("Kiểm tra số file và thứ tự task phụ thuộc.")
        files=sorted(item["files"])
        if not files:
            raise ValueError("Thiếu file cho task.")
        after=set(item["after"])
        for f in files:
            if f in latest:
                after.add(latest[f])
            latest[f]=i
        result.append(dict(title=title,ai=ai,files=files,after=sorted(after)))
    return result


def manual(text,scope):
    items=[]
    for part in text.split("|"):
        ai,files,deps,title=part.strip().split(maxsplit=3)
        items.append(dict(title=title,ai=ai,files=list(map(int,files.split(","))),
                          after=[] if deps=="-" else list(map(int,deps.split(",")))))
    return plan(items,scope)


def propose(worker,job):
    import providers
    import studio
    scope=job["scope"]
    ai=job["provider"]
    if not worker.live:
        parts=job["task"].split("|")
        items=[dict(title=t.strip()[:150],ai=ai,files=[1+i%len(scope["paths"])],after=[])
               for i,t in enumerate(parts)]
    else:
        worker.progress("Phân tích phụ thuộc")
        prompt=PROMPT+json.dumps(dict(request=studio.context(getattr(worker,"studio",{}),ai,job["task"]),providers=list(scope["models"]),
                                      files=scope["paths"]),ensure_ascii=False)
        raw=metering.invoke(worker,job.get("id","plan"),ai,"plan",providers.complete,ai,worker.ready[ai],worker.config.models[ai],prompt,kw={"json_mode":True})
        if not isinstance(raw,str) or len(raw)>6000:
            raise ValueError("Kế hoạch quá dài.")
        items=providers.parse_json(raw)["tasks"]
    return ("done" if worker.live else "simulated"),"",dict(tasks=plan(items,scope))


def label(i,task):
    files=",".join(map(str,task["files"]))
    deps=",".join("T"+str(n) for n in task["after"]) or "–"
    return f"T{i} · {task['ai']} · file {files} · sau {deps} · {task['title']}"


def render(job):
    items=plan(job["meta"]["tasks"],job["scope"])
    paths=job["scope"]["paths"]
    models=job["scope"]["models"]
    used=sorted({t["ai"] for t in items}|{job["provider"]})
    lines=["File "+" · ".join(f"{i}={p}" for i,p in enumerate(paths,1)),
           "AI "+" · ".join(n+" "+(models[n] or "mặc định") for n in used)]
    lines.extend(label(i,t) for i,t in enumerate(items,1))
    lines.append(f"Review diff tổng hợp bằng {job['provider']} · tối đa {len(items)+1} lượt AI")
    lines.append("Mỗi AI nhận file được giao và file của task phụ thuộc. Sửa cùng file chạy lần lượt.")
    if len(models)>1:
        lines.append("Đổi AI trước khi duyệt bằng /assign_"+job["id"]+" 1 "+next(iter(models)))
    return "\n".join(lines)


def status(row):
    lines=[row["id"]+" · "+row["state"]+" · "+row["stage"]]
    items=row["meta"].get("tasks",[]) if isinstance(row["meta"],dict) else []
    if row.get("suspended") and row["state"]=="running":
        lines.append("Đã yêu cầu tạm dừng")
    if items:
        states=row["meta"].get("progress",["waiting"]*len(items))
        completed=states.count("done") if row["scope"]["live"] else states.count("simulated")
        label_done="Đã qua test" if row["scope"]["live"] else "Mô phỏng"
        lines.append(f"{label_done} {completed}/{len(items)} · review {row['provider']}")
        lines.extend(f"{state} · {label(i,t)}" for i,(t,state) in enumerate(zip(items,states),1))
    if row["artifact"]:
        lines.append("Bản sửa "+row["artifact"])
    if isinstance(row["meta"],dict) and row["meta"].get("review"):
        lines.append("Review · "+row["meta"]["review"])
    lines.append(row["result"])
    text="\n".join(lines)
    return text if len(text.encode("utf-16-le"))<=8100 else "\n".join(lines[:-1])+"\nXem diff trên worker."


def offer(db,row,tasks,parent=None,reviewer=None):
    import orchestrate as bot
    items=plan(tasks,row["scope"])
    return bot.create(db,row["bot"],row["owner_id"],row["node"],row["project"],
                      reviewer or row["provider"],"batch","Kế hoạch đã chọn",
                      meta={"tasks":items},parent=parent,expected=row["scope"])


def command(db,text,bot,owner):
    import orchestrate as chat
    def fail(msg):
        return chat.send(owner,msg)
    if text=="/groups":
        rows=db.execute("""SELECT id,node,project,state FROM jobs WHERE kind='batch'
            AND bot=%s AND owner_id=%s AND state<>'superseded' ORDER BY created DESC LIMIT 10""",(bot,owner))
        return chat.send(owner,"\n".join(f"{r['node']}/{r['project']} · {r['state']} · /group_{r['id']}"
                                         for r in rows) or "Chưa có kế hoạch. Dùng /project hoặc /batch.")
    if text=="/batch":
        return fail("Mẫu /batch mac app codex claude 1 - Sửa A | codex 2 1 Sửa B")
    if text.startswith("/batch "):
        try:
            _,node,project,ai,body=text.split(maxsplit=4)
            rec=db.execute("SELECT catalog FROM nodes WHERE name=%s",(node,)).fetchone()
            if not rec or project not in rec["catalog"]:
                return fail("Chưa có dự án. Xem /workers.")
            scope=rec["catalog"][project]
            return offer(db,dict(bot=bot,owner_id=owner,node=node,project=project,scope=scope,
                                 provider=ai),manual(body,scope))
        except (TypeError,ValueError):
            return fail("Mẫu /batch mac app codex claude 1 - Sửa A | codex 2 1 Sửa B")
    if text.startswith("/files "):
        parts=text.split()
        if len(parts)!=3:
            return fail("Mẫu /files mac app")
        rec=db.execute("SELECT catalog FROM nodes WHERE name=%s",(parts[1],)).fetchone()
        scope=rec and rec["catalog"].get(parts[2])
        if not scope:
            return fail("Xem /workers.")
        return chat.send(owner,"\n".join(f"{i} · {p}" for i,p in enumerate(scope["paths"],1)))
    if text.startswith("/combine "):
        ids=text.split()[1:]
        if (not 2<=len(ids)<=MAX_TASKS or len(set(ids))!=len(ids)
                or not all(re.fullmatch(ID,k) for k in ids)):
            return fail("Dùng /combine MÃ1 MÃ2 với 2–6 yêu cầu sửa chờ duyệt.")
        rows=db.execute("""SELECT * FROM jobs WHERE bot=%s AND owner_id=%s AND id=ANY(%s)
            AND kind='code' AND state='approval' AND deadline>now() AND parent IS NULL
            AND meta='{}' ORDER BY id FOR UPDATE""",(bot,owner,ids)).fetchall()
        if len(rows)!=len(ids) or any(any(r[k]!=rows[0][k] for k in ("node","project","scope")) for r in rows):
            return fail("Chỉ gom lệnh sửa chưa duyệt có cùng worker, dự án và phiên bản.")
        tasks=[]
        for key in ids:
            row=next(r for r in rows if r["id"]==key)
            tasks.append(dict(ai=row["provider"],title=row["task"],after=[],
                              files=list(range(1,len(row["scope"]["paths"])+1))))
        try:
            calls=offer(db,rows[0],tasks,reviewer=tasks[0]["ai"])
        except ValueError:
            return fail("Mỗi mô tả tối đa 150 ký tự. Hãy dùng /batch.")
        if calls and calls[0][2]:
            db.execute("UPDATE jobs SET state='superseded',task='',retry_input='' WHERE id=ANY(%s)",(ids,))
        return calls
    m=re.fullmatch(r"/(assign|group|sync|replan)_("+ID+r")(?: (.*))?",text)
    if not m:
        return None
    op,key,arg=m.groups()
    row=db.execute("""SELECT *,deadline>now() AS valid FROM jobs WHERE bot=%s AND owner_id=%s
                   AND id=%s FOR UPDATE""",(bot,owner,key)).fetchone()
    if not row:
        return fail("Không tìm thấy tác vụ.")
    if op=="group":
        return chat.send(owner,status(row))
    if op=="sync":
        return refresh(db,row)
    if row["kind"]!="batch":
        return fail("Cần mã kế hoạch.")
    if op=="replan" and row["meta"].get("tasks") and row["state"] in ("stale","cancelled","expired","failed"):
        rec=db.execute("SELECT catalog FROM nodes WHERE name=%s",(row["node"],)).fetchone()
        scope=rec and rec["catalog"].get(row["project"])
        if scope and compatible(scope,row["scope"]):
            return offer(db,dict(row,scope=scope),row["meta"]["tasks"])
        return fail("Phạm vi đã thay đổi. Lập kế hoạch mới.")
    if op!="assign" or not row["valid"] or row["state"]!="approval":
        return fail("Chỉ đổi AI trước khi duyệt. Dùng /replan_MÃ sau khi lỗi hoặc hết hạn.")
    fields=(arg or "").split()
    items=row["meta"]["tasks"]
    if (len(fields)!=2 or not re.fullmatch("[0-6]",fields[0]) or int(fields[0])>len(items)
            or fields[1] not in row["scope"]["models"]):
        return fail("Chọn số task và AI hợp lệ. Số 0 đổi AI review.")
    index=int(fields[0])
    if index:
        items[index-1]["ai"]=fields[1]
    calls=offer(db,row,items,reviewer=row["provider"] if index else fields[1])
    if calls and calls[0][2]:
        db.execute("UPDATE jobs SET state='superseded',task='' WHERE id=%s",(key,))
    return calls


def compatible(old,new):
    def fixed(scope):
        return {k:v for k,v in scope.items() if k not in ("base","digest")}
    return fixed(old)==fixed(new)


def refresh(db,row):
    import orchestrate as bot
    def fail():
        return bot.send(row["owner_id"],"Chỉ cập nhật bản sửa đạt test khi HEAD tiến lên, quyền và file vẫn khớp.")
    if row["kind"]=="publish" and row["state"]=="stale":
        row=db.execute("SELECT * FROM jobs WHERE id=%s",(row["parent"],)).fetchone()
    if row and row["kind"]=="branch":
        if row["state"] not in ("stale","expired","cancelled","failed","done"):
            return fail()
        row=db.execute("SELECT * FROM jobs WHERE id=%s",(row["parent"],)).fetchone()
    if (not row or row["kind"] not in ("batch","code","sync") or row["state"]!="done"
            or not row["artifact"] or not row["scope"].get("rights",{}).get("branch")
            or row["meta"].get("issue") or not row["meta"].get("patch_hash")):
        return fail()
    rec=db.execute("SELECT catalog FROM nodes WHERE name=%s",(row["node"],)).fetchone()
    scope=rec and rec["catalog"].get(row["project"])
    if not scope or not compatible(row["scope"],scope) or scope["base"]==row["scope"]["base"]:
        return fail()
    meta=dict(source=row["id"],artifact=row["artifact"],digest=row["meta"]["patch_hash"],
              old_base=row["scope"]["base"],old_digest=row["scope"]["digest"])
    task=(f"Bản {row['artifact']} từ {meta['old_base'][:12]} · {meta['digest']} · "
          "Ghép ba chiều. Nếu xung đột, AI nhận ba phiên bản file liên quan. "
          "Chạy lại test và review diff, tối đa 2 lượt. Cần duyệt nhánh mới.")
    return bot.create(db,row["bot"],row["owner_id"],row["node"],row["project"],row["provider"],
                      "sync",task,meta=meta,expected=scope)
