# Phase 19–21 · Phục hồi công việc, ngân sách và giám sát

## Bắt đầu trên Mac

Chạy bộ cài đã cập nhật trong Terminal.

```zsh
"$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
```

Chọn **16 → 5** để thử trong thư mục tạm. Demo dùng lại kết quả T1, chặn T3 khi hết ngân sách và mô phỏng lỗi khởi động lặp. Demo chạy cục bộ, không cần bot, API key hay VPS.

Chọn **16 → 3** để điều chỉnh thời gian chờ, đặt hạn mức, bật lưu checkpoint hoặc cho phép tự khởi động lại Docker và VPN. Xem lại giá trị rồi xác nhận lưu. Các tùy chọn tự phục hồi mặc định tắt. Mục **16 → 1** xem trạng thái, **16 → 2** xem mức sử dụng và **16 → 4** kiểm tra công cụ cho các dịch vụ đã cấu hình.

Các lệnh tương đương có thể chạy riêng trên từng worker.

```zsh
p="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$p" ops demo
"$p" ops status
"$p" ops check
"$p" ops budget
"$p" ops set --help
```

## 19 · Công việc dài và phục hồi

| Tham số | Mặc định | Khoảng cho phép, giây |
|---|---:|---:|
| `--review` | 180 | 30–3600 |
| `--plan` | 180 | 30–3600 |
| `--code` | 600 | 30–3600 |
| `--test` | 90 | 30–900 |
| `--pause` | 900 | 0–3600 |

Các giới hạn áp dụng từng lượt. Khi dùng tmux cho coding, phần tạm dừng được cộng thêm đến mức `--pause` tính gộp trong phiên. Hub tính thời hạn theo loại việc, số task và cấu hình lúc bắt đầu. Mức tối thiểu là 15 phút cho việc đơn và 60 phút cho batch. Hub chỉ nhận thời hạn tối đa 24 giờ.

Ví dụ cho phép tiếp tục việc đủ điều kiện và tăng thời gian coding lên 20 phút.

```zsh
"$p" ops set --recover on --code 1200 --test 180 --pause 900
```

- **Local** áp dụng cho review và coding thật đã duyệt trong hàng đợi Telegram, với dự án Git có bản chụp tập tin. Khi bot khởi động lại, worker kiểm tra chủ sở hữu, phiên bản, quyền, dự án, commit, nội dung file và lựa chọn AI. File mẫu, nội dung đơn lẻ ngoài dự án và issue không tự chạy lại.
- **Cloud** đối soát khi worker kết nối lại. Hub phải xác nhận đúng worker, mã tác vụ, phiếu còn hiệu lực và quyền thực hiện. Nếu worker đã lưu thông báo hoàn tất thì chỉ gửi lại thông báo đó. Cập nhật Hub và worker cùng phiên bản trước khi bật tính năng.
- Worker dùng lại câu trả lời AI đã lưu. Bước kiểm tra Git, chạy test và tạo báo cáo có thể chạy lại. Khi chưa rõ AI đã xử lý xong hay chưa, hệ thống dừng để người dùng kiểm tra. Không tự chạy lại thao tác tạo nhánh, đăng PR/MR hay tác vụ từ issue.
- Nếu thấy `interrupted` hoặc `uncertain`, kiểm tra Git, diff, báo cáo và trạng thái trên nhà cung cấp trước khi giao lại. Tắt bằng `"$p" ops set --recover off`. Tắt phục hồi không hủy công việc đang chạy.

Checkpoint có thể chứa yêu cầu, trả lời AI kèm mã nguồn và phiếu Cloud. Thư mục `checkpoints` có quyền `0700`, file `0600`. Dữ liệu lưu dạng JSON trên đĩa. Worker xóa bản ghi khi hoàn tất hoặc hủy. Bản ghi đủ 24 giờ hết hiệu lực và được dọn ở lần quét phục hồi tiếp theo. Lệnh xem trạng thái chỉ đọc.

## 20 · Hạn mức theo worker

