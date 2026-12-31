# Review và đề xuất sửa code qua Telegram trên macOS

Một phiên giữ bản chụp các file đã chọn trong RAM. Gửi yêu cầu, chọn AI, xem danh sách nơi nhận dữ liệu rồi duyệt. Bot gửi trạng thái về Telegram. Báo cáo chi tiết ở trên Mac. Lệnh review chỉ đọc. Phase 3 cho phép bật riêng việc đề xuất sửa Python và chạy test trong Docker cho từng dự án.

## Phase 22–24 · Build đa ngôn ngữ, sửa nhiều vòng và bộ nhớ dự án

Xem [hướng dẫn Phase 22–24](PHASE22-24.md). Chọn **17 → 4** để thử Git và Docker cục bộ. Chọn **1** để cấu hình lần đầu hoặc **17 → 6** để chỉnh một dự án. Mặc định dùng unittest. Các môi trường khác cần chuẩn bị thư viện theo từng dự án.

## Phase 19–21 · Phục hồi, ngân sách và giám sát

Xem [hướng dẫn cấu hình trên từng worker](PHASE19-21.md). Chọn **16 → 5** để thử cục bộ và **16 → 3** để cấu hình. Dùng `ops status` xem checkpoint và `ops budget` xem chi phí dự toán.

## Phase 18 · Phiên tmux cho coding

Xem [hướng dẫn bật tmux và điều khiển phiên từ Telegram](PHASE18.md). Chọn **15 → 4** để chạy thử cục bộ bằng CLI mô phỏng hoặc **15 → 1** để bật trên máy chạy worker.

## Phase 17 · Chuẩn bị công cụ trên Mac và Linux

Xem [hướng dẫn cài các thành phần còn thiếu](PHASE17.md). Chạy bộ cài không đối số để thiết lập từ đầu hoặc chọn **14** trên máy đã cài. Dùng `deps` để kiểm tra riêng từng máy.

## Phase 14–16 · Nhiều task trong một dự án

Xem [hướng dẫn lập kế hoạch, chạy song song và xử lý xung đột](PHASE14-16.md). Gửi `/project` để AI chia việc hoặc `/batch` để chỉ định từng task và AI. Dùng `/groups` theo dõi tiến độ.

## Phase 11–13 · Telegram Cloud, phân quyền và phục hồi

Xem [hướng dẫn triển khai và kiểm thử](PHASE11-13.md). Dùng cùng bộ cài, chọn **1 → 4** để thử cục bộ hoặc **1 → 3** để ghép worker Mac với Hub trên VPS. Menu **5** quản lý theo dõi issue, sao lưu và dừng khẩn cấp.

## Phase 10.1 — VPN và SSH

Xem [hướng dẫn VPN và SSH](PHASE10.1.md). Trong menu quản lý trên Mac, chọn **13** để kiểm tra kết nối, kết nối Tailscale trên Mac hoặc đổi đường kết nối tới VPS đã thiết lập. Cài mới Hybrid bằng **1 → 3**. Sau bước cài Hub, chọn **3** để dùng SSH Tunnel qua Tailscale.

## Phase 10 — Triển khai bằng một script

Trên Mac, mở Terminal và chạy lệnh sau để vào [trình cài đặt từng bước](PHASE10.md).

```zsh
"$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
```

Máy đã cài sẽ mở menu quản lý. Chọn **1** để thiết lập rồi **4** để thử Demo khi chưa có VPS. Khi có tiến độ chưa hoàn tất, chọn **2** để tiếp tục. Mặc định AI ở chế độ mô phỏng. Bot Local, Cloud và Hybrid vẫn cần Telegram thật. Các lệnh quản trị riêng bên dưới vẫn được hỗ trợ.

### Ghép nhanh bot Mac bằng lệnh setup

