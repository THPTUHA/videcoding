# HybridAI Phase 9 — Bộ điều phối và worker

Một file `hybrid-ai-setup.sh` dùng được cho cả hai phía. Trên Linux, chạy qua Bash. Bộ điều phối gồm dịch vụ Telegram, hàng đợi PostgreSQL và dashboard chỉ đọc. Mỗi lệnh chỉ định chính xác worker sẽ chạy. Mac có thể ngủ sau khi đã đồng bộ danh sách dự án ít nhất một lần. Công việc dành cho Mac sẽ chờ máy kết nối lại. Worker Linux xử lý các dự án đã đăng ký riêng trên Linux.

## 1. Chạy thử ở Mac khi chưa có VPS

Cần Docker Desktop đang chạy, Git, Python 3.9+ và mạng để tải các gói phần mềm nếu chưa có trong bộ nhớ đệm.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" cloud demo
"$SETUP" cloud node-status
```

Demo dùng container và volume tạm, cổng loopback ngẫu nhiên và Git repo mẫu. Bài thử kiểm tra quyền chủ bot, duyệt trùng, xử lý khi máy mất kết nối, khởi động lại bộ điều phối, thu hồi khóa và thay đổi file. Telegram và AI được mô phỏng. Demo tự dọn dữ liệu thử, không bật LaunchAgent.

## 2. Khi có VPS

Dùng tài khoản Linux riêng có Python 3.9+, Bash, Docker Engine và Docker Compose v2 có hỗ trợ `up --wait`. Sao chép script sang thư mục nhà trên VPS. Dùng tài khoản tin cậy vì người quản trị máy chủ có thể điều phối tác vụ trên các worker. Kiểm tra chủ sở hữu bot và chỉ dùng bot AI riêng chưa chạy ở máy nào khác.

```bash
cd "$HOME"
bash hybrid-ai-setup.sh cloud up
bash hybrid-ai-setup.sh cloud status
bash hybrid-ai-setup.sh cloud bot --owner 123456789
bash hybrid-ai-setup.sh cloud add mac
```

Thay số mẫu bằng Telegram ID cá nhân của bạn. Nhập token bot ở ô ẩn trên VPS, kiểm tra tên bot và xác nhận. Lệnh `cloud add mac` hiển thị khóa worker một lần. Chuyển khóa qua kênh riêng đến ô nhập ẩn của `cloud join`. Giữ kín khóa, không đưa vào lệnh, git hoặc chat. Khi cần thay khóa, chạy `cloud revoke mac` trước khi đăng ký lại.

Docker lưu dữ liệu PostgreSQL trong volume riêng. Cấu hình và khóa nằm trong `~/.hybridai-hub`. Bảo vệ thư mục này và bản sao lưu. Dùng `cloud down` để dừng cụm và giữ volume. Chạy lại `cloud up` để khởi động hoặc cập nhật. Việc thay đổi container có thể làm gián đoạn tác vụ đang xử lý.

## 3. Ghép Mac và cấp quyền

Ví dụ dùng SSH alias `hybrid-vps`. Xác minh khóa máy chủ, đăng nhập bằng SSH key và bảo đảm phiên chạy nền có thể kết nối không cần nhập mật khẩu. Máy chủ SSH phải cho phép chuyển tiếp cục bộ, có thể giới hạn bằng `AllowTcpForwarding local` và `PermitOpen 127.0.0.1:18763` cho tài khoản worker. Không cần mở cổng nhận kết nối vào Mac.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" update
"$SETUP" cloud join hybrid-vps mac
"$SETUP" project add app "$HOME/Code/app" --file stats.py
"$SETUP" project preview app
"$SETUP" cloud share app --select 1 --allow codex,claude
"$SETUP" cloud start
"$SETUP" cloud node-status
```

Thay đường dẫn và file mẫu bằng repo Git thực tế. Bỏ qua bước `project add` nếu đã đăng ký dự án. Kiểm tra tên file và model trước khi gõ `SHARE app`. Mặc định là mô phỏng. Lệnh `cloud join` đặt lại danh sách chia sẻ trên máy đó. Worker lưu khóa trong macOS Keychain và dùng LaunchAgent riêng. Khi cập nhật worker, dừng bằng `cloud stop` sau khi các việc đã hoàn thành, chạy `update`, rồi `cloud start`.

**Chạy thật** cần đăng nhập AI trên worker. Để sửa code, cần Docker cục bộ và phải bật đề xuất sửa cho dự án. Chỉ cấp quyền cho file Python nguồn đã commit, loại trừ file test. Ví dụ dùng Claude cho cả review và sửa.

