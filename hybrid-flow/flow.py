"""Single-user, one-task-at-a-time Telegram review pilot for macOS."""
import argparse
import getpass
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
from typing import NamedTuple, Optional
import subprocess
import sys
import tempfile
import time
import metering
import studio
import threading
import recovery
import warnings

from providers import CONFIG, MODES, NAMES, Config, Plan, doctor, review

SAMPLE = Path(__file__).with_name("example.py")
TTL = 300


def snapshot(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Chọn file văn bản thường, không dùng symlink.")
    if path.name.lower().startswith(".env") or path.suffix.lower() in {".pem", ".key", ".p12"}:
        raise ValueError("Không dùng file môi trường hoặc khóa bí mật.")
    with path.open("rb") as source:
        data = source.read(48001)
    if not data or len(data) > 48000 or b"\0" in data:
        raise ValueError("Cần file UTF-8 từ 1 đến 48.000 byte.")
    text = data.decode("utf-8")
    import guard
    if guard.unsafe(text):
        raise ValueError("File có dấu hiệu chứa khóa hoặc mật khẩu.")
    return text


def save_report(report):
    folder = Path.home() / ("Library/Application Support/HybridAI" if sys.platform=="darwin"
                            else ".local/share/HybridAI") / "reports"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder,
                                    prefix="review-", suffix=".txt", delete=False) as out:
        out.write(report)
    return out.name


class Telegram:
    def __init__(self, token):
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
            raise ValueError("Sai định dạng Bot Token.")
        self.token = token

    def call(self, method, **payload):
        timeout = 4 if method == "answerCallbackQuery" else 40
        conn = http.client.HTTPSConnection("api.telegram.org", timeout=timeout)
        try:
            conn.request("POST", f"/bot{self.token}/{method}", json.dumps(payload).encode(),
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Telegram HTTP {response.status}. Kiểm tra token, kết nối và bot khác.")
            raw = response.read(4_000_001)
            if len(raw) > 4_000_000:
                raise RuntimeError("Telegram phản hồi quá lớn.")
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                raise RuntimeError("Telegram trả dữ liệu không hợp lệ.") from None
            if not isinstance(data, dict) or not data.get("ok"):
                raise RuntimeError("Telegram từ chối yêu cầu.")
            return data["result"]
        finally:
            conn.close()


class Pending(NamedTuple):
    key: str
    task: str
    deadline: float
    plan: Optional[Plan]
    coding: Optional[object] = None
    issue: Optional[object] = None


def printable(text):
    return "".join(c if c.isprintable() else ascii(c) for c in text)


class Worker:
    def __init__(self, config, ready, content, live):
        self.config = config
        self.ready = ready
        self.content = content
        self.live = live
        self.budget = 5
        self.include_results = False
        self.scope = ""
        self.report_path = None
        self.alerts = []
        self.studio = {}
        self.plans = {}
        self.plan_lock = threading.Lock()
        self.outcome = "failed"
        self.progress = lambda stage: None

    def charge(self):
        self.budget -= 1

    def run(self, item):
        self.outcome = "failed"
        plan = item.plan
        self.report_path = None
        if self.content is None:
            return "Chưa chọn file."
        if not plan or not plan.names or any(n not in self.ready or n not in self.config.models for n in plan.names):
            return "Từ chối yêu cầu ngoài danh sách AI được phép."
        if (1 if plan.mode=="fallback" else len(plan.names)) > self.budget+recovery.cached(self):
            return f"Còn {self.budget} lượt. Tạo yêu cầu ít AI hơn."
        if not self.live:
            self.budget -= len(plan.names)
            self.outcome = "simulated"
            return "MÔ PHỎNG · " + plan.describe(self.config) + ". Chưa gọi AI."
        results, status = [], []
        prior = None
        for index, name in enumerate(plan.names, 1):
            self.progress(f"Review {NAMES[name]} ({index}/{len(plan.names)})")
            try:
                result = metering.invoke(self,item.key,name,"review",review,name,self.ready[name],
                                         self.config.models[name],studio.context(self.studio,name,item.task),self.content,prior)
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired,
                    http.client.HTTPException, KeyError, TypeError, IndexError, AttributeError) as exc:
                # Do not log credentials, provider responses or request bodies.
                print(f"{name} · lỗi {type(exc).__name__}", flush=True)
                status.append(f"{NAMES[name]} ✗")
                if plan.mode == "pipeline":
                    break
                continue
            results.append(f"=== {NAMES[name]} ===\n{result}")
            status.append(f"{NAMES[name]} ✓")
            if plan.mode == "fallback":
                break
            if plan.mode == "pipeline":
                prior = result
        summary = " · ".join(status)
        if not results:
            return summary + " · Không có báo cáo. Kiểm tra kết nối và tài khoản."
        self.progress("Lưu báo cáo")
        try:
            report = [f"#{item.key} · {plan.describe(self.config)}", summary, self.scope, item.task] + results
            filename = self.report_path = save_report("\n\n".join(part for part in report if part))
        except (OSError, UnicodeError):
            return summary + " · Lưu báo cáo thất bại. Kiểm tra quyền ghi trên Mac."
        print(f"Báo cáo trên Mac: {filename!r}", flush=True)
        self.outcome = "done" if plan.mode == "fallback" or len(results) == len(plan.names) else "partial"
        reply = summary + f" · Báo cáo trên Mac. Còn {self.budget} lượt."
        if self.include_results:
            excerpt = "\n\n".join(results)
            reply += "\n\n" + excerpt[:1600] + ("…" if len(excerpt) > 1600 else "")
        return reply


