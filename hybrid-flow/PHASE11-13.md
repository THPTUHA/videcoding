# HybridAI · Phase 11–13

## Chạy trên Mac

Mở Terminal và chạy bộ cài đã đóng gói.

~~~zsh
"./dist/hybrid-ai-setup.sh"
~~~

- **Chưa có VPS** → Chọn **1 → 4** để chạy Demo. Nếu là lần cài đầu tiên, chọn **4** ở màn hình kiến trúc. Có thể chạy thẳng bằng lệnh bên dưới khi Docker đang hoạt động.
- **Có VPS** → Chọn **1 → 3** cho Hybrid, Hub trên VPS và worker trên Mac. Chọn **1 → 2** cho Cloud nếu cả hai cùng chạy trên VPS. Chuẩn bị một bot Telegram riêng và repo Git có commit. Dùng tài khoản Linux thường có quyền Docker. Chọn cách kết nối SSH hoặc VPN ở bước cài Hub.
- **Đã có Hub cũ** → Cập nhật Hub qua **5 → 2**, sau đó chạy lại phần thiết lập worker để cấp quyền mới. Cấu hình cũ giữ phạm vi review và tạo bản sửa đã có.

~~~zsh
SETUP="./dist/hybrid-ai-setup.sh"
"$SETUP" cloud demo
~~~

Demo dùng PostgreSQL 16 và Hub trong Docker tạm. Telegram, nhà cung cấp AI và API mở bản nháp được mô phỏng. Nếu thiếu image Python đã ghim, demo bỏ qua ca chạy test Python trong Docker. Chạy thêm lệnh dưới đây rồi chạy lại demo để kiểm tra phần đó.

~~~zsh
"$SETUP" code prepare
~~~

## Phase 11 · Từ yêu cầu đến bản nháp

Trong chat riêng của chủ bot, gửi `/workers` rồi `/task Kiểm tra average khi danh sách rỗng`. Chọn máy và dự án, sau đó chọn AI và thao tác. Mỗi lần duyệt có hiệu lực 5 phút. Việc đã xếp hàng có thể chờ máy tối đa 24 giờ. Nút chỉ dùng được trên đúng tin nhắn. Khi ứng dụng không gửi được thao tác bấm, sao chép toàn bộ lệnh `/approve_…` hoặc `/cancel_…` trong tin.

| Lệnh mẫu | Kết quả |
|---|---|
| `/review mac app claude Xem lỗi biên` | Báo cáo trên worker. Có thể gửi trích đoạn qua Hub. |
| `/plan mac app codex Xử lý danh sách rỗng` | Duyệt lập kế hoạch trước, sau đó duyệt riêng yêu cầu sửa. |
| `/code mac app deepseek Sửa average` | Đề xuất sửa Python trong Git worktree và chạy unittest trong Docker. |
| `/queue` và `/job_MÃ` | Xem hàng đợi, kết quả và bước gần nhất. |
| `/pause_MÃ`, `/resume_MÃ`, `/cancel_MÃ` | Điều khiển việc đang chờ trước khi worker nhận. |
| `/retry_MÃ` | Tạo yêu cầu mới cần duyệt trong vòng 24 giờ đối với việc thông thường đã lỗi, hủy, hết hạn hoặc đổi phạm vi. |

Thay `mac`, `app`, AI và mã bằng giá trị thật. Chỉ gửi mã nguồn khi duyệt thao tác cần mã nguồn ở chế độ thật. Lập kế hoạch dùng yêu cầu, nội dung issue nếu có và tên file. Mô phỏng kết thúc với trạng thái `simulated`.

Trong **Quyền Cloud**, chọn AI được dùng cho từng dự án. Quyền gửi kết quả cho phép Hub lưu và chuyển kế hoạch, trích đoạn review hoặc diff ngắn sang Telegram. Phải bật quyền này để lập kế hoạch thật, nhận issue hoặc duyệt nhánh. Bật thêm quyền tạo nhánh và đăng bản nháp nếu cần.

1. Khi bật issue, chọn AI, nhãn và nhập token đọc ẩn trên Hub. Có thể đổi hoặc tắt qua **5 → 6**. Hub quét tối đa 100 mục mới cập nhật mỗi nguồn sau mỗi 120 giây. Hệ thống loại issue đóng, bị khóa, confidential, PR và nội dung có dấu hiệu chứa khóa hoặc chỉ dẫn nguy hiểm. Hub xác minh lại phiên bản issue khi bắt đầu từng bước.
2. Chỉ đề nghị tạo nhánh khi test đạt, đủ quyền và toàn bộ diff vừa tin duyệt, tối đa 2.150 ký tự. Diff dài hoặc nhạy cảm ở lại trên worker. Có thể dùng `code diff MÃ_BẢN_SỬA` tại worker.
3. Duyệt tạo nhánh riêng `hybrid-ai/MÃ`. Worker đối chiếu lại phạm vi, HEAD, bản sửa đã test và nội dung đã duyệt. Nhánh đang làm việc giữ nguyên.
4. Nếu đã cho phép, duyệt riêng commit, origin và nhánh đích để push nhánh mới và mở PR GitHub hoặc MR GitLab dạng nháp. Bước này có thể kích hoạt CI. Không tự merge hay deploy. Token ghi được nhập trên worker và dùng chung theo dịch vụ. Token đọc của Hub được lưu riêng.

