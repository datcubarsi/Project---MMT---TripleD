<h1 align="center">CHÍNH SÁCH QUYỀN RIÊNG TƯ VÀ TỐI THIỂU DỮ LIỆU</h1>
<p align="center"><strong>ĐỒ ÁN MÔN HỌC — OPENGUARD KIDS (OPENPACT)</strong></p>

> Tài liệu đặc tả chính sách dữ liệu của hệ thống **OpenGuard Kids (OGK / OpenPact)** theo nguyên tắc **NT2 (Tối thiểu dữ liệu)**, **NT5 (Minh bạch hai chiều)** và **Nghị định 13/2023/NĐ-CP** về bảo vệ dữ liệu cá nhân của trẻ em.

---

## 1. Bảng ánh xạ Dữ liệu – Mục đích – Thời hạn lưu – Quyền truy cập

Mọi trường dữ liệu lưu trữ trên `OGK-Server` và `OGK-Agent` đều phải giải trình mục đích sử dụng cụ thể. Các trường không phục vụ trực tiếp cho mục đích quản lý minh bạch đều bị loại bỏ khỏi lược đồ.

| Nhóm dữ liệu | Trường dữ liệu lưu trữ | Mục đích sử dụng | Thời hạn lưu | Ai xem được | Cơ chế bảo vệ |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Tài khoản (`User`)** | `email`, `full_name`, `role` (`parent` / `child-view` / `admin`), `password_hash`, `totp_secret` | Đăng nhập, phân quyền RBAC và xác thực 2 lớp TOTP | Đến khi xóa tài khoản | Chủ tài khoản (`admin` chỉ xem audit hệ thống) | Băm **Argon2id**; `totp_secret` mã hóa **AES-GCM** |
| **Hồ sơ trẻ (`Child`)** | `display_name`, `age_group` (`6-8`, `9-11`, `12-14`, `15-17`), `paused_until`, `data_purged_at` | Gắn tên hiển thị và áp dụng preset hạn mức/bộ lọc theo độ tuổi | Đến khi phụ huynh xóa hồ sơ | Phụ huynh sở hữu & tài khoản `child-view` tương ứng | `display_name` mã hóa **AES-GCM**; chống IDOR ở tầng truy vấn |
| **Thiết bị (`Device`, `DeviceToken`)** | `name`, `fingerprint_hash`, `device_key`, `access_token`, `refresh_token`, `last_seen_at`, `used_today_sec`, `locked`, `clock_skew_sec` | Ghép đôi có đồng thuận phụ huynh (mã 8 ký tự, hạn 10 phút), xác thực API và bù lệch giờ | Đến khi gỡ thiết bị (`revoked` / `uninstall`) | Phụ huynh sở hữu (`child-view` chỉ xem trạng thái dùng) | `fingerprint_hash` & token băm **SHA-256**; trên Agent lưu bằng **DPAPI** |
| **Chính sách (`Policy`)** | `version`, `data` (lịch 7×48, quota, danh sách web/app, chế độ offline), `signature` | Quy định khung giờ, hạn mức và quy tắc lọc trên thiết bị | Phiên bản hiện hành (cập nhật đè) | Phụ huynh sở hữu & trẻ (**NT5**) | Ký **HMAC-SHA256** bằng `device_key`; Agent từ chối nếu sai chữ ký |
| **Sự kiện (`Event`)** | 7 trường bắt buộc: `ts`, `device_id`, `child_id`, `type`, `subject`, `duration_sec`, `policy_id` (+ `event_id` chống ghi đôi) | Thống kê thời gian, top 10 app/tên miền, số lần chặn và cảnh báo | **Tối đa 90 ngày** (`retention_job`), hoặc xóa ngay theo yêu cầu | Phụ huynh sở hữu & chính trẻ đó (**NT5**) | `subject` chỉ giữ tên app hoặc tên miền cấp hai (`sanitize_subject`) |
| **Yêu cầu & Nhiệm vụ (`ChildRequest`, `RewardTask`)** | `type`, `subject`, `minutes`, `message`, `title`, `reward_minutes`, `child_note`, `status` | Thực hiện **NT3** (*Xin thêm giờ*, *Báo chặn nhầm*) và thưởng giờ làm nhiệm vụ | Đến khi xóa dữ liệu/hồ sơ trẻ | Phụ huynh sở hữu & chính trẻ đó | `message` mã hóa **AES-GCM** tại SQLite |
| **Nhật ký kiểm toán (`AuditLog`)** | `ts`, `actor_id`, `action`, `target`, `ip`, `old_value`, `new_value` | Minh bạch mọi thay đổi luật, tạm nghỉ, gỡ thiết bị (**NT5**) | Phục vụ truy vết kiểm toán đến khi xóa tài khoản | Phụ huynh (đầy đủ); `child-view` **ẩn `ip` và `actor_id`** | Chỉ đọc qua API; tự động ghi mọi thao tác nhạy cảm |
| **Bộ đệm cục bộ (`agent_cache.db`)** | `policy_cache`, `quota_state`, `event_queue`, `recent_blocks` | Thực thi khi mất mạng và hiển thị lý do chặn gần nhất (**NT4**) | Xóa ngay khi nhận `purge_cache` / `uninstall` (hoặc quá 90 ngày) | Chỉ `SYSTEM` & `Administrators` trên máy (ACL `icacls`) | Bảo vệ thư mục bằng ACL; tự dọn khi có lệnh xóa |

