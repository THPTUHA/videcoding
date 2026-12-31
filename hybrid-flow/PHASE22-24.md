# Phase 22–24 · Build, sửa nhiều vòng và bộ nhớ dự án

## Chạy thử trong 2 phút

Mở Terminal trên Mac và chạy bộ cài.

```zsh
p="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$p"
```

- **17 → 4** chạy thử với Git và Docker thật trong thư mục tạm. Đề xuất đầu tiên sai, lần sửa tiếp theo qua test, AI thứ hai duyệt nội dung và hệ thống chờ người dùng duyệt tạo nhánh. AI được mô phỏng. Demo không gọi Telegram hay đẩy code. Nếu thiếu image Python, mở Docker và chạy `"$p" code prepare`.
- **17 → 2** nhận diện công nghệ trong repo Git đã có commit. Chỉ đọc danh sách file ở HEAD.
- **17 → 1** xem cấu hình. **17 → 5** xem tóm tắt và lịch sử các vòng sửa.
- **17 → 6** chỉnh cấu hình dự án đã đăng ký. Gõ `SAVE` để lưu. Nếu dịch vụ đang chạy, wizard báo trước khi khởi động lại. Với dự án cần đổi AI khả dụng hoặc phạm vi file, chọn **1** từ menu chính.

Các lệnh tương đương có thể chạy riêng.

```zsh
"$p" studio demo
"$p" studio status
"$p" studio scan /duong/dan/repo
"$p" studio history demo
```

## Cấu hình lần đầu

1. Chọn **1 → 1** để chạy Local trên Mac. Khi có VPS, chọn **1 → 2** để chạy Cloud hoặc **1 → 3** để chạy Hybrid. Hub và worker cần cùng phiên bản. Với Hybrid, môi trường build và ghi chú ở máy worker.
2. Chọn ít nhất hai AI nếu muốn review độc lập. Ví dụ nhập `codex,claude`. Chế độ thật yêu cầu đăng nhập hoặc nhập API key trong wizard và có thể phát sinh phí. Dùng bot Telegram riêng. Nếu token từng được gửi vào chat, đổi token trước khi dùng.
3. Chọn quyền đề xuất sửa và test trong Docker. Chọn repo Git, rồi chọn các file nguồn được phép sửa. Bỏ qua file test và cấu hình build. Chọn một công cụ test cho mỗi tên dự án. Nếu một repo có nhiều bộ build, có thể đăng ký thêm tên dự án với phạm vi riêng.
4. Xác nhận cách chuẩn bị thư viện. Chọn AI lập kế hoạch, viết, sửa và review. Chọn 0–3 vòng sửa bổ sung. Dùng dấu `-` nếu muốn tắt AI dự phòng.
5. Nhập ghi chú nếu cần và chọn từng AI có quyền nhận. Thiết lập đường dẫn cấm sửa, hạn mức và timeout. Chọn khởi động dịch vụ. Xem lại rồi gõ `LIVE` để chạy thật hoặc `APPLY` cho mô phỏng.
6. Với Cloud hoặc Hybrid, cần cấp quyền gửi kết quả để dùng bước lập kế hoạch. Cấp riêng quyền duyệt nhánh và đăng bản nháp khi cần.

## 22 · Chọn môi trường test

| Loại dự án | Cách nhận diện và kiểm tra |
|---|---|
| Python | `unittest` dùng image Python có sẵn. `pytest` cài pytest và đọc `requirements.txt`, `requirements-dev.txt` ở thư mục gốc nếu có. |
| Java hoặc Kotlin, gồm Spring Boot | `pom.xml` dùng Maven. `build.gradle` hoặc `build.gradle.kts` dùng Gradle. Chạy test offline, cần báo cáo JUnit có test thực thi. |
| Node.js, TypeScript, React hoặc Next.js | `package.json` dùng npm. Nếu có `pnpm-lock.yaml`, dùng pnpm. Phải có lockfile và script `test`. Chạy thêm `lint` và `build` nếu có. Cấu hình Jest hoặc Vitest ở chế độ chạy một lần. |
| Android | Gradle và `AndroidManifest.xml`. Cần image cục bộ đã chuẩn bị. Runner gọi `testDebugUnitTest` và `assembleDebug`, kiểm tra JUnit và sự tồn tại của APK. APK thử nằm trong container tạm, không ký phát hành hay xuất lên máy. |