Dùng Python 3.9 trở lên có venv và pip, Git, zsh và một phiên đăng nhập macOS. Không chạy sudo. Bản đóng gói trong Downloads đã chứa mã nguồn và test. Có thể sao chép file .sh đó sang máy Mac khác. Lần cài đầu cần Internet để tải PyYAML vào môi trường riêng.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" setup
```

1. Tạo bot AI riêng bằng `/newbot` trong [@BotFather](https://t.me/BotFather). Script từ chối bot cảnh báo production đã định danh và bot có webhook. Không chạy đồng thời chương trình đọc tin nhắn khác với cùng token.
2. Dán token vào ô nhập ẩn tại Terminal. Mở đường dẫn mà script in ra, bấm Start trong chat riêng trong 5 phút. Nếu biết Telegram ID, dùng `"$SETUP" setup --owner ID` để chỉ cho phép tài khoản đó ghép. Giữ kín mã ghép.
3. Sau khi ghép, token được lưu trong Keychain. LaunchAgent chạy dưới tài khoản người dùng khi đăng nhập. Không cần giữ Terminal mở. Mac phải thức và có mạng. Mặc định bot mô phỏng. Gửi `/help`, `/task Kiểm tra average([])`, chọn AI rồi duyệt. Gõ `Claude` nếu Telegram mở ô trả lời. Có thể bấm lệnh `/approve_...` trong tin xác nhận.
4. Khi sẵn sàng, chạy `"$SETUP" live --allow codex` và gõ LIVE. Để nhận trích đoạn báo cáo trong Telegram, thêm `--send-results` vào lệnh live. Trích đoạn có tối đa 1.600 ký tự và có thể chứa source code. Mặc định báo cáo chỉ lưu trên Mac. Mỗi lần duyệt sẽ gửi bản chụp file cho những AI đã chọn. Bot nền mặc định giới hạn tổng cộng 5 lượt gọi AI mỗi ngày theo giờ Mac, tính cả lượt lỗi. Bật lại mô phỏng với `"$SETUP" simulate`.

### Quản lý bằng lệnh

Các ví dụ dùng biến SETUP ở trên. Không cần sửa YAML, JSON hoặc plist. Chọn từng lệnh phù hợp.

```zsh
"$SETUP" plan
"$SETUP" install
"$SETUP" doctor
"$SETUP" demo --mode pipeline
"$SETUP" verify
"$SETUP" status
"$SETUP" logs
"$SETUP" stop
"$SETUP" start
"$SETUP" restart
"$SETUP" connect
"$SETUP" update
"$SETUP" rollback
```

- `install` và `update` cài phiên bản nằm trong script, kiểm tra mã trước khi kích hoạt, giữ cấu hình và trạng thái chạy. Muốn nhận bản mới, dùng file .sh đã đóng gói lại. `rollback` quay lại bản mã trước nếu có, không khôi phục các khóa hoặc cấu hình cũ. `verify` chỉ kiểm tra Telegram khi đã ghép.
- `stop` tắt cả tự chạy lúc đăng nhập, `start` bật lại. `connect` ghép lại khi đổi bot hoặc token và chuyển về mô phỏng. Thay đổi cấu hình khi bot đang chạy sẽ khởi động lại dịch vụ. Hãy đợi hết tác vụ trước khi làm. Yêu cầu chưa duyệt nằm trong RAM. Sau khi khởi động lại, bot chọn lại file mẫu và đánh dấu các tác vụ dang dở là gián đoạn.
- Dữ liệu nằm trong `~/Library/Application Support/HybridAI`. LaunchAgent là `~/Library/LaunchAgents/local.hybridai.review.plist`. Không lưu token trong plist. Mã cũ trước khi đóng gói được giữ ở file cùng tên có đuôi `.original`. Lệnh `legacy` trong bản Downloads chạy trình cài cũ, gồm cả các bước PostgreSQL cũ và không được chạy tự động.
- Phiên bản trong thư mục project dùng mã tại `hybrid-flow/`. Sau khi sửa mã nguồn, chạy `./hybrid-ai-setup.sh bundle "$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"` từ project rồi chạy `"$SETUP" update`.

### Phase 2 — Chọn nhiều file trong repo Git

Chạy ngay trong Terminal sau khi cài. Lệnh demo tạo repo tạm có hai file Python liên quan và tự dọn khi thoát. Mặc định chỉ mô phỏng. Không cần bot Telegram.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" project demo
"$SETUP" project demo --mode pipeline
```

Để đăng ký dự án thật, mở Terminal **ở thư mục gốc của repo Git** và chạy các lệnh dưới đây. Thay tên `mobile` bằng tên tùy chọn. Dùng tên đang có sẽ thay đổi phạm vi của dự án đó.

```zsh
"$SETUP" project add mobile "$PWD" --repo
"$SETUP" project list
"$SETUP" project preview mobile
"$SETUP" project preview mobile --select 1,2
"$SETUP" project review mobile --select 1,2 --task "Kiểm tra logic giữa hai file"
```

- `--repo` cho phép chọn theo số trong các file nguồn phù hợp đã được Git theo dõi. Khi cần giới hạn rõ hơn, thay `--repo` bằng `--file src/a.py --file src/b.py`. Đường dẫn tính từ gốc repo. Cấu hình cũ với một `--file` vẫn được đọc.
- `preview` hiển thị nhánh Git, mã commit, loại file và danh sách đánh số. Dùng `--page 2` để chuyển trang. `--select 1,2` chọn theo số. `--select changed` lấy các file nguồn mới hoặc sửa đã stage và các file sửa chưa stage trong phạm vi cho phép. Bản chụp lấy **toàn bộ nội dung trên đĩa** của từng file, kể cả thay đổi sau khi stage. File đã xóa hoặc chưa được Git theo dõi không nằm trong danh sách.
- `--select all` chọn mọi file đủ điều kiện. Đây cũng là mặc định của lệnh review trong Terminal nếu bỏ `--select`. Giới hạn mỗi lượt là 12 file, tổng 48.000 byte nội dung và 1.100 byte tên file. Chọn nhóm nhỏ hơn khi vượt giới hạn. Không cắt bớt nội dung để gửi.
- Để gọi thật từ Terminal, thêm `--mode codex --live` vào lệnh review hoặc demo. Kiểm tra tên AI, mã bản chụp và danh sách file trước khi gõ `LIVE`. Không cần ghép bot. Cấu hình mới mặc định chỉ cho phép Codex khi gọi thật. CLI và dịch vụ nền dùng chung ngân sách mặc định 5 lượt/ngày. Báo cáo lưu trên Mac, bao gồm tên file, mã bản chụp và kết quả.
- Chỉ dùng repo đáng tin cậy. Bộ lọc loại file ẩn, một số thư mục sinh tự động, đường dẫn liên kết và một số mẫu khóa phổ biến. Bộ lọc không thể nhận biết mọi bí mật. Tên file và thông tin Git trong lệnh Telegram cũng được gửi qua Telegram.
- `"$SETUP" project remove mobile` bỏ đăng ký và giữ nguyên repo. Không thay đổi đăng ký khi còn tác vụ đang chạy.

**Trong Telegram** sau khi ghép bot riêng, gửi lần lượt:

```text
/projects
/project mobile
/files
/select 1,2
/review codex Kiểm tra logic giữa hai file
```

Xem lại danh sách file rồi bấm Duyệt. Có thể dùng `/files 2`, `/select changed`, `/select all` và `/task nội dung` để chọn AI từ menu. Chọn lại project để cập nhật danh sách file, chọn lại file để lấy nội dung mới. Trong thời gian chờ duyệt, bot khóa lựa chọn. Nếu thao tác chọn file thất bại, bot xóa bản chụp cũ để tránh gửi nhầm.

### Phase 3 — Đề xuất sửa Python và duyệt Git diff

