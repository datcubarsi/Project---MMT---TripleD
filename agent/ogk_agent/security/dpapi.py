"""Bảo vệ bí mật cục bộ trên Windows bằng DPAPI (`CryptProtectData` / `CryptUnprotectData`).

TODO:
- Mã hóa và giải mã `device_key`, `access_token`, `refresh_token` nhận từ `POST /enroll/claim`.
- Lưu trữ ciphertext an toàn trong cấu hình cục bộ để tránh lộ khóa dạng plaintext.
"""
