"""Windows Service chính của OGK Agent (dùng pywin32).

Chức năng dự kiến:
- Đăng ký và quản lý vòng đời Windows Service (`SvcDoRun`, `SvcStop`).
- Khởi chạy và giám sát các worker nền: `dns_proxy`, `enforcer`, `sync` (heartbeat + WebSocket).
- Tự phục hồi kết nối khi mất mạng hoặc service khởi động cùng Windows.

TODO: Triển khai lớp kế thừa `win32serviceutil.ServiceFramework` và chế độ chạy console để debug.
"""