Mở Docker Desktop. Lệnh `code prepare` tải image Python 3.12 Alpine theo digest cố định. Lệnh `code demo` dùng đề xuất mô phỏng trong repo Git tạm, chạy hai test thật trong Docker và in diff. Không cần tài khoản AI hoặc bot. Repo mẫu tự xóa sau khi chạy.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" code prepare
"$SETUP" code demo
```

Ví dụ sau dùng một repo Python đã có commit, với file nguồn `stats.py` và bộ test `unittest`. Thay đường dẫn và tên file theo dự án. Dùng `project preview` để xem số thứ tự nếu đăng ký nhiều file. Chỉ bật tính năng này cho repo tin cậy. Đăng ký lại project sẽ tắt quyền đề xuất sửa.

```zsh
"$SETUP" project add stats /duong/dan/repo --file stats.py
"$SETUP" code enable stats
"$SETUP" project preview stats
"$SETUP" code run stats --select 1 --task "Trả về 0 khi average nhận danh sách trống"
```

- Lệnh trên chỉ xem trước. Để gọi thật, thêm `--mode codex --live` và gõ `LIVE`. Có thể chọn một AI đã cấp quyền như `claude` hoặc `deepseek`. CLI và Telegram dùng chung hạn mức mặc định 5 lượt mỗi ngày.
- Trên Telegram, chọn `/project stats`, dùng `/select 1` nếu cần, rồi gửi `/code codex Trả về 0 khi average nhận danh sách trống`. Kiểm tra phạm vi, tên AI và mã commit trước khi bấm **Duyệt**. Ở chế độ mô phỏng, bot chỉ xác nhận thao tác. Khi chạy thật, AI nhận nội dung các file đã chọn và trả về các đoạn văn bản cần thay. Bot chỉ gửi trích đoạn diff khi bật `--send-results`.
- File được sửa phải trùng với HEAD, có đuôi `.py`, nằm trong phạm vi đã chọn và không thuộc nhóm file test thông thường. Script từ chối đường dẫn mới, đoạn tìm kiếm trùng lặp và thay đổi ngoài phạm vi. Mọi sửa đổi ở worktree tạm đều dựa trên commit đã chọn. Những thay đổi chưa commit ở file khác sẽ không tham gia test.
- Docker nhận qua stdin các file Python hợp lệ trong cây Git sau sửa, kể cả test ngoài nhóm gửi cho AI. Không gắn thư mục Mac, không cấp mạng, không cài thêm thư viện. Giới hạn 16 MiB mã, 2.000 file, 1 CPU, 512 MiB RAM, 90 giây. Chạy `unittest` discovery từ thư mục gốc. Dự án cần thư viện ngoài, tài nguyên khác hoặc cấu trúc test riêng có thể chưa chạy được. Cần ít nhất một test chạy thành công và không có test lỗi.
- Xem log và diff trên Mac. Thay `ID` bằng mã từ `code list`. Chọn một trong hai lệnh cuối để tạo nhánh hoặc từ chối.

```zsh
"$SETUP" code list
"$SETUP" code diff ID
"$SETUP" code approve ID
# Hoặc từ chối
"$SETUP" code reject ID
```

Chỉ `code approve ID` mới tạo commit trên nhánh cục bộ `hybrid-ai/ID`. Script giữ nguyên nhánh đang checkout và không tự merge, push hoặc deploy. Nếu HEAD đổi, diff bị sửa, dự án bị tắt hoặc test lỗi, phải tạo yêu cầu mới. Dùng `code disable stats` để tắt tính năng. Diff và log có thể chứa mã nguồn, được lưu tại `~/Library/Application Support/HybridAI/jobs` kể cả sau khi từ chối. Git có thể dọn các object chưa có nhánh khi bảo trì repo. Khi đó hãy tạo lại đề xuất.

### Phase 4 — Hàng đợi và lịch sử Telegram

Dịch vụ cài bằng `setup` nhận yêu cầu mới trong khi AI hoặc Docker đang chạy. Sau khi duyệt, bot trả mã tác vụ 12 ký tự và vị trí trong hàng. Mỗi tác vụ giữ riêng bản chụp file và lựa chọn AI của lần duyệt đó. Bạn có thể đổi project và gửi yêu cầu kế tiếp. Mặc định bot xử lý lần lượt theo thứ tự duyệt, tối đa 10 tác vụ trong hàng gồm cả tác vụ đang chạy. Xem Phase 6 để bật chạy song song. Hạn mức AI mặc định là 5 lượt mỗi ngày, kiểm tra khi bắt đầu xử lý. Việc xếp hàng chưa trừ lượt.

| Trong chat riêng của chủ bot | Kết quả |
|---|---|
| `/queue` | Xem tác vụ đang chạy, bước hiện tại và các tác vụ đang chờ |
| `/workers` | Xem số tác vụ đang chạy trên Mac và giới hạn chung |
| `/status` | Xem yêu cầu chưa duyệt, hoặc phạm vi, hạn mức và hàng đợi |
| `/history` | Xem 10 tác vụ kết thúc gần nhất, kể cả lỗi và hủy |
| `/job ID` | Xem trạng thái, thời gian từ lúc duyệt, tên báo cáo hoặc mã diff trên Mac |
| `/drop ID` | Hủy tác vụ còn trong hàng chờ. Tác vụ đã bắt đầu sẽ tiếp tục chạy |

Có thể bấm `/job_...` và `/drop_...` trong tin nhắn của bot. Bot gửi kết quả bằng tin riêng kèm mã tác vụ. Nếu mất thông báo do lỗi mạng, xem lại `/history`. Với tác vụ sửa code, dùng mã diff **16 ký tự** từ chi tiết tác vụ để chạy `code diff` và `code approve` trên Mac.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" queue demo
# Sau khi ghép bot
"$SETUP" queue list
"$SETUP" queue history
"$SETUP" queue show ID
```

Demo dùng SQLite tạm và ba yêu cầu mô phỏng, hủy một yêu cầu chờ. Lịch sử thật theo từng bot và chủ tài khoản lưu trong `~/Library/Application Support/HybridAI/tasks-*.sqlite3`, quyền 0600. Cơ sở dữ liệu lưu mã tác vụ, dự án, AI, mã commit khi sửa, mốc thời gian, bước xử lý, trạng thái, tên báo cáo hoặc mã diff và vị trí đọc Telegram. Nội dung yêu cầu, bản chụp, mã nguồn và khóa API không được ghi vào SQLite. Các file báo cáo và diff lưu riêng vẫn có thể chứa mã nguồn.