**Chuẩn bị thư viện** diễn ra khi thiết lập. Với npm, pnpm, pytest, Maven hoặc Gradle, nhập `-` trong chế độ thật để build image từ các manifest Git đã commit. Bước này có mạng và có thể chạy plugin, mã build hoặc trình cài thư viện. Chỉ xác nhận với repo và nguồn thư viện tin cậy. npm và pnpm tắt các script cài đặt tự động. Image được ghim theo ID cục bộ. Khi manifest thay đổi, chọn **17 → 6** và chuẩn bị lại môi trường. Image tùy chỉnh phải có sẵn trên Docker cục bộ.

**Chạy test** dùng cây Git tạm, không gắn thư mục máy chủ, Docker tắt mạng, bỏ capability và chạy bằng UID 65534. Chỉ các file nguồn đã chọn được gửi cho AI sửa. Container nhận thêm các file phục vụ build/test từ commit, gồm test và tài nguyên thuộc loại hỗ trợ. File chưa commit và symlink không được dùng làm nguồn sửa. Mỗi nhóm AI tối đa 12 file và 48.000 byte. Bộ test mở rộng tối đa 64 MiB và 10.000 file. Môi trường mặc định unittest giới hạn 16 MiB và 2.000 file.

**Image tùy chỉnh** cần có `/bin/sh`, tar, các tiện ích Unix và công cụ tương ứng. Node dùng `/opt/project/node_modules`. Maven dùng `/opt/cache/m2`. Gradle dùng `/opt/cache/gradle`. Android cần Gradle trong PATH, SDK có thư mục `platforms` qua `ANDROID_HOME` hoặc `ANDROID_SDK_ROOT`, các gói SDK và cache thư viện phù hợp. Worker kiểm tra điều kiện cơ bản lúc thiết lập. Dự án dùng kho riêng, plugin đặc thù, module con, code sinh tự động hoặc dịch vụ bên ngoài có thể cần image tùy chỉnh. Tránh đưa khóa vào image. Nếu cần nhiều thời gian hơn, dùng **16 → 3** điều chỉnh timeout test.

## 23 · Giao việc qua Telegram

Ví dụ trên Local, sau khi ghép bot và chọn vai trò Claude lập kế hoạch, Codex viết và sửa, Claude review.

```text
/projects
/project_demo
/plan Sửa lỗi tính trung bình khi danh sách trống
```

Duyệt yêu cầu lập kế hoạch đầu tiên. AI nhận yêu cầu, tên file và các ghi chú được phép. Bot trả kế hoạch kèm lệnh `/implement_MÃ`. Bấm lệnh trong vòng 5 phút để mở phiếu viết code. Kiểm tra file, vai trò và số lượt rồi bấm **Duyệt**. Nếu đã có yêu cầu rõ ràng, dùng thẳng `/code codex Sửa lỗi tính trung bình khi danh sách trống`.

Với Cloud hoặc Hybrid, dùng `/plan mac demo claude Sửa lỗi tính trung bình` hoặc chọn qua `/task`. Hub tạo phiếu duyệt tiếp theo cho AI viết code sau khi kế hoạch đạt. Thay tên worker, dự án và AI theo cấu hình.