class Session:
    def __init__(self, config, ready, remote=False, owner=None, label="example.py"):
        self.config = config
        self.ready = tuple(ready)
        self.label = label
        self.pair = secrets.token_hex(8)
        self.owner = owner
        self.remote = remote
        self.pending = None
        self.menu_message = None
        self.project_command = None
        self.publication = None
        self.started = int(time.time())
        self.pair_until = time.monotonic() + TTL

    def choices(self, task):
        options = {n: NAMES[n] for n in self.ready}
        for mode, label in MODES.items():
            try:
                plan = self.config.plan(mode, task, self.ready)
            except ValueError:
                continue
            if mode != "all" or len(plan.names) > 1:
                options[mode] = label
        return options

    def markup(self):
        p = self.pending
        if not p:
            return {}

        def button(label, command):
            return {"text": label, "callback_data": command}
        cancel = button("Hủy", "/cancel " + p.key)
        if p.plan:
            rows = [[button("Duyệt", "/approve " + p.key), cancel]]
        else:
            buttons = [button(label, f"/choose {p.key} {name}")
                       for name, label in self.choices(p.task).items()]
            rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [[cancel]]
        return {"reply_markup": {"inline_keyboard": rows}}

    def status(self):
        p = self.pending
        if not p:
            return "Không có yêu cầu chờ duyệt. Gửi /task <yêu cầu review>."
        if p.plan is None:
            commands = "  ".join("/" + name for name in self.choices(p.task))
            return (f"Chọn AI cho {self.label}. Nếu nút không phản hồi, gửi tên AI hoặc bấm lệnh.\n"
                    f"{commands}\n/choose {p.key} <tên>")
        left = max(0, int(p.deadline - time.monotonic()))
        action=""
        maximum=len(p.plan.names)
        if p.coding:
            public=studio.public(p.coding.studio)
            if p.coding.planning:
                action="Lập kế hoạch · gửi yêu cầu và tên file. Cần duyệt riêng bước viết code.\n"
            else:
                maximum=studio.max_calls(public)
                action=f"Đề xuất sửa · worktree {p.coding.base[:12]} · test Docker\nTạo nhánh cần duyệt riêng trên Mac.\n"
                action+=studio.duplicate(p.coding,p.task)
            if public:
                action+=studio.describe(public,"plan" if p.coding.planning else "code")+"\n"
        elif getattr(self,"studio",None):
            action=studio.describe(studio.public(self.studio),"review")+"\n"
        return (f"{action}{self.label} · {p.plan.describe(self.config)}\n"
                f"Tối đa {maximum} lượt · còn {left}s\n"
                f"Yêu cầu: {printable(p.task)}\n/approve_{p.key}\n/cancel_{p.key}")

    def menu_input(self, msg, text):
        """Resolve Telegram text replies without granting approval to unrelated messages."""
        p = self.pending
        if not p:
            return text
        match = re.fullmatch(r"/(approve|cancel)_([0-9a-f]+)", text)
        if match:
            return "/" + match[1] + " " + match[2]
        quoted = msg.get("reply_to_message")
        current = (quoted and quoted.get("message_id") is not None
                   and self.menu_message == (p.key, quoted["message_id"]))
        if quoted and not current:
            return text
        name = text.casefold().removeprefix("/")
        if not p.plan:
            for mode, label in self.choices(p.task).items():
                if name in (mode, label.casefold()):
                    return f"/choose {p.key} {mode}"
        if current and name in ("hủy", "cancel"):
            return "/cancel " + p.key
        if (current and p.plan and name in ("duyệt", "approve")
                and "/approve_" + p.key in quoted.get("text", "")):
            return "/approve " + p.key
        return text

    def receive(self, msg, confirm, run):
        sender, chat = msg.get("from", {}), msg.get("chat", {})
        uid = sender.get("id")
        if (not uid or sender.get("is_bot") or chat.get("type") != "private"
                or chat.get("id") != uid or "forward_origin" in msg or "via_bot" in msg
                or msg.get("date", 0) < max(self.started, time.time() - TTL)):
            return
        text = msg.get("text", "").strip()
        if self.pair:
            if self.owner is not None and uid != self.owner:
                return
            if time.monotonic() >= self.pair_until or not hmac.compare_digest(
                    text.encode(), ("/start " + self.pair).encode()):
                return
            self.owner, self.pair = uid, None
            print(f"Đã ghép Telegram ID {uid}", flush=True)
            return "Đã ghép. Gửi /task <yêu cầu> để chọn AI hoặc xem /providers."
        if uid != self.owner:
            return
        if self.pending and time.monotonic() >= self.pending.deadline:
            self.pending = None
        if self.project_command:
            response = self.project_command(self, text)
            if response is not None:
                return response
        text = self.menu_input(msg, text)
        if text in ("/providers", "/help"):
            return ("AI khả dụng: " + ", ".join(self.ready) +
                    "\n/task <yêu cầu> hoặc /review <tên AI hoặc chế độ> <yêu cầu>"
                    "\nChế độ: auto, economy, private, all, fallback, pipeline."
                    "\n/status để xem yêu cầu. Chỉ bật chế độ có đủ AI.")
        args = text.split(maxsplit=2)
        if args and args[0] in ("/task", "/review"):
            if self.pending:
                return "Đang có yêu cầu chờ duyệt. Dùng /status."
            if args[0] == "/review":
                if len(args) != 3:
                    return "Gửi /review <tên AI hoặc chế độ> <yêu cầu>."
                try:
                    plan = self.config.plan(args[1].lower(), args[2], self.ready)
                except ValueError as error:
                    return str(error)
                task = args[2]
            else:
                task = text[5:].strip()
                plan = None
            if not 1 <= len(task) <= 1200 or len(printable(task)) > 1500:
                return "Yêu cầu cần từ 1 đến 1.200 ký tự thông thường."
            self.pending = Pending(secrets.token_hex(6), task, time.monotonic() + TTL, plan)
            return self.status()
        p = self.pending
        if not p:
            return self.status()
        if text == "/cancel " + p.key:
            self.pending = None
            return "Đã hủy."
        if len(args) == 3 and args[:2] == ["/choose", p.key] and p.plan is None:
            try:
                plan = self.config.plan(args[2], p.task, self.ready)
            except ValueError as error:
                return str(error)
            self.pending = Pending(secrets.token_hex(6), p.task, p.deadline, plan)
            return self.status()
        if not p.plan or text != "/approve " + p.key:
            return self.status()
        self.pending = None
        if not self.remote and not confirm(p):
            return "Đã từ chối tại Mac."
        if time.monotonic() >= p.deadline:
            return "Hết thời gian duyệt. Tạo yêu cầu mới."
        return run(p)


