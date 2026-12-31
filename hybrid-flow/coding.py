"""Propose scoped edits, test a detached Git tree and publish only on local approval."""
from dataclasses import dataclass
import hashlib
import io
import json
import metering
import os
import runtimes
from pathlib import Path
import re
import secrets
import subprocess
import tarfile
import tempfile

from deploy import BASE, atomic, save_json
from projects import MAX_BYTES, SECRET, Project, allowed, git, read_file

JOBS = BASE / "jobs"
IMAGE = "python@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc"
AUTHOR = ("-c", "user.name=HybridAI", "-c", "user.email=hybridai@localhost",
          "-c", "commit.gpgsign=false")


def engine():
    if not os.environ.get("DOCKER_CONTEXT") and os.environ.get("DOCKER_HOST"):
        host = os.environ["DOCKER_HOST"].strip()
        if not host.startswith("unix:///"):
            raise ValueError("Cần Docker Engine cục bộ dùng Unix socket.")
        return ["docker", "--host", host]
    try:
        host = subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            stderr=subprocess.DEVNULL, timeout=10).decode().strip()
        if not host.startswith("unix:///"):
            raise ValueError("Cần Docker Engine cục bộ trên Mac.")
        return ["docker","--host",host]
    except (OSError,subprocess.SubprocessError):
        raise ValueError("Cần Docker Engine cục bộ.") from None


def docker(pull=False,runtime=None):
    if runtime:
        cmd=engine()
        runtimes.validate(runtime)
        if runtimes.image_id(cmd,runtime["image"])!=runtime["image"]:
            raise ValueError("Image kiểm thử đã đổi.")
        return cmd
    try:
        cmd=engine()
        if pull:
            subprocess.run(cmd + ["pull", IMAGE], check=True, timeout=300)
        subprocess.run(cmd + ["image", "inspect", IMAGE], check=True,
                       capture_output=True, timeout=10)
        return cmd
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Mở Docker Desktop rồi chạy code prepare.") from None


@dataclass(frozen=True)
class Request:
    project: str
    root: Path
    base: str
    files: dict
    studio: object = None
    planning: bool = False


def head(root):
    sha = git(root, "rev-parse", "--verify", "HEAD", optional=True).decode().strip()
    if not sha:
        raise ValueError("Cần commit đầu tiên trong repo.")
    return sha


def request(name, entry, files):
    if not entry.get("coding"):
        raise ValueError("Chưa bật sửa cho dự án. Trên Mac chạy code enable " + name)
    repo = Project(entry)
    if not files or not files.keys() <= set(repo.names):
        raise ValueError("Chọn lại file từ project.")
    base = head(repo.root)
    studio=entry.get("studio",{})
    runtime=studio.get("runtime")
    profile=runtimes.check(repo.root,base,runtime)
    for path, data in files.items():
        if not runtimes.editable(path,profile):
            raise ValueError("Chọn mã nguồn "+profile+", bỏ file test và cấu hình.")
        if any(path==p or path.startswith(p+"/") for p in studio.get("protected",[])):
            raise ValueError("File thuộc phạm vi cấm sửa.")
        meta = git(repo.root, "ls-tree", base, "--", path).partition(b"\t")[0].split()
        if (read_file(repo.root, path) != data or len(meta) != 3
                or meta[0] not in (b"100644", b"100755")
                or meta[2] != git(repo.root, "hash-object", "--stdin", input_data=data.encode()).strip()
                or git(repo.root, "diff", "--cached", "--name-only", base, "--", path)):
            raise ValueError("File đã thay đổi hoặc chưa commit. Chọn lại từ HEAD.")
    return Request(name, repo.root, base, files.copy(),studio or None)


