# HybridAI · Trình cài đặt từng bước

Mở Terminal trên Mac và chạy một lệnh.

```zsh
"$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
```

Nếu máy đã cài, chọn **1** để thiết lập hoặc đổi cấu hình. Máy mới hiện thẳng phần chọn kiến trúc. Nhấn Enter để dùng giá trị trong ngoặc vuông. Dùng Ctrl+C để tạm dừng, hoặc gõ `:q` trong ô văn bản thông thường. Chạy lại cùng script, chọn **2** để tiếp tục. Mục **12** cho phép sửa một bước đã lưu và làm lại các bước phía sau.

Từ Phase 22, xem [môi trường đa ngôn ngữ, phân vai và ghi chú](PHASE22-24.md) để chọn thêm công cụ test. Hướng dẫn Python bên dưới mô tả lựa chọn mặc định.

## Chọn nơi chạy

| Phím | Chế độ | Phù hợp khi |
|---|---|---|
| 1 | Local | Mac chạy bot và thực thi tác vụ. Cần Mac thức và có mạng. |
| 2 | Cloud | VPS Linux chạy Hub và worker. Các câu hỏi về AI và repo được trả lời trong phiên SSH trên VPS. |
| 3 | Hybrid | VPS chạy bot và PostgreSQL. Mac chủ động kết nối để nhận việc đã duyệt. |
| 4 | Demo | Dùng Git mẫu và Telegram, AI mô phỏng. Không cần VPS, token hoặc tài khoản AI. |

**Khi chưa có VPS**, chọn Demo. Nếu có Docker Desktop, trả lời `y` để thử thêm PostgreSQL, duyệt, xếp hàng, mất kết nối và khởi động lại. Script tạo cụm thử riêng trên máy rồi dọn tài nguyên của phiên đó. Chọn `n` để chỉ thử luồng cục bộ. Demo không bật dịch vụ nền.

## Cấu hình lần đầu

