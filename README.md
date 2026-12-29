# OpenPact (OGK) — Hệ thống Quản lý & Bảo vệ Trẻ em Trực tuyến Minh bạch

OpenPact gồm 2 phần chính:
- **`server/` + `dashboard/`**: Máy chủ backend & giao diện web cho Phụ huynh quản lý quy tắc, lịch 7×48, lệnh khóa/cộng giờ và xem báo cáo.
- **`agent/`**: Phần mềm chạy trên máy Windows của trẻ để thực thi chặn web (DNS Proxy + SafeSearch), chặn ứng dụng (tên + SHA-256), đếm thời gian, khóa máy và hiển thị màn hình minh bạch.

> Dự án viết hoàn toàn bằng **Python**, nên **không cần biên dịch (compile)** — chỉ cần cài thư viện là chạy được ngay.

---

## 1. Chuẩn bị & Cài thư viện (làm 1 lần duy nhất)

### Yêu cầu
- Hệ điều hành: **Windows 10 / 11**
- **Python 3.11+** (khi cài Python nhớ tick **"Add python.exe to PATH"**)

### Tải mã nguồn & Cài các thư viện cần thiết
Mở **Command Prompt (`cmd`)** tại thư mục gốc `Project---MMT---TripleD`:

```cmd
git clone https://github.com/datcubarsi/Project---MMT---TripleD.git
```
```cmd
cd Project---MMT---TripleD
```

Cài đầy đủ thư viện cho cả **Server** và **Agent**:

```cmd
python -m pip install -r requirements.txt -r agent\requirements.txt
```

> **Các thư viện chính sẽ được tự động cài:**
> - **Server (`requirements.txt`)**: `fastapi`, `uvicorn`, `sqlalchemy`, `pydantic`, `passlib[argon2]`, `cryptography`, `Jinja2`, `websockets`, `reportlab`.
> - **Agent (`agent/requirements.txt`)**: `httpx`, `websockets`, `dnspython`, `psutil`, `cryptography`, `pillow`, `pywin32`, `pystray`.
>
> *(Mẹo: Nếu máy bạn gõ `python` không chạy, hãy thay `python` bằng `py` trong toàn bộ các lệnh bên dưới.)*

---

## 2. Trường hợp A — Chạy Server và Agent trên CÙNG 1 MÁY (KHUYẾN KHÍCH)

Phù hợp để tự chạy thử, kiểm tra tính năng hoặc demo nhanh trên 1 laptop.

Đảm bảo đường dẫn cmd hiện tại đang ở thư mục Project---MMT---TripleD.

### Bước 1: Chạy Server & Dashboard (mở cửa sổ CMD #1)

```cmd
cd server
```
```cmd
set OGK_COOKIE_SECURE=false
```
```cmd
python -m app.scripts.seed_demo
```
```cmd
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- Lệnh `seed_demo` tạo sẵn dữ liệu mẫu (chỉ cần chạy lần đầu; chạy lại cũng không sao).
- Giữ nguyên cửa sổ CMD #1 đang chạy.

### Bước 2: Lấy mã ghép đôi 8 ký tự trên trình duyệt

1. Mở trình duyệt vào **`http://127.0.0.1:8000`**.
2. Đăng nhập bằng tài khoản phụ huynh mẫu:
   - **Email**: `parent@openpact.app`
   - **Mật khẩu**: `OpenPact@2026-Demo`
3. Ở trang **Tổng quan cả nhà**, bấm **`Thiết bị & Lệnh →`** trên thẻ của **Minh Khôi** (hoặc **Gia Hân**).
4. Bấm nút **`Tạo mã ghép 8 ký tự`** → bấm **Sao chép mã** *(mã có hiệu lực 10 phút)*.

### Bước 3: Chạy Agent và Ghép đôi (mở cửa sổ CMD #2)
Di chuyển vào thư mục agent
```cmd
cd agent
```
Chạy Agent theo **1 trong 2 chế độ**:

- **Chế độ Test nhẹ (không cần quyền Admin — không khóa màn hình thật):**
  ```cmd
  python -m ogk_agent.service run --dns-port 15353 --tray
  ```
