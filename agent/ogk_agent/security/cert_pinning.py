"""Kiểm tra ghim chứng chỉ TLS (Certificate Pinning) khi agent giao tiếp với server.

TODO:
- Xác minh fingerprint (SHA-256 SPKI / cert) của TLS server trong phiên HTTPS và WebSocket (`wss://`).
- Cho phép cấu hình pin chính/dự phòng để hỗ trợ xoay vòng chứng chỉ an toàn.
"""
