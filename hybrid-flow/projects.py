"""Read-only Git project index and bounded, explicit source snapshots."""
from collections import Counter
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

TRUSTED_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

MAX_FILES = 12
MAX_BYTES = 48_000
PAGE = 12
SOURCE_TYPES = set("""
.py .pyi .kt .kts .java .groovy .gradle .swift .m .mm .h .hpp .cc .cpp .c .cs
.go .rs .rb .php .scala .dart .js .jsx .ts .tsx .mjs .cjs .mts .cts .vue .svelte .html
.css .scss .sql .sh .bash .zsh .lua .md .xml .toml .proto .graphql .ex .exs
""".split())
BUILD_FILES = {"dockerfile", "makefile", "cmakelists.txt", "package.json", "go.mod",
               "gemfile", "requirements.txt", "pubspec.yaml", "podfile"}
BLOCK_DIRS = {"build", "dist", "node_modules", "vendor", "target", "__pycache__",
              "generated", "pods", "secrets", "credentials", "deriveddata"}
BLOCK_NAMES = {"local.properties", "gradle.properties", "google-services.json",
               "googleservice-info.plist", "id_rsa", "id_ed25519", "key.properties"}
BLOCK_SUFFIXES = {".key", ".pem", ".p12", ".pfx", ".jks", ".keystore", ".crt", ".der",
                  ".mobileprovision", ".kdbx", ".db", ".sqlite", ".p8", ".env"}
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    r"\b(?:sk-[a-zA-Z0-9_-]{20,}|gh[pousr]_[a-zA-Z0-9]{25,}|AKIA[A-Z0-9]{16})\b|"
    r"\b\d{6,12}:[a-zA-Z0-9_-]{30,}\b|"
    r'''(?i:\b(?:api[_-]?key|password|access[_-]?token|client[_-]?secret)["']?\s*[:=]\s*["'][^"'\r\n]{8,}["'])'''
)


def git_bin():
    return shutil.which("git", path=TRUSTED_PATH) or "/usr/bin/git"


def git(root, *args, optional=False, input_data=None):
    result = subprocess.run(
        [git_bin(), "--no-optional-locks", "-c", "core.fsmonitor=false",
         "-c", "core.hooksPath=/dev/null", "--literal-pathspecs",
         "-C", str(root), *args], capture_output=True, timeout=15, input=input_data,
        env={"PATH": TRUSTED_PATH, "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
             "GIT_NO_REPLACE_OBJECTS": "1"})
    if result.returncode:
        if optional:
            return b""
        raise ValueError("Cần thư mục gốc của một repo Git đọc được.")
    return result.stdout


def allowed(name, automatic):
    path = Path(name)
    if (not name or path.is_absolute() or str(path) != name or not name.isprintable()
            or len(name) > 220 or any(p.startswith(".") or p.casefold() in BLOCK_DIRS
                                     for p in path.parts)):
        return False
    base = path.name.casefold()
    if (base in BLOCK_NAMES or path.suffix.casefold() in BLOCK_SUFFIXES
            or re.search(r"(^|[._-])(secret[s]?|credentials?|private[_-]?key|keystore|id_rsa)([._-]|$)", base)):
        return False
    return not automatic or base in BUILD_FILES or path.suffix.casefold() in SOURCE_TYPES


def read_file(root, name):
    # Open every component relative to its parent fd. A symlink replacement
    # between discovery and selection must never redirect the read.
    if not allowed(name, False):
        raise ValueError("Đường dẫn bị loại khỏi phạm vi review.")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        path = Path(name)
        for part in path.parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(os.open(path.name, flags | os.O_NONBLOCK, dir_fd=fd), "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Chỉ đọc file thường không có liên kết.")
            data = source.read(MAX_BYTES + 1)
    finally:
        os.close(fd)
    if not data or len(data)>MAX_BYTES or b"\0" in data:
        raise ValueError(f"{name} trống, có dữ liệu nhị phân hoặc vượt {MAX_BYTES} byte.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{name} không phải văn bản UTF-8.") from None
    import guard
    if guard.unsafe(text):
        raise ValueError(f"{name} có dấu hiệu chứa khóa hoặc mật khẩu. Hãy chọn file khác.")
    return text


