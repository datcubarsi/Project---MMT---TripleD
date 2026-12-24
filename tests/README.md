# Bộ kiểm thử tự động OpenGuard Kids (`/tests`)

Bộ kiểm thử gồm **60 test case** (**48 unit test** và **12 kịch bản tích hợp**), vượt mức tối thiểu theo đặc tả (≥ 15 unit test và ≥ 5 kịch bản tích hợp):

- **Unit tests (`tests/unit/`)**:
  - Xác thực Argon2id, khóa tài khoản 5 lần sai, rate-limit, CSRF & thu hồi phiên, mã hóa AES-GCM tại chỗ, **TOTP 2FA** (`setup`/`enable`/`login`/`disable`), RBAC (bao gồm vai trò `admin` trên `/audit/admin/all`) & chống IDOR.
  - Chữ ký HMAC-SHA256 chính sách, 4 nhóm tuổi (`6-8`, `9-11`, `12-14`, `15-17`) kèm phân hóa preset web/app/khung giờ, danh sách miễn chặn NT6, lược đồ sự kiện tối thiểu NT2, retention 90 ngày, xuất CSV/PDF.
  - Bộ 210 tên miền 6 nhóm + 50 miền chặn & 20 miền giáo dục F2 + 60 miền Phụ lục, SafeSearch, DNS Proxy UDP/TCP IPv4 & IPv6 (`::1`), `WindowsDNSConfigurator` (sao lưu/khôi phục IPv4/IPv6 + xóa DNS cache + **tự phát hiện/khôi phục nếu DNS bị đổi thủ công** + tạm nghỉ 2h).
  - Kiểm soát ứng dụng theo SHA-256 chống đổi tên & tạm nghỉ 2h, hạn mức 7×48 (`WARNING_MINUTES = (10, 5, 1)`, idle `300s`, **ân hạn lưu bài 60s**), chính sách ngoại tuyến, Certificate Pinning (`gen_dev_tls.py`), DPAPI, **ACL `icacls` SID chuẩn Windows**.
  - Dashboard SSR (Parent/Child UI + banner **Tạm nghỉ 2h**), luồng giao/hoàn thành/duyệt nhiệm vụ thưởng giờ, `tray_ui` helpers, Local IPC và chế độ **chống ẩn Tray (`strict_tray`)**.
- **Integration tests (`tests/integration/`)**: 12 kịch bản đầu-cuối chạy với `OGK-Server` (Uvicorn + SQLite tạm) và `OGK-Agent` (`AgentRuntime`, `WebSocketWorker`, `HeartbeatWorker`, `LocalDNSProxy`, đồng bộ nhiệm vụ thưởng giờ, nhóm tuổi, **Tạm nghỉ 2h realtime + NT1/NT4 giải thích lý do chặn**, **đồng bộ `purge_cache` xóa bộ đệm cục bộ qua WS & Heartbeat**, và **gỡ cài đặt hợp pháp đòi mật khẩu phụ huynh**).

---

## Hướng dẫn cài đặt và chạy trên máy sạch

### Bước 1: Cài Python
1. Tải và cài **Python 3.11+** trên Windows (khi cài nhớ tick **"Add python.exe to PATH"**).
2. Tải mã nguồn về máy và di chuyển vào thư mục gốc dự án `Project---MMT---TripleD`.

### Bước 2: Tạo môi trường ảo và cài thư viện
Mở dòng lệnh tại thư mục gốc dự án và chạy lần lượt:

```powershell
python -m venv env
.\env\Scripts\python.exe -m pip install --upgrade pip
.\env\Scripts\python.exe -m pip install -r requirements.txt -r agent\requirements.txt pytest
```

### Bước 3: Chạy kiểm thử
Chạy toàn bộ 60 test:

```powershell
.\env\Scripts\python.exe -m pytest
```

Hoặc chạy riêng từng nhóm:

```powershell
.\env\Scripts\python.exe -m pytest -m unit
.\env\Scripts\python.exe -m pytest -m integration
```

> Lưu ý nộp bài (Mục 8): Chụp ảnh màn hình kết quả chạy `pytest` thành công và đính kèm vào thư mục `/tests` hoặc phụ lục báo cáo.
