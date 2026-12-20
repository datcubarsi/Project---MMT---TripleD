# Bộ kiểm thử tự động OpenGuard Kids (`/tests`)

Bộ kiểm thử gồm **41 test case** (**35 unit test** và **6 kịch bản tích hợp**), vượt mức tối thiểu theo đặc tả (≥ 15 unit test và ≥ 5 kịch bản tích hợp):

- **Unit tests (`tests/unit/`)**:
  - Xác thực Argon2id, khóa tài khoản 5 lần sai, rate-limit, CSRF & thu hồi phiên, mã hóa AES-GCM tại chỗ, RBAC & chống IDOR.
  - Chữ ký HMAC-SHA256 chính sách, danh sách miễn chặn NT6, lược đồ sự kiện tối thiểu NT2, retention 90 ngày, xuất CSV/PDF.
  - Bộ 210 tên miền 6 nhóm + 50 miền chặn & 20 miền giáo dục F2 + 60 miền Phụ lục, SafeSearch, DNS Proxy UDP/TCP IPv4 & IPv6 (`::1`), `WindowsDNSConfigurator` (sao lưu/khôi phục IPv4/IPv6 + xóa DNS cache).
  - Kiểm soát ứng dụng theo SHA-256 chống đổi tên, hạn mức 7×48, chính sách ngoại tuyến, Certificate Pinning, DPAPI.
  - Dashboard SSR (Parent/Child UI), `tray_ui` helpers và Local IPC (`/status`, `/policy`, `/notifications`).
- **Integration tests (`tests/integration/`)**: 6 kịch bản đầu-cuối chạy với `OGK-Server` (Uvicorn + SQLite tạm) và `OGK-Agent` (`AgentRuntime`, `WebSocketWorker`, `HeartbeatWorker`, `LocalDNSProxy`).

## Quy tắc môi trường & trình biên dịch (tránh crash)

- **Chỉ dùng môi trường Python dựng sẵn `.\env\Scripts\python.exe` hoặc gói wheel dựng sẵn (`--only-binary :all:`)**.
- **KHÔNG dùng `g++` / MinGW / MSYS2** để build bất kỳ thư viện hay công cụ nào (trộn GCC/MinGW với CPython Windows dễ gây crash).
- Nếu cần toolchain C/C++ trên Windows, **chỉ sử dụng `vcpkg` của Visual Studio (MSVC)** (VD: `D:\vcpkg\vcpkg.exe` và *Developer Command Prompt for Visual Studio*).

## Cách chạy

Từ thư mục gốc dự án (`Project---MMT---TripleD`):

```powershell
.\env\Scripts\python.exe -m pytest
```

Chạy riêng từng nhóm:

```powershell
.\env\Scripts\python.exe -m pytest -m unit
.\env\Scripts\python.exe -m pytest -m integration
```

Nếu tạo môi trường mới trên máy sạch (không dùng `g++`):

```powershell
python -m pip install --only-binary :all: -r requirements.txt -r agent\requirements.txt pytest
python -m pytest
```

> Lưu ý nộp bài (Mục 8): Chụp ảnh màn hình kết quả chạy `pytest` thành công và đính kèm vào thư mục `/tests` hoặc phụ lục báo cáo.
