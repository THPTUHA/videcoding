#!/usr/bin/env zsh
set -euo pipefail
umask 077
root=${0:A:h}
if [[ "${1:-}" == bundle ]]; then
    shift
    exec python3 -B "$root/build_installer.py" "$@"
fi
exec python3 -B "$root/hybrid-flow/deploy.py" "$@"