- Vòng sửa áp dụng cho từng yêu cầu code đã bật phân vai. Chế độ batch giữ luồng duyệt kế hoạch nhiều task và review tích hợp riêng.
- Mỗi lần AI chỉ được đề xuất thay đổi trong phạm vi đã duyệt. Khi test lỗi, AI sửa nhận thông tin lỗi đã lọc, gồm loại lỗi, tên file liên quan và một số giá trị số. Khi test đạt, AI review đọc diff và trả quyết định kèm lý do. Nếu yêu cầu sửa, lần tiếp theo phải qua test và review mới.
- AI review phải khác AI viết, sửa và dự phòng. AI dự phòng chỉ dùng cho bước viết hoặc sửa khi gặp một số lỗi kết nối, HTTP 429 hoặc 5xx. Không thay AI khi người dùng dừng, phiên CLI tmux bị gián đoạn hay hết ngân sách.
- Ví dụ đặt 2 vòng sửa bổ sung thì có tối đa 3 lần đề xuất và 3 lần review. Nếu bật dự phòng, trần của phiếu code tăng lên 9 lượt. Lập kế hoạch là một phiếu riêng. Hạn mức mặc định 5 lượt/ngày có thể dừng công việc sớm. Xem `/budget` trước khi chạy.
- Nếu review thiếu, trả sai định dạng, test lỗi, vượt ngân sách hoặc HEAD đã đổi, hệ thống khóa duyệt. Những bản trung gian vẫn nằm trên worker. Chỉ bản vượt qua các bước bắt buộc mới có thể duyệt nhánh. Worker giữ nguyên nhánh hiện tại.
- Trên Local, dùng `"$p" code diff ID` để xem log, review và diff, sau đó `"$p" code approve ID` nếu đồng ý. Đăng PR/MR là bước riêng. Hub gửi phiếu duyệt nhánh khi có đủ quyền và diff vừa giới hạn Telegram.

## 24 · Quản lý bộ nhớ

Ghi chú gồm kiến trúc, công nghệ, quy tắc code, dữ liệu, quyết định kỹ thuật và kinh nghiệm sửa lỗi. Mỗi mục tối đa 600 ký tự. Mở **17 → 6** để nhập hoặc cập nhật, nhập `-` để xóa từng mục. Chỉ nhập thông tin được phép lưu và gửi cho những AI đã chọn. Ghi chú nằm trong cấu hình riêng của worker, có thể xuất hiện trong bản sao lưu và tiến độ wizard. Không nhập token hoặc dữ liệu khách hàng.

- `/memory` trên Local xem tên mục, quyền chia sẻ, đường dẫn cấm sửa và tóm tắt số task. `/related login` gợi ý file theo tên trong phạm vi đã đăng ký. Chọn rõ file qua `/select` trước khi giao việc.
- Lịch sử giữ tối đa 50 yêu cầu sửa nhiều vòng mỗi dự án. Bản tóm tắt lưu mã task, mã commit, tên file, dấu vân tay yêu cầu, số lần test lỗi và kết quả review. Khi trùng yêu cầu và file trong lịch sử, bot Local cảnh báo trước khi duyệt. Worker khóa ghi theo repo.
- AI chỉ nhận trực tiếp các ghi chú được cho phép. Đầu ra của AI có thể diễn đạt lại một phần ngữ cảnh trong kế hoạch, code hay nhận xét được chuyển sang bước kế tiếp. Kiểm tra lại trước khi duyệt chia sẻ. Chỉ người dùng cập nhật ghi chú lâu dài, hệ thống không tự đưa toàn bộ hội thoại hay log lỗi vào prompt.
- Cấm sửa áp dụng theo đường dẫn file hoặc thư mục chính xác từ gốc Git. File cấm sửa vẫn có thể được đọc khi review nếu nằm trong phạm vi đã chọn. Để loại cả quyền xem, bỏ file đó khi đăng ký phạm vi.

## Phạm vi kiểm thử

Bộ test cục bộ dùng repo mẫu, Docker, PostgreSQL và mô phỏng AI, Telegram, đăng PR. Đã chạy trực tiếp unittest, pytest, npm, pnpm, Maven, Gradle Java và React với TypeScript, Vitest, tsc và Vite. Với Android, đã kiểm tra nhận diện và lệnh runner. Cần image SDK phù hợp để xác nhận build APK thật. Kiểm thử riêng dự án thực tế trước khi cấp quyền đăng nhánh hoặc PR.
