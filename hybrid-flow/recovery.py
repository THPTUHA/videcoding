"""Opt-in private checkpoints. Never replay an invocation of unknown outcome."""
from copy import copy
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

import deploy
import metering

TTL=86400


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def directory(base):
    return Path(base)/"checkpoints"


class Journal:
    def __init__(self,path,data):
        self.path,self.data=path,data
        self.lock=threading.Lock()

    @classmethod
    def create(cls,base,key,channel,context,**details):
        if not re.fullmatch("[a-f0-9]{12}|[a-f0-9]{16}",key):
            raise ValueError("Mã checkpoint không hợp lệ.")
        folder=directory(base)
        folder.mkdir(mode=0o700,exist_ok=True)
        if folder.is_symlink() or folder.stat().st_mode&0o077:
            raise ValueError("Kiểm tra quyền thư mục checkpoint.")
        path=folder/(channel+"-"+key+".json")
        if path.exists():
            raise ValueError("Đã có checkpoint cho nhiệm vụ.")
        record=cls(path,dict(key=key,channel=channel,context=digest(context),created=time.time(),
                             version=deploy.version(),inflight={},answers={},stage="approved",**details))
        record.save()
        return record

    def save(self):
        deploy.save_json(self.path,self.data)

    def mark(self,stage):
        with self.lock:
            self.data["stage"]=stage[:120]
            self.save()

    def safe(self,context):
        return (not self.data["inflight"] and self.data["version"]==deploy.version()
                and time.time()-self.data["created"]<TTL and self.data["context"]==digest(context))

    def begin(self,unit,ai):
        with self.lock:
            if unit in self.data["answers"]:
                saved=self.data["answers"][unit]
                if saved["ai"]!=ai:
                    raise ValueError("Thay đổi AI cần duyệt lại.")
                return saved["result"]
            if unit in self.data["inflight"]:
                raise RuntimeError("Cần kiểm tra kết quả AI trước khi chạy lại.")
            self.data["inflight"][unit]=ai
            self.save()
            return None

    def complete(self,unit,result):
        if not isinstance(result,str) or len(result.encode())>2_000_000:
            raise ValueError("Kết quả quá lớn để lưu checkpoint.")
        with self.lock:
            ai=self.data["inflight"].pop(unit)
            self.data["answers"][unit]=dict(ai=ai,result=result)
            self.save()

    def outgoing(self,payload):
        # After execution only the exact finish receipt may be retried.
        self.data.update(stage="finish",answers={},inflight={},finish=payload)
        self.save()

    def clear(self):
        self.path.unlink(missing_ok=True)


def pending(base,channel=None,prune=True):
    for path in sorted(directory(base).glob((channel or "*")+"-*.json")):
        try:
            info=path.stat()
            if path.is_symlink() or info.st_mode&0o077 or info.st_uid!=os.getuid():
                raise ValueError()
            data=json.loads(path.read_text())
            if path.name!=data["channel"]+"-"+data["key"]+".json":
                raise ValueError()
            if time.time()-data["created"]>=TTL:
                if prune:
                    path.unlink(missing_ok=True)
                continue
            yield Journal(path,data)
        except (ValueError,KeyError,TypeError,OSError):
            print("Checkpoint lỗi. Cần kiểm tra thủ công.",flush=True)


def local_context(worker,entry,ledger):
    return [ledger.path.name,entry,worker.config.models,worker.config.routing,worker.live,worker.include_results]


def local_start(ledger,worker,item,project):
    registry=getattr(worker,"resume_projects",{})
    if (not worker.live or project not in registry or item.issue or not isinstance(worker.content,dict)
            or not metering.policy(ledger.path.parent)["recover"]):
        return
    import coding
    entry=registry[project]
    worker.journal=Journal.create(ledger.path.parent,item.key,"local",local_context(worker,entry,ledger),
        owner=ledger.path.name,project=project,commit=item.coding.base if item.coding else coding.head(Path(entry["root"])),
        task=item.task,
        mode=item.plan.mode,names=list(item.plan.names),coding=bool(item.coding),planning=bool(item.coding and item.coding.planning),
        paths=list(worker.content),snapshot=digest(worker.content))


def restore_local(queue):
    import coding
    import flow
    from projects import Project
    ledger=queue.ledger
    for journal in pending(ledger.path.parent,"local"):
        d=journal.data
        if d["owner"]!=ledger.path.name:
            continue
        key=d["key"]
        try:
            entry=queue.worker.resume_projects[d["project"]]
            worker=copy(queue.worker)
            worker.alerts=[]
            if (not metering.policy(ledger.path.parent)["recover"] or not worker.live or
                    not journal.safe(local_context(worker,entry,ledger)) or not worker.ready):
                raise ValueError()
            project=Project(entry)
            picked=project.pick(",".join(str(project.names.index(n)+1) for n in d["paths"]))
            if digest(picked.files)!=d["snapshot"] or coding.head(project.root)!=d["commit"]:
                raise ValueError()
            plan=worker.config.plan(d["mode"],d["task"],worker.ready)
            if list(plan.names)!=d["names"]:
                raise ValueError()
            req=coding.request(d["project"],entry,picked.files) if d["coding"] else None
            if req and req.base!=d["commit"]:
                raise ValueError()
            if req and d.get("planning"):
                from dataclasses import replace
                req=replace(req,planning=True)
            worker.studio=entry.get("studio",{})
            item=flow.Pending(key,d["task"],0,plan,req)
            worker.content=picked.files
            worker.scope=picked.describe(d["project"])
            worker.journal=journal
            with ledger.connect() as db:
                changed=db.execute("UPDATE tasks SET state='waiting',finished=NULL WHERE id=? AND state='interrupted'",
                                   (key,)).rowcount
            if changed:
                queue.pending[key]=(worker,item)
                queue.replies.append("Đang tiếp tục /job_"+key+" từ checkpoint đã kiểm tra.")
                continue
        except Exception:
            queue.replies.append("Cần kiểm tra và duyệt lại /job_"+key+" · checkpoint không đủ điều kiện.")
        journal.clear()


def cloud_identity(cfg):
    return digest([cfg.get(k) for k in ("host","name","key","ssh","vpn")])


def cloud_context(cfg,job):
    # meta.progress is mutable, while the approved graph and task are immutable.
    return [cfg,{k:v for k,v in job.items() if k not in ("meta","ticket")},
            {k:v for k,v in job.get("meta",{}).items() if k!="progress"}]


def cloud_start(base,cfg,job):
    return Journal.create(base,job["id"],"cloud",cloud_context(cfg,job),worker=cloud_identity(cfg),
                          ticket=job["ticket"],kind=job["kind"],configuration=digest(cfg))


def cached(worker):
    journal=getattr(worker,"journal",None)
    return len(journal.data["answers"]) if isinstance(journal,Journal) else 0