def edit(files, response):
    import providers
    error = ValueError("AI trả bản sửa sai định dạng, vượt giới hạn hoặc ngoài phạm vi.")
    if not isinstance(response, str) or len(response) > 120000:
        raise error
    try:
        data = providers.parse_json(response)
    except (ValueError, RecursionError):
        raise error from None
    if not isinstance(data, dict) or set(data) != {"edits"}:
        raise error
    edits = data["edits"]
    if not isinstance(edits, list) or not 1 <= len(edits) <= 32:
        raise error
    result = files.copy()
    for part in edits:
        if (not isinstance(part, dict) or set(part) != {"path", "old", "new"}
                or not all(isinstance(v, str) for v in part.values())):
            raise error
        path, old, new = part["path"], part["old"], part["new"]
        if path not in files or not old or result[path].count(old) != 1:
            raise error
        text = result[path].replace(old, new, 1)
        if not text.strip() or "\0" in text or SECRET.search(text):
            raise error
        result[path] = text
    if result == files or sum(len(s.encode()) for s in result.values()) > MAX_BYTES * 2:
        raise error
    return result


def archive(root, tree, profile="unittest"):
    # Only Git blobs, never the host checkout, .git, symlinks or untracked files.
    entries = []
    total = 0
    for row in git(root, "ls-tree", "-rlz", tree).split(b"\0"):
        if not row:
            continue
        meta, raw = row.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        name = raw.decode(errors="surrogateescape")
        if kind != b"blob" or not runtimes.include(name,profile) or not (allowed(name, False) or runtimes.safe_dotfile(name, profile)):
            continue
        if mode not in (b"100644", b"100755"):
            raise ValueError("Không hỗ trợ symlink trong bộ test.")
        total += int(size)
        size_limit,count_limit=(16,2000) if profile=="unittest" else (64,10000)
        if total > size_limit*1024*1024 or len(entries)>=count_limit:
            raise ValueError("Bộ mã vượt giới hạn của môi trường test.")
        entries.append((name, oid, int(size)))
    blobs = io.BytesIO(git(root, "cat-file", "--batch",
                           input_data=b"".join(oid+b"\n" for _,oid,_ in entries)))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, oid, size in entries:
            if blobs.readline().split() != [oid, b"blob", str(size).encode()]:
                raise ValueError("Git trả dữ liệu không khớp.")
            info = tarfile.TarInfo(name)
            info.size = size
            tar.addfile(info, blobs)
            if blobs.read(1) != b"\n":
                raise ValueError("Git trả dữ liệu bị thiếu.")
    return buf.getvalue()


RUNNER = """
import sys, unittest
sys.path.insert(0, '/work')
suite = unittest.defaultTestLoader.discover('.')
result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.wasSuccessful() or result.testsRun <= len(result.skipped):
    sys.exit(1)
print('HYBRID_TESTS_PASSED', flush=True)
"""


def test_tree(payload,runtime=None):
    profile=runtimes.validate(runtime)
    cmd = docker(runtime=runtime) if runtime else docker()
    name = "hybrid-test-" + secrets.token_hex(12)
    args = cmd + ["run", "--name", name, "--rm", "-i", "--pull=never", "--network=none",
                  "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
                  "--read-only", "--memory=512m", "--cpus=1", "--pids-limit=64",
                  "--log-driver=none", "--tmpfs=/work:size=64m,mode=1777",
                  "--tmpfs=/tmp:size=16m,mode=1777", "-w", "/work", "--entrypoint=/bin/sh",
                  IMAGE, "-c", 'tar xf - || exit 1\npython -IB -c "$1" >/tmp/log 2>&1\n'
                  'rc=$?\ntail -c 8192 /tmp/log\nexit "$rc"', "test", RUNNER]
    if runtime:
        # No bind mounts, network access or repository-selected Docker flags.
        args=args[:args.index(IMAGE)]
        for old,new in (("--memory=512m","--memory=4g"),("--cpus=1","--cpus=2"),
                        ("--pids-limit=64","--pids-limit=384"),
                        ("--tmpfs=/work:size=64m,mode=1777","--tmpfs=/work:size=3g,mode=1777,exec"),
                        ("--tmpfs=/tmp:size=16m,mode=1777","--tmpfs=/tmp:size=512m,mode=1777,exec")):
            args[args.index(old)]=new
        args+= [runtime["image"],"-c",'tar xf - || exit 1\n/bin/sh -c "$1" >/tmp/log 2>&1\n'
                'rc=$?\ntail -c 8192 /tmp/log\nexit "$rc"',"test",runtimes.command(profile)]
    limit=metering.policy()["test"]
    try:
        proc = subprocess.run(args, input=payload, capture_output=True, timeout=limit)
        marker = b"HYBRID_TESTS_PASSED\n"
        passed = proc.returncode == 0 and proc.stdout.endswith(marker)
        return passed, (proc.stdout.removesuffix(marker) + proc.stderr)[-8192:]
    except subprocess.TimeoutExpired:
        return False, f"Timeout ({limit}s)".encode()
    finally:
        subprocess.run(cmd + ["rm", "-f", name], capture_output=True, timeout=15)


