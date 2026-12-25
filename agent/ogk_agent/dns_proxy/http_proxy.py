"""Proxy HTTP/HTTPS cục bộ tùy chọn (F2 — Có thì tốt): lọc URL theo đường dẫn (HTTP) và tên miền (HTTPS CONNECT).

Nguyên tắc bảo vệ quyền riêng tư (NT2):
- Với HTTP thuần: kiểm tra tên miền qua `BlocklistManager` và kiểm tra quy tắc đường dẫn (`blocked_url_paths`),
  nếu bị chặn sẽ trả về trang HTML 403 giải thích lý do minh bạch của OpenPact.
- Với HTTPS (`CONNECT host:port`): kiểm tra hostname (SNI/Authority) qua `BlocklistManager` mà KHÔNG giải mã
  nội dung TLS (không MITM, không đọc tin nhắn hay mật khẩu của trẻ).
"""
from __future__ import annotations

import html
import logging
import select
import socket
import socketserver
import threading
from typing import Callable, Iterable
from urllib.parse import urlsplit

from ogk_agent.dns_proxy.blocklist import BlocklistManager, DomainDecision, normalize_domain
from ogk_agent.tray_ui.block_dialog import explain_block_reason

log = logging.getLogger("ogk_agent.http_proxy")


def _render_block_html(target: str, reason: str) -> bytes:
    short_title, detail = explain_block_reason(reason)
    body = f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<title>OpenPact — Trang web đã được chặn</title>
