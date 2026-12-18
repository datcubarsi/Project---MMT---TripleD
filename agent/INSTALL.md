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

Khi chạy production với đầy đủ chức năng khóa hệ thống và lọc DNS toàn máy, đặt biến môi trường hệ thống:
- `OGK_SERVER_URL`: URL HTTPS của server (VD: `https://openpact.example.com`).
- `OGK_TLS_PINS`: Danh sách pin SPKI/Cert cách nhau dấu phẩy (VD: `sha256/<primary>,sha256/<backup>`).
- `OGK_CONFIGURE_SYSTEM_DNS=true`: Tự động trỏ DNS adapter Windows về `127.0.0.1:53` và khôi phục khi dừng service.
- `OGK_ENFORCE_OS_LOCK=true`: Gọi `LockWorkStation()` khi hết hạn mức, ngoài khung giờ 7×48 hoặc nhận lệnh `lock`.