def diff(root, base, tree):
    return git(root, "-c", "color.ui=false", "diff", "--no-ext-diff", "--no-textconv",
               "--no-renames", "--text", "--full-index", base, tree, "--")


def execute(req, response, jobs=None, progress=None):
    return test_changes(req,edit(req.files,response),jobs,progress)


def test_changes(req,changes,jobs=None,progress=None,*,component=False,review_required=False):
    """Build an isolated tree for a validated set of replacements."""
    import guard
    if (not changes or not changes.keys()<=req.files.keys() or
            sum(len(v.encode()) for v in changes.values())>MAX_BYTES*2):
        raise ValueError("Bản sửa ngoài phạm vi hoặc quá lớn.")
    if any(guard.unsafe(text) for text in changes.values()):
        raise ValueError("Bản sửa có dấu hiệu chứa khóa.")
    if head(req.root) != req.base:
        raise ValueError("HEAD đã đổi, hãy tạo yêu cầu mới.")
    with tempfile.TemporaryDirectory(prefix="hybrid-code-") as tmp:
        work = Path(tmp).resolve() / "tree"
        git(req.root, "worktree", "add", "--detach", "--no-checkout", str(work), req.base)
        try:
            # Populate only selected files. Avoid checkout/smudge filters from repository config.
            git(work, "read-tree", req.base)
            for name, text in changes.items():
                if text == req.files[name]:
                    continue
                mode = git(work, "ls-tree", req.base, "--", name).split()[0]
                if mode not in (b"100644", b"100755"):
                    raise ValueError("File Git không hợp lệ.")
                path = work / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text.encode())
                oid = git(work, "hash-object", "-w", "--no-filters", "--", name).decode().strip()
                git(work, "update-index", "--cacheinfo", mode.decode(), oid, name)
            tree = git(work, "write-tree").decode().strip()
            patch = diff(work, req.base, tree)
            if not patch:
                raise ValueError("Bản sửa trống.")
            runtime=(req.studio or {}).get("runtime")
            profile=runtimes.check(work,tree,runtime)
            payload = archive(work, tree,profile)
            if progress:
                progress("Chạy "+profile+" trong Docker")
            passed,log=test_tree(payload,runtime) if runtime else test_tree(payload)
        finally:
            git(req.root, "worktree", "remove", "--force", str(work))
    if component:
        return passed
    job = (jobs or JOBS) / secrets.token_hex(8)
    job.mkdir(parents=True, mode=0o700)
    atomic(job/"change.patch", patch)
    atomic(job/"test.log", log)
    save_json(job/"job.json", dict(project=req.project, root=str(req.root), base=req.base,
              studio=guard.fingerprint(req.studio or {}),tree=tree, paths=list(req.files), digest=hashlib.sha256(patch).hexdigest(),
              state=("reviewing" if review_required else "ready") if passed else "failed"))
    return job, passed


def display(raw):
    return "".join(c if c.isprintable() or c in "\n\t" else ascii(c)
                   for c in raw.decode(errors="replace"))