def update_menu(api, session, mode, message_id, reply, markup):
    payload = dict(chat_id=session.owner, text=f"[{mode}] {reply}",
                   link_preview_options={"is_disabled": True})
    if message_id is not None:
        try:
            edited = api.call("editMessageText", message_id=message_id, **payload,
                              reply_markup=markup.get("reply_markup", {"inline_keyboard": []}))
            if isinstance(edited, dict):
                return edited
        except RuntimeError as err:
            if "HTTP 400" not in str(err):
                raise
            # The user may have deleted the original menu.
    return api.call("sendMessage", **payload, **markup)


def poll(api, session, mode, confirm, run, tasks=None):
    offset = tasks.ledger.offset() if tasks else 0
    delay=2
    while True:
        if session.pair and time.monotonic() >= session.pair_until:
            raise ValueError("Mã ghép đã hết hạn. Chạy lại listen.")
        busy = False
        if tasks:
            messages, busy = tasks.drain()
            for message in messages:
                try:
                    update_menu(api, session, mode, None, message, {})
                except (OSError, RuntimeError, http.client.HTTPException):
                    print("Không gửi được thông báo. Xem /history.", flush=True)
        try:
            updates = api.call("getUpdates", offset=offset, timeout=2 if busy else 20,
                               allowed_updates=["message", "callback_query"])
        except (OSError, http.client.HTTPException, RuntimeError) as exc:
            if not tasks or (isinstance(exc, RuntimeError) and
                             not any(code in str(exc) for code in ("HTTP 5", "HTTP 429", "dữ liệu không hợp lệ"))):
                raise
            time.sleep(delay)
            delay=min(60,delay*2)
            continue
        delay=2
        for update in updates:
            if update["update_id"] < offset:
                continue
            offset = update["update_id"] + 1
            if session.publication and session.publication(update):
                continue
            msg = update.get("message", {})
            cb = update.get("callback_query")
            pending = session.pending
            menu_id = None
            if pending and session.menu_message and session.menu_message[0] == pending.key:
                menu_id = session.menu_message[1]
            if cb:
                data = cb.get("data", "")
                chat = cb.get("message", {}).get("chat", {})
                if (not pending or session.pair or cb.get("from", {}).get("id") != session.owner
                        or chat.get("type") != "private" or chat.get("id") != session.owner):
                    continue
                # A double click or an old keyboard must not re-send the current
                # prompt or delay newer approvals behind extra network requests.
                buttons = session.markup()["reply_markup"]["inline_keyboard"]
                if not any(b["callback_data"] == data for row in buttons for b in row):
                    continue
                msg = {"from": cb.get("from", {}), "chat": chat,
                       "text": data, "date": int(time.time())}
                try:
                    api.call("answerCallbackQuery", callback_query_id=cb["id"], text="Đã nhận thao tác")
                except (RuntimeError, OSError, http.client.HTTPException):
                    # Acknowledgement only dismisses the spinner. Session still checks
                    # the sender, chat, one-time key and approval deadline below.
                    print("Không xác nhận được hiệu ứng nút Telegram.", flush=True)
            def run_approved(item):
                if not tasks and mode == "THẬT" and menu_id is not None:
                    progress = "Đang tạo và kiểm thử bản sửa…" if item.coding else "Đang review…"
                    update_menu(api, session, mode, menu_id, "Đã duyệt. " + progress, {})
                return run(item)

            reply = session.receive(msg, confirm, run_approved)
            if reply:
                markup = session.markup()
                if pending == session.pending:
                    menu_id = None
                    # Auxiliary messages (such as /files) are not approval prompts.
                    if pending and msg.get("text", "").strip() != "/status":
                        markup = {}
                try:
                    sent = update_menu(api, session, mode, menu_id, reply, markup)
                except (OSError, RuntimeError, http.client.HTTPException):
                    if not tasks:
                        raise
                    print("Không cập nhật được Telegram. Xem /status hoặc /history.", flush=True)
                    continue
                if markup and session.pending and isinstance(sent, dict) and "message_id" in sent:
                    session.menu_message = (session.pending.key, sent["message_id"])
                if not session.pending:
                    session.menu_message = None
        if tasks and updates:
            tasks.ledger.checkpoint(offset)


