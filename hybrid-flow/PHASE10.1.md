# HybridAI 10.1 · VPN và SSH

Mở Terminal trên Mac và chạy cùng bộ cài.

```zsh
"$HOME/Downloads/AnhNH/hybrid-ai-setup.sh"
```

## Khi chưa có VPS

Nếu máy đã cài, chọn **13 · VPN và SSH** để xem trạng thái. Chọn **1** khi muốn kết nối Tailscale trên Mac. Gõ `VPN` rồi xác nhận cài đặt hoặc kết nối nếu có lời nhắc. Tailscale có thể mở trình duyệt yêu cầu đăng nhập và macOS có thể hỏi quyền tạo VPN. Chọn **0** để quay lại mà không đổi mạng.

Chọn **1 → 4** từ menu quản lý để thử Demo. Demo dùng dữ liệu mẫu và có tùy chọn chạy Cloud Hub trong Docker. Không cần đăng nhập VPN, Telegram hoặc AI.

## Khi có VPS Linux

1. Chọn **1 → 3** cho Hybrid. Trên Mac mới cài lần đầu, chọn **3** tại màn hình chọn kiến trúc. Nếu muốn chạy cả Hub lẫn worker trên VPS, chọn Cloud. Trong Cloud, worker Linux kết nối Hub qua loopback. VPN phục vụ kết nối từ Mac tới VPS.
2. Điền SSH alias hoặc `user@host`, cổng SSH và phương thức đăng nhập. Chọn tài khoản thường có quyền Docker, Git, Python 3.9+, venv và Docker Compose v2. Một số bước cài gói cần sudo.
3. Xác minh fingerprint của máy chủ với nhà cung cấp VPS. Khi chưa có SSH key, chọn **3 · Mật khẩu VPS để đăng ký khóa riêng mới**. Sau khi gõ `KEY`, OpenSSH hỏi mật khẩu trong Terminal. Khóa riêng được tạo trong `~/.ssh/hybridai_…` trên Mac. Chỉ public key được thêm vào `authorized_keys` của tài khoản đã chọn. Có thể dùng SSH agent để mở khóa khi chạy nền. Không gửi mật khẩu, token hoặc private key qua chat.
4. Bộ cài dùng SSH ban đầu để triển khai Hub. Đến bước **VPN và SSH**, chọn đường kết nối. Script giữ nguyên firewall và cổng SSH ban đầu. Duy trì quyền truy cập console của nhà cung cấp VPS để phục hồi nếu cần.

| Phím | Chế độ | Cách hoạt động |
|---|---|---|
| 1 | SSH Tunnel | Mặc định tương thích với bản trước. Worker mở đường hầm SSH đến cổng 18763 trên loopback của VPS. |
| 2 | Tailscale HTTPS | Worker kết nối trực tiếp qua HTTPS cổng 18443 trong tailnet. Cần HTTPS, MagicDNS, quyền Tailscale Serve và SSH qua VPN để quản trị. |
| 3 | Tailscale + SSH | Khuyến nghị cho Hybrid. SSH sử dụng IPv4 của VPS trong tailnet. Hub giữ cổng 18763 trên loopback. |
| 4 | WireGuard + SSH | Dùng tunnel WireGuard hiện có hoặc tạo cặp cấu hình mới cho một Mac và một VPS. SSH đi qua IP riêng. |

## Tailscale

- Dùng cùng tailnet cho Mac và VPS. Script hỗ trợ cài [ứng dụng Mac qua Homebrew](https://formulae.brew.sh/cask/tailscale-app) và [gói chính thức cho Ubuntu hoặc Debian](https://pkgs.tailscale.com/stable/). Đăng nhập theo liên kết do Tailscale cung cấp. Kiểm tra quyền thiết bị trong bảng quản trị Tailscale nếu mạng yêu cầu phê duyệt.
- Cho phép Mac truy cập cổng SSH của VPS trong chính sách tailnet. Với chế độ 3, SSH server cần cho phép chuyển tiếp tới `127.0.0.1:18763`. Bộ cài sử dụng OpenSSH thường và giữ kiểm tra danh tính máy chủ qua [HostKeyAlias](https://man.openbsd.org/ssh_config#HostKeyAlias).
- Với chế độ 2, chỉ gõ `SERVE` nếu bạn đồng ý chia sẻ cả Hub và dashboard cho các máy được chính sách tailnet cho phép. Giới hạn quyền truy cập TCP 18443 vào các máy cần thiết. Tên máy có thể xuất hiện trong nhật ký chứng chỉ công khai. [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve) chạy nền, duy trì sau khởi động lại. Script không bật Funnel. Nếu muốn tắt, chuyển sang chế độ khác, kiểm tra các worker liên quan rồi chọn **13 → 4** và gõ `OFF`.
- Khi Tailscale báo Stopped, hãy dùng **13 → 1** để kết nối. Nếu VPS được đăng ký lại với ID hoặc IP mới, cần xác minh lại thiết bị trước khi dùng worker.

## WireGuard

Gõ `WG` khi muốn tạo cấu hình riêng. Cần [wireguard-tools](https://www.wireguard.com/install/) và wireguard-go trên Mac, wg-quick và systemd trên VPS. Khóa được tạo riêng ở từng máy. Mặc định VPS dùng `10.77.41.1`, Mac dùng `10.77.41.2`. Chọn cặp IPv4 riêng chưa trùng với mạng đang sử dụng. Mỗi bên chỉ định tuyến địa chỉ bên kia bằng `/32`.

VPS cần nhận UDP trên cổng đã chọn, mặc định 51820. Kiểm tra firewall của VPS và của nhà cung cấp trước khi chạy. Script không mở cổng thay bạn. Trên VPS, cấu hình nằm ở `/etc/wireguard/hybridai.conf` và dùng `wg-quick@hybridai`. Trên Mac, cấu hình nằm trong `~/Library/Application Support/HybridAI/wireguard`. Nếu Mac khởi động lại, dùng **13 → 5** để bật lại profile đã tạo. Khi chọn tunnel đã có, hãy bật tunnel bằng công cụ bạn đang dùng.

## Kiểm tra và đổi kết nối

Chọn **13 → 2** để kiểm tra Hub và worker đã ghép hoặc **13 → 3** để đổi chế độ. Khi thay đường kết nối của worker, script kiểm tra khóa và phạm vi dự án trước khi hỏi xác nhận `ROUTE`. Cấu hình mới được nạp giữa các tác vụ. Nếu muốn trở về đích SSH ban đầu, chọn chế độ 1 và xác nhận `SSH`.

Khi VPN ngắt, worker chờ kết nối lại. Hệ thống không tự chuyển sang IP công khai. Lỗi kiểm tra trước khi chuyển sẽ giữ nguyên cấu hình worker cũ. Các gói VPN đã cài, public key đã đăng ký, profile đã tạo, kết nối đã bật và Tailscale Serve có thể vẫn còn sau khi hủy hoặc gặp lỗi.
