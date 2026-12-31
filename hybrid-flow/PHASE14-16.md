# HybridAI · Nhiều task trong cùng một dự án

## Dùng thử khi chưa có VPS

Chạy lệnh sau trên Mac có Docker đang hoạt động.

~~~zsh
"$HOME/Downloads/AnhNH/hybrid-ai-setup.sh" cloud demo
~~~

Bài thử tạo Hub và PostgreSQL tạm, dùng Git thật, mô phỏng Telegram và phản hồi của AI. Nếu máy thiếu image Python đã ghim, dùng `code prepare` với cùng script trước khi chạy lại để thử cả phần unittest trong Docker. Dữ liệu và container của demo được dọn sau khi kết thúc.

## Bật cho worker Cloud hoặc Hybrid

1. Chạy `"$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"`. Trên Mac đã cài, chọn **1 → 3** cho Hybrid hoặc **1 → 2** cho Cloud. Với Hub cũ, cập nhật cả Hub và worker. Hai bên cần cùng phiên bản để hiểu kế hoạch và quyền mới.
2. Chọn AI, repo Git và các file Python đã commit. Bật quyền sửa và chọn các AI được phép cho từng dự án. Với AI thật, bật quyền gửi kết quả về Hub và Telegram. Quyền tạo nhánh và đăng PR/MR nháp là hai lựa chọn riêng.
3. Chọn **2 hoặc 3 tác vụ song song** nếu máy đủ tài nguyên. Mặc định có thể là 1. Mỗi task kiểm thử dùng một container riêng. Đặt hạn mức đủ cho số lượt AI dự kiến. Hạn mức dùng chung với các việc khác trên cùng máy.
4. Dùng bot riêng, vào chat cá nhân của chủ bot và gửi `/workers`. Các ví dụ dưới đây dùng worker `mac`, dự án `app`. Thay bằng tên đã đăng ký.

## Phase 16 · Nhờ AI chia việc

~~~text
/project mac app codex Sửa đăng nhập, cập nhật profile và kiểm tra dữ liệu sau đăng nhập
~~~

Hoặc gửi `/task` kèm yêu cầu, chọn máy và dự án, rồi chọn AI và **Chia yêu cầu thành task**. Lần duyệt đầu cho phép AI lập kế hoạch từ mô tả, danh sách AI và tên file. Bot trả kế hoạch gồm 1–6 task, AI từng task, số file, các task phải hoàn tất trước và AI review tổng hợp.

Bấm **Đổi AI T1** hoặc **Đổi AI review** để chuyển qua các AI đã cấp quyền. Có thể dùng `/assign_MÃ 1 claude` để chọn trực tiếp. Dùng số 0 cho AI review. Mỗi lần đổi sinh mã kế hoạch mới và vô hiệu hóa lần duyệt cũ.

**Duyệt kế hoạch** cho phép chạy toàn bộ các task trong kế hoạch và một lượt review bản ghép. Từng AI được nhận file đã giao và các file thay đổi từ task phụ thuộc. AI review nhận diff tổng hợp. Hãy kiểm tra nơi nhận dữ liệu trước khi bấm duyệt. Trong chế độ mô phỏng, bot dùng dấu `|` để tách yêu cầu mẫu và chỉ mô phỏng tiến độ.

## Phase 14 · Tự giao nhiều task

Gửi `/files mac app` để xem số thứ tự file. Giả sử file 1 là `auth.py`, file 2 là `profile.py`.

~~~text
/batch mac app codex claude 1 - Sửa đăng nhập | codex 2 - Sửa profile | claude 1 1,2 Kiểm tra phiên sau cập nhật
~~~

- `codex` sau tên dự án là AI review cuối. Sau đó mỗi đoạn có dạng `AI số_file số_task_phụ_thuộc mô_tả`. Dùng dấu phẩy cho nhiều số, dấu `-` nếu không có phụ thuộc. Mỗi mô tả tối đa 150 ký tự.
- T1 và T2 chạy song song khi còn hai chỗ trống. T3 chờ cả hai qua test rồi nhận các thay đổi đã kiểm thử. T3 chỉ được sửa file 1. Hệ thống tự thêm phụ thuộc khi nhiều task cùng sửa một file.
- Nếu có sẵn 2–6 lệnh `/code` đang chờ duyệt, gửi `/combine MÃ1 MÃ2`. Các lệnh phải cùng worker, phiên bản và phạm vi. Bot thay các yêu cầu cũ bằng một kế hoạch mới cần duyệt. Vì lệnh cũ có quyền trên cả tập file, các task được xếp lần lượt theo thứ tự mã bạn nhập.
- Các lệnh `/code` đã duyệt riêng vẫn là các bản sửa độc lập. Dùng `/batch` hoặc `/project` nếu cần kế thừa thay đổi.

