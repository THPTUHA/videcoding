# HybridAI

HybridAI nhận yêu cầu qua Telegram, cho phép chọn AI và yêu cầu chủ bot duyệt trước khi chạy. Worker có thể review code, thử bản sửa trong Git worktree, chạy test bằng Docker và chờ duyệt tạo nhánh.

## Chạy thử trên Mac

Sau khi clone repo, mở Terminal tại thư mục gốc. Dùng Python 3.9 trở lên để tạo bộ cài Bash độc lập.

```bash
mkdir -p dist
python3 -B build_installer.py dist/hybrid-ai-setup.sh
./dist/hybrid-ai-setup.sh
```

Trên máy mới, chọn **4 · Demo**. Nếu đã cài HybridAI, chọn **1 → 4**. Demo dùng dữ liệu mẫu, không cần tài khoản AI, Telegram hoặc VPS. Khi có Docker, chọn **17 → 4** trong menu quản lý để thử một lượt sửa lỗi và review độc lập.

File `hybrid-ai-setup.sh` ở gốc repo là script Zsh dành cho phát triển. Có thể sao chép riêng file Bash vừa tạo trong `dist/` sang máy khác. Trong các hướng dẫn bên dưới, thay đường dẫn bộ cài bằng đường dẫn thực tế trên máy.

## Cấu hình và vận hành

- [Thiết lập Local, Cloud hoặc Hybrid](hybrid-flow/PHASE10.md)
- [Công cụ cần cài](hybrid-flow/PHASE17.md) và [VPN, SSH](hybrid-flow/PHASE10.1.md)
- [Duyệt tác vụ trên Cloud](hybrid-flow/PHASE11-13.md) và [chạy nhiều task](hybrid-flow/PHASE14-16.md)
- [Phiên tmux](hybrid-flow/PHASE18.md) và [phục hồi, ngân sách, giám sát](hybrid-flow/PHASE19-21.md)
- [Build đa ngôn ngữ, phân vai AI và bộ nhớ dự án](hybrid-flow/PHASE22-24.md)
- [Tài liệu đầy đủ và các lệnh quản trị](hybrid-flow/README.md)

Dùng bot riêng và nhập token trong ô ẩn của trình cài đặt. Giữ khóa, thông tin đăng nhập và dữ liệu riêng của dự án ngoài Git. Kiểm tra phạm vi file và AI được phép nhận dữ liệu trước khi bật `LIVE`.

## Kiểm thử từ mã nguồn

```bash
cd hybrid-flow
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -B -m unittest discover -q
```
