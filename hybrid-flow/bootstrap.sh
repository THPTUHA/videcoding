# Bash 3.2+. Shared by the macOS/Linux bundle and the SSH preflight.
hybrid_confirm() {
    if [[ "$hybrid_interactive" != 1 ]]; then
        printf '%s\n' "$1" 'Chạy lại script không đối số hoặc dùng deps --apply để cài phần thiếu.' >&2
        return 1
    fi
    if [[ ! -t 0 || $(id -u) == 0 ]]; then
        printf '%s\n' "$1" 'Cần tài khoản thường và Terminal tương tác để cài đặt.' >&2
        return 1
    fi
    local answer
    printf '%s [y/N] ' "$1"
    IFS= read -r answer || return 1
    [[ "$answer" == y || "$answer" == Y ]]
}

hybrid_clt() {
    /usr/bin/xcode-select -p >/dev/null 2>&1 && /usr/bin/xcrun --find git >/dev/null 2>&1
}

hybrid_brew() {
    export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
    if command -v brew >/dev/null && brew --version >/dev/null 2>&1; then return 0; fi
    local script_dir
    script_dir=$(mktemp -d) || return 1
    if ! /usr/bin/curl -q --proto '=https' --proto-redir '=https' --max-time 180 -fsSL \
        https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$script_dir/install.sh" ||
        ! /bin/bash "$script_dir/install.sh"; then
        rm -rf -- "$script_dir"
        return 1
    fi
    rm -rf -- "$script_dir"
    hash -r
    brew --version
}

hybrid_python() {
    local py
    for py in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
        if [[ "$hybrid_os" == Darwin && $(command -v "$py" || true) == /usr/bin/python3 ]] && ! hybrid_clt; then
            continue
        fi
        if "$py" -I -c 'import sys,venv,ssl,ensurepip; sys.exit(sys.version_info < (3,9))' >/dev/null 2>&1; then
            HYBRID_PYTHON=$(command -v "$py")
            return 0
        fi
    done
    return 1
}

hybrid_bootstrap() {
    local hybrid_os hybrid_cpu hybrid_interactive=0 answer distro packages="" arg mode="${1:-check}"
    hybrid_os=$(uname -s)
    hybrid_cpu=$(uname -m)
    case "$hybrid_cpu" in arm64|aarch64|x86_64|amd64) ;; *) echo "CPU chưa hỗ trợ · $hybrid_cpu" >&2; return 1 ;; esac
    case "$hybrid_os" in
        Darwin) PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.docker/bin" ;;
        Linux) PATH="$PATH:$HOME/.local/bin" ;;
        *) echo "Hệ điều hành chưa hỗ trợ · $hybrid_os" >&2; return 1 ;;
    esac
    export PATH
    case "$mode" in
        setup|remote) hybrid_interactive=1 ;;
        deps) for arg in "$@"; do
            case "$arg" in --apply|--repair|--upgrade) hybrid_interactive=1 ;; esac
        done ;;
    esac
    if [[ "$hybrid_os" == Darwin ]]; then
        if ! hybrid_clt && [[ "$hybrid_interactive" == 1 ]]; then
            hybrid_confirm "Mở trình cài Xcode Command Line Tools của Apple?" || return 1
            /usr/bin/xcode-select --install || true
            printf '%s' 'Hoàn tất cài đặt của Apple rồi nhấn Enter · '
            IFS= read -r answer || return 1
            hybrid_clt || { echo 'Command Line Tools chưa sẵn sàng. Chạy lại sau khi cài xong.' >&2; return 1; }
        fi
        if ! hybrid_python; then
            if ! command -v brew >/dev/null; then
                hybrid_confirm "Thiếu Python 3.9+. Tải và chạy bộ cài Homebrew từ github.com/Homebrew/install?" || return 1
                hybrid_brew || return 1
            fi
            hybrid_confirm "Cài hoặc nâng cấp Python 3 bằng Homebrew?" || return 1
            if brew list --versions python >/dev/null 2>&1; then
                brew upgrade python || return 1
            else
                brew install python || return 1
            fi
            hash -r
        fi
    else
        if ! hybrid_python; then packages="python3 python3-venv ca-certificates"; fi
        if [[ "$mode" == remote ]]; then
            command -v tar >/dev/null || packages="$packages tar"
            command -v gzip >/dev/null || packages="$packages gzip"
        fi
        if [[ -n "$packages" ]]; then
            distro=""
            if [[ -r /etc/os-release ]]; then
                distro=$( . /etc/os-release && printf '%s' "${ID:-}" )
            fi
            case "$distro" in ubuntu|debian) ;; *) echo 'Cần Ubuntu hoặc Debian để cài bằng apt.' >&2; return 1 ;; esac
            hybrid_confirm "Cài phần nền còn thiếu qua sudo apt-get trên $distro · $packages?" || return 1
            command -v sudo >/dev/null || { echo 'Cần quản trị viên cấp quyền sudo cho tài khoản này.' >&2; return 1; }
            sudo apt-get update || return 1
            sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove $packages || return 1
        fi
    fi
    hybrid_python || { echo 'Cần Python 3.9+ với ssl, venv và ensurepip. Hãy kiểm tra phiên bản hệ điều hành.' >&2; return 1; }
}
