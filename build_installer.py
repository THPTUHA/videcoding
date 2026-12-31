"""Build a portable Bash single-file installer with literal, quoted here-documents."""
from pathlib import Path
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parent / "hybrid-flow"
MARKER = "# HybridAI managed installer v2"
HEADER = r"""#!/usr/bin/env bash
# HybridAI managed installer v2
if [ -z "${BASH_VERSION:-}" ]; then exec /bin/bash "$0" "$@"; fi
set -euo pipefail
umask 077
if [[ "${1:-}" == legacy ]]; then
    old="$0.original"
    [[ -f "$old" ]] || { echo "Không có bản gốc cạnh script." >&2; exit 1; }
    shift
    exec /bin/zsh "$old" "$@"
fi
work=$(mktemp -d "${TMPDIR:-/tmp}/hybrid-setup.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
"""


def build(target):
    if target.is_symlink() or target.resolve() == SOURCE.parent / "hybrid-ai-setup.sh":
        raise ValueError("Không ghi đè symlink hoặc script phát triển.")
    sys.path.insert(0, str(SOURCE))
    import deploy
    assets = ["bootstrap.sh", "providers.yaml", "requirements.txt", "dashboard.html", "dashboard.css", "dashboard.js"]
    paths = sorted([*SOURCE.glob("*.py"), *(SOURCE / name for name in assets)])
    names = {path.name for path in paths}
    manifest = set(deploy.FILES)
    if names != manifest:
        extra = sorted(names - manifest)
        missing = sorted(manifest - names)
        raise ValueError(f"Danh sách file đóng gói không khớp deploy.FILES (thừa={extra}, thiếu={missing}).")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(HEADER)
        for path in paths:
            name = path.name
            if not name.replace(".", "").replace("_", "").isalnum():
                raise ValueError("Tên file không hợp lệ.")
            text = path.read_text(encoding="utf-8")
            delimiter = "HYBRID_EOF_" + name.replace(".", "_")
            if delimiter in text.splitlines():
                raise ValueError("Trùng dấu kết thúc heredoc")
            body = text[:-1] if text.endswith("\n") else text
            out.write(f"""cat > "$work/{name}" <<'{delimiter}'\n{body}\n{delimiter}\n""")
        out.write(r"""source "$work/bootstrap.sh"
if [[ $# -eq 0 ]]; then set -- wizard; fi
case "$1" in
    wizard|setup|install|update) hybrid_bootstrap setup ;;
    deps) hybrid_bootstrap "$@" ;;
    *) hybrid_bootstrap check ;;
esac
"$HYBRID_PYTHON" -B "$work/deploy.py" "$@"
""")
    try:
        subprocess.run(["/bin/bash", "-n", tmp], check=True)
        if target.exists() and MARKER not in target.read_text(encoding="utf-8")[:100]:
            backup = Path(str(target) + ".original")
            with backup.open("xb") as dest, target.open("rb") as src:
                shutil.copyfileobj(src, dest)
            backup.chmod(0o700)
            print(f"Đã sao lưu tại {backup}")
        tmp.chmod(0o700)
        os.replace(tmp, target)
        print(f"Đã đóng gói {target}")
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    build(parser.parse_args().target)