---

## 2. Chuẩn tối thiểu dữ liệu sự kiện & Danh mục không thu thập (NT2)

- **Lược đồ sự kiện gửi từ Agent lên Server** chỉ gồm đúng **7 trường dữ liệu** (`ts`, `device_id`, `child_id`, `type`, `subject`, `duration_sec`, `policy_id`) kèm khóa kỹ thuật `event_id` (`idempotency_key` chống ghi trùng khi đồng bộ ngoại tuyến). Trường `type` chỉ nhận 9 giá trị định sẵn: `app_start`, `app_stop`, `domain_query`, `blocked_app`, `blocked_domain`, `quota_warning`, `locked`, `unlock_request`, `override_granted`.
- **Dữ liệu tuyệt đối không thu thập (Danh mục cấm):**
  - Đường dẫn URL đầy đủ kèm tham số truy vấn (`?token=...`, `/bai-viet/...`).
  - Nội dung tin nhắn, email, tài liệu cá nhân hoặc nội dung tìm kiếm chi tiết.
  - Phím gõ (keylogger), tiêu đề cửa sổ, ảnh chụp màn hình, webcam hoặc micro.
  - Không chia sẻ hay gửi dữ liệu tới bất kỳ dịch vụ bên thứ ba nào.

---

## 3. Đồng thuận pháp lý & Cơ chế xóa dữ liệu hai đầu (Nghị định 13/2023/NĐ-CP)

1. **Điểm kiểm soát đồng thuận:** Agent không thể gửi dữ liệu nếu chưa được phụ huynh chủ động tạo **mã ghép đôi 8 ký tự** (hiệu lực 10 phút, dùng một lần) trên Dashboard; thời điểm xác nhận được ghi vào `AuditLog`.
2. **Tự động hủy dữ liệu sau 90 ngày:** Tác vụ nền `retention_job` định kỳ xóa các bản ghi `Event` có `ts` quá 90 ngày.
3. **Xóa toàn bộ dữ liệu tức thì:** Khi phụ huynh chọn **"Xóa toàn bộ dữ liệu của con tôi"** (`DELETE /reports/children/{child_id}/data`), Server xóa sạch sự kiện/yêu cầu trên cơ sở dữ liệu và gửi lệnh `purge_cache` (qua WebSocket nếu trực tuyến hoặc qua Heartbeat nếu thiết bị từng ngoại tuyến) để Agent xóa sạch bộ đệm cục bộ.
4. **Gỡ cài đặt hợp pháp:** Lệnh `uninstall` yêu cầu xác thực đúng email và mật khẩu phụ huynh (`POST /enroll/uninstall`), thu hồi token thiết bị, ghi nhật ký `device.uninstall` và xóa khóa DPAPI cùng cache cục bộ.

---

## 4. Bản tóm tắt dành cho học sinh

OpenPact là công cụ giúp cân bằng thời gian học và giải trí trên máy tính, **không phải phần mềm theo dõi lén**.

- **OpenPact ghi lại những gì?**
  - Tên trang web vừa mở (ví dụ `olm.vn` — chỉ lưu tên trang, **không lưu** đường link chi tiết hay nội dung bên trong).
  - Tên ứng dụng đã mở và tổng thời gian dùng máy trong ngày (ví dụ dùng `code.exe` hết `30 phút`).
  - Lời nhắn khi bấm **Xin thêm giờ**, **Báo chặn nhầm** hoặc nhiệm vụ thưởng giờ từ Bố/Mẹ.
- **OpenPact KHÔNG BAO GIỜ xem hay lưu những gì?**
  - Không đọc tin nhắn, email, bài làm hay tệp cá nhân.
  - Không ghi lại các phím đã bấm, không chụp ảnh màn hình, không bật camera hay micro.
  - Không gửi thông tin ra cho người lạ hoặc bên thứ ba.
- **Dữ liệu giữ trong bao lâu?**
  - Tự động xóa sau **90 ngày**, hoặc xóa sạch ngay lập tức nếu Bố/Mẹ bấm **Xóa toàn bộ dữ liệu**.
- **Quyền lợi của người dùng nhỏ tuổi:**
  - Biểu tượng khiên OpenPact luôn hiện rõ ở góc màn hình (nếu bị ẩn, ứng dụng sẽ tự dừng).
  - Xem được bảng thống kê thời gian dùng máy và nhật ký thay đổi luật giống hệt Bố/Mẹ.
  - Có thể bấm **Xin thêm giờ** hoặc **Báo chặn nhầm** bất cứ lúc nào.
  - Các trang an toàn như Tổng đài bảo vệ trẻ em **111** (`tongdai111.vn`) và trang trường học **luôn luôn mở**.
