"""Cloud access boundaries, secret filtering and cooperative stop checks."""
import hashlib
import json
import re
import sys

import deploy
from projects import SECRET

SCHEMA="""
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS expires timestamptz DEFAULT now()+interval '90 days';
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS metrics jsonb DEFAULT '{}';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS meta jsonb NOT NULL DEFAULT '{}';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS result text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS parent text;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS retry_input text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS updated timestamptz NOT NULL DEFAULT now();
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS suspended boolean NOT NULL DEFAULT false;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS stage text NOT NULL DEFAULT '';
CREATE UNIQUE INDEX IF NOT EXISTS child_job ON jobs(parent) WHERE parent IS NOT NULL;
CREATE TABLE IF NOT EXISTS controls (singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    stopped boolean NOT NULL DEFAULT false);
INSERT INTO controls DEFAULT VALUES ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS audit (seq bigserial PRIMARY KEY, at timestamptz DEFAULT now(),
    actor text NOT NULL,event text NOT NULL,job text,node text,project text);
ALTER TABLE audit ADD COLUMN IF NOT EXISTS provider text;
ALTER TABLE audit ADD COLUMN IF NOT EXISTS revision text;
CREATE TABLE IF NOT EXISTS alarms (name text PRIMARY KEY, active boolean, stamp timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS inbox (digest text PRIMARY KEY,created timestamptz DEFAULT now());
CREATE OR REPLACE FUNCTION job_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' OR NEW.state IS DISTINCT FROM OLD.state THEN
    NEW.updated=now();
    INSERT INTO public.audit(actor,event,job,node,project,provider,revision) VALUES
      (COALESCE(NULLIF(current_setting('hybrid.actor',true),''),'scheduler'),
       NEW.kind||'.'||NEW.state,NEW.id,NEW.node,NEW.project,NEW.provider,\n       COALESCE(NEW.meta->>'commit',NEW.meta->>'digest',NEW.scope->>'base'));
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS audit_job ON jobs;
CREATE TRIGGER audit_job BEFORE INSERT OR UPDATE ON jobs FOR EACH ROW EXECUTE FUNCTION job_audit();
"""
EXTRA=re.compile(r"(?i)(?:github_pat_|glpat-|xox[baprs]-|sk-ant-|AIza|tskey-)[\w-]{12,}|"
    r"\b(?:(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|npm_[A-Za-z0-9]{20,}|pypi-[A-Za-z0-9_-]{30,})\b|"
    r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b|"
    r"(?:bearer\s+|(?:password|token|api[_-]?key|secret)\s*[=:]\s*['\"]?)[\w./+=:-]{10,}|"
    r"://[^/\s:@]+:[^/\s@]+@")
INJECTION=re.compile(r"(?i)(ignore|disregard|bypass|override|bỏ qua).{0,55}"
                    r"(instruction|previous|rules|policy|approval|chỉ dẫn|yêu cầu trước|phê duyệt)|"
                    r"system prompt|printenv|\.ssh/id_|/etc/shadow|(?:curl|wget).{0,150}\|\s*(?:ba)?sh")


def unsafe(text):
    return not isinstance(text,str) or bool(SECRET.search(text) or EXTRA.search(text))


def clean(text,limit=900,lines=False):
    return (isinstance(text,str) and 0<len(text)<=limit and bool(text.strip()) and not unsafe(text)
            and all(c.isprintable() or (lines and c in "\n\t\r") for c in text))


def valid_task(text):
    return clean(text) and not INJECTION.search(text)


def actor(db,name):
    db.execute("SELECT set_config('hybrid.actor',%s,true)",(name,))


def record(db,who,action,node=None):
    db.execute("INSERT INTO audit(actor,event,node) VALUES (%s,%s,%s)",(who,action,node))


def stopped(db,lock=False):
    row=db.execute("SELECT stopped FROM controls"+(" FOR SHARE" if lock else "")).fetchone()
    return row["stopped"]


def emergency(db,who,stop):
    db.execute("UPDATE controls SET stopped=%s",(stop,))
    if stop:
        db.execute("""UPDATE jobs SET state=CASE WHEN state='running' THEN 'uncertain' ELSE 'cancelled' END,
                   task='',ticket=NULL WHERE state IN ('selecting','approval','queued','paused','leased','running')""")
    record(db,who,"emergency_stop" if stop else "unlocked")


def permissions(spec):
    options=spec.get("rights",{})
    if not isinstance(options,dict) or set(options)-{"results","branch","publish","issues","origin"}:
        raise ValueError("Quyền dự án không hợp lệ.")
    if any(type(v) is not bool for k,v in options.items() if k!="origin"):
        raise ValueError("Quyền phải là bật hoặc tắt.")
    if options.get("issues") and not (spec["live"] and options.get("results")):
        raise ValueError("Đọc issue cần quyền lập và gửi kế hoạch thật.")
    if options.get("branch") and not (options.get("results") and spec["code"] and spec["live"]):
        raise ValueError("Duyệt nhánh cần quyền gửi diff và sửa thật.")
    if options.get("publish") and not options.get("branch"):
        raise ValueError("Chưa cấp quyền duyệt nhánh.")
    if "origin" in options or options.get("issues") or options.get("publish"):
        import pulls
        origin=options.get("origin")
        if not isinstance(origin,str):
            raise ValueError("Thiếu origin.")
        host,repo=pulls.destination("https://"+origin)
        if origin!=host+"/"+repo or not spec["code"]:
            raise ValueError("Sai origin hoặc quyền sửa.")
    return options


def credential(name):
    import service
    if name not in ("github","gitlab"):
        raise ValueError("Sai dịch vụ Git.")
    key="hybrid-ai."+name
    if sys.platform=="darwin":
        return service.keychain_read(key)
    path=deploy.BASE/key
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Thiếu khóa Git riêng cho worker.")
    return path.read_text().strip()


def authorize(client,args,stage):
    if not client.call("gate",stage=stage,**args).get("ok"):
        raise RuntimeError("Đã dừng hoặc thu hồi quyền.")


def audit_lines(db):
    rows=db.execute("""SELECT to_char(at,'MM-DD HH24:MI') AS stamp,actor,event,job,node,project
        FROM audit ORDER BY seq DESC LIMIT 15""")
    return "\n".join(" · ".join(str(v) for v in row.values() if v) for row in rows)[:3000] or "Chưa có sự kiện."


def fingerprint(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
