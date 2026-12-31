"""Local task dispatch with per-session snapshots. Approved Git tasks can opt into private checkpoints."""
from collections import OrderedDict, deque
from contextlib import closing
from copy import copy, deepcopy
from datetime import datetime
from pathlib import Path
import fcntl
import re
import sqlite3
import tempfile
import threading
import time
import recovery

from workers import MAX_WORKERS, Pool

LIMIT = 10
LABELS = {"waiting": "Đang chờ", "running": "Đang chạy", "done": "Hoàn tất",
          "partial": "Có kết quả một phần", "failed": "Thất bại", "cancelled": "Đã hủy",
          "interrupted": "Gián đoạn", "simulated": "Đã mô phỏng"}
ACTIVE = "state IN ('waiting','running')"


class Ledger:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, providers TEXT NOT NULL,
                project TEXT NOT NULL, base TEXT NOT NULL,
                live INTEGER NOT NULL, created INTEGER NOT NULL, started INTEGER,
                finished INTEGER, state TEXT NOT NULL, stage TEXT DEFAULT '',
                artifact TEXT DEFAULT '')""")
            db.execute("CREATE INDEX IF NOT EXISTS tasks_state_finished ON tasks(state, finished DESC)")
            db.execute("""CREATE TABLE IF NOT EXISTS polling (
                singleton INTEGER PRIMARY KEY CHECK (singleton=1), next_id INTEGER, saved INTEGER)""")
        path.chmod(0o600)

    def connect(self):
        conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=5)
        conn.execute("PRAGMA busy_timeout=5000")
        return closing(conn)

    def interrupt(self):
        with self.connect() as db:
            db.execute(f"UPDATE tasks SET state='interrupted',finished=? WHERE {ACTIVE}",
                       (int(time.time()),))

    def offset(self):
        with self.connect() as db:
            row = db.execute("SELECT next_id FROM polling WHERE saved>?",
                             (int(time.time()) - 86400,)).fetchone()
        return row[0] if row else 0

    def checkpoint(self, offset):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO polling VALUES (1,?,?)", (offset,int(time.time())))

    def add(self, item, live, project=""):
        if not re.fullmatch("[a-z][a-z0-9_-]{0,30}", project):
            project = ""
        with self.connect() as db:
            result = db.execute("""INSERT OR IGNORE INTO tasks
                (id,kind,providers,project,base,live,created,state) VALUES (?,?,?,?,?,?,?,'waiting')""",
                (item.key, "Sửa" if item.coding else "Review", ", ".join(item.plan.names),
                 project, item.coding.base if item.coding else "", int(live), int(time.time())))
            return result.rowcount == 1

    def start(self, key):
        with self.connect() as db:
            db.execute("UPDATE tasks SET state='running',started=? WHERE id=?",
                       (int(time.time()), key))

    def stage(self, key, value):
        with self.connect() as db:
            db.execute("UPDATE tasks SET stage=? WHERE id=? AND state='running'", (value, key))

    def finish(self, key, state, artifact=""):
        with self.connect() as db:
            db.execute(f"UPDATE tasks SET state=?,finished=?,artifact=? WHERE id=? AND {ACTIVE}",
                       (state, int(time.time()), artifact, key))

    def show(self, view, key=None):
        if view == "job":
            if not re.fullmatch("[0-9a-f]{12}", key or ""):
                return "Dùng /job ID với mã 12 ký tự từ /queue hoặc /history."
            query, params = "WHERE id=?", (key,)
        elif view == "queue":
            query, params = f"WHERE {ACTIVE} ORDER BY rowid", ()
        elif view == "history":
            query, params = f"WHERE NOT ({ACTIVE}) ORDER BY finished DESC, rowid DESC LIMIT 10", ()
        else:
            raise ValueError("Dùng queue list, queue history hoặc queue show ID.")
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM tasks " + query, params).fetchall()
        if not rows:
            return {"job": "Không tìm thấy tác vụ.", "queue": "Hàng đợi trống.",
                    "history": "Chưa có lịch sử."}[view]
        lines = []
        for row in rows:
            stamp = datetime.fromtimestamp(row["created"]).strftime("%d/%m %H:%M")
            seconds = max(0, (row["finished"] or int(time.time())) - row["created"])
            state = row["state"]
            label = LABELS[state]
            if row["stage"] and state == "running":
                label += " · " + row["stage"]
            project = " · " + row["project"] if row["project"] else ""
            mode = "" if row["live"] else " · mô phỏng"
            lines.append(f"/job_{row['id']} · {stamp}{project} · {row['kind']} {row['providers']}{mode}"
                         f"\n{label} · {seconds}s từ lúc duyệt")
            if view == "job":
                if row["base"]:
                    lines.append("Commit gốc · " + row["base"][:12])
                if row["finished"] and row["stage"]:
                    lines.append("Bước cuối · " + row["stage"])
                if state == "waiting":
                    lines.append("/drop_" + row["id"])
                if state == "interrupted":
                    lines.append("Hãy kiểm tra kết quả trên Mac trước khi tạo lại yêu cầu.")
                if row["artifact"]:
                    prefix = "code diff " if row["kind"] == "Sửa" else "reports/"
                    lines.append("Trên Mac · " + prefix + row["artifact"])
        return "\n".join(lines)


class TaskQueue:
    def __init__(self, ledger, worker, source="Mac"):
        self.ledger = ledger
        self.worker = worker
        self.pool = Pool(ledger.path.parent)
        self.source = source
        self.pending = OrderedDict()
        self.active = {}
        self.replies = deque()
        self.cv = threading.Condition()
        self.closed = False
        self.threads = [threading.Thread(target=self._loop, name=f"hybrid-worker-{i}", daemon=True)
                        for i in range(MAX_WORKERS)]

    def __enter__(self):
        self.owner = self.ledger.path.with_suffix(".owner.lock").open("a")
        try:
            fcntl.flock(self.owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.ledger.interrupt()
            if hasattr(self.worker,"resume_projects"):
                recovery.restore_local(self)
            for thread in self.threads:
                thread.start()
        except BaseException:
            self.owner.close()
            raise
        return self

    def __exit__(self, *exc):
        try:
            with self.cv:
                self.closed = True
                self.pending.clear()
                self.cv.notify_all()
            for thread in self.threads:
                thread.join()
            self.ledger.interrupt()
        finally:
            self.owner.close()

    def submit(self, item):
        with self.cv:
            if self.closed or not any(t.is_alive() for t in self.threads):
                return "Worker đã dừng. Kiểm tra dịch vụ trên Mac."
            position = len(self.pending) + len(self.active) + 1
            if position > LIMIT:
                return "Hàng đợi đủ 10 tác vụ. Xem /queue rồi tạo lại yêu cầu."
            project = item.coding.project if item.issue else self.worker.scope.partition(" · ")[0]
            overlap=""
            if item.coding and getattr(item.coding,"studio",None):
                for other,(_,pending) in self.pending.items():
                    req=pending.coding
                    if req and req.root==item.coding.root and req.files.keys() & item.coding.files.keys():
                        overlap=" Trùng file với /job_"+other+". Worker sẽ kiểm tra lại HEAD trước khi chạy."
                        break
            if not self.ledger.add(item, self.worker.live, project):
                return "Đã nhận tác vụ này. Xem /job_" + item.key
            # The chat can immediately change project without touching this approval.
            worker = copy(self.worker)
            if item.issue:
                worker.scope = project
                worker.content = item.coding.files.copy()
            else:
                worker.content = deepcopy(self.worker.content)
            worker.alerts=[]
            try:
                recovery.local_start(self.ledger,worker,item,project)
            except Exception:
                self.ledger.finish(item.key,"failed")
                return "Không lưu được checkpoint. Hãy kiểm tra thư mục dữ liệu."
            self.pending[item.key] = (worker, deepcopy(item))
            self.cv.notify_all()
            return f"Đã nhận /job_{item.key} · Vị trí {position}. Xem /queue."+overlap

    def command(self, text):
        if text == "/workers":
            return self.pool.describe()
        if text in ("/queue", "/history"):
            return self.ledger.show(text[1:])
        match = re.fullmatch(r"/(job|drop)(?:[ _](.*))?", text)
        if not match:
            return None
        op, key = match.groups()
        if op == "job":
            return self.ledger.show("job", key)
        if not key:
            return "Dùng /drop ID với mã từ /queue."
        with self.cv:
            if key in self.active:
                return "Tác vụ đã bắt đầu. Chỉ hủy được tác vụ đang chờ."
            if key not in self.pending:
                return "Không có tác vụ đang chờ với mã này."
            worker,_=self.pending[key]
            if isinstance(getattr(worker,"journal",None),recovery.Journal):
                worker.journal.clear()
            self.ledger.finish(key, "cancelled")
            del self.pending[key]
            return "Đã hủy /job_" + key

    def drain(self):
        with self.cv:
            messages = list(self.replies)
            self.replies.clear()
            busy = bool(self.pending or self.active)
            return messages, busy

    def _loop(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.closed or self.pending)
                if self.closed:
                    return
                try:
                    claim = self.pool.claim((v[1] for v in self.pending.values()),self.source)
                except (OSError, ValueError):
                    # Fail closed if the shared slot files are unavailable.
                    claim = None
                if claim is None:
                    # A different process can release a slot or adjust the limit.
                    self.cv.wait(timeout=0.4)
                    continue
                key, number, lease = claim
                worker, item = self.pending.pop(key)
                self.active[key] = number
            try:
                with lease:
                    self._run(key, number, worker, item)
            finally:
                with self.cv:
                    del self.active[key]
                    self.cv.notify_all()
            del worker, item

    def _run(self, key, number, worker, item):
        try:
            self.ledger.start(key)
            def progress(stage):
                self.ledger.stage(key,f"#{number} · {stage}")
                if isinstance(getattr(worker,"journal",None),recovery.Journal):
                    worker.journal.mark(stage)
            worker.progress=progress
            reply = worker.run(item)
            artifact = ""
            if item.coding and getattr(worker, "job", None):
                artifact = worker.job.name
            elif worker.report_path:
                artifact = Path(worker.report_path).name
            self.ledger.finish(key, worker.outcome, artifact)
            reply = f"/job_{key} · {LABELS[worker.outcome]}\n" + reply
        except Exception as error:
            print("Lỗi tác vụ", key, type(error).__name__, flush=True)
            reply = f"/job_{key} · Tác vụ gặp lỗi. Kiểm tra trên Mac."
            try:
                self.ledger.finish(key, "failed")
            except sqlite3.Error:
                print("Không ghi được lịch sử.", flush=True)
        if isinstance(getattr(worker,"journal",None),recovery.Journal):
            worker.journal.clear()
        with self.cv:
            self.replies.append(reply)
            self.replies.extend(dict.fromkeys(worker.alerts))


def demo():
    import flow
    config = flow.Config()
    worker = flow.Worker(config, dict.fromkeys(config.models), flow.snapshot(flow.SAMPLE), False)
    with tempfile.TemporaryDirectory() as tmp:
        ledger = Ledger(Path(tmp)/"demo.sqlite3")
        with TaskQueue(ledger, worker) as tasks:
            # Hold dispatch while demonstrating a queued cancellation deterministically.
            with tasks.cv:
                for i, name in enumerate(list(config.models)[:3], 1):
                    item = flow.Pending(f"{i:012x}", "demo", time.monotonic()+flow.TTL,
                                        config.plan(name, "demo", worker.ready))
                    print(tasks.submit(item))
                print(tasks.command("/queue"))
                print(tasks.command("/drop_000000000003"))
            with tasks.cv:
                if not tasks.cv.wait_for(lambda: not tasks.pending and not tasks.active, 10):
                    raise RuntimeError("Quá thời gian chờ demo.")
            print("\nLịch sử sau khi xử lý")
            print(ledger.show("history"))
