# Hướng dẫn cài đặt và vận hành OGK Agent (Windows)

OGK Agent là ứng dụng chạy trên máy Windows của trẻ, kết nối với **OGK Server** (`server/`) và **Dashboard OpenPact** (`dashboard/`) để thực thi chính sách an toàn trực tuyến một cách minh bạch.

---

## 1. Cài đặt phụ thuộc

Từ thư mục gốc dự án:

```powershell
cd agent
pip install -r requirements.txt
```

> Lưu ý:
> - DPAPI (`CryptProtectData`/`CryptUnprotectData`), theo dõi tương tác (`GetLastInputInfo`) và khóa màn hình (`LockWorkStation`) gọi trực tiếp Win32 API qua `ctypes`.
> - `pywin32` chỉ bắt buộc khi bạn cài Agent thành **Windows Service**.
> - `pystray` chỉ cần để hiển thị biểu tượng ở khay hệ thống (nếu chưa cài, lệnh `tray` sẽ tự mở trực tiếp cửa sổ minh bạch Tkinter).

---

## 2. Ghép đôi thiết bị (Enrollment)

1. Phụ huynh đăng nhập Dashboard OpenPact (VD: `http://127.0.0.1:8000`), chọn hồ sơ trẻ và nhấn **Tạo mã ghép đôi** (mã 8 ký tự, hiệu lực 10 phút).
2. Trên máy trẻ, chạy lệnh:

```powershell
cd agent
python -m ogk_agent.service enroll --server http://127.0.0.1:8000 --code XXXXXXXX --name "Laptop của bé"
```

Nếu chuẩn bị cài thành Windows Service (chạy dưới tài khoản `LocalSystem`), thêm cờ `--machine-scope` (chạy bằng PowerShell quyền Administrator):

```powershell
python -m ogk_agent.service enroll --server https://server.example.com --code XXXXXXXX --name "Laptop của bé" --machine-scope
```

Thông tin `device_id`, `device_key`, `access_token` và `refresh_token` được mã hóa bằng **Windows DPAPI** và lưu tại `%ProgramData%\OGKAgent\credentials.dpapi` (hoặc `%LOCALAPPDATA%\OGKAgent\`).

---

## 3. Chạy thử chế độ Console (Debug / Demo)

Chế độ này không cần quyền Administrator khi dùng cổng DNS > 1024 (VD: `--dns-port 5353`):

```powershell
cd agent
python -m ogk_agent.service run --dns-port 5353
```

Mở giao diện khay hệ thống / màn hình minh bạch cho trẻ ở một cửa sổ PowerShell khác:

```powershell
cd agent
python -m ogk_agent.service tray
# Hoặc mở thẳng cửa sổ minh bạch:
python -m ogk_agent.service transparency
```

---

## 4. Cài đặt làm Windows Service (Triển khai thực tế)

Mở **PowerShell với quyền Administrator**:

```powershell
cd agent
python -m ogk_agent.service install
python -m ogk_agent.service start
```

Các lệnh quản lý khác:

```powershell
python -m ogk_agent.service stop
python -m ogk_agent.service remove
```

## 5. Bảo vệ nâng cao, Gỡ cài đặt hợp pháp & HTTPS TLS Pinning

- **Khóa quyền thư mục dữ liệu (ACL SYSTEM + Administrators — F5):**
  `python -m ogk_agent.service protect-dir` (hoặc thêm `--lock-acl` khi chạy `run` / `--machine-scope` khi `enroll`)
- **Khóa chống tự ý đổi DNS thủ công (Windows Firewall Outbound UDP/TCP 53 — F2):**
  `python -m ogk_agent.service run --tray --system-dns --lock-dns`
- **Chống ẩn Tray minh bạch (F5):**
  Thêm `--require-tray` khi chạy `run --tray` để Agent tự dừng nếu Tray không khởi tạo được hoặc bị tắt bất thường.
- **Gỡ cài đặt hợp pháp (F4 — bắt buộc xác nhận email + mật khẩu phụ huynh):**
  `python -m ogk_agent.service uninstall --email <email_phu_huynh>`
- **TLS Pinning khi chạy Server HTTPS (`gen_dev_tls.py`):**
  Đặt biến môi trường `$env:OGK_TLS_PINS = "sha256/<PIN_TU_GEN_DEV_TLS>"` trước khi chạy Agent.

---

## 6. Đối phó DNS-over-HTTPS (DoH) và chống đổi DNS thủ công (F2)

### 6.1. Khi bật DoH (Secure DNS) trong Chrome / Edge / Firefox

- **Firefox**: Tự động gửi truy vấn canary `use-application-dns.net`. `LocalDNSProxy` trả `NXDOMAIN`, nên Firefox tự tắt DoH và quay về DNS cục bộ `127.0.0.1:53`.
- **Chrome / Edge**:
  - Khi bật chế độ *"With your current service provider"* hoặc *"Custom"* bằng tên miền (`dns.google`, `cloudflare-dns.com`, `chrome.cloudflare-dns.com`, ...): `LocalDNSProxy` trả `NXDOMAIN` cho các điểm cuối DoH.
  - **Lưu ý giới hạn & cách xử lý dứt điểm**: Chrome/Edge có sẵn danh sách **IP bootstrap cứng** (`8.8.8.8`, `1.1.1.1`, `9.9.9.9`) nên khi người dùng chọn nhà cung cấp có sẵn trong Chrome, trình duyệt có thể kết nối thẳng HTTPS (TCP/UDP 443) tới IP đó mà không cần phân giải DNS. Để chặn triệt để:
    1. Áp dụng **Group Policy Registry** tắt Secure DNS cho Chrome & Edge (chạy PowerShell quyền Administrator):
       ```powershell
       python -m ogk_agent.service harden-dns --apply
       ```
       (Thiết lập `DnsOverHttpsMode = "off"` và `BuiltInDnsClientEnabled = 0` tại `HKLM:\SOFTWARE\Policies\Google\Chrome` và `HKLM:\SOFTWARE\Policies\Microsoft\Edge`.)
    2. Bật `DNSBypassGuard` (tự động kích hoạt khi chạy với `--system-dns` trên cổng `53`): chặn outbound TCP/UDP 443 tới các IP bootstrap DoH và chặn DoT (TCP 853).

### 6.2. Chống đổi cấu hình DNS thủ công sang `8.8.8.8`

Khi chạy Agent với `--system-dns` (quyền Administrator / Windows Service):
1. **Windows Firewall**: Chỉ cho phép tiến trình `OGK Agent` gửi truy vấn UDP/TCP cổng `53` ra ngoài; mọi ứng dụng khác gửi thẳng tới `8.8.8.8:53` bị chặn.
2. **DNS Watchdog (chu kỳ 5 giây)**: Tự động phát hiện nếu DNS của card mạng bị đổi khỏi `127.0.0.1` / `::1`, lập tức ép lại về `127.0.0.1`, xóa cache DNS (`Clear-DnsClientCache`) và ghi nhận sự kiện cảnh báo.
3. **Giới hạn cần nêu rõ**: Tài khoản trẻ **phải là Standard User** trên Windows (không có quyền Administrator); nếu trẻ có quyền Administrator, trẻ có thể tự tắt Windows Firewall hoặc gỡ Service.

