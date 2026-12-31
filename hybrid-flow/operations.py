"""Worker telemetry, incident transitions, scheduler checks and database maintenance."""
from datetime import date
import http.client
import json
import healthguard
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

import guard
import metering

FAILURES=set()


def validate_metrics(values):
    if not isinstance(values,dict) or not values.keys()<={"cpu","ram","disk","quota","budget","login","repair","limited"}:
        raise ValueError("Sai chỉ số.")
    if any(type(v) not in (float,int) or not 0<=v<=100 for v in values.values()):
        raise ValueError("Giá trị ngoài giới hạn.")
    return values


def sample(path):
    total,used,_=shutil.disk_usage(path)
    m=dict(disk=round(100*used/total,1))
    try:
        if sys.platform=="darwin":
            output=subprocess.check_output(["/usr/bin/vm_stat"],text=True,timeout=4)
            pages={k:int(v.strip(". ")) for k,v in re.findall(r"^(Pages [^:]+):\s+(\d+)",output,re.M)}
            total=sum(pages[k] for k in ("Pages free","Pages active","Pages inactive","Pages wired down",
                                          "Pages occupied by compressor","Pages speculative"))
            m["ram"]=round(100*(1-(pages["Pages free"]+pages["Pages inactive"])/total),1)
            out=subprocess.check_output(["/usr/bin/top","-l","2","-n","0","-s","1"],text=True,timeout=5)
            m["cpu"]=round(100-float(re.findall(r"([\d.]+)% idle",out)[-1]),1)
        else:
            info=dict(re.findall(r"^(\w+):\s+(\d+)",Path("/proc/meminfo").read_text(),re.M))
            m["ram"]=round(100*(1-int(info["MemAvailable"])/int(info["MemTotal"])),1)
            def cpu():
                fields=list(map(int,Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
                return sum(fields),fields[3]+fields[4]
            t,i=cpu()
            time.sleep(.3)
            total,idle=cpu()
            m["cpu"]=round(100*(1-(idle-i)/max(1,total-t)),1)
    except (KeyError,IndexError,ValueError,OSError,subprocess.SubprocessError,ZeroDivisionError):
        pass
    return validate_metrics(m)


def heartbeat(client,stop):
    import service
    while not stop.is_set():
        try:
            metrics=sample(service.BUDGET.parent)
            usage=json.loads(service.BUDGET.read_text()) if service.BUDGET.exists() else {}
            used=usage["calls"] if usage.get("date")==date.today().isoformat() else 0
            metrics["quota"]=max(0,service.daily_limit()-used)
            data=metering.usage(service.BUDGET)
            metrics["budget"]=metering.percent(data,metering.policy(service.BUDGET.parent),service.daily_limit())
            warnings=healthguard.snapshot(service.BUDGET.parent,"node").get("warnings",[])
            metrics["repair"]=int(bool(warnings))
            metrics["login"]=int(any("đăng nhập" in w for w in warnings))
            metrics["limited"]=int(any(item["until"]>time.time() for item in data["cooldown"].values()))
            client.call("heartbeat",metrics=metrics)
        except Exception as exc:
            print("Heartbeat",type(exc).__name__,flush=True)
        stop.wait(15)


def summary(db):
    lines=["HybridAI · "+("ĐÃ KHÓA" if guard.stopped(db) else "hoạt động")]
    rows=db.execute("""SELECT name,metrics,seen>now()-interval '60 seconds' AS online,
                        floor(extract(epoch from expires-now())/86400)::int AS days FROM nodes ORDER BY name""")
    for row in rows:
        lines.append(row["name"]+(" online" if row["online"] else " offline")+f" · khóa còn {row['days']} ngày · "+
                     " ".join(f"{k}={v}"+("%" if k in ("budget","cpu","ram","disk") else "") for k,v in row["metrics"].items()))
    rows=db.execute("""SELECT state,count(*) AS n FROM jobs WHERE created>now()-interval '24 hours'
                        AND kind<>'menu' GROUP BY state ORDER BY state""")
    lines.append("24h · "+", ".join(r["state"]+" "+str(r["n"]) for r in rows))
    lines.extend("⚠ "+r["name"] for r in db.execute("SELECT name FROM alarms WHERE active ORDER BY name"))
    return "\n".join(lines)[:3000]


def conditions(db,host,last_ok):
    alerts=set(FAILURES)
    if time.time()-last_ok>30*3600:
        alerts.add("Thiếu backup đã kiểm chứng trong 30h")
    def check(name,metrics):
        for key,limit in (("cpu",95),("ram",90),("disk",85)):
            if metrics.get(key,0)>=limit:
                alerts.add(name+" · "+key+" cao")
        threshold=next((x for x in (100,90,80) if metrics.get("budget",0)>=x),None)
        if threshold:
            alerts.add(name+f" · ngân sách đạt {threshold}%")
        if metrics.get("login"):
            alerts.add(name+" · kiểm tra xác thực AI")
        if metrics.get("limited"):
            alerts.add(name+" · AI đang bị giới hạn hoặc thiếu quyền")
        if metrics.get("repair"):
            alerts.add(name+" · kiểm tra dịch vụ trên worker")
        if metrics.get("quota",1)<=0:
            alerts.add(name+" · hết lượt AI")
    check("Hub",host)
    for row in db.execute("""SELECT name,metrics,seen<now()-interval '60 seconds' AS offline,
                            expires<now()+interval '7 days' AS renew FROM nodes"""):
        if row["offline"] is not False:
            alerts.add(row["name"]+" · offline")
        else:
            check(row["name"],row["metrics"])
        if row["renew"]:
            alerts.add(row["name"]+" · cần đổi khóa")
    for r in db.execute("""SELECT DISTINCT node FROM jobs WHERE
                 (state='running' AND updated<now()-interval '10 minutes')
                 OR (state='uncertain' AND updated>now()-interval '24 hours')
                 OR (state='queued' AND updated<now()-interval '30 minutes')"""):
        alerts.add(r["node"]+" · tác vụ chậm hoặc chưa rõ kết quả")
    for r in db.execute("""SELECT node,provider FROM jobs WHERE state='failed' AND kind IN ('code','plan','review','project','batch','sync')
            AND updated>now()-interval '15 minutes' GROUP BY node,provider HAVING count(*)>=2"""):
        alerts.add(r["node"]+" · kiểm tra API hoặc tác vụ "+r["provider"])
    return alerts


def transitions(db,alerts,notify):
    active={r["name"] for r in db.execute("SELECT name FROM alarms WHERE active")}
    for name in sorted(alerts^active):
        on=name in alerts
        if notify:
            notify(("⚠ " if on else "Đã hết cảnh báo · ")+name)
        db.execute("""INSERT INTO alarms VALUES(%s,%s,now()) ON CONFLICT(name)
                   DO UPDATE SET active=excluded.active,stamp=now()""",(name,on))
    if notify and db.execute("""INSERT INTO alarms VALUES('daily',false,now()) ON CONFLICT(name)
                DO UPDATE SET stamp=now() WHERE alarms.stamp::date<current_date RETURNING name""").fetchone():
        notify(summary(db))


def validate_watchdog_url(raw):
    url=(raw or "").strip()
    parts=urlsplit(url)
    if (parts.scheme!="https" or not parts.hostname or parts.username or parts.password
            or len(url)>512 or not url.isprintable()):
        raise ValueError("Watchdog cần URL HTTPS hợp lệ, không chứa user/password.")
    return url


def ping_watchdog(private):
    path=private/"watchdog.url"
    if not path.is_file() or path.is_symlink():
        return
    url=validate_watchdog_url(path.read_text())
    parts=urlsplit(url)
    target=(parts.path or "/")+(("?"+parts.query) if parts.query else "")
    conn=http.client.HTTPSConnection(parts.hostname,parts.port or 443,timeout=5)
    try:
        conn.request("GET",target,headers={"User-Agent":"HybridAI-Watchdog"})
        resp=conn.getresponse()
        resp.read(1024)
        if not 200<=resp.status<300:
            raise RuntimeError(f"Watchdog HTTP {resp.status}")
    finally:
        conn.close()


def cycle(connect,private,scan):
    import flow
    import orchestrate
    cfg=private/"bot.json"
    notify=None
    if cfg.is_file():
        bot=json.loads(cfg.read_text())
        if scan:
            return orchestrate.scan(connect,private,int(bot["token"].split(":")[0]),bot["owner"])
        api=flow.Telegram(bot["token"])
        def notify(text):
            api.call("sendMessage",chat_id=bot["owner"],text=text)
    if not scan:
        path=Path("/archive/last-ok")
        last=int(path.read_text()) if path.exists() else 0
        host=sample("/")
        with connect() as db:
            db.execute("UPDATE jobs SET retry_input='' WHERE retry_input<>'' AND (state NOT IN ('failed','stale','expired','cancelled','approval','queued','leased','paused','running') OR created<now()-interval '24 hours')")
            db.execute("UPDATE jobs SET result='' WHERE result<>'' AND updated<now()-interval '7 days'")
            db.execute("""UPDATE jobs SET meta=meta-'review'-'tasks'-'progress'
                       WHERE kind IN ('batch','sync') AND updated<now()-interval '7 days'
                       AND (meta ? 'review' OR meta ? 'tasks')""")
            alerts=conditions(db,host,last)
            transitions(db,alerts,notify)
        if not FAILURES and time.time()-last<=30*3600:
            try:
                ping_watchdog(private)
            except Exception as exc:
                print("Watchdog",type(exc).__name__,flush=True)


def loop(connect,private,scan,stop=None):
    label="API issue" if scan else "Giám sát Hub"
    while not (stop and stop.is_set()):
        try:
            cycle(connect,private,scan)
            FAILURES.discard(label)
        except Exception as exc:
            FAILURES.add(label)
            print(label,type(exc).__name__,flush=True)
        wait_sec=120 if scan else 60
        if stop:
            stop.wait(wait_sec)
        else:
            time.sleep(wait_sec)


def monitor(connect,private,stop=None):
    loop(connect,private,False,stop)


def issues_loop(connect,private,stop=None):
    loop(connect,private,True,stop)


MAINTAIN=r'''#!/bin/sh
set -eu
umask 077
cd /archive
verify() (
    scratch="verify_$(date +%s)_$$"
    createdb -U postgres -O scheduler "$scratch"
    trap 'dropdb -U postgres "$scratch"' EXIT
    pg_restore -U scheduler --exit-on-error --no-owner -d "$scratch" "$1"
    psql -X -v ON_ERROR_STOP=1 -U scheduler -d "$scratch" -Atc \
      "BEGIN; UPDATE jobs SET state='cancelled' WHERE state='approval'; ROLLBACK;" >/dev/null
    psql -X -v ON_ERROR_STOP=1 -U scheduler -d "$scratch" -Atc \
      'SELECT count(*) FROM audit; SELECT count(*) FROM jobs; SELECT count(*) FROM nodes; SELECT stopped FROM controls' >/dev/null
)
case "$1" in
  start)
    if [ -r /run/secrets/db ]; then
      APP_PASSWORD=$(cat /run/secrets/db)
      export APP_PASSWORD
    fi
    (sleep 30
     while true; do
       last=$(cat last-ok 2>/dev/null || echo 0)
       if [ "$(($(date +%s)-last))" -ge 86400 ]; then
         sh /maintain.sh backup || echo "Backup failed" >&2
       fi
       sleep 900
     done) &
    exec docker-entrypoint.sh postgres ;;
  backup)
    for stale in $(psql -X -U postgres -d hybrid -Atc "SELECT datname FROM pg_database WHERE datname LIKE 'verify_%'" 2>/dev/null || true); do
      dropdb -U postgres --if-exists "$stale" 2>/dev/null || true
    done
    name="hybrid-$(date -u +%Y%m%dT%H%M%SZ)-$$.dump"
    trap 'rm -f "$name.part"' EXIT
    pg_dump -Fc -U scheduler --no-owner --no-acl -f "$name.part" hybrid
    verify "$name.part"
    mv "$name.part" "$name"
    date +%s > ".stamp-$$"
    chmod 644 ".stamp-$$"
    mv ".stamp-$$" last-ok
    find . -name 'hybrid-*.dump' -type f -mtime +7 -delete
    echo "$name" ;;
  list) ls -1t hybrid-*.dump 2>/dev/null || true ;;
  verify) verify "$2" ;;
  restore)
    verify "$2"
    sql="/archive/.recovery-$$"
    trap 'rm -f "$sql"' EXIT
    pg_restore --no-owner --clean --if-exists -f "$sql" "$2"
    psql -X -v ON_ERROR_STOP=1 -U scheduler -d hybrid -1 \
      -c 'CREATE TEMP TABLE current_nodes AS SELECT name,credential,expires FROM nodes;
          CREATE TEMP TABLE current_pos AS SELECT * FROM offsets;' \
      -f "$sql" -c "SET LOCAL search_path=pg_catalog,public; DELETE FROM public.nodes;
        INSERT INTO public.nodes(name,credential,expires) SELECT * FROM current_nodes;
        INSERT INTO public.offsets SELECT * FROM current_pos ON CONFLICT(bot)
          DO UPDATE SET pos=greatest(public.offsets.pos,excluded.pos);
        UPDATE public.controls SET stopped=true;
        UPDATE public.jobs SET state=CASE WHEN state='running' THEN 'uncertain' ELSE 'cancelled' END,
          ticket=NULL,task='' WHERE state IN ('approval','queued','leased','running','paused','selecting');
        UPDATE public.jobs SET notified=true;
        INSERT INTO public.audit(actor,event) VALUES('admin','restore_locked');" >/dev/null
    ;;
  *) exit 2 ;;
esac
'''
