"""One owner, one approval per effect. Worker output cannot choose an executable or repository."""
import hashlib
import json
from pathlib import Path
import re
import secrets
import tempfile
import time

import coding
import deploy
import guard
import sessions
import studio
import metering
import sessionhub
import multitask
import issues
import providers
import pulls

HELP=("/task yêu cầu · chọn máy, dự án và AI bằng nút\n"
      "/review mac app claude Kiểm tra lỗi\n/plan mac app codex Lập kế hoạch sửa\n"
      "/code mac app codex Sửa lỗi\n/workers · /queue · /job_MÃ\n"
      "/pause_MÃ · /resume_MÃ · /cancel_MÃ · /retry_MÃ\n"
      "/project mac app codex Yêu cầu lớn\n/files mac app · /batch · /combine\n"
      "/groups · /group_MÃ · /assign_MÃ · /replan_MÃ · /sync_MÃ\n"
      "/health · /budget · /audit · /stopall · /unlock CONFIRM\n"+sessions.HELP)
TITLE={"review":"Review","plan":"Lập kế hoạch","code":"Tạo diff và chạy test",
       "branch":"Tạo nhánh trên worker","publish":"Push và mở PR/MR nháp · có thể chạy CI"}
TITLE.update(multitask.TITLES)
IDS=r"[0-9a-f]{16}"


def permitted(scope,kind,mode):
    if not scope or mode not in scope["models"]:
        return False
    roles=scope.get("studio",{}).get("roles",{})
    if roles and kind in ("code","plan") and roles["coder" if kind=="code" else "planner"]!=mode:
        return False
    rights=guard.permissions(scope)
    if kind in ("branch","publish","sync"):
        return rights.get("branch" if kind=="sync" else kind,False)
    if kind in ("project","batch"):
        return scope["code"] and (not scope["live"] or rights.get("results",False))
    return kind=="review" or (scope["code"] and (kind=="code" or
           (kind=="plan" and (not scope["live"] or rights.get("results",False)))))


def send(owner,text,key=None,buttons=None):
    args=dict(chat_id=owner,text=text,link_preview_options={"is_disabled":True})
    if buttons:
        args["reply_markup"]={"inline_keyboard":[[dict(text=t,callback_data=v) for t,v in row] for row in buttons]}
    return [("sendMessage",args,key)]


def approval(job):
    scope=job["scope"]
    meta,key,provider=job["meta"],job["id"],job["provider"]
    yes,no="/approve_"+key,"/cancel_"+key
    text=(f"{'THẬT' if scope['live'] else 'MÔ PHỎNG'} · {job['node']}/{job['project']} · "
          f"{TITLE[job['kind']]} · {provider} {scope['models'][provider]}\n"
          f"HEAD {scope['base'][:12]} · #{scope['digest'][:12]}\n"+", ".join(scope["paths"])+"\n")
    if job["kind"]=="batch":
        text=text.rsplit("\n",2)[0]+"\n"+multitask.render(job)+"\n"
    if scope.get("studio") and job["kind"] not in ("branch","publish"):
        text+=studio.describe(scope["studio"],job["kind"])+"\n"
    if meta.get("issue"):
        text+=meta["issue"]["origin"]+" #"+str(meta["issue"]["number"])+"\n"
    if job["kind"] in ("code","review","plan","batch","sync") and scope.get("rights",{}).get("results"):
        text+="Gửi kết quả qua Hub và Telegram\n"
    if job["kind"] in ("branch","publish"):
        text+=f"hybrid-ai/{meta['artifact']} · diff {meta['digest']}\n"
        if job["kind"]=="publish":
            text+=f"{scope['rights']['origin']} → {meta['target']} · {meta['commit']}\n"
    text+=job["task"]+f"\nDuyệt trong 5 phút · {key}\n{yes}\n{no}"
    if len(text.encode("utf-16-le"))>8192:
        raise ValueError("Nội dung vượt giới hạn Telegram.")
    buttons=[[("Duyệt",yes),("Hủy",no)]]
    if job["kind"]=="batch" and len(scope["models"])>1:
        buttons.extend([[("Đổi AI T"+str(i),f"/change_{key}_{i}")] for i in range(1,len(meta["tasks"])+1)])
        buttons.append([("Đổi AI review",f"/change_{key}_0")])
    return send(job["owner_id"],text,key,buttons)