def listen(args, config):
    if not sys.stdin.isatty():
        raise ValueError("Cần terminal tương tác để nhập token an toàn.")
    if (args.remote or args.live) and (not args.owner or args.owner <= 0):
        raise ValueError("Chế độ thật hoặc duyệt từ xa cần --owner ID đã kiểm tra ở lần ghép đầu.")
    path = args.file or SAMPLE
    content = snapshot(path)
    ready = doctor(config) if args.live else dict.fromkeys(config.models)
    if not ready:
        raise ValueError("Không có AI sẵn sàng. Kiểm tra doctor.")
    mode = "THẬT" if args.live else "MÔ PHỎNG"
    print(f"{mode} | Bản chụp {str(path.resolve())!r} | {len(content.encode())} byte")
    print("Có thể chọn: " + ", ".join(ready))
    if args.live:
        print("Gửi yêu cầu và cả file cho AI được duyệt. Pipeline chuyển tiếp nhận xét.")
        if args.remote:
            print("Cho phép duyệt từ điện thoại trong phiên này, tối đa 5 lần gọi.")
        if input("Gõ LIVE để tiếp tục: ") != "LIVE":
            return
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        api = Telegram(getpass.getpass("Bot Token (ẩn, chỉ giữ trong RAM): ").strip())
    bot = api.call("getMe")
    if api.call("getWebhookInfo").get("url"):
        raise ValueError("Bot đang dùng webhook. Hãy dùng một bot riêng.")
    session = Session(config, ready, args.remote, args.owner, printable(path.name)[:150])
    worker = Worker(config, ready, content, args.live)
    print(f"Gửi riêng cho @{bot['username']} trong 5 phút: /start {session.pair}", flush=True)

    def confirm(p):
        print(f"{p.plan.describe(config)} · {printable(p.task)}")
        return input(f"Gõ {p.key} để duyệt tại Mac, Enter để hủy: ").strip() == p.key

    poll(api, session, mode, confirm, worker.run)


