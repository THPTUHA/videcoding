"""Local admission control shared by the bot, dashboard and installed CLI."""
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import tempfile
import threading
import time

from deploy import save_json

MAX_WORKERS = 3


class Pool:
    """Serialize only slot allocation. The running job owns an OS lock until close."""
    def __init__(self, base):
        self.folder = Path(base)/"workers"
        self.folder.mkdir(exist_ok=True, mode=0o700)
        self.config = self.folder/"limit.json"

    def limit(self):
        try:
            count = json.loads(self.config.read_text())["limit"]
        except FileNotFoundError:
            return 1
        except (TypeError, KeyError, ValueError):
            return 1
        return count if type(count) is int and 1 <= count <= MAX_WORKERS else 1

    @contextmanager
    def _guard(self):
        with (self.folder/"pool.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def resize(self, count):
        if type(count) is not int or not 1 <= count <= MAX_WORKERS:
            raise ValueError(f"Chọn từ 1 đến {MAX_WORKERS} tác vụ song song.")
        with self._guard():
            save_json(self.config, {"limit":count})

    def _slot(self, number):
        return (self.folder/f"slot-{number}.lock").open("a+")

    def _occupied(self):
        active = []
        for number in range(1, MAX_WORKERS+1):
            with self._slot(number) as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    stream.seek(0)
                    active.append(dict(json.load(stream), number=number))
        return active

    def snapshot(self):
        with self._guard():
            active = self._occupied()
            for slot in active:
                del slot["repo"]
            return dict(limit=self.limit(),active=active)

    def describe(self):
        state = self.snapshot()
        lines = [f"Đang chạy {len(state['active'])} tác vụ · Giới hạn {state['limit']} trên Mac."]
        for slot in state["active"]:
            lines.append(f"#{slot['number']} · {slot['source']} · {slot['kind']} · {slot['key']}")
        return "\n".join(lines)

    @staticmethod
    def _repo(item):
        if not item.coding:
            return ""
        # Resolve aliases without persisting repository paths.
        try:
            info = item.coding.root.stat()
            return f"{info.st_dev}-{info.st_ino}"
        except OSError:
            # Worker revalidates the Git snapshot before any live provider call.
            return "unavailable"

    def claim(self, items, source):
        """Take the first eligible request, skipping blocked writes to the same root."""
        with self._guard():
            active = self._occupied()
            if len(active) >= self.limit():
                return None
            taken = {slot["number"] for slot in active}
            number = next(i for i in range(1,MAX_WORKERS+1) if i not in taken)
            for item in items:
                repo = self._repo(item)
                if any(slot["key"] == item.key or (repo and repo == slot["repo"]) for slot in active):
                    continue
                stream = self._slot(number)
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    stream.truncate(0)
                    json.dump(dict(key=item.key, source=source, repo=repo,
                                   kind="Sửa" if item.coding else "Review",
                                   since=int(time.time())),stream)
                    stream.flush()
                    return item.key, number, stream
                except BaseException:
                    stream.close()
                    raise
        return None

    def direct(self, worker, item):
        if not worker.live:
            return worker.run(item)
        claim = self.claim([item],"Terminal")
        if claim is None:
            raise ValueError("Worker đang bận hoặc repo đang được sửa. Xem workers status rồi thử lại.")
        with claim[2]:
            return worker.run(item)


def demo():
    import flow
    import tasks

    entered = threading.Barrier(3, timeout=5)
    release = threading.Event()

    class Example(flow.Worker):
        def run(self, item):
            if item.task == "parallel":
                entered.wait()
                release.wait(5)
            return super().run(item)

    config = flow.Config()
    ready = dict.fromkeys(config.models)
    worker = Example(config, ready, "demo", False)
    with tempfile.TemporaryDirectory(prefix="hybrid-workers-") as tmp:
        root = Path(tmp)
        pool = Pool(root)
        pool.resize(2)
        plan = config.plan(next(iter(ready)), "demo", ready)
        with tasks.TaskQueue(tasks.Ledger(root/"demo.db"),worker) as queue:
            try:
                for i in range(1,4):
                    task = "parallel" if i < 3 else "waiting"
                    queue.submit(flow.Pending(f"{i:012x}",task,time.monotonic()+flow.TTL,plan))
                entered.wait()
                print("Mô phỏng cục bộ · Không gọi AI")
                print(pool.describe())
                print(queue.command("/queue"))
                print(queue.command("/drop_000000000003"))
            finally:
                release.set()
            with queue.cv:
                if not queue.cv.wait_for(lambda: not queue.active and not queue.pending, 5):
                    raise ValueError("Demo quá thời gian.")
            print(queue.command("/history"))