Khi dịch vụ khởi động lại, tác vụ đang chạy hoặc chờ được đánh dấu **Gián đoạn**. Bot không tự chạy lại vì bản chụp chỉ tồn tại trong RAM. Kiểm tra báo cáo và `code list` trước khi gửi lại. Các lệnh review và sửa trực tiếp trong Terminal chạy riêng, dùng chung hạn mức nhưng không vào lịch sử Telegram.

### Phase 5 — Dashboard trên Mac

Sau khi cài hoặc cập nhật, mở Terminal và chạy lệnh sau. Dashboard mặc định mô phỏng, không cần ghép Telegram.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" dashboard
```

Trình duyệt mở một địa chỉ `127.0.0.1` với cổng ngẫu nhiên. Giữ Terminal mở và bấm Ctrl+C khi muốn dừng. Có thể dùng `dashboard --no-open` rồi mở liên kết riêng hiển thị trong Terminal. Không chia sẻ liên kết. Mỗi phiên tạo khóa truy cập mới. Đóng tab vẫn để máy chủ chạy đến khi dừng bằng Terminal.

![Tổng quan trên Mac](docs/dashboard.png)

1. Trong **Tổng quan**, chọn dự án mẫu, chọn AI, nhập yêu cầu, bấm **Xem lại yêu cầu** và **Chạy mô phỏng**. Tác vụ hiện ở **Hoạt động**. Bấm tác vụ để xem chi tiết, xem báo cáo nếu có hoặc hủy việc đang chờ của dashboard.
2. **Thử Git diff** tạo một repo tạm, dùng đề xuất mẫu và chạy hai test thật trong Docker. Cần Docker Desktop và image từ `code prepare`. Dùng **Xem diff**, đọc test và diff rồi chọn **Duyệt bản sửa** hoặc **Từ chối**. Xác nhận tạo nhánh mới bằng **Tạo nhánh**. Repo mẫu cùng các nhánh mẫu tự xóa khi đóng phiên bằng Ctrl+C.
3. Trong **Dự án**, thêm thư mục gốc Git với tên ngắn. Chỉ định file bằng đường dẫn tương đối, mỗi dòng một file. Để trống danh sách nếu muốn chọn từ các file nguồn trong repo. Bật quyền sửa Python riêng cho từng dự án. Nút **Gỡ** bỏ đăng ký và giữ các file. Các thay đổi cấu hình có hiệu lực thật kể cả khi mô phỏng AI. Nếu bot đang chạy, thay đổi cấu hình dự án sẽ khởi động lại bot.
4. Muốn gọi AI thật, dừng phiên mô phỏng rồi chạy `"$SETUP" dashboard --live`. Dashboard kiểm tra AI trong danh sách đã cấp quyền, mặc định Codex. Chọn **Review code** hoặc **Đề xuất sửa**, kiểm tra dự án, AI, tên file và mã bản chụp, rồi gõ `LIVE` để xác nhận từng lần gửi. Mỗi lượt duyệt có hiệu lực 5 phút. Hạn mức mặc định 5 lượt/ngày dùng chung với Terminal và Telegram.
5. Trong **Bản sửa**, các đề xuất của dự án thật dùng chung với `code list` và Telegram. Tạo nhánh và từ chối có hiệu lực thật kể cả ở phiên mô phỏng AI. Mỗi lần mở diff cấp một mã duyệt riêng cho bản vừa xem trong 5 phút. Chỉ tạo được nhánh khi test đạt và Git vẫn khớp. Dashboard không checkout, merge, push hoặc triển khai code.

![Xem kết quả test và Git diff](docs/git-diff.png)

Hàng đợi của dashboard dùng `tasks-web.sqlite3` riêng. Dashboard hiển thị tối đa 40 tác vụ gần nhất từ mỗi nguồn Mac và Telegram, ưu tiên tác vụ đang chạy. Tác vụ tạo bằng Terminal không vào hai hàng đợi này. Hủy việc Telegram bằng `/drop ID` trong chat riêng. Thông báo tức thời của dashboard chỉ giữ trong phiên, lịch sử và báo cáo thật lưu trên Mac. Đợi hoàn tất tác vụ trước khi dừng hoặc cập nhật.

### Phase 6 — Chạy song song trên một máy Mac

Trong **Tổng quan → Hoạt động**, bấm **Đang chạy**. Chọn **1**, **2** hoặc **3** rồi bấm **Lưu giới hạn**. Thay đổi có hiệu lực với cả dashboard và bot đang chạy, kể cả khi lưu từ phiên mô phỏng. Không cần khởi động lại bot. Mặc định các dịch vụ của cùng tài khoản macOS xử lý một tác vụ tại một thời điểm.

![Giới hạn chạy song song trên Mac](docs/workers.png)

Có thể dùng Terminal để kiểm tra, thử trên dữ liệu tạm hoặc thay đổi giới hạn.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" workers status
"$SETUP" workers demo
```

Demo tạo hai tác vụ đồng thời, hủy tác vụ thứ ba đang chờ rồi in lịch sử. Demo dùng thư mục tạm, giữ nguyên cấu hình và hạn mức thật.

```zsh
# Cho phép hai tác vụ đồng thời
"$SETUP" workers 2

# Trở về chế độ tuần tự
"$SETUP" workers 1
```

