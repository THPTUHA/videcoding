# Phase 18 · Quản lý phiên coding với tmux

Tính năng này mặc định tắt. Khi bật, mỗi lượt Codex hoặc Claude CLI được duyệt để sửa code có một phiên tmux riêng. Các task con trong một nhóm chạy độc lập. Một lượt xử lý xung đột hoặc review bản ghép bằng CLI cũng có phiên riêng.

## Thử ngay trên Mac

```bash
bash "$HOME/Downloads/AnhNH/hybrid-ai-setup.sh" sessions demo
```

Lệnh tạo phiên tmux thật với chương trình Python mô phỏng Codex, thử tạm dừng, tiếp tục và dừng, sau đó dọn phiên. Không cần Telegram, API key, VPS hoặc dự án Git. Cấu hình hiện tại được giữ nguyên.

Nếu thiếu tmux, mở bộ cài, chọn **15 → 4** để kiểm tra công cụ và chạy thử. Có thể dùng các lệnh sau trong thư mục chứa bộ cài.

```bash
bash hybrid-ai-setup.sh deps --mode worker --tmux
bash hybrid-ai-setup.sh deps --mode worker --tmux --apply
```

Script hỗ trợ tmux 3 trở lên, dùng Homebrew trên Mac hoặc apt trên Ubuntu và Debian. Script hỏi trước khi cài.

## Bật và tắt

- Khi thiết lập mới, chọn Codex hoặc Claude, bật AI thật và chọn quyền đề xuất sửa Python. Trình thiết lập sẽ hỏi có bật tmux trên máy đang chạy worker hay không.
- Trên máy đã cài, chọn **15 → 1** để bật, **15 → 2** để tắt. Thay đổi áp dụng từ lượt coding tiếp theo trên máy này. Lựa chọn được lưu riêng trong `tmux.json`.
- Với Local và Hybrid, bật trên Mac. Với Cloud, bật trên VPS chạy worker. Cần cập nhật cả Hub và worker lên Phase 18 để điều khiển từ Telegram. Khi nâng cấp dịch vụ đang chạy, chờ các tác vụ hoàn tất rồi khởi động lại worker để nạp mã mới.

```bash
bash hybrid-ai-setup.sh sessions on
bash hybrid-ai-setup.sh sessions
bash hybrid-ai-setup.sh sessions off
```

## Điều khiển trong chat riêng với bot

Chỉ chủ bot đã ghép mới được dùng lệnh. Gửi `/sessions` để lấy đúng mã đang chạy rồi thay `ID` trong bảng. Giữ khoảng trắng trước mã.

| Lệnh | Tác dụng |
| --- | --- |
| `/sessions` | Liệt kê phiên CLI đang mở và AI tương ứng. Cloud hiển thị cả tên worker. |
| `/status ID` | Xem trạng thái hoặc lệnh đang chờ worker xác nhận. |
| `/logs ID` | Xem tối đa 8 mốc trạng thái gần nhất theo giờ UTC. |
| `/pause ID` | Tạm dừng nhóm tiến trình CLI của riêng phiên này. |
| `/resume ID` | Cho phép phiên tiếp tục nếu cả nhóm task đang hoạt động. |
| `/stop ID` | Dừng CLI và bỏ kết quả của phiên. Trong một nhóm, task này thất bại và chặn bước tích hợp. |

Ví dụ, nếu mã nhóm là `0123456789abcdef`, lệnh `/pause 0123456789abcdef_2` tạm dừng riêng T2. Lệnh cũ `/pause_0123456789abcdef` tạm dừng cả nhóm tại các điểm kiểm tra. Dùng `/resume_0123456789abcdef` để tiếp tục cả nhóm. Hậu tố `_0` chỉ lượt review bản ghép và `_7` chỉ lượt giải quyết xung đột. Lệnh `/status` không có mã vẫn giữ chức năng cũ trên bot Local.

Trên Cloud, trạng thái cần thời gian truyền giữa worker và Hub. Kiểm tra lại bằng `/status ID`. Khi mất quyền hoặc mất kết nối Hub, worker dừng xử lý phiên và bỏ kết quả. Lệnh dừng không thu hồi được dữ liệu đã gửi cho AI hoặc chi phí đã phát sinh.

## Xem từ Terminal hoặc SSH

Trên máy chạy worker, dùng cùng tài khoản hệ điều hành với worker.

```bash
bash hybrid-ai-setup.sh sessions
bash hybrid-ai-setup.sh sessions attach ID
```

Có thể chọn **15 → 3** và nhập mã. Màn hình chỉ đọc hiển thị AI, mã phiên, trạng thái và số giây đã chạy. Nhấn **Ctrl+B**, thả phím rồi nhấn **D** để rời màn hình mà vẫn giữ phiên chạy. Có thể kết nối lại khi phiên còn hoạt động. Mỗi phiên dùng socket riêng, nên hãy dùng lệnh của bộ cài để tìm phiên.

## Giới hạn và quyền

- Telegram và màn hình tmux chỉ hiển thị tiến độ. Prompt, mã nguồn và đầu ra thô của CLI đi qua kênh riêng trên worker. Quyền gửi kết quả đã duyệt của dự án vẫn áp dụng riêng. Bot không nhận lệnh shell hoặc phím gõ từ Telegram.
- Từ Phase 19, mỗi lượt coding mặc định có 600 giây xử lý và được cộng tối đa 900 giây tạm dừng. Xem [cấu hình thời gian](PHASE19-21.md). Việc tạm dừng trên máy không đảm bảo nhà cung cấp AI dừng xử lý yêu cầu đã nhận.
- Khi CLI kết thúc, phiên được dọn. Nhật ký Local giữ tối đa 32 phiên gần nhất trong bộ nhớ của bot. Cloud lưu mốc trạng thái với tác vụ. Dùng `/queue` và `/job_MÃ` để xem các bước Git, Docker và kiểm thử sau khi CLI đã đóng.
- Review thông thường, API DeepSeek và Gemini, Ollama, Git và Docker tiếp tục dùng cơ chế cũ. LaunchAgent và systemd vẫn quản lý dịch vụ nền. Việc ngắt trình xem khác với việc dừng worker. Khi worker mất kết nối với tiến trình giám sát, phiên kết thúc.
