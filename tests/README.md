# Bộ kiểm thử tự động OpenGuard Kids (`/tests`)

Bộ kiểm thử gồm **47 test case** (**39 unit test** và **8 kịch bản tích hợp**), vượt mức tối thiểu theo đặc tả (≥ 15 unit test và ≥ 5 kịch bản tích hợp):

- **Unit tests (`tests/unit/`)**:
  - Xác thực Argon2id, khóa tài khoản 5 lần sai, rate-limit, CSRF & thu hồi phiên, mã hóa AES-GCM tại chỗ, RBAC & chống IDOR.
  - Chữ ký HMAC-SHA256 chính sách, 4 nhóm tuổi (`6-8`, `9-11`, `12-14`, `15-17`) kèm phân hóa preset web/app/khung giờ, danh sách miễn chặn NT6, lược đồ sự kiện tối thiểu NT2, retention 90 ngày, xuất CSV/PDF.
  - Bộ 210 tên miền 6 nhóm + 50 miền chặn & 20 miền giáo dục F2 + 60 miền Phụ lục, SafeSearch, DNS Proxy UDP/TCP IPv4 & IPv6 (`::1`), `WindowsDNSConfigurator` (sao lưu/khôi phục IPv4/IPv6 + xóa DNS cache).
  - Kiểm soát ứng dụng theo SHA-256 chống đổi tên, hạn mức 7×48, chính sách ngoại tuyến, Certificate Pinning, DPAPI.
  - Dashboard SSR (Parent/Child UI), luồng giao/hoàn thành/duyệt nhiệm vụ thưởng giờ, `tray_ui` helpers và Local IPC (`/status`, `/policy`, `/notifications`, `/tasks`).
- **Integration tests (`tests/integration/`)**: 8 kịch bản đầu-cuối chạy với `OGK-Server` (Uvicorn + SQLite tạm) và `OGK-Agent` (`AgentRuntime`, `WebSocketWorker`, `HeartbeatWorker`, `LocalDNSProxy`, đồng bộ nhiệm vụ thưởng giờ & nhóm tuổi).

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
Chạy toàn bộ 47 test:

```powershell
.\env\Scripts\python.exe -m pytest
```

Hoặc chạy riêng từng nhóm:

```powershell
.\env\Scripts\python.exe -m pytest -m unit
.\env\Scripts\python.exe -m pytest -m integration
```

> Lưu ý nộp bài (Mục 8): Chụp ảnh màn hình kết quả chạy `pytest` thành công và đính kèm vào thư mục `/tests` hoặc phụ lục báo cáo.