def demo(config, mode):
    ready = dict.fromkeys(config.models)
    session = Session(config, ready)
    worker = Worker(config, ready, snapshot(SAMPLE), False)
    def send(text):
        msg = {"from": {"id": 42}, "chat": {"id": 42, "type": "private"},
               "date": int(time.time()), "text": text}
        reply = session.receive(msg, lambda *_: True, worker.run)
        print(text.split()[0], "→", reply)
    send("/start " + session.pair)
    send("/task Kiểm tra hàm average khi danh sách rỗng")
    config.plan(mode, session.pending.task, ready)
    send(f"/choose {session.pending.key} {mode}")
    approval = "/approve " + session.pending.key
    send(approval)
    send(approval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=CONFIG, help="Đường dẫn YAML cho phiên này")
    common.add_argument("--allow", help="Thu hẹp danh sách AI, ví dụ codex,claude")
    commands = parser.add_subparsers(dest="command", required=True)
    simulation = commands.add_parser("demo", parents=[common])
    simulation.add_argument("--mode", default="all")
    commands.add_parser("doctor", parents=[common])
    start = commands.add_parser("listen", parents=[common])
    start.add_argument("--owner", type=int, help="Giới hạn Telegram user ID")
    start.add_argument("--live", action="store_true", help="Cho phép gọi AI thật")
    start.add_argument("--remote", action="store_true", help="Duyệt trên Telegram, bỏ bước xác nhận tại Mac")
    start.add_argument("--file", type=Path, help="Một file UTF-8 đã kiểm tra, mặc định example.py")
    args = parser.parse_args()
    config = Config(args.config, args.allow)
    if args.command == "demo":
        demo(config, args.mode)
    elif args.command == "doctor":
        checked = doctor(config)
        if not checked:
            raise ValueError("Không có AI sẵn sàng.")
        if args.allow and len(checked) != len(config.models):
            raise ValueError("Thiếu AI trong danh sách --allow.")
    else:
        listen(args, config)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nĐã dừng.")
    except (ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"Dừng vì {type(exc).__name__}. Kiểm tra mạng, quyền file và terminal.")