Ví dụ dưới đây dùng giá minh họa. Thay bằng mức dự toán cho từng AI bạn cho phép.

```zsh
"$p" ops set --monthly 100 --task 4 \
  --rate codex=1500 --rate claude=2500 --rate deepseek=500 \
  --day-vnd 10000 --month-vnd 150000 --task-vnd 6000
```

- Giới hạn lượt theo ngày được giữ từ thiết lập ban đầu, mặc định 5. Các giới hạn bổ sung có giá trị 0 sẽ tắt. Lượt và tiền được ghi trước khi gọi AI, kể cả khi yêu cầu sau đó thất bại. Các task con của batch dùng chung hạn mức của batch. Dữ liệu chi tiết đặt lại khi đổi tháng theo ngày trên worker. Khi nâng cấp từ bản cũ chỉ có thể kế thừa số lượt của ngày hiện tại nếu đã ghi nhận.
- Khi bật hạn mức VND, mọi AI được sử dụng phải có giá. Đặt `--rate ollama=0` nếu muốn ghi nhận 0 đồng mỗi lượt hoặc `--rate ollama=-` để xóa giá. **Số VND là dự toán theo lượt. Xem hóa đơn thực tế ở nhà cung cấp.**
- Cảnh báo khi vượt mốc 80%, 90% và 100%. Worker chặn yêu cầu sẽ vượt trần. Một số lỗi xác thực hoặc hạn mức khiến AI tạm nghỉ 60–300 giây. Chế độ Dự phòng chỉ thử AI khác trong danh sách đã duyệt.
- Bộ đếm chỉ cộng token nếu phản hồi có số liệu từ [DeepSeek](https://api-docs.deepseek.com/api/create-chat-completion), [Gemini](https://ai.google.dev/api/generate-content) hoặc [Ollama](https://docs.ollama.com/api/chat). Codex và Claude CLI hiện ghi lượt và dự toán. Cột số lượt có số liệu cho biết phạm vi đo token.
- Telegram Local dùng `/budget`, `/budget ID` và `/health`. Hub hỗ trợ `/budget` để xem lượt còn lại và phần trăm cao nhất trong các hạn mức ngày hoặc tháng của từng worker, cùng `/health` để xem tình trạng. Trên máy chạy task, dùng `"$p" ops budget ID` với mã thật để xem chi tiết.

## 21 · Giám sát dịch vụ

Bộ giám sát hoạt động cùng bot và Cloud worker. Khoảng 90 giây một lần, nó kiểm tra công cụ AI đã chọn, Docker nếu cần coding và VPN nếu đã cấu hình. Kiểm tra đăng nhập không gửi prompt trả phí. Khi dịch vụ đang dừng, dữ liệu có thể trống hoặc cũ. Sau 240 giây, màn hình trạng thái đánh dấu dữ liệu cũ.

- `"$p" ops set --docker on` cho phép mở Docker Desktop trên Mac hoặc yêu cầu systemd bật Docker trên Linux với quyền sẵn có.
- `"$p" ops set --vpn on` cho phép bật lại Tailscale đang dừng hoặc dùng profile WireGuard HybridAI khớp IP máy chủ. Nếu thiếu quyền hoặc cần đăng nhập, xử lý trực tiếp trên máy.
- `"$p" ops set --docker off --vpn off` tắt hai tùy chọn này. Mỗi loại được thử phục hồi tối đa 3 lần trong 10 phút, cách nhau ít nhất 90 giây. Bot và worker có giới hạn riêng cho các lần khởi động lặp. Sau khi khắc phục lỗi, bật lại dịch vụ qua menu **4**.

Cấu hình `ops.json`, bộ đếm `usage.json` và trạng thái nằm trong `~/Library/Application Support/HybridAI` trên Mac hoặc `~/.local/share/HybridAI` trên Linux. Mỗi worker có ngân sách riêng. Kiểm thử Cloud cục bộ dùng Docker và PostgreSQL. Khi có VPS, cần kiểm tra riêng kết nối VPN, dịch vụ nền, ghép Telegram và một tác vụ thật đã duyệt.