def inspect_job(key, action, registry, jobs=None):
    if not key or not re.fullmatch("[0-9a-f]{16}", key):
        raise ValueError("Mã yêu cầu không hợp lệ.")
    job = (jobs or JOBS)/key
    if not (job/"job.json").is_file():
        raise ValueError("Không có yêu cầu này.")
    data = json.loads((job/"job.json").read_text())
    if action == "reject":
        if data["state"] not in ("ready", "failed"):
            raise ValueError("Yêu cầu đã xử lý.")
        data["state"] = "rejected"
        save_json(job/"job.json", data)
        return "Đã từ chối bản sửa."
    patch = (job/"change.patch").read_bytes()
    if hashlib.sha256(patch).hexdigest() != data["digest"]:
        raise ValueError("Diff đã thay đổi.")
    if action == "diff":
        return (f"{data['project']} · {data['base'][:12]} · {data['state']}\n"
                + display((job/"test.log").read_bytes()) + "\n"
                + ("Review · "+display((job/"review.txt").read_bytes())+"\n" if (job/"review.txt").is_file() else "")
                + display(patch))
    if action != "approve" or data["state"] != "ready":
        raise ValueError("Chỉ duyệt một lần cho bản đã qua test.")
    entry = registry.get(data["project"], {})
    if not entry.get("coding") or data["root"] != entry.get("root"):
        raise ValueError("Dự án đã bị tắt hoặc thay đổi.")
    import guard
    if data.get("studio",guard.fingerprint({}))!=guard.fingerprint(entry.get("studio",{})):
        raise ValueError("Chính sách dự án đã đổi. Cần kiểm thử và duyệt lại.")
    root = Path(data["root"])
    base, tree = data["base"], data["tree"]
    if head(root) != base or not re.fullmatch("[0-9a-f]{40,64}", tree):
        raise ValueError("HEAD hoặc mã bản sửa đã đổi. Tạo lại yêu cầu.")
    changed = git(root, "diff", "--no-renames", "--name-only", "-z", base, tree, "--")
    paths = {p.decode() for p in changed.split(b"\0") if p}
    if not paths or not paths <= set(data["paths"]) or diff(root, base, tree) != patch:
        raise ValueError("HEAD, phạm vi hoặc nội dung đã đổi. Tạo lại yêu cầu.")
    request(data["project"], entry, {name: read_file(root, name) for name in paths})
    branch = "hybrid-ai/" + key
    commit = git(root, *AUTHOR, "commit-tree", tree, "-p", base, "-m",
                 "HybridAI proposal " + key).decode().strip()
    git(root, "branch", branch, commit)
    data["state"] = "approved"
    data["commit"] = commit
    save_json(job/"job.json", data)
    return f"Đã tạo nhánh {branch}. Chưa checkout, merge hoặc push."


def demo_repo(root):
    git(root, "init", "-q", "--template=")
    (root/"stats.py").write_text("def average(xs):\n    return sum(xs) / len(xs)\n")
    (root/"test_stats.py").write_text(
        "import unittest\nfrom stats import average\nclass Tests(unittest.TestCase):\n"
        "    def test_empty(self): self.assertEqual(average([]), 0)\n"
        "    def test_values(self): self.assertEqual(average([2,4]), 3)\n")
    git(root, "add", ".")
    git(root, *AUTHOR, "commit", "-qm", "sample")
    entry = dict(root=str(root), file="stats.py", coding=True)
    return entry


def demo_patch(entry, jobs):
    req = request("sample", entry, Project(entry).pick("all").files)
    response = json.dumps({"edits":[dict(path="stats.py", old="return sum(xs) / len(xs)",
                                         new="return sum(xs) / len(xs) if xs else 0")]})
    return execute(req, response, jobs)


def demo():
    with tempfile.TemporaryDirectory(prefix="hybrid-demo-") as tmp:
        root = Path(tmp).resolve()
        entry = demo_repo(root)
        job, passed = demo_patch(entry, root/"jobs")
        print("Đề xuất mô phỏng · Git và Docker thật · repo tạm")
        print(display((job/"test.log").read_bytes()))
        print(display((job/"change.patch").read_bytes()))
        if not passed or git(root, "diff", "--name-only", "HEAD", "--", "stats.py"):
            raise ValueError("Demo chưa đạt.")