- **Chế độ Chặn thật trên Chrome/Edge & Khóa máy thật** *(mở CMD #2 bằng **Run as Administrator**)*:
  ```cmd
  python -m ogk_agent.service run --dns-port 53 --system-dns --enforce-lock --tray
  ```

> Cờ `--tray` sẽ tự mở luôn biểu tượng khiên OpenPact ở góc phải thanh taskbar (bấm đúp để mở **Màn hình minh bạch** cho trẻ).

Sau khi Agent khởi động và hiện biểu tượng trên khay hệ thống (Tray UI), tiến hành Ghép đôi thiết bị:
1. Đăng nhập Dashboard phụ huynh và tạo mã ghép đôi 8 ký tự.
2. Trên giao diện Tray UI của Agent, nhập mã ghép đôi rồi xác nhận.
3. Khi màn hình hiện Ghép đôi thành công!, Agent sẽ tự động đồng bộ chính sách và bắt đầu giám sát.

### Bước 4: Kiểm tra nhanh hoạt động
- Tải lại Dashboard (`F5`) → thiết bị chuyển từ **Offline** sang **Online**.
- **Test chặn web (nếu chạy cổng 15353)** — mở CMD #3 trong `agent\`:
  ```cmd
  python -m ogk_agent.service test-dns facebook.com m.tiktok.com dns.google www.google.com canva.com chinhphu.vn --port 15353
  ```
- **Test chặn ứng dụng thật**: Trên Dashboard → **Quy tắc & Lịch 7×48** → thêm `notepad.exe` vào danh sách chặn → bấm **Lưu** → mở Notepad trên máy sẽ tự bị tắt sau ~2 giây.
- **Test lệnh khẩn**: Bấm **Khóa máy / Cộng +15 phút / Mở khóa** trên Dashboard → Agent nhận và thực thi trong < 5 giây.

---

## 3. Trường hợp B — Chạy trên 2 MÁY RIÊNG BIỆT (LAN / Wi-Fi)

- **Máy 1 (Phụ huynh)**: Chạy Server + mở trình duyệt Dashboard.
- **Máy 2 (Trẻ)**: Chỉ chạy OGK Agent.
- **Điều kiện**: Cả 2 máy kết nối **cùng 1 mạng Wi-Fi** *(khuyên dùng điện thoại phát **Wi-Fi Hotspot** chung để tránh Wi-Fi trường/quán cafe chặn 2 máy thấy nhau)*.

### Trên Máy 1 (Server & Dashboard)

1. **Tìm IP của Máy 1**: mở CMD gõ `ipconfig`, ghi lại dòng **`IPv4 Address`** (ví dụ: `192.168.1.15`).
2. **Mở cổng `8000` trên Windows Firewall** *(chỉ làm 1 lần, mở CMD bằng **Run as Administrator**)*:
   ```cmd
   netsh advfirewall firewall add rule name="OGK Server 8000" dir=in action=allow protocol=TCP localport=8000
   ```
3. **Chạy Server cho phép máy khác kết nối (`--host 0.0.0.0`)**:
   ```cmd
   cd server
   ```
   ```cmd
   set OGK_COOKIE_SECURE=false
   ```
   ```cmd
   python -m app.scripts.seed_demo
   ```
   ```cmd
   python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. Mở trình duyệt vào `http://127.0.0.1:8000` → đăng nhập → vào hồ sơ bé → bấm **`Tạo mã ghép 8 ký tự`**.

### Trên Máy 2 (Máy của trẻ — chạy Agent)

1. Clone repo về Máy 2 và cài riêng thư viện cho Agent:
   ```cmd
   python -m pip install -r agent\requirements.txt
   ```
   *(Giữ nguyên thư mục `server\app\data\` đi kèm repo để Agent đọc danh sách phân loại 210 tên miền và 20 endpoint DoH; không cần chạy server trên Máy 2.)*
2. **Kiểm tra thông mạng tới Máy 1** *(thay `192.168.1.15` bằng IP thật của Máy 1)*:
   ```cmd
   curl http://192.168.1.15:8000/health
   ```
   → Hiện `{"status":"ok"}` là hai máy đã thông nhau.
3. **Chạy Agent** *(mở CMD bằng **Run as Administrator** để chặn web thật trên trình duyệt & khóa màn hình thật)*:
   ```cmd
   cd agent
   ```
   ```cmd
   python -m ogk_agent.service run --dns-port 53 --system-dns --enforce-lock --tray
   ```
   *(Nếu chỉ muốn test nhẹ không khóa màn hình / không đổi DNS toàn máy, chạy: `python -m ogk_agent.service run --dns-port 5353 --tray`.)*
4. **Ghép đôi với Máy 1** *(làm 1 lần)*:
   - Đăng nhập Dashboard phụ huynh và tạo mã ghép đôi 8 ký tự.
   - Trên giao diện Tray UI của Agent, nhập mã ghép đôi rồi xác nhận.
   - Khi màn hình hiện Ghép đôi thành công!, Agent sẽ tự động đồng bộ chính sách và bắt đầu giám sát.

> **Nếu 2 máy ở khác mạng (qua Internet):** Trên Máy 1 chạy thêm `ngrok http 8000` hoặc `cloudflared tunnel --url http://127.0.0.1:8000` để lấy link `https://...`, rồi truyền link đó vào `--server` ở bước `enroll` trên Máy 2.

---

## 4. Dừng chương trình an toàn

- Nhấn **`Ctrl + C`** ở cửa sổ CMD đang chạy Server / Agent.
- Khi dừng bằng `Ctrl + C`, Agent sẽ tự động đẩy nốt log còn lại lên Server và **tự khôi phục lại DNS gốc của Windows** (nếu đã dùng `--system-dns`).

---

## 5. Tính năng bảo mật & Vận hành nâng cao (HTTPS / ACL / Chống vượt DNS / Gỡ cài đặt)

- **Chạy Server qua HTTPS/TLS nội bộ + lấy SPKI Pin cho Agent:**
  ```powershell
  python server\app\scripts\gen_dev_tls.py --out server\certs --hosts 127.0.0.1,<IP_MAY_1>
  ```
  Script tạo `cert.pem`, `key.pem` (TLS 1.2+) và in sẵn câu lệnh chạy `uvicorn --ssl-keyfile ... --ssl-certfile ...` cùng biến `$env:OGK_TLS_PINS` để Agent ghim khóa công khai (SPKI pinning).
- **Khóa DNS hệ thống & chống ẩn Tray (trên máy con, quyền Admin):**
  ```powershell
  python -m ogk_agent.service run --dns-port 53 --system-dns --lock-dns --lock-acl --require-tray
  ```
  - `--lock-dns`: kiểm tra định kỳ và bật tường lửa chặn DNS ra ngoài (`UDP/TCP 53`) nếu trẻ tự đổi DNS thủ công.
  - `--lock-acl`: dùng `icacls` giới hạn thư mục dữ liệu Agent chỉ cho `SYSTEM` & `Administrators`.
  - `--require-tray`: tự động dừng Agent nếu Tray UI không mở được hoặc bị đóng bất thường (chống chạy ẩn).
- **Gỡ cài đặt hợp pháp (yêu cầu email + mật khẩu phụ huynh):**
  ```powershell
  python -m ogk_agent.service uninstall --email <email_phu_huynh>
  ```

---

## 6. Xử lý nhanh các lỗi thường gặp

| Lỗi gặp phải | Cách sửa nhanh |
| :--- | :--- |
| `'uvicorn' is not recognized...` | Dùng `python -m uvicorn ...` (hoặc `py -m uvicorn ...`) thay vì gõ `uvicorn` trực tiếp. |
| `The syntax of the command is incorrect.` khi chạy `enroll` | Bạn đang giữ dấu `< >` quanh mã. Hãy bỏ `< >` và điền đúng mã 8 ký tự (VD: `--code AB3K9M2P`). |
| `Ghép đôi thất bại (HTTP 400)` | Mã 8 ký tự sai, đã dùng rồi hoặc quá hạn 10 phút → bấm **Tạo mã ghép 8 ký tự** lại trên Dashboard. |
| Đã chạy `--dns-port 53 --system-dns` nhưng Chrome/Edge vẫn vào được Facebook | Mở Settings trình duyệt → tìm **Use secure DNS** và tắt tạm (hoặc chạy `ipconfig /flushdns` rồi mở tab ẩn danh). |
| Máy 2 chạy `curl http://<IP_MAY_1>:8000/health` bị timeout | Kiểm tra lại bước mở Firewall cổng `8000` ở Máy 1, đảm bảo Server chạy `--host 0.0.0.0`, hoặc chuyển 2 máy sang bắt chung Wi-Fi Hotspot điện thoại. |

---

*(Hướng dẫn cài đặt Agent chạy ngầm tự động dưới dạng Windows Service xem chi tiết tại [`agent/INSTALL.md`](agent/INSTALL.md).)*