def index(root):
    if (not root.is_absolute() or root.resolve()!=root
            or Path(os.fsdecode(git(root,"rev-parse","--show-toplevel").rstrip(b"\n"))).resolve()!=root):
        raise ValueError("Chọn thư mục gốc Git, không qua symlink.")
    entries = set()
    for line in git(root, "ls-files", "--stage", "-z").split(b"\0"):
        if line:
            fields, path = line.split(b"\t",1)
            mode, _, stage = fields.split()
            if stage == b"0" and mode in (b"100644", b"100755"):
                entries.add(os.fsdecode(path))
    return entries


@dataclass(frozen=True)
class Snapshot:
    files: dict
    size: int
    fingerprint: str

    def describe(self, name):
        return (f"{name} · {len(self.files)} file · {self.size} byte · #{self.fingerprint}\n"
                + "\n".join(self.files))


class Project:
    def __init__(self, entry):
        self.root = Path(entry["root"])
        entries = index(self.root)
        self.whole = entry.get("repo") is True
        if self.whole:
            names = sorted(p for p in entries if allowed(p, True))
        else:
            names = entry.get("files") or [entry["file"]]
            if any(p not in entries or not allowed(p, False) for p in names):
                raise ValueError("File phải được Git theo dõi và nằm trong phạm vi cho phép.")
        self.names = tuple(dict.fromkeys(names))
        if not self.names:
            raise ValueError("Không có file nguồn phù hợp.")
        self.branch = git(self.root,"symbolic-ref","--short","-q","HEAD",optional=True).decode(
            errors="replace").strip() or "detached"
        self.commit = git(self.root,"rev-parse","--short","--verify","HEAD",
                          optional=True).decode().strip() or "chưa commit"

    def summary(self):
        types = Counter(Path(n).suffix.lower() or "khác" for n in self.names)
        overview = ", ".join(f"{s[:20]} × {n}" for s,n in types.most_common(8))
        branch = "".join(c for c in self.branch if c.isprintable())[:100]
        return f"Git {branch} · {self.commit} · {len(self.names)} file\n{overview}"

    def page(self, number=1):
        pages = (len(self.names) + PAGE-1)//PAGE
        if not 1 <= number <= pages:
            raise ValueError(f"Chọn trang 1–{pages}.")
        start = (number-1)*PAGE
        lines = [f"Trang {number}/{pages}"]
        for i,name in enumerate(self.names[start:start+PAGE],start+1):
            lines.append(f"{i}. {name}")
        if number > 1:
            lines.append(f"/files_{number-1} ←")
        if number < pages:
            lines.append(f"/files_{number+1} →")
        return "\n".join(lines)

    def pick(self, selection):
        if selection == "all":
            names = self.names
        elif selection == "changed":
            # Paths only. Do not ask Git for file contents or run external diff tools.
            dirty = set()
            for options in ([],["--cached"]):
                out = git(self.root, "diff", "--name-only", "--no-ext-diff", "--no-textconv",
                          "--no-renames", "--diff-filter=AM", "-z", *options, "--")
                dirty.update(map(os.fsdecode, out.split(b"\0")))
            names = tuple(n for n in self.names if n in dirty)
            if not names:
                raise ValueError("Không có file mới hoặc đã sửa trong phạm vi này.")
        else:
            if not re.fullmatch(r"[1-9][0-9]{0,7}(?:,[1-9][0-9]{0,7})*", selection):
                raise ValueError("Chọn số file, ví dụ 1,3 hoặc all hoặc changed.")
            ids = list(dict.fromkeys(map(int,selection.split(","))))
            if max(ids) > len(self.names):
                raise ValueError("Số file ngoài danh sách. Xem /files.")
            names = tuple(self.names[i-1] for i in ids)
        if len(names)>MAX_FILES or sum(len(n.encode())+1 for n in names)>1100:
            raise ValueError(f"Chọn nhóm nhỏ hơn, tối đa {MAX_FILES} file và 1.100 byte tên file.")
        if not set(names) <= index(self.root):
            raise ValueError("Danh sách Git đã thay đổi. Chọn lại project.")
        files, total = {}, 0
        digest = hashlib.sha256()
        for name in names:
            text = read_file(self.root,name)
            data = text.encode()
            total += len(data)
            if total>MAX_BYTES:
                raise ValueError(f"Tổng nội dung vượt {MAX_BYTES} byte. Chọn ít file hơn.")
            files[name] = text
            digest.update(name.encode()+b"\0"+data+b"\0")
        return Snapshot(files, total, digest.hexdigest()[:12])
