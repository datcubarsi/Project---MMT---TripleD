# OpenPact (OGK) — Hệ thống bảo vệ & quản lý thời gian trực tuyến minh bạch cho trẻ

## 1. Cài đặt (chỉ làm 1 lần)

Mở **CMD** tại thư mục gốc dự án:

```cmd
python -m pip install -r requirements.txt -r agent\requirements.txt
```

## 2. Chạy Server & Dashboard (CMD 1)

```cmd
cd server
set OGK_COOKIE_SECURE=false
python -m app.scripts.seed_demo
python -m uvicorn app.main:app --reload
```

- Mở trình duyệt: **`http://127.0.0.1:8000`**
- Đăng nhập phụ huynh mẫu: `parent@openpact.app` / `OpenPact@2026-Demo`
- Vào mục **Thiết bị** → bấm **Tạo mã ghép đôi** để lấy **mã 8 ký tự**.

## 3. Chạy OGK Agent trên máy trẻ (CMD 2)

```cmd
cd agent
python -m ogk_agent.service enroll --server http://127.0.0.1:8000 --code THAY_MA_8_KY_TU
python -m ogk_agent.service run --dns-port 5353 --tray
```

> - Lệnh `enroll` chỉ cần chạy **1 lần duy nhất**; các lần sau chỉ cần chạy `python -m ogk_agent.service run --dns-port 5353 --tray`.
> - Cờ `--tray` tự mở luôn **System Tray / Màn hình minh bạch** cho trẻ (không cần mở thêm CMD thứ 3).
> - **Chế độ thực thi thật toàn máy** *(mở CMD bằng Run as Administrator)*: thay dòng cuối bằng:
>   ```cmd
>   python -m ogk_agent.service run --dns-port 53 --system-dns --enforce-lock --tray
>   ```
> - Nhấn **`Ctrl + C`** để dừng an toàn (tự khôi phục DNS Windows).

---

Chi tiết cài đặt Windows Service xem thêm tại [`agent/INSTALL.md`](agent/INSTALL.md).