<style>
  body {{ font-family: 'Segoe UI', sans-serif; background: #f4f7fc; color: #0f172a; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 20px; padding: 28px 32px; max-width: 520px; box-shadow: 0 12px 30px rgba(15,23,42,.08); }}
  .badge {{ display: inline-block; background: #ffe4e6; color: #be123c; font-weight: 700; font-size: 12px; padding: 4px 10px; border-radius: 999px; }}
  h1 {{ font-size: 20px; margin: 12px 0 8px; }}
  .reason {{ background: #fff1f2; border: 1px solid #fecdd3; border-radius: 12px; padding: 12px 14px; font-size: 14px; color: #881337; }}
  p.note {{ font-size: 13px; color: #64748b; margin-top: 14px; }}
</style>
</head>
<body>
  <div class="card">
    <span class="badge">OpenPact — Minh bạch & An toàn</span>
    <h1>Không thể truy cập {html.escape(target)}</h1>
    <div class="reason"><strong>{html.escape(short_title)}</strong><br/>{html.escape(detail)}</div>
    <p class="note">Nếu đây là trang học tập bị chặn nhầm, em hãy mở ứng dụng OpenPact ở khay hệ thống để gửi báo chặn nhầm tới Bố/Mẹ.</p>
  </div>
</body>
</html>"""
    return body.encode("utf-8")


class _ThreadingProxyServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


class LocalHTTPProxy:
    """Proxy HTTP/HTTPS cục bộ tích hợp `BlocklistManager` và quy tắc chặn theo đường dẫn HTTP."""

    def __init__(
        self,
        blocklist: BlocklistManager,
        *,
        host: str = "127.0.0.1",
        port: int = 8080,
        blocked_url_paths: Iterable[str] = (),
        on_blocked: Callable[[str, DomainDecision], None] | None = None,
    ) -> None:
        self.blocklist = blocklist
        self.host = host
        self.port = int(port)
        self._lock = threading.RLock()
        self._blocked_paths: list[tuple[str, str]] = []
        self._paused: bool = False
        self._on_blocked = on_blocked
        self._server: _ThreadingProxyServer | None = None
        self._thread: threading.Thread | None = None
        self.set_blocked_url_paths(blocked_url_paths)

    def set_blocked_url_paths(self, patterns: Iterable[str]) -> None:
        """Cập nhật danh sách quy tắc đường dẫn dạng `example.com/games` hoặc `/shorts`."""
        parsed: list[tuple[str, str]] = []
        for raw in patterns:
            clean = (raw or "").strip().lower()
            if not clean:
                continue
            if "://" in clean:
                parts = urlsplit(clean)
                host = normalize_domain(parts.hostname or "")
                path = parts.path or "/"
            elif clean.startswith("/"):
                host = ""
                path = clean
            elif "/" in clean:
                h, p = clean.split("/", 1)
                host = normalize_domain(h)
                path = "/" + p
            else:
                host = normalize_domain(clean)
                path = "/"
            parsed.append((host, path))
        with self._lock:
            self._blocked_paths = parsed

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)

    def evaluate_url(self, host: str, path: str = "/") -> DomainDecision:
        """Đánh giá truy cập theo tên miền (qua BlocklistManager) và đường dẫn HTTP."""
        with self._lock:
            paused = self._paused
        if paused:
            return DomainDecision(action="allow", reason="paused", category="uncategorized")
        dom = normalize_domain(host)
        dom_dec = self.blocklist.evaluate(dom)
        if dom_dec.action == "block":
            return dom_dec
        if dom_dec.reason == "mandatory_allow":
            return dom_dec

        clean_path = (path or "/").lower()
        with self._lock:
            rules = list(self._blocked_paths)
        for rule_host, rule_prefix in rules:
            host_ok = (not rule_host) or dom == rule_host or dom.endswith("." + rule_host)
            if host_ok and clean_path.startswith(rule_prefix):
                return DomainDecision(action="block", reason=f"blocked_path:{rule_prefix}", category=dom_dec.category)
        return dom_dec

    def _notify_blocked(self, host: str, decision: DomainDecision) -> None:
        if self._on_blocked:
            try:
                self._on_blocked(host, decision)
            except Exception as exc:
                log.debug("Lỗi callback on_blocked của HTTP proxy: %s", exc)

    def _tunnel(self, client_sock: socket.socket, remote_sock: socket.socket) -> None:
        sockets = [client_sock, remote_sock]
        try:
            while True:
                readable, _, _ = select.select(sockets, [], [], 30.0)
                if not readable:
                    break
                for src in readable:
                    dst = remote_sock if src is client_sock else client_sock
                    data = src.recv(16384)
                    if not data:
                        return
                    dst.sendall(data)
        except OSError:
            pass

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(10.0)
        try:
            buf = bytearray()
            while b"\r\n\r\n" not in buf and len(buf) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf.extend(chunk)
            header_end = buf.find(b"\r\n\r\n")
            if header_end < 0:
                return
            header_bytes = bytes(buf[:header_end])
            rest_bytes = bytes(buf[header_end + 4:])
            lines = header_bytes.decode("iso-8859-1", errors="replace").split("\r\n")
            if not lines:
                return
            req_parts = lines[0].split(" ")
            if len(req_parts) < 3:
                return
            method, target, version = req_parts[0].upper(), req_parts[1], req_parts[2]

            if method == "CONNECT":
                host, _, port_str = target.partition(":")
                port = int(port_str) if port_str.isdigit() else 443
                dec = self.evaluate_url(host, "/")
                if dec.action == "block":
                    self._notify_blocked(normalize_domain(host), dec)
                    msg = f"{version} 403 Forbidden\r\nContent-Type: text/plain; charset=utf-8\r\nConnection: close\r\n\r\nBlocked by OpenPact ({dec.reason})"
                    conn.sendall(msg.encode("utf-8"))
                    return
                try:
                    with socket.create_connection((host, port), timeout=6.0) as remote:
                        conn.sendall(f"{version} 200 Connection Established\r\n\r\n".encode("ascii"))
                        self._tunnel(conn, remote)
                except OSError:
                    conn.sendall(f"{version} 502 Bad Gateway\r\nConnection: close\r\n\r\n".encode("ascii"))
                return

            # HTTP request thông thường: kiểm tra cả host lẫn path
            parts = urlsplit(target)
            host = parts.hostname or ""
            port = parts.port or 80
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            if not host:
                for hdr in lines[1:]:
                    if hdr.lower().startswith("host:"):
                        hval = hdr.split(":", 1)[1].strip()
                        host, _, pstr = hval.partition(":")
                        if pstr.isdigit():
                            port = int(pstr)
                        break
            dec = self.evaluate_url(host, parts.path or "/")
            if dec.action == "block":
                self._notify_blocked(normalize_domain(host), dec)
                html_body = _render_block_html(f"{host}{parts.path or ''}", dec.reason)
                resp_hdr = (
                    f"{version} 403 Forbidden\r\n"
                    "Content-Type: text/html; charset=utf-8\r\n"
                    f"Content-Length: {len(html_body)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
                conn.sendall(resp_hdr + html_body)
                return

            # Chuyển tiếp HTTP request hợp lệ
            fwd_lines = [f"{method} {path} {version}"]
            for hdr in lines[1:]:
                if hdr.lower().startswith("proxy-connection:"):
                    continue
                fwd_lines.append(hdr)
            fwd_lines.append("Connection: close")
            raw_fwd = ("\r\n".join(fwd_lines) + "\r\n\r\n").encode("iso-8859-1") + rest_bytes
            try:
                with socket.create_connection((host, port), timeout=6.0) as remote:
                    remote.sendall(raw_fwd)
                    while True:
                        data = remote.recv(16384)
                        if not data:
                            break
                        conn.sendall(data)
            except OSError:
                conn.sendall(f"{version} 502 Bad Gateway\r\nConnection: close\r\n\r\n".encode("ascii"))
        except OSError:
            pass

    def start(self) -> bool:
        proxy = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                proxy._handle_client(self.request)

        try:
            self._server = _ThreadingProxyServer((self.host, self.port), Handler)
            self.port = self._server.server_address[1]
        except OSError as exc:
            log.warning("Không thể mở HTTP/HTTPS Proxy tại %s:%d (%s)", self.host, self.port, exc)
            return False

        self._thread = threading.Thread(target=self._server.serve_forever, name="ogk-http-proxy", daemon=True)
        self._thread.start()
        log.info("HTTP/HTTPS Proxy cục bộ lắng nghe tại http://%s:%d", self.host, self.port)
        return True

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