- Dashboard và bot Telegram có hàng đợi riêng, mỗi hàng tối đa 10 tác vụ gồm cả việc đang chạy. Cả hai cùng dùng giới hạn đã chọn. Các lệnh `project review --live` và `code run --live` cũng phải có chỗ trống. Khi bận, Terminal báo lý do và chưa gọi AI. Lệnh `flow.py listen` độc lập và các demo cục bộ nằm ngoài cơ chế này.
- Khi giảm giới hạn, việc đã bắt đầu được chạy đến hết. Hệ thống chỉ nhận thêm việc khi số đang chạy xuống dưới giới hạn mới. Trong từng hàng, ưu tiên yêu cầu đủ điều kiện được duyệt trước. Hai lần đề xuất sửa cùng thư mục Git chạy lần lượt, kể cả khi đăng ký thư mục đó bằng hai tên. Các review độc lập vẫn có thể chạy đồng thời.
- Nhiều AI trong một lần review vẫn được gọi tuần tự theo chế độ đã duyệt. Ngân sách chung mặc định là 5 lượt gọi AI mỗi ngày. Mỗi lần gọi được kiểm tra lại ngay trước khi gửi. Nếu tác vụ khác dùng hết ngân sách giữa chừng, báo cáo có thể chỉ gồm kết quả một phần.
- Cấu hình lưu ở `~/Library/Application Support/HybridAI/workers/limit.json`. Các tiến trình phối hợp bằng khóa file của macOS. Nếu tiến trình dừng đột ngột, hệ điều hành giải phóng khóa. Lần khởi động tiếp theo đánh dấu tác vụ dang dở là gián đoạn và giữ nguyên lịch sử. Xem lại báo cáo trước khi gửi lại.
- Gửi `/workers` qua chat riêng đã ghép để xem tình trạng. Chỉ thay đổi giới hạn từ Mac. Phiên bản này không mở cổng truy cập từ máy khác.

### Phase 7 — GitHub Pull Request và GitLab Merge Request

Quy trình này dùng nhánh cục bộ `hybrid-ai/ID` do Hybrid AI tạo sau khi test đạt và bạn duyệt diff. Có thể kiểm thử với repo tạm và Docker trước khi ghép Telegram hoặc lưu khóa Git. Demo không gọi AI, không kết nối GitHub/GitLab và không gửi tin Telegram.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" pr demo
```

**Trong dashboard**, mở **Bản sửa → Xem diff → Duyệt bản sửa → Tạo nhánh**. Bấm **PR / MR** cạnh nhánh đã tạo. Kiểm tra máy chủ, nhánh đích, commit và các file thay đổi. Chọn AI rồi bấm **Xem lại yêu cầu review**. Có thể thử quy trình này bằng **Thử Git diff** với repo mẫu. Chỉ Terminal mới có lệnh đẩy code và đăng bản nháp thật.

![Xem trước PR và chọn AI kiểm tra Git diff](docs/pull-request.png)

**Trên Terminal**, thay `ID` bằng mã bản sửa gồm 16 ký tự từ `code list`.

```zsh
"$SETUP" code list
"$SETUP" pr preview ID
"$SETUP" pr review ID --mode codex
```

Thêm `--live` vào `pr review`, kiểm tra diff và gõ `LIVE` để gửi riêng diff cho một AI được phép. Giới hạn 48.000 byte. Diff gồm cả các dòng bị xóa và dòng ngữ cảnh, có thể chứa thông tin nhạy cảm. Kết quả lưu trên Mac, không tự chèn báo cáo vào PR/MR. Review này là bước tùy chọn. Thao tác duyệt nhánh Git và duyệt đăng nháp là hai quyết định riêng.

**Điều kiện đăng bản thật**

- Dự án đã đăng ký và bật sửa Python. Bản sửa có trạng thái `approved` và mã commit đã lưu từ Phase 7. Với bản cũ thiếu mã commit, tạo lại yêu cầu từ đầu.
- Dùng một `origin` duy nhất trên github.com hoặc gitlab.com với URL HTTPS hoặc SSH thông thường, không nhúng khóa, không đặt `pushurl` riêng. GitLab hỗ trợ nhóm con. Đường đẩy sử dụng HTTPS và token theo nhà cung cấp, kể cả khi origin dùng SSH.
- Nhánh checkout là nhánh đích. Commit hiện tại và commit nhánh đích trên máy chủ phải trùng với commit gốc từng được kiểm thử. Nếu nhánh đích tiến thêm, hãy tạo lại bản sửa trên commit mới.
- Chọn đúng một lệnh dưới đây và nhập token tại ô nhập ẩn trên Mac. Dùng tài khoản có quyền đọc dự án, tạo nhánh và mở PR/MR. Khóa được lưu vào Keychain, tách riêng với khóa AI và Telegram.

```zsh
"$SETUP" key github
# Hoặc
"$SETUP" key gitlab
```

**Đăng nháp** có thể kích hoạt CI và thông báo của dự án. Lệnh mặc định chỉ hiện kế hoạch. Chỉ chọn một trong hai cách chạy thật sau khi xem kỹ repo và commit.

```zsh
# Xác nhận trên Mac
"$SETUP" pr publish ID --live

