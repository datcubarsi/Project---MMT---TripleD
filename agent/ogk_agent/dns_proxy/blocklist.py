"""Quản lý danh sách tên miền chặn/cho phép cho DNS Proxy.

TODO:
- Kết hợp `blocked_domains`, `allowed_domains`, `blocked_categories` từ policy hiện hành.
- Luôn ưu tiên danh sách miễn chặn (`allowed_domains` bắt buộc) và chặn các endpoint DoH nhằm tránh vượt lọc DNS.
- Hỗ trợ khớp tên miền gốc và tên miền con (subdomain).
"""