## Phase 12 · Khóa và kiểm soát quyền

- `/audit` hiển thị 15 sự kiện gần nhất. `/stopall` khóa cấp việc, hủy việc chờ và đánh dấu việc đang chạy là `uncertain`. Worker kiểm tra quyền trước các bước quan trọng. Thao tác đã gửi ra bên ngoài có thể hoàn tất. Kiểm tra Git và dịch vụ bên ngoài trước khi tiếp tục.
- Khi Telegram gặp sự cố, dùng **5 → 11** để khóa Hub qua SSH. Gửi `/unlock CONFIRM` để mở lại sau khi kiểm tra. Việc đã hủy không tự khởi động lại.
- Khóa worker có hạn 90 ngày. Dừng worker rồi chọn **4 → 7** để đổi khóa, sau đó bật lại. Dùng **5 → 4** thu hồi khóa. Nếu khóa hết hạn, thu hồi đăng ký cũ và ghép lại bằng khóa mới. **5 → 10** kiểm tra kết nối Hub theo đường đã chọn, cổng loopback, quyền file và thiết lập Docker.
- Bộ lọc bí mật và chỉ dẫn trong dữ liệu chỉ nhận diện một số mẫu. Chỉ chọn file được phép chia sẻ. Khi lộ token Telegram, thu hồi và tạo lại qua BotFather, cập nhật những nơi dùng token.

## Phase 13 · Theo dõi và khôi phục

- Worker gửi heartbeat khoảng 15 giây một lần, độc lập với quá trình chạy AI. Hub kiểm tra mỗi phút. Dùng `/health` xem trạng thái, lượt AI còn lại, số việc trong 24 giờ và cảnh báo. Khi có bot, Hub gửi báo cáo theo ngày UTC.
- Cảnh báo khi mất liên lạc quá 60 giây, việc chờ quá 30 phút, đang chạy không có tiến triển quá 10 phút, kết quả chưa rõ, có ít nhất hai lỗi cùng AI trong 15 phút, CPU từ 95%, RAM từ 90%, đĩa từ 85%, hết lượt hoặc khóa còn dưới 7 ngày. Số liệu tài nguyên của Hub phản ánh môi trường Docker. Khi VPS hoặc Telegram ngừng hoạt động hoàn toàn, cùng bot này có thể không gửi được cảnh báo.
- Docker dùng [chính sách khởi động lại](https://docs.docker.com/engine/containers/start-containers-automatically/) cho Hub và database. Worker thử kết nối lại. Hub chỉ tự cấp lại việc đã nhận nhưng chưa xác nhận bắt đầu. Việc đã bắt đầu mà mất kết quả cần kiểm tra thủ công.
- Database được sao lưu khoảng mỗi 24 giờ bằng [pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html). Mỗi bản được [khôi phục thử](https://www.postgresql.org/docs/16/app-pgrestore.html) vào database tạm trước khi đánh dấu đạt. Hub cảnh báo khi quá 30 giờ chưa có bản đạt. Các tệp cũ được dọn sau khoảng 8 ngày. Kết quả trên Hub được dọn sau 7 ngày, văn bản dùng để thử lại sau tối đa khoảng 24 giờ. Lịch sử trạng thái vẫn nằm trong PostgreSQL.
- **5 → 7** sao lưu ngay, **5 → 8** kiểm thử khôi phục, **5 → 9** khôi phục database sau khi nhập `RESTORE`. Dừng worker trước khi khôi phục thật. Hub tạo bản dự phòng, giữ đăng ký và khóa worker hiện hành, giữ mốc xử lý Telegram mới nhất, hủy hàng chờ cũ và khóa cấp việc. Xác minh `/audit`, `/health`, `/queue`, sau đó mở lại có chủ đích.
- Database lưu trong volume Docker riêng trên cùng máy chủ. Để sao lưu ngoài VPS, dùng `cloud export-backup /duong/dan/dich` để trích bản dump đã kiểm chứng (quyền `0600`) và đồng bộ sang máy Mac hoặc lưu trữ ngoài. Có thể cấu hình cảnh báo độc lập ngoài Telegram bằng `cloud watchdog https://...` (hoặc `cloud watchdog off`). Hub lưu tối đa 10 bản cấu hình trong `~/.hybridai-hub/snapshots` khi cài, đổi cấu hình hoặc sao lưu thủ công. Thư mục này có thể chứa token dạng rõ, chỉ dành cho tài khoản vận hành. Khôi phục database giữ nguyên cấu hình hiện tại. Menu **8**, **9** quản lý bản cấu hình cục bộ của worker. Git và Keychain cần biện pháp lưu trữ riêng.