# Hoặc xác nhận trên Mac và yêu cầu chủ bot duyệt thêm
"$SETUP" pr publish ID --live --telegram
```

Gõ `PUBLISH ID` theo dòng nhắc, thay ID bằng đúng mã bản sửa. Với `--telegram`, bot riêng phải được ghép, đang chạy và bật live. Giữ Terminal mở. Chủ bot có 5 phút để bấm **Duyệt đăng nháp** hoặc **Từ chối** trong chat riêng. Nếu nút không hoạt động, dùng lệnh kèm mã trong tin nhắn. Bot chỉ gửi thông tin repo, nhánh, mã commit và tóm tắt diff. Bỏ qua hoặc từ chối sẽ dừng lần đăng đó. Chỉ sử dụng lệnh không có `--telegram` khi bạn chủ đích xác nhận riêng trên Mac.

Script kiểm tra lại nhánh, commit, diff và đích trước khi push, chỉ tạo nhánh nguồn mới hoặc dùng lại nhánh khớp commit. Không tự merge, không xóa nhánh. Nếu lỗi API sau khi đẩy, nhánh có thể đã tồn tại. Hãy kiểm tra trên máy chủ trước khi thử lại. Script tra cứu PR/MR cùng nhánh, từ chối khi có xung đột và lưu đường dẫn kết quả tại `jobs/ID/publication.json`.

Tài liệu đối chiếu gồm [GitHub Pull Requests API](https://docs.github.com/en/rest/pulls/pulls#create-a-pull-request), [GitLab Merge Requests API](https://docs.gitlab.com/api/merge_requests/#create-a-merge-request), [GitLab Drafts](https://docs.gitlab.com/user/project/merge_requests/drafts/) và [Git push](https://git-scm.com/docs/git-push).

### Phase 8 — Từ issue đến kế hoạch được duyệt trên Telegram

Theo dõi mặc định tắt. Có thể thử trên repo Git tạm, với dữ liệu giả cho GitHub, GitLab, Telegram và AI. Demo kiểm tra cả thao tác bấm Duyệt hai lần.

```zsh
SETUP="$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
"$SETUP" issues demo
"$SETUP" issues list
```

**Bật cho một dự án**

1. Dùng bot riêng đã ghép bằng `setup`. Kiểm tra `status` và dùng `start` nếu dịch vụ đã dừng. Đăng ký dự án như Phase 2, chuẩn bị Docker và bật sửa Python như Phase 3. Dự án cần đúng một URL `origin` trên github.com hoặc gitlab.com.
2. Dùng `key github` hoặc `key gitlab` theo máy chủ. Chỉ cần quyền đọc issue nếu dùng riêng Phase 8. Khóa được dùng chung với Phase 7. Thay khóa có thể ảnh hưởng quyền mở bản nháp. Nhập khóa vào ô ẩn trên Mac.
3. Chọn một nhãn riêng mà chỉ người đáng tin cậy gắn được. Kiểm tra cả các issue cũ đang mang nhãn trước khi bật. Nội dung issue có thể do người ngoài cung cấp. Bộ lọc tự động có thể bỏ sót bí mật hoặc chỉ dẫn độc hại.
4. Ví dụ dưới đây dùng dự án đã đăng ký tên `app`, file Python số 1 và Claude. Có thể đổi thành Codex, DeepSeek hoặc AI khác đã bật và nằm trong danh sách `--allow`. Sau khi kiểm tra thông tin, gõ `ENABLE app` ở Terminal.

```zsh
"$SETUP" live --allow codex,claude
"$SETUP" project preview app
"$SETUP" issues enable app --select 1 --mode claude --label hybrid-ai
"$SETUP" issues list
```

**Khi có issue**

- Dịch vụ kiểm tra khi khởi động và nghỉ 120 giây giữa các vòng. Mỗi dự án quét tối đa 100 mục mới cập nhật nhất đang mở có nhãn đã chọn. Bỏ qua mục khóa, bí mật, tiêu đề quá 200 ký tự hoặc mô tả quá 6.000 ký tự. Danh sách [GitHub Issues](https://docs.github.com/en/rest/issues/issues#list-repository-issues) có thể chứa pull request nên script loại các mục này. Với [GitLab Issues](https://docs.gitlab.com/api/issues/#list-project-issues), script dùng số issue trong dự án và bỏ qua issue confidential.
- Mỗi dự án chờ tối đa một kế hoạch. Mỗi phiên bản issue tính theo nội dung và thời gian cập nhật chỉ được lập kế hoạch tự động một lần. Lượt này gửi tiêu đề, mô tả và tên file cho AI. Khi chỉ còn một lượt trong hạn mức chung của máy, bot dừng lập kế hoạch mới. Lượt cuối vẫn có thể được dùng cho tác vụ khác.
- Bot gửi kế hoạch, tên file, commit và AI vào chat riêng. Trong 5 phút, chọn **Duyệt tạo diff** hoặc **Từ chối**. Nếu nút không hoạt động, gửi nguyên lệnh `/issue_yes_…` hoặc `/issue_no_…` kèm mã trong chính tin đó. Mã hết hiệu lực sau khi dùng hoặc khởi động lại dịch vụ.
- Khi đến lượt, worker đọc lại issue và kiểm tra cấu hình, origin, HEAD và nội dung file. Nếu khớp, AI nhận kế hoạch đã duyệt cùng mã nguồn đã chọn để đề xuất sửa, tốn thêm một lượt. Xem tiến độ qua `/queue` và `/history`. Test chạy trong Docker. Xem diff rồi duyệt nhánh riêng trên Mac theo Phase 3. Đăng PR/MR vẫn cần bước riêng ở Phase 7. Dịch vụ không bình luận hoặc đóng issue.
- `issues list` hiển thị cấu hình và tối đa 15 trạng thái gần đây. `job_…` là mã hàng đợi, dùng `/job_…` trên Telegram để xem kết quả. Lịch sử issue lưu mã băm, tên dự án, số issue, thời điểm và trạng thái. Kế hoạch chờ duyệt chỉ ở RAM. Có thể yêu cầu thử lại kế hoạch có trạng thái `expired`, `interrupted`, `declined` hoặc `failed`. Lần quét tiếp theo có thể dùng thêm một lượt AI.

```zsh
"$SETUP" issues retry app 13
"$SETUP" issues disable app
```

Chạy `simulate`, ghép lại bot hoặc tắt sửa Python sẽ xóa cấu hình theo dõi tương ứng. Sau khi đổi AI, model hoặc origin, kiểm tra và bật lại theo dõi với đúng cấu hình. Dùng `logs` nếu dịch vụ gặp lỗi đọc issue.

### Phase 9 — Điều phối trên VPS, worker trên Mac và Linux

[Hướng dẫn cài đặt và thử Phase 9](PHASE9.md) dùng cùng script trong Downloads. Dùng `"$SETUP" cloud demo` để thử trên Docker cục bộ. Lệnh này chạy PostgreSQL và bộ điều phối tạm, mô phỏng Telegram và AI, rồi dọn tài nguyên của phiên thử.

### Cấu hình thêm AI

```zsh
"$SETUP" key deepseek
"$SETUP" provider gemini on --model gemini-3.5-flash
"$SETUP" key gemini
"$SETUP" live --allow codex,claude,deepseek
```

Codex và Claude dùng phiên đăng nhập CLI của cùng tài khoản macOS. Dùng `codex login` hoặc `claude auth login` khi cần. Với bot chạy nền, dùng `key` để lưu khóa dịch vụ vào Keychain. Dịch vụ không lấy biến môi trường riêng của Terminal. Kiểm tra `doctor --allow codex,claude,deepseek` trước khi bật cả ba. Chạy `update` sau khi nhận script mới và `restart` khi đường dẫn CLI thay đổi.

## Chạy trực tiếp từ mã nguồn

Các mục sau dành cho chạy thử bằng Terminal. Hãy dừng LaunchAgent trước khi dùng cùng bot. Phiên chạy trực tiếp ghép lại mỗi lần và giữ token trong RAM.

## 1. Chạy thử không cần tài khoản

```zsh
cd hybrid-flow
python3 flow.py demo
python3 flow.py demo --mode pipeline
python3 -B -m unittest -q
python3 flow.py doctor
```

Dùng Python 3.9 trở lên và PyYAML. Nếu máy thiếu PyYAML, tạo môi trường riêng bằng `python3 -m venv .venv`, chạy `source .venv/bin/activate` rồi `python3 -m pip install -r requirements.txt`. Không cần chạy script setup cũ hay mở cổng trên Mac.

Demo và test không gọi AI hoặc Telegram thật. Demo dùng danh sách AI đã bật trong YAML. `doctor` kiểm tra CLI, trạng thái đăng nhập, khóa API và model Ollama đã bật. Với dịch vụ dùng khóa, công cụ chỉ kiểm tra có khóa, chưa xác minh hạn mức hay quyền model. Dùng `doctor --allow codex,claude` nếu cần mã thoát khác 0 khi thiếu một trong hai CLI.

### Cấu hình AI

| Lựa chọn | Chuẩn bị trên Mac |
|---|---|
| Codex | Dùng `codex login` nếu CLI chưa đăng nhập. Model mặc định của CLI, có thể đặt `model` trong YAML. |
| Claude | Chạy `claude auth login` bằng tài khoản Claude trực tiếp. Model mặc định ở đây là `sonnet`. |
| DeepSeek | Đặt biến môi trường `DEEPSEEK_API_KEY` hoặc lưu mật khẩu chung trong macOS Keychain, service `hybrid-ai.deepseek`. |
| Gemini | Đổi `enabled` thành `true`, đặt `GEMINI_API_KEY` hoặc dùng Keychain service `hybrid-ai.gemini`. |
| Ollama | Bật Ollama trong YAML, dùng tên model đã tải trên máy và chạy server tại `127.0.0.1:11434`. Tắt tính năng cloud ở server bằng `OLLAMA_NO_CLOUD=1` và khởi động lại server. |

Nếu dùng zsh, đoạn dưới nhập khóa DeepSeek ẩn trong một shell con, kết thúc cùng phiên bot. Thay ID sau bước ghép đầu tiên. Keychain được dùng khi thiếu biến môi trường. Không đặt khóa trong YAML, nội dung chat hay đối số lệnh.

```zsh
(
  read -rs 'DEEPSEEK_API_KEY?DeepSeek API key: '
  echo
  export DEEPSEEK_API_KEY
  python3 flow.py listen --live --owner 123456789 --allow codex,claude,deepseek
)
```

## 2. Thử bot với Telegram thật, mô phỏng phần AI

Tạo bot riêng bằng `/newbot` trong [@BotFather](https://t.me/BotFather). Dùng bot riêng vì polling xác nhận các cập nhật của bot. Không dùng hai chương trình polling cùng token. Nếu bot có webhook, chương trình sẽ dừng và giữ nguyên webhook.

```zsh
python3 flow.py listen
```

1. Dán **Bot Token** vào ô nhập ẩn trên Mac. Token chỉ giữ trong RAM.
2. Kiểm tra tên bot hiện trên terminal. Gửi riêng cho đúng bot dòng `/start ...` hiện trên Mac trong 5 phút. Tài khoản gửi đúng mã trước sẽ được ghép. Có thể truyền `--owner ID` để khóa từ lần đầu nếu đã biết ID.
3. Xác nhận chat của bạn nhận được phản hồi, ghi lại Telegram ID dạng số trên Mac. Nếu ghép nhầm, dừng bằng Ctrl+C và chạy lại.
4. Gửi `/task Kiểm tra hàm average khi danh sách rỗng`, chọn nút AI. Nếu Telegram mở ô Reply, trả lời tin chọn AI bằng `Claude`, hoặc gửi riêng `/claude` hay `/choose MÃ claude`. Kiểm tra tên file, yêu cầu và các AI sẽ nhận dữ liệu.
5. Bấm **Duyệt** hoặc gửi `/approve MÃ_MỚI`. Nhập mã duyệt vừa nhận vào terminal. Enter trống để từ chối. Chọn **Hủy** hoặc gửi `/cancel MÃ` trước khi duyệt. Mã lựa chọn và mã duyệt khác nhau. Yêu cầu hết hạn sau 5 phút kể từ lúc tạo.
6. Kiểm tra phản hồi ghi MÔ PHỎNG. Dừng bằng Ctrl+C.

### Câu lệnh trên Telegram

| Ví dụ | Hành vi |
|---|---|
| `/providers` hoặc `/status` | Xem danh sách khả dụng hoặc yêu cầu đang chờ. |
| `/review claude Xem lỗi logic` | Chọn trực tiếp. Có thể thay bằng `codex`, `deepseek`, `gemini` hoặc `ollama`. |
| `/review all Tìm lỗi` | Gọi tuần tự mọi AI khả dụng trong phiên, mỗi AI nhận cùng yêu cầu và file. Báo cáo gồm từng phần riêng, giữ cả phần thành công nếu AI khác lỗi. |
| `/review pipeline Xác minh lỗi` | Mặc định Codex review trước, Claude nhận cả file và nhận xét Codex để kiểm tra chéo. Dừng nếu một bước lỗi. |
| `/review fallback Tìm lỗi` | Mặc định thử Codex, chỉ chuyển sang Claude nếu Codex lỗi. Cả hai phải được duyệt trước. |
| `/review auto Phân tích hiệu năng` | So từ khóa theo thứ tự `routing.auto`, dùng `routing.default` nếu không khớp. |
| `/review economy Tìm lỗi` | Dùng AI đặt trong `routing.economy`, không tự so giá. |
| `/review private Kiểm tra dữ liệu` | Chỉ gọi Ollama trên loopback. Telegram vẫn nhận tin nhắn, tên file và trạng thái. Tránh ghi bí mật trong yêu cầu. |

Cấu hình mặc định bật Codex, Claude và DeepSeek. Gemini và Ollama cần bật trong [providers.yaml](providers.yaml). Để tách chính sách cho từng dự án, tạo bản sao YAML, tắt AI không cho phép và truyền `--config /duong/dan/project.yaml`. Cờ `--allow` chỉ thu hẹp thêm tập AI. Mỗi phiên đọc cấu hình một lần. Nếu thiếu AI đã chỉ định, ví dụ quy tắc auto chọn Claude nhưng Claude chưa đăng nhập, bot từ chối lựa chọn đó. Chỉ chế độ fallback mới chuyển AI khi lỗi. Với all, danh sách trước khi bấm duyệt là danh sách thực tế sẽ gọi.

## 3. Chạy review thật

Thay số ví dụ bằng Telegram ID đã xác minh. Kiểm tra nội dung file và danh sách AI trước khi gõ `LIVE`. Nhập token, ghép lại bằng mã mới rồi gửi lệnh trên Telegram. Mặc định vẫn phải duyệt thêm ở Mac.

```zsh
OWNER=123456789
cat example.py
python3 flow.py listen --owner "$OWNER" --live --allow codex,claude --file ./example.py
```

Mỗi lần duyệt có thể tính phí hoặc trừ hạn mức. Với file mẫu, kiểm tra báo cáo có phân tích trường hợp chia cho 0 trong `average([])`. Xem báo cáo bằng lệnh sau.

```zsh
open "$HOME/Library/Application Support/HybridAI/reports"
```

Bot chỉ gửi trạng thái và thông tin duyệt qua Telegram. Báo cáo dạng văn bản có quyền 0600, không tự xóa và có thể chứa source code. Không tự động chạy lệnh từ báo cáo.

## 4. Vận hành riêng phiên Terminal `flow.py listen`

- Thêm `--remote` để bỏ bước xác nhận tại Mac cho phiên hiện tại. Giữ máy thức và terminal chạy. Nếu Telegram bị chiếm, người khác có thể dùng các AI đã bật cho bản chụp đang mở.
- Dùng file UTF-8 tối đa 48.000 byte đã kiểm tra. Bộ lọc tên file không phát hiện mọi secret. Khởi động lại khi đổi file. Tất cả AI được duyệt đều nhận toàn bộ nội dung file khi đến lượt.
- Giới hạn 5 lượt gọi AI mỗi phiên, kể cả lượt lỗi. Chế độ nhiều AI cần đủ ngân sách cho toàn bộ danh sách trước khi chạy. Fallback chỉ trừ số lượt thực tế. Mỗi CLI có tối đa 180 giây. HTTP có thời gian chờ socket 180 giây. Chỉ xử lý một task mỗi lần. Khi bận, bot chưa đọc thêm tin nhắn. Ctrl+C để dừng.
- Mất kết nối có thể cần ghép lại. Kiểm tra báo cáo trước khi gửi lại yêu cầu. Khi token bị lộ, thu hồi qua BotFather. Không có dịch vụ nền tự chạy sau khi khởi động Mac.
- CLI chạy trong thư mục tạm, truyền prompt qua stdin. Codex dùng read-only, Claude dùng restricted, tắt công cụ tích hợp và giới hạn MCP. Cách này chưa cách ly như máy ảo. Cần kiểm tra chính sách quản trị của CLI và cấu hình server Ollama trước khi xử lý dữ liệu nhạy cảm.

## 5. Lộ trình triển khai rộng hơn

Các bước sau là đề xuất phát triển tiếp. Phase 9 bổ sung bộ điều phối đa máy cho review và đề xuất sửa Python.

| Giai đoạn | Việc triển khai | Điều kiện để chuyển bước |
|---|---|---|
| Chuẩn hóa setup | Tách kiểm tra, lập kế hoạch, áp dụng và xác minh. Hiện diff trước khi đổi file và service. Ghi file tạm với quyền 0600 rồi đổi tên. Lưu token dịch vụ dài hạn trong Keychain. | Chạy setup hai lần cho cùng kết quả. Hủy trước khi áp dụng giữ nguyên mật khẩu, Git remote và dịch vụ cũ. |
| Vận hành nhiều máy | Bổ sung bản sao ngoài VPS và cảnh báo độc lập khi VPS ngừng hoạt động. | Thử khôi phục dữ liệu ở môi trường riêng và kiểm tra lại lịch sử tác vụ. |
| Triển khai | Tách quyền deploy khỏi worker, gắn duyệt với commit cụ thể, có thao tác phục hồi. | Log không lộ token. Có thể truy vết ai duyệt, commit nào đã chạy, test nào đạt và cách quay lại bản cũ. |

Tài liệu đối chiếu gồm [Telegram Bot API](https://core.telegram.org/bots/api#inlinekeyboardbutton), [Codex CLI](https://developers.openai.com/codex/cli/reference/), [Claude CLI](https://code.claude.com/docs/en/cli-reference), [DeepSeek](https://api-docs.deepseek.com/), [Gemini](https://ai.google.dev/api/generate-content) và [Ollama](https://docs.ollama.com/faq).
