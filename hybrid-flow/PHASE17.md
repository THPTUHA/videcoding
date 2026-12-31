# Phase 17 · Cài công cụ còn thiếu bằng một script

Dùng Terminal với tài khoản thường trên macOS, Ubuntu hoặc Debian, CPU ARM64 hoặc x86-64. Khi cần tải gói, máy phải có Internet và quyền cài phần mềm. Trên Linux cần Bash và quyền sudo cho gói hệ thống. Bộ cài yêu cầu Python 3.9 trở lên và Git 2.31 trở lên. Nếu kho của bản Linux quá cũ, hãy dùng bản hệ điều hành mới hơn.

## Chạy trên Mac

```bash
bash "$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
```

Nếu đã cài HybridAI, chọn **1** để thiết lập. Máy mới hiển thị thẳng các lựa chọn sau khi chuẩn bị Python. Chưa có VPS thì chọn **4** để thử Demo, trả lời **n** ở câu hỏi Docker để dùng Git và dữ liệu mẫu.

| Lựa chọn | Nơi cài công cụ |
| --- | --- |
| 1 · Local | Mac chạy bot và worker. Chọn AI và quyền sửa code trước khi ghép Telegram. |
| 2 · Cloud | Mac kết nối SSH. VPS chạy Hub, PostgreSQL và worker. Chọn AI trong phiên trên VPS. |
| 3 · Hybrid | VPS chạy Hub và PostgreSQL. Mac chạy worker, AI và kiểm thử code. |
| 4 · Demo | Mô phỏng Telegram và AI. Có thể thử thêm Hub với PostgreSQL trong Docker tạm. |

Trên Ubuntu hoặc Debian, chép đúng file vào máy rồi chạy `bash hybrid-ai-setup.sh`. Chọn **2** hoặc **4**. Máy Linux chạy dịch vụ worker nền cần có systemd user. SSH từ Mac cần tài khoản thường và đăng nhập được vào VPS. Script không tạo VPS.

## Script sẽ hỏi gì?

1. Trên Mac, nếu thiếu [Command Line Tools](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools), hoàn tất hộp thoại của Apple rồi nhấn Enter. Khi cần, script đề nghị cài [Homebrew](https://docs.brew.sh/Installation) và Python. Trên Linux, script đề nghị cài Python, venv và gói cần thiết qua apt. Các lần cài qua SSH cũng chuẩn bị tar và gzip trước khi chuyển mã.
2. Xem danh sách công cụ còn thiếu và xác nhận bằng `y`. Nhập mật khẩu quản trị trực tiếp khi hệ điều hành yêu cầu. Script kiểm tra lại sau khi cài. HybridAI dùng môi trường Python riêng với PyYAML 6.0.3.
3. Khi bật AI thật, CLI được chọn mới cần cài. Mac dùng Homebrew. Linux tải trình cài qua HTTPS từ [Codex](https://developers.openai.com/codex/cli/), [Claude Code](https://code.claude.com/docs/en/setup) hoặc [Ollama](https://docs.ollama.com/linux). Đăng nhập Codex hoặc Claude khi được hỏi. Với Ollama, xác nhận khởi động và tải model nếu cần. DeepSeek và Gemini dùng API key. Chỉ nhập khóa ở bước xác thực.
4. Hub cần Docker và Compose hỗ trợ `--wait-timeout`. Worker cần Docker khi bật sửa code thật. Mac dùng [Docker Desktop](https://formulae.brew.sh/cask/docker-desktop). Linux dùng apt và có thể thêm kho Docker cho [Ubuntu](https://docs.docker.com/engine/install/ubuntu/) hoặc [Debian](https://docs.docker.com/engine/install/debian/). PostgreSQL chạy trong container. Nếu gói Docker hiện có xung đột, script dừng và giữ gói cũ.
5. Chỉ gõ `DOCKER` nếu đồng ý cấp [quyền tương đương root cho nhóm docker](https://docs.docker.com/engine/install/linux-postinstall/). Qua SSH, script kết nối lại để kiểm tra quyền. Khi chạy trực tiếp trên Linux, đăng xuất rồi đăng nhập lại nếu có yêu cầu.
6. Nếu chọn VPN, thực hiện đăng nhập Tailscale hoặc xác nhận thiết lập WireGuard theo hướng dẫn. Tùy chọn `deps --vpn` chỉ chuẩn bị công cụ. Dùng trình thiết lập để cấu hình kết nối.

## Kiểm tra và sửa lỗi

Trên máy đã cài, chọn **14** để kiểm tra, cài phần thiếu, sửa hoặc nâng cấp trên máy đang chạy script. Chọn **2** để tiếp tục sau khi tạm dừng hoặc **12** để sửa lựa chọn đã lưu. Nếu tạm dừng trước khi có Python, chạy lại script từ đầu. Các gói đã cài được kiểm tra lại. Dùng **7** để cập nhật bản thân HybridAI.

Các lệnh dưới đây chạy trong thư mục chứa bộ cài. Lệnh đầu chỉ kiểm tra trên Mac. Cả ba lệnh sau đều hỏi trước khi thay đổi công cụ.

```bash
bash hybrid-ai-setup.sh deps --mode hybrid --ai codex,claude --code --vpn tailscale
bash hybrid-ai-setup.sh deps --mode worker --ai claude --apply
bash hybrid-ai-setup.sh deps --mode worker --ai claude --repair
bash hybrid-ai-setup.sh deps --mode worker --ai claude --upgrade
```

- `--mode hub` kiểm tra Docker và Compose trên máy chạy lệnh. Chạy trực tiếp trên VPS để kiểm tra Hub riêng. `--mode cloud` trên Mac kiểm tra công cụ kết nối. Dùng wizard để cài trên VPS qua SSH.
- `--apply` cài phần thiếu. `--repair` yêu cầu cài lại gói lỗi khi trình quản lý gói hỗ trợ. Nếu môi trường HybridAI đã cài bị hỏng, script tạo môi trường mới và xác minh trước khi chuyển sang dùng.
- `--upgrade` nâng cấp các gói đã chọn, gồm cả Git nếu do trình quản lý gói hỗ trợ. Trên Mac, công cụ đang hoạt động ngoài Homebrew được bỏ qua. Việc nâng cấp hệ điều hành và cập nhật các model Ollama được quản lý riêng.
- Khi kiểm tra đủ điều kiện chạy Python, mã thoát 0 báo đạt, 2 báo thiếu công cụ hoặc sai tham số. Mã 75 báo cần phiên đăng nhập Linux mới. Kiểm tra công cụ không xác nhận tài khoản AI hoặc quyền truy cập dự án.
- Dùng `bash hybrid-ai-setup.sh deps --help` để xem các tùy chọn. Lệnh `setup` cũ dùng cho ghép bot Mac nhanh. Chạy script không đối số để vào luồng đầy đủ.