1. Dùng tài khoản thường và Terminal tương tác. [Phase 17](PHASE17.md) hỗ trợ cài Python, Git và các công cụ còn thiếu. Script cài môi trường Python riêng và kiểm thử phiên bản mới trước khi kích hoạt. Trên Mac có Homebrew, script có thể đề nghị cài [Codex](https://formulae.brew.sh/cask/codex), [Claude Code](https://formulae.brew.sh/cask/claude-code) hoặc [Docker Desktop](https://formulae.brew.sh/cask/docker-desktop). Xác nhận khi muốn cài. Một số bước đăng nhập và cấp quyền cần thực hiện trực tiếp.
2. Với Cloud hoặc Hybrid, nhập SSH alias hoặc `user@host`, cổng và đường dẫn key nếu cần. Xác minh máy chủ, gõ `VPS` để cho phép cài. Chỉ dùng VPS do bạn quản lý. Máy đích cần tài khoản Linux thường có quyền Docker, Python với venv, Git, tar và Docker Compose v2. Trên Ubuntu hoặc Debian có thể chọn cài các gói thiếu bằng apt và sudo. Việc thêm người dùng vào nhóm Docker cần xác nhận riêng. SSH cần cho phép chuyển tiếp tới `127.0.0.1:18763` cho Hybrid và đăng nhập bằng key không cần tương tác khi chạy nền. Hub được bật ở bước này. Cấu hình và dữ liệu của Hub được giữ khi tạm dừng.
3. Tạo bot riêng bằng `/newbot` trong @BotFather. Không dùng bot cảnh báo hoặc token đang do dịch vụ khác đọc. Điền token vào ô ẩn, mở liên kết riêng và bấm Start trong 5 phút. Nếu đồng ý gửi một tin thử, bấm **Xác nhận kết nối** trong 90 giây. Chế độ mô phỏng của Local, Cloud và Hybrid vẫn dùng Telegram thật. Chỉ Demo bỏ qua Telegram.
4. Với worker Cloud hoặc Hybrid, đặt tên và gõ `JOIN`. Script cấp khóa riêng và kiểm tra kết nối. Không cần chép khóa thủ công. Nếu ghép sang VPS khác, dừng và ngắt ghép worker cũ. Thu hồi khóa cũ ở mục quản lý VPS.
5. Chọn AI, ví dụ `codex,claude,deepseek`. Có thể giữ model mặc định. Codex và Claude dùng CLI, DeepSeek và Gemini dùng API key, Ollama cần model cục bộ. Với bot Local có nhiều AI, thứ tự nhập được dùng cho kiểm tra chéo và tùy chọn dự phòng. Cloud và Hybrid chọn một AI cho từng lệnh. Mặc định mô phỏng. Bước kiểm tra API key chỉ xác nhận có khóa, không gọi thử tính phí.
6. Nhập tên dự án, thư mục gốc repo Git trên máy thực thi, sau đó chọn số file như `1,3`. Dùng `p2` để xem trang thứ hai. Có thể thêm nhiều dự án. Với dự án đã đăng ký, chọn trong phạm vi có sẵn. Mỗi nhóm tối đa 12 file, tổng nội dung 48.000 byte.
7. Chọn review hoặc review kèm đề xuất sửa Python. Quyền áp dụng cho các dự án trong lần thiết lập này. Để sửa, chọn file nguồn Python đã commit và bỏ file test. Chạy thật cần Docker trên worker. Duyệt tạo nhánh và đăng PR/MR là các thao tác riêng.
8. Chọn hạn mức chung theo máy từ 1 đến 100 lượt AI mỗi ngày, mặc định 5. Số tác vụ đồng thời trên máy từ 1 đến 3. Mỗi worker Cloud hiện nhận lần lượt từng việc. Việc tăng hạn mức không xóa lượt đã dùng. Chọn có tự khởi động dịch vụ hay không. Mac dùng LaunchAgent, Linux dùng systemd user. Để Linux hoạt động sau khi đăng xuất, kiểm tra chính sách duy trì phiên người dùng của VPS.
9. Đọc lại máy đích, AI, danh sách file, quyền và hạn mức. Gõ `APPLY` cho mô phỏng hoặc `LIVE` cho AI thật. Quyền trên worker Cloud độc lập với chế độ bot Mac. Cấu hình bot Local giới hạn dự án Telegram theo danh sách vừa chọn. Các đăng ký Git khác vẫn còn trên máy.

## Thử trên Telegram sau khi bật

Bot Local nhận `/projects`, sau đó chọn dự án và gửi `/task Kiểm tra lỗi logic`. Chọn AI rồi duyệt. Nếu nút không phản hồi, dùng lệnh duyệt kèm mã trong cùng tin nhắn.

Với Cloud hoặc Hybrid, gửi `/workers` và đợi worker báo tên dự án. Thay `mac`, `app` và `claude` bằng giá trị đã đăng ký.

```text
/review mac app claude Kiểm tra lỗi logic
/queue
```

## Quản lý và phục hồi

- Mục 3 kiểm tra trạng thái. Mục 4 bật, dừng, ngắt ghép worker hoặc quản lý bot Mac. Mục 5 quản lý Hub đã lưu. Mục 6 kiểm tra bản cài và kết nối đã ghép. Mục 7 cập nhật chương trình.
- Mục 8 và 9 sao lưu, phục hồi cấu hình cục bộ. Bản sao chứa đăng ký dự án, model, hạn mức và tham chiếu khóa. Không chứa giá trị khóa, báo cáo, Git repo hoặc dữ liệu PostgreSQL. Sau khôi phục, kiểm tra quyền trước khi bật dịch vụ lại.
- Nếu bước áp dụng lỗi, script khôi phục cấu hình cục bộ và thử đưa dịch vụ về trạng thái trước đó. Các gói đã cài, khóa đã lưu và thay đổi trên VPS được giữ. Mục 10 đổi lại phiên bản chương trình trên Mac. Mục 11 dừng và chuyển thư mục dữ liệu sang kho lưu trữ cục bộ, giữ Keychain và Hub.
- Tiến độ cục bộ nằm trong `~/Library/Application Support/HybridAI/wizard.json` trên Mac hoặc `~/.local/share/HybridAI/wizard.json` trên Linux. Không cần chỉnh file này. Khóa lưu trong Keychain trên Mac hoặc file riêng có quyền 0600 trên Linux.
- Các lệnh cũ vẫn dùng được. `wizard new` mở thẳng phần chọn kiến trúc. `wizard resume` tiếp tục lần cài dở. `setup` vẫn là lệnh ghép nhanh bot Mac của phiên bản trước.