def create(db,bot,owner,node,project,provider,kind,task,*,meta=None,parent=None,expected=None):
    if guard.stopped(db,True):
        return send(owner,"Hệ thống đang dừng.")
    rec=db.execute("SELECT catalog FROM nodes WHERE name=%s AND expires>now()",(node,)).fetchone()
    scope=rec and rec["catalog"].get(project)
    valid=guard.clean(task,2150,True) if kind in ("branch","publish") else guard.valid_task(task)
    if (not valid or not permitted(scope,kind,provider) or (expected and expected!=scope)
            or (kind in ("branch","publish") and not parent)):
        return send(owner,"Tác vụ không hợp lệ, thiếu quyền hoặc phạm vi đã đổi. Xem /workers.")
    if db.execute("""SELECT count(*) AS n FROM jobs WHERE state IN
                  ('approval','paused','queued','leased','running')""").fetchone()["n"]>=30:
        return send(owner,"Hàng đợi đầy.")
    job=dict(id=secrets.token_hex(8),node=node,project=project,provider=provider,kind=kind,task=task,
             scope=scope,meta=meta or {},owner_id=owner)
    try:
        calls=approval(job)
    except ValueError:
        return send(owner,"Nội dung quá dài hoặc kế hoạch không hợp lệ. Kiểm tra trên worker.")
    row=db.execute("""INSERT INTO jobs(id,bot,owner_id,node,project,kind,provider,task,scope,meta,parent,retry_input)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (job["id"],bot,owner,node,project,kind,provider,task,json.dumps(scope),json.dumps(job["meta"]),parent,task if not meta and not parent else "")).fetchone()
    return calls if row else []


def choose(db,bot,owner,task,selected=None):
    if not guard.valid_task(task) or guard.stopped(db,True):
        return send(owner,"Tác vụ không hợp lệ hoặc đã tạm dừng.")
    options=[]
    for row in db.execute("SELECT name,catalog FROM nodes WHERE expires>now() ORDER BY name"):
        for project,scope in row["catalog"].items():
            pair=[row["name"],project]
            if selected is None:
                options.append(pair)
            elif pair==selected:
                for name in scope["models"]:
                    for kind in ("review","plan","code","project"):
                        if permitted(scope,kind,name):
                            options.append(pair+[name,kind])
    if not options:
        return send(owner,"Chưa có dự án khả dụng. Xem /workers.")
    key=secrets.token_hex(8)
    options=options[:40]
    db.execute("""INSERT INTO jobs(id,bot,owner_id,node,project,kind,provider,task,scope,meta,state)
        VALUES(%s,%s,%s,'','','menu','',%s,'{}',%s,'selecting')""",(key,bot,owner,task,json.dumps(options)))
    labels=[("/".join(v) if len(v)==2 else v[2]+" · "+TITLE[v[3]]) for v in options]
    return send(owner,("Chọn AI và thao tác" if selected else "Chọn worker và dự án")+"\n"+task,
                key,[[(v,f"/pick_{key}_{i}")] for i,v in enumerate(labels)])


def cancel_batch(db,row):
    db.execute("UPDATE jobs SET state='cancelled',task='',ticket=NULL WHERE id=%s",(row["id"],))
    return send(row["owner_id"],"Đã hủy kế hoạch. Lượt AI đang chạy có thể hoàn tất.")


def control(db,text,bot,owner,cb,msg):
    if cb:
        action=re.fullmatch(r"/(change|group|pause|resume|cancelrun)_("+IDS+r")(?:_([0-6]))?",text)
        if action:
            op,key,index=action.groups()
            row=db.execute("""SELECT * FROM jobs WHERE id=%s AND bot=%s AND owner_id=%s
                   AND message=%s AND kind='batch' FOR UPDATE""",(key,bot,owner,msg.get("message_id"))).fetchone()
            ack=[("answerCallbackQuery",dict(callback_query_id=cb["id"]),None)]
            if not row:
                return ack
            if op=="change":
                if row["state"]!="approval" or not index or int(index)>len(row["meta"]["tasks"]):
                    return ack
                modes=sorted(row["scope"]["models"])
                ai=row["meta"]["tasks"][int(index)-1]["ai"] if int(index) else row["provider"]
                new=modes[(modes.index(ai)+1)%len(modes)]
                return ack+multitask.command(db,f"/assign_{key} {index} {new}",bot,owner)
            if op=="cancelrun":
                op="cancel"
            if op=="cancel" and row["state"] in ("queued","paused","leased"):
                return ack+cancel_batch(db,row)
            return ack+(control(db,f"/{op}_{key}",bot,owner,None,{"date":time.time()}) or [])
        m=re.fullmatch(r"/pick_("+IDS+r")_(\d{1,2})",text)
        if not m:
            return None
        ack=[("answerCallbackQuery",dict(callback_query_id=cb["id"]),None)]
        row=db.execute("""SELECT * FROM jobs WHERE id=%s AND bot=%s AND owner_id=%s AND state='selecting'
               AND message=%s AND deadline>now() FOR UPDATE""",(m[1],bot,owner,msg.get("message_id"))).fetchone()
        if not row or int(m[2])>=len(row["meta"]):
            return ack
        value=row["meta"][int(m[2])]
        db.execute("UPDATE jobs SET state='selected',task='',meta='{}' WHERE id=%s",(m[1],))
        if len(value)==2:
            return ack+choose(db,bot,owner,row["task"],value)
        return ack+create(db,bot,owner,*value,row["task"])
    if text=="/audit":
        return send(owner,guard.audit_lines(db))
    if text=="/budget":
        rows=db.execute("SELECT name,metrics,seen>now()-interval '60 seconds' AS online FROM nodes ORDER BY name")
        return send(owner,"\n".join(r["name"]+(" · offline" if not r["online"] else "")+
            " · còn "+str(r["metrics"].get("quota","?"))+" lượt · ngân sách cao nhất "+
            str(r["metrics"].get("budget","?"))+"%" for r in rows)[:3000] or "Chưa có worker.")
    if text=="/health":
        import operations
        return send(owner,operations.summary(db))
    if abs(time.time()-msg.get("date",0))>300:
        return send(owner,"Lệnh đã cũ. Gửi lại trong chat riêng.")
    reply=sessionhub.command(db,text,bot,owner)
    if reply is not None:
        return send(owner,reply)
    if text in ("/stopall","/unlock CONFIRM"):
        stop=text=="/stopall"
        guard.emergency(db,"owner:"+str(owner),stop)
        return send(owner,"Đã khóa cấp việc. Kiểm tra tác vụ đang chạy trên worker." if stop else
                    "Đã mở lại. Các việc đã hủy không tự chạy lại.")
    calls=multitask.command(db,text,bot,owner)
    if calls is not None:
        return calls
    if text.startswith("/task "):
        return choose(db,bot,owner,text[6:].strip())
    m=re.fullmatch(r"/(pause|resume|retry|job|cancel)_("+IDS+")",text)
    if not m:
        return None
    op,key=m.groups()
    row=db.execute("""SELECT *,deadline>now() AS valid FROM jobs WHERE id=%s AND bot=%s
                    AND owner_id=%s FOR UPDATE""",(key,bot,owner)).fetchone()
    if not row:
        return send(owner,"Không tìm thấy tác vụ.")
    if op=="job":
        return send(owner,multitask.status(row))
    if row["kind"]=="batch" and row["state"]=="leased" and row["valid"] and op=="cancel":
        return cancel_batch(db,row)
    if row["kind"]=="batch" and row["state"]=="running" and row["valid"]:
        if op=="cancel":
            return cancel_batch(db,row)
        if op in ("pause","resume"):
            db.execute("UPDATE jobs SET suspended=%s WHERE id=%s",(op=="pause",key))
            guard.record(db,"owner:"+str(owner),op+"."+key,row["node"])
            return send(owner,"Dừng ở bước kiểm tra tiếp theo. Đồng hồ vẫn chạy." if op=="pause" else "Đã tiếp tục.")
    if op=="cancel":
        return None
    if op=="retry" and time.time()-row["created"].timestamp()<86400 and row["state"] in ("failed","stale","expired","cancelled") and row["retry_input"]:
        return create(db,bot,owner,row["node"],row["project"],row["provider"],row["kind"],row["retry_input"])
    if (row["valid"] and not guard.stopped(db,True) and
            (op,row["state"]) in (("pause","queued"),("resume","paused"))):
        db.execute("UPDATE jobs SET state=%s WHERE id=%s",("paused" if op=="pause" else "queued",key))
        return send(owner,"Đã tạm dừng." if op=="pause" else "Đã tiếp tục.")
    return send(owner,"Không thể chuyển trạng thái. Chỉ thử lại việc thông thường, cần duyệt lại.")


def watch_config(private):
    path=private/"watch.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def source(private,spec):
    origin=spec["origin"]
    name,repo=origin.split("/",1)
    if pulls.destination("https://"+origin)!=(name,repo) or not re.fullmatch(issues.LABEL,spec["label"]):
        raise ValueError("Sai nguồn.")
    return issues.Source(dict(host=name,repo=repo,label=spec["label"]),
                         lambda key:(private/key).read_text().strip())


def issue_payload(private,row):
    ref=row["meta"].get("issue")
    if not ref:
        return {}
    try:
        watch=watch_config(private)[row["node"]+"/"+row["project"]]
        expected=row["scope"].get("studio",{}).get("roles",{}).get("planner",row["provider"])
        if (watch["origin"]!=ref["origin"] or watch["label"]!=ref["label"]
                or watch["provider"]!=expected or row["scope"]["rights"]["origin"]!=ref["origin"]):
            raise ValueError()
        src=source(private,watch)
        item=issues.parse(src.request("GET","/"+str(ref["number"])),src,row["project"])
        if not item or item.digest!=ref["digest"] or not acceptable(item):
            raise ValueError()
        return {"title":item.title,"body":item.body} if row["kind"]=="plan" else {}
    except Exception:
        raise ValueError("Issue đã đổi hoặc không xác minh được.") from None


def acceptable(item):
    text=item.title+" "+item.body
    return not guard.unsafe(text) and not guard.INJECTION.search(" ".join(text.split()))


def scan(connect,private,bot,owner):
    failed=False
    for key,spec in watch_config(private).items():
        try:
            scan_source(connect,private,bot,owner,key,spec)
        except Exception as exc:
            print("Issue",type(exc).__name__,flush=True)
            failed=True
    if failed:
        raise RuntimeError("Một số nguồn issue chưa phản hồi.")


def scan_source(connect,private,bot,owner,key,spec):
    node,project=key.split("/")
    with connect() as db:
        record=db.execute("SELECT catalog FROM nodes WHERE name=%s AND expires>now()",(node,)).fetchone()
        scope=record and record["catalog"].get(project)
        if not scope or guard.stopped(db):
            return
        rights=scope.get("rights",{})
        if not rights.get("issues") or rights["origin"]!=spec["origin"] or spec["provider"] not in scope["models"]:
            return
    src=source(private,spec)
    for row in src.pages():
        issue=issues.parse(row,src,project)
        if not issue or not acceptable(issue):
            continue
        with connect() as db:
            guard.actor(db,"issue:"+spec["origin"].split("/")[0])
            if not db.execute("INSERT INTO inbox(digest) VALUES(%s) ON CONFLICT DO NOTHING RETURNING digest",
                              (issue.digest,)).fetchone():
                continue
            ref=dict(origin=spec["origin"],number=issue.number,label=spec["label"],digest=issue.digest)
            calls=create(db,bot,owner,node,project,spec["provider"],"plan",
                         "Phân tích issue · "+issue.title,meta={"issue":ref},expected=scope)
            if not calls or not calls[0][2]:
                db.rollback()
        break


def followup(db,row,payload):
    """Only the server determines the next permitted transition."""
    if row["kind"]=="project" and row["state"] in ("done","simulated"):
        try:
            calls=multitask.offer(db,row,payload.get("tasks"),parent=row["id"])
        except (KeyError,TypeError,ValueError):
            calls=[]
        if not calls or not calls[0][2]:
            db.execute("UPDATE jobs SET result=%s WHERE id=%s",
                       ("Không thể lập kế hoạch. Kiểm tra đầu ra, quyền hoặc hàng đợi.",row["id"]))
        return
    if row["state"]!="done":
        return
    rights=row["scope"].get("rights",{})
    result=payload.get("result","")
    meta=dict(row["meta"])
    kind=row["kind"]
    child=None
    if kind=="plan" and rights.get("results") and guard.valid_task(result):
        child="code"
    elif kind in ("code","batch","sync") and rights.get("branch") and result and row["artifact"]:
        diff=payload.get("diff_hash","")
        if hashlib.sha256(result.encode()).hexdigest()!=diff or not guard.clean(result,2150,True):
            return
        db.execute("UPDATE jobs SET meta=meta||%s::jsonb WHERE id=%s",
                   (json.dumps({"patch_hash":diff}),row["id"]))
        meta=dict(artifact=row["artifact"],digest=diff,**({"issue":meta["issue"]} if meta.get("issue") else {}))
        child="branch"
    elif kind=="branch" and rights.get("publish"):
        commit,target=payload.get("commit",""),payload.get("target","")
        if not re.fullmatch("[0-9a-f]{40,64}",commit) or not re.fullmatch(r"[\w./-]{1,200}",target):
            return
        meta.update(commit=commit,target=target)
        result="Đăng bản nháp của commit đã duyệt. Có thể kích hoạt CI."
        child="publish"
    if child:
        ai=row["provider"]
        if child=="code":
            ai=row["scope"].get("studio",{}).get("roles",{}).get("coder",ai)
        calls=create(db,row["bot"],row["owner_id"],row["node"],row["project"],ai,child,
               result,meta=meta,parent=row["id"],expected=row["scope"])
        if calls and not calls[0][2]:
            db.execute("UPDATE jobs SET result=%s WHERE id=%s",(calls[0][1]["text"],row["id"]))


def git_action(worker,job):
    meta=job["meta"]
    key=meta["artifact"]
    if not re.fullmatch(IDS,key):
        raise ValueError("Sai mã bản sửa.")
    folder=coding.JOBS/key
    scope=job["scope"]
    rights=guard.permissions(scope)
    registry=deploy.load_settings()["projects"]
    saved=json.loads((folder/"cloud.json").read_text())
    data=json.loads((folder/"job.json").read_text())
    patch=(folder/"change.patch").read_bytes()
    if (folder.is_symlink() or saved!=receipt(job,job["parent"],meta["digest"])
            or data["project"]!=job["project"] or data["base"]!=scope["base"]
            or data["paths"]!=scope["paths"] or data["digest"]!=meta["digest"]
            or hashlib.sha256(patch).hexdigest()!=meta["digest"] or guard.unsafe(patch.decode())):
        raise ValueError("Thông tin bản sửa đã đổi.")
    if job["kind"]=="branch":
        if patch!=job["task"].encode():
            raise ValueError("Diff không khớp.")
        worker.progress("Tạo nhánh riêng")
        result=coding.inspect_job(key,"approve",registry)
        extras=dict(result=result)
        if rights.get("publish"):
            try:
                plan,_=pulls.prepare(key,registry)
                if rights["origin"]==plan.host+"/"+plan.repo:
                    deploy.save_json(folder/"proposal.json",saved)
                    deploy.save_json(folder/"cloud.json",receipt(job,job["id"],plan.digest))
                    extras.update(commit=plan.commit,target=plan.target)
            except (OSError,ValueError):
                extras["result"]+=" Chưa đủ điều kiện đăng bản nháp."
        return "done",key,extras
    plan,_=pulls.prepare(key,registry)
    if (rights["origin"]!=plan.host+"/"+plan.repo or plan.commit!=meta["commit"]
            or plan.target!=meta["target"] or plan.digest!=meta["digest"]):
        raise ValueError("Đích đăng đã thay đổi.")
    forge=pulls.Forge(plan,guard.credential(plan.provider))
    with tempfile.TemporaryDirectory() as tmp:
        remote=pulls.Remote(plan,Path(tmp))
        worker.progress("Xác nhận đăng bản nháp")
        link=pulls.publish(plan,registry,forge,remote,progress=worker.progress)
    return "done",key,dict(result=link)


def receipt(job,parent,digest):
    return dict(parent=parent,scope=guard.fingerprint(job["scope"]),digest=digest,
                project=job["project"],provider=job["provider"])


def execute(worker,item,job,begin):
    kind=job["kind"]
    if kind=="project":
        return multitask.propose(worker,job)
    if kind in ("batch","sync"):
        import batchworker
        return batchworker.run(worker,item,job)
    if not worker.live:
        if kind in ("review","code"):
            worker.run(item)
        return "simulated","",{}
    if kind in ("branch","publish"):
        return git_action(worker,job)
    if kind=="plan":
        mode=job["provider"]
        body=begin.get("issue",{}).get("body","")
        prompt=issues.PROMPT+json.dumps(dict(title=studio.context(getattr(worker,"studio",{}),mode,job["task"]),body=body,files=job["scope"]["paths"]),
                                         ensure_ascii=False)
        worker.progress("Lập kế hoạch")
        raw=metering.invoke(worker,job.get("id","plan"),mode,"plan",providers.complete,mode,worker.ready[mode],worker.config.models[mode],prompt,kw={"json_mode":True})
        result=" · ".join(issues.task_text(raw).splitlines())
        if not guard.valid_task(result):
            raise ValueError("Kế hoạch không an toàn.")
        return "done","",dict(result=result)
    message=worker.run(item)
    state="failed" if worker.outcome=="cancelled" else worker.outcome
    key,extra="",{}
    rights=guard.permissions(job["scope"])
    if kind=="code" and getattr(worker,"job",None):
        key=worker.job.name
        if rights.get("results") and job["scope"].get("studio",{}).get("roles"):
            extra["summary"]=message.split("\nXem code diff")[0][:500]
        if rights.get("results") and state=="done":
            patch=(worker.job/"change.patch").read_bytes()
            result=patch.decode()
            if guard.clean(result,2150,True) and len(result.encode("utf-16-le"))<=5600:
                extra["result"]=result
                if rights.get("branch"):
                    digest=hashlib.sha256(patch).hexdigest()
                    deploy.save_json(worker.job/"cloud.json",receipt(job,job["id"],digest))
                    extra["diff_hash"]=digest
            else:
                extra["result"]="Diff quá dài hoặc có dữ liệu nhạy cảm. Kiểm tra trên worker."
    elif kind=="review" and rights.get("results") and worker.report_path:
        report=Path(worker.report_path).read_text()
        if guard.clean(report,100000,True):
            extra["result"]=report[:1500]+("…" if len(report)>1500 else "")
    return state,key,extra