```zsh
"$SETUP" code prepare
"$SETUP" code enable app
"$SETUP" cloud share app --select 1 --allow claude --code --live
```

Quyền `cloud share --live` độc lập với chế độ của bot chạy trực tiếp trên Mac. Để ngừng chia sẻ, dùng `cloud unshare app`. Để chuyển về mô phỏng, chạy lại `cloud share` và bỏ `--live`. Phạm vi mới có hiệu lực từ lần đồng bộ tiếp theo. Việc đang chạy có thể hoàn tất. Giới hạn mặc định 5 lượt AI/ngày áp dụng theo từng máy, dùng chung ngân sách với dịch vụ cục bộ trên máy đó.

## 4. Gửi việc qua chat riêng của bot Cloud

```text
/workers
/review mac app claude Kiểm tra average khi đầu vào rỗng
/code mac app claude Trả về 0 nếu danh sách rỗng
/queue
```

Chọn Duyệt hoặc Hủy trong 5 phút, hoặc dùng nguyên lệnh kèm mã trong tin. Mỗi việc chờ tối đa 24 giờ kể từ khi tạo. Dùng `/cancel_MÃ` khi còn chờ. Hub chỉ nhận tên dự án, tên file, model, chế độ, HEAD, mã băm, yêu cầu Telegram, trạng thái và mã bản sửa. Tránh đưa bí mật vào yêu cầu. Nội dung file gửi trực tiếp từ worker đến AI khi chạy thật. Báo cáo và Git diff lưu trên worker. Kết quả review nằm trong `reports` dưới thư mục HybridAI của máy thực thi. Xem diff bằng `code diff ID`. Duyệt nhánh và đăng PR/MR là các thao tác riêng. Theo dõi issue Phase 8 vẫn thuộc dịch vụ bot cục bộ. Hai dịch vụ cần token khác nhau nếu chạy đồng thời.

Worker từ chối khi phạm vi, model, HEAD hoặc mã băm đã thay đổi. Trạng thái `stale` yêu cầu tạo lại tác vụ. Nếu mất mạng trước khi bắt đầu, quyền nhận việc hết hạn sau 60 giây và việc có thể được giao lại cho cùng worker. Sau khi đã bắt đầu, nếu không nhận được kết quả trong 15 phút, trạng thái chuyển thành `uncertain`. Kiểm tra trên máy thực thi trước khi gửi lại để tránh tốn lượt AI. Worker đang chạy việc lâu có thể hiện offline vì chỉ đồng bộ giữa các việc.

## 5. Dashboard riêng và worker Linux tùy chọn

Trên VPS, dùng `bash hybrid-ai-setup.sh cloud dashboard` để xem tài khoản và mật khẩu. Trên Mac, mở đường hầm và giữ cửa sổ Terminal đó trong lúc truy cập.

```zsh
ssh -NT -L 127.0.0.1:18764:127.0.0.1:18763 hybrid-vps
```

Mở [dashboard qua đường hầm](http://127.0.0.1:18764/) trên Mac. Hub chỉ công bố cổng trên loopback của VPS. PostgreSQL nằm trong mạng Docker riêng. Không công khai cổng 18763 hoặc 5432. Tham khảo [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/), [OpenSSH forwarding](https://man.openbsd.org/ssh#L) và [PostgreSQL 16 về khóa hàng](https://www.postgresql.org/docs/16/sql-select.html#SQL-FOR-UPDATE-SHARE).

Để chạy tác vụ ngay trên VPS, cần Git, Python với venv, tài khoản thường và một bản repo trên máy đó. Ví dụ sau dùng mô phỏng. Thay đường dẫn bằng repo của bạn. Nếu worker nằm ở máy Linux khác, dùng SSH alias thay cho `local`.

```bash
bash hybrid-ai-setup.sh cloud add linux
bash hybrid-ai-setup.sh cloud node-install
bash hybrid-ai-setup.sh cloud join local linux
bash hybrid-ai-setup.sh cloud node project add app "$HOME/Code/app" --file stats.py
bash hybrid-ai-setup.sh cloud share app --select 1 --allow deepseek
bash hybrid-ai-setup.sh cloud run
```

Dừng chạy trực tiếp bằng Ctrl+C. Trên máy có systemd user, dùng `cloud start`, `cloud node-status` và `cloud stop` để quản lý worker. Kiểm tra chính sách duy trì phiên người dùng khi đăng xuất. Khóa worker Linux nằm trong `~/.local/share/HybridAI` với quyền 0600. Khi chạy thật bằng DeepSeek, cần cung cấp `DEEPSEEK_API_KEY` trong môi trường riêng của worker. Dùng `cloud node code diff ID` để xem diff trên Linux.