Một kế hoạch 3 task thủ công cần tối đa 4 lượt AI, gồm 3 lượt sửa và 1 lượt review. Dùng `/project` tốn thêm 1 lượt lập kế hoạch. Worker kiểm tra lượt còn lại trước khi chạy và trừ từng lượt thực tế, kể cả khi nhà cung cấp báo lỗi. Việc khác chạy đồng thời có thể dùng hết hạn mức.

## Điều khiển trong Telegram

| Lệnh hoặc nút | Tác dụng |
|---|---|
| `/groups` | Liệt kê 10 kế hoạch gần nhất. |
| **Tiến độ** hoặc `/group_MÃ` | Xem từng task, phụ thuộc, trạng thái và kết quả review. |
| **Tạm dừng**, **Tiếp tục** | Tạm dừng hoặc tiếp tục kế hoạch ở lần kiểm tra tiếp theo. |
| **Hủy** hoặc `/cancel_MÃ` | Thu hồi quyền tiếp tục. Lượt AI hoặc container đang chạy có thể hoàn tất. |
| `/replan_MÃ` | Đề nghị duyệt chạy lại cả kế hoạch sau lỗi, hủy, hết hạn hoặc đổi HEAD, nếu phạm vi vẫn tương thích. |
| `/sync_MÃ` | Xin duyệt cập nhật bản sửa đã đạt test lên HEAD mới của worker. |
| `/stopall` | Khóa cấp việc trên Hub. Kiểm tra các việc chưa rõ kết quả trước khi mở lại. |

Mỗi đề nghị duyệt có hiệu lực 5 phút. Hàng đợi chờ tối đa 24 giờ. Từ Phase 19, thời hạn của batch được tính theo số task và [cấu hình thời gian](PHASE19-21.md), tối thiểu 60 phút. Khi một task lỗi, các task chưa chạy bị chặn. Các task đang chạy có thể hoàn tất. Nếu mất liên lạc sau khi bắt đầu, kiểm tra trạng thái `uncertain` và Git trước khi giao lại.

## Phase 15 · Tích hợp và xử lý xung đột

Hub cấp quyền ghi theo repo cho một worker tại một thời điểm. Cùng tên dự án, cùng HEAD hoặc cùng mã nhận diện repo đều được xử lý thận trọng như cùng repo. Mã nhận diện dùng origin GitHub/GitLab chuẩn hóa hoặc các commit gốc nếu thiếu origin được hỗ trợ. Nên đặt cùng tên dự án trên các worker, đặc biệt với shallow clone. Khóa chỉ điều phối các worker của cùng Hub.

Một kế hoạch chạy trên **một worker** để giữ mã nguồn và bản sửa trung gian tại đó. Worker kiểm thử từng phần trong Git worktree riêng, ghép kết quả theo thứ tự phụ thuộc, chạy lại toàn bộ unittest Python có sẵn trong Docker rồi yêu cầu AI review. Chỉ các file nguồn Python được cấp quyền mới được sửa. Luồng này chưa tạo file mới hoặc sửa file test. Review là nhận xét để chủ bot quyết định.

Nếu HEAD của worker đã tiến lên khi Hub chuẩn bị cấp việc tạo nhánh hoặc đăng bản nháp, đề nghị cũ mất hiệu lực. Khi đủ điều kiện, bot tự gửi yêu cầu cập nhật. Sau khi duyệt, worker ghép ba chiều. Nếu có xung đột, AI nhận các phiên bản liên quan và đề xuất cách sửa. Worker kiểm thử và review lại, sau đó xin duyệt diff mới. Mỗi lần cập nhật dùng tối đa 2 lượt AI. Luồng này không tự fetch, pull, ghi đè nhánh cũ, merge vào nhánh chính hoặc deploy. Nếu chỉ nhánh trên server Git thay đổi, việc đăng bị chặn đến khi worker cập nhật HEAD.

Duyệt nhánh qua Telegram yêu cầu quyền tạo nhánh và diff đầy đủ vừa tin nhắn, tối đa 2.150 ký tự. Nếu vượt giới hạn, dùng `code diff MÃ_BẢN_SỬA` trên worker. Duyệt đăng PR/MR nháp là bước riêng và có thể kích hoạt CI. Kết quả và nội dung kế hoạch trên Hub được dọn sau khoảng 7 ngày. Nhật ký trạng thái được giữ lại.
