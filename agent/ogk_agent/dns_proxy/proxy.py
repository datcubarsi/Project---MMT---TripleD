"""Máy chủ DNS Proxy cục bộ lắng nghe tại `127.0.0.1:53` (UDP & TCP).

Tính năng:
- Tiếp nhận truy vấn DNS từ Windows, kiểm tra `BlocklistManager` và `SafeSearchEnforcer`.
- Chặn tên miền vi phạm bằng phản hồi `NXDOMAIN` (TTL ngắn 30 giây để khi mở khóa có hiệu lực ngay).
- Chuyển tiếp truy vấn hợp lệ lên upstream DNS kèm bộ đệm ngắn hạn (TTL cache).
- Ghi nhận sự kiện `domain_query` (có gom tần suất tránh spam) và `blocked_domain` (chỉ tên miền, không URL).
- Hỗ trợ tự động cấu hình và khôi phục DNS adapter trên Windows khi bật `configure_system_dns=True`.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
from typing import Callable, Iterable

import dns.message
import dns.query
import dns.rcode
import dns.rdatatype

from ogk_agent.dns_proxy.blocklist import BlocklistManager, DomainDecision, normalize_domain
from ogk_agent.dns_proxy.dns_guard import DNSBypassGuard
from ogk_agent.dns_proxy.safesearch import SafeSearchEnforcer
from ogk_agent.dns_proxy.wfp_guard import WFPFirewallSession, resolve_agent_executables

log = logging.getLogger("ogk_agent.dns_proxy")


class WindowsDNSConfigurator:
    """Cấu hình DNS (IPv4 & IPv6) các card mạng đang hoạt động trên Windows sang loopback và khôi phục an toàn khi dừng."""

    _FW_BLOCK_RULE = "OGKAgent-Block-External-DNS"
    _FW_ALLOW_RULE = "OGKAgent-Allow-Proxy-DNS"

    def __init__(self, proxy_ip: str = "127.0.0.1", proxy_ipv6: str = "::1", *, lock_firewall: bool = False) -> None:
        self.proxy_ip = proxy_ip
        self.proxy_ipv6 = proxy_ipv6
        self.lock_firewall = bool(lock_firewall)
        self._backup: list[dict] = []
        self._applied = False
        self._fw_applied = False

    def _run_ps(self, script: str) -> str:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or f"PowerShell exit {proc.returncode}")
        return proc.stdout.strip()

    @staticmethod
    def _split_nameservers(raw: str | None, exclude: set[str]) -> list[str]:
        if not raw:
            return []
        tokens = raw.replace(",", " ").split()
        return [t.strip() for t in tokens if t.strip() and t.strip() not in exclude]

    def flush_cache(self) -> None:
        """Xóa bộ đệm DNS cục bộ của Windows để quy tắc chặn/khôi phục có hiệu lực ngay."""
        if os.name != "nt":
            return
        try:
            self._run_ps("Clear-DnsClientCache")
        except Exception as exc:
            log.debug("Không xóa được cache DNS Windows: %s", exc)

    def apply(self, *, include_ipv6: bool = True) -> bool:
        """Đổi DNS IPv4 (và IPv6 nếu proxy IPv6 chạy) của các adapter đang Up sang loopback (cần quyền Admin)."""
        if os.name != "nt":
            return False
        try:
            raw = self._run_ps(
                "Get-NetAdapter | Where-Object {$_.Status -eq 'Up'} | ForEach-Object {"
                "  $guid = $_.InterfaceGuid;"
                "  $v4 = (Get-ItemProperty -Path \"HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters\\Interfaces\\$guid\" -Name NameServer -ErrorAction SilentlyContinue).NameServer;"
                "  $v6 = (Get-ItemProperty -Path \"HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip6\\Parameters\\Interfaces\\$guid\" -Name NameServer -ErrorAction SilentlyContinue).NameServer;"
                "  [PSCustomObject]@{ifIndex=$_.ifIndex; Name=$_.Name; StaticV4=$v4; StaticV6=$v6}"
                "} | ConvertTo-Json -Compress"
            )
            if not raw:
                return False
            parsed = json.loads(raw)
            adapters = parsed if isinstance(parsed, list) else [parsed]
            self._backup = adapters
            ipv6_applied = 0
            for ad in adapters:
                idx = int(ad["ifIndex"])
                self._run_ps(f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{self.proxy_ip}')")
                if include_ipv6 and self.proxy_ipv6:
                    try:
                        self._run_ps(
                            f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{self.proxy_ipv6}')"
                        )
                        ipv6_applied += 1
                    except Exception as exc:
                        log.debug("Bỏ qua cấu hình DNS IPv6 cho adapter %s: %s", ad.get("Name"), exc)
            self._applied = True
            self.flush_cache()
            if self.lock_firewall:
                self._apply_dns_firewall()
            log.info(
                "Đã trỏ DNS Windows sang %s (và %s cho %d/%d adapter) & xóa DNS cache.",
                self.proxy_ip,
                self.proxy_ipv6 if include_ipv6 else "không dùng IPv6",
                ipv6_applied,
                len(adapters),
            )
            return True
        except Exception as exc:
            log.warning("Không thể tự cấu hình DNS Windows (cần quyền Admin): %s", exc)
            return False

    def verify_and_reapply(self, *, include_ipv6: bool = True) -> bool:
        """Kiểm tra card mạng có bị đổi DNS thủ công ra khỏi loopback không; nếu có thì đặt lại ngay (F2)."""
        if os.name != "nt" or not self._applied or not self._backup:
            return False
        reapplied = False
        for ad in self._backup:
            try:
                idx = int(ad["ifIndex"])
                cur = self._run_ps(
                    f"(Get-DnsClientServerAddress -InterfaceIndex {idx} -AddressFamily IPv4).ServerAddresses -join ','"
                )
                addrs = [a.strip() for a in cur.split(",") if a.strip()]
                if addrs != [self.proxy_ip]:
                    log.warning("Phát hiện DNS adapter %s bị đổi thành %s -> tự khôi phục về %s", ad.get("Name"), addrs, self.proxy_ip)
                    self._run_ps(f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{self.proxy_ip}')")
                    if include_ipv6 and self.proxy_ipv6:
                        try:
                            self._run_ps(f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{self.proxy_ipv6}')")
                        except Exception:
                            pass
                    reapplied = True
            except Exception as exc:
                log.debug("Lỗi kiểm tra DNS adapter %s: %s", ad.get("Name"), exc)
        if reapplied:
            self.flush_cache()
        return reapplied

    def _apply_dns_firewall(self) -> bool:
        """Chặn DNS outbound port 53 ngoài loopback bằng WFP (Permit OGK Agent > Block port 53)."""
        if os.name != "nt":
            return False
        try:
            self._remove_dns_firewall()
            wfp = WFPFirewallSession()
            wfp.apply(resolve_agent_executables(), include_ipv6=True, block_dot_and_doh=False)
            self._wfp_session = wfp
            self._fw_applied = True
            log.info("Đã bật bộ lọc WFP khóa DNS port 53 ngoài OGK Proxy.")
            return True
        except Exception as exc:
            log.warning("Chưa bật được Firewall khóa port 53 (cần quyền Admin): %s", exc)
            return False

    def _remove_dns_firewall(self) -> None:
        if os.name != "nt":
            return
        wfp = getattr(self, "_wfp_session", None)
        if wfp is not None:
            try:
                wfp.close()
            except Exception:
                pass
            self._wfp_session = None
        try:
            self._run_ps(
                f"Remove-NetFirewallRule -DisplayName '{self._FW_BLOCK_RULE}','{self._FW_ALLOW_RULE}' -ErrorAction SilentlyContinue"
            )
        except Exception:
            pass
        self._fw_applied = False

    def restore(self) -> None:
        """Khôi phục cấu hình DNS ban đầu (hoặc về DHCP/tự động cho cả IPv4 & IPv6) khi agent dừng."""
        if os.name != "nt":
            return
        if self._fw_applied or self.lock_firewall:
            self._remove_dns_firewall()
        if not self._applied:
            return
        exclude = {self.proxy_ip, self.proxy_ipv6}
        for ad in self._backup:
            try:
                idx = int(ad["ifIndex"])
                self._run_ps(f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ResetServerAddresses")
                v4_addrs = self._split_nameservers(ad.get("StaticV4"), exclude)
                if v4_addrs:
                    joined = ",".join(f"'{a}'" for a in v4_addrs)
                    self._run_ps(f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ({joined})")
                v6_addrs = self._split_nameservers(ad.get("StaticV6"), exclude)
                if v6_addrs:
                    joined = ",".join(f"'{a}'" for a in v6_addrs)
                    self._run_ps(f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ({joined})")
            except Exception as exc:
                log.warning("Lỗi khôi phục DNS cho adapter %s: %s", ad.get("Name"), exc)
        self._applied = False
        self.flush_cache()
        log.info("Đã khôi phục cấu hình DNS gốc của Windows.")


class _ThreadingUDPServer(socketserver.ThreadingMixIn, socketserver.UDPServer):
    daemon_threads = True
    allow_reuse_address = True


class _ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


class _ThreadingUDPServer6(socketserver.ThreadingMixIn, socketserver.UDPServer):
    address_family = socket.AF_INET6
    daemon_threads = True
    allow_reuse_address = True


class _ThreadingTCPServer6(socketserver.ThreadingMixIn, socketserver.TCPServer):
    address_family = socket.AF_INET6
    daemon_threads = True
    allow_reuse_address = True


class LocalDNSProxy:
    """DNS Proxy UDP + TCP tích hợp bộ lọc tên miền, SafeSearch và phát sự kiện."""

    def __init__(
        self,
        blocklist: BlocklistManager,
        safesearch: SafeSearchEnforcer,
        *,
        host: str = "127.0.0.1",
        port: int = 53,
        upstream_dns: Iterable[str] = ("8.8.8.8", "1.1.1.1"),
        configure_system_dns: bool = False,
        lock_system_dns: bool = False,
        enforce_dns_guard: bool = True,
        on_domain_allowed: Callable[[str, str], None] | None = None,
        on_domain_blocked: Callable[[str, DomainDecision], None] | None = None,
        on_dns_tamper: Callable[[str, list[str]], None] | None = None,
        query_log_cooldown_sec: float = 30.0,
        max_response_ttl: int = 10,
    ) -> None:
        self.blocklist = blocklist
        self.safesearch = safesearch
        self.host = host
        self.port = int(port)
        self.upstream_dns = tuple(upstream_dns) or ("8.8.8.8", "1.1.1.1")
        self.configure_system_dns = configure_system_dns
        self.enforce_dns_guard = enforce_dns_guard
        self._on_domain_allowed = on_domain_allowed
        self._on_domain_blocked = on_domain_blocked
        self._on_dns_tamper = on_dns_tamper
        self._query_log_cooldown = query_log_cooldown_sec
        self.max_response_ttl = max(1, int(max_response_ttl))
        self._paused: bool = False

        # Tránh cài trùng 2 phiên WFP khi DNSBypassGuard đã bật sẵn
        sys_lock = bool(lock_system_dns and not enforce_dns_guard)
        self._sys_dns = WindowsDNSConfigurator(proxy_ip=host, lock_firewall=sys_lock) if configure_system_dns else None
        self._dns_guard = (
            DNSBypassGuard(proxy_ip=host, on_dns_tamper=on_dns_tamper)
            if (configure_system_dns and enforce_dns_guard)
            else None
        )
        self._udp_server: _ThreadingUDPServer | None = None
        self._tcp_server: _ThreadingTCPServer | None = None
        self._udp_server6: _ThreadingUDPServer6 | None = None
        self._tcp_server6: _ThreadingTCPServer6 | None = None
        self._threads: list[threading.Thread] = []

        self._cache_lock = threading.Lock()
        # (domain, rdtype) -> (expires_monotonic, wire_without_id)
        self._resp_cache: dict[tuple[str, int], tuple[float, bytes]] = {}
        # domain -> last_logged_monotonic (chống ghi log domain_query trùng quá dày)
        self._last_logged: dict[str, float] = {}

    def clear_cache(self, *, flush_system: bool = True) -> None:
        """Xóa cache phản hồi DNS cục bộ (và xóa cache DNS Windows chạy nền nếu đang cấu hình)."""
        with self._cache_lock:
            self._resp_cache.clear()
        if flush_system and self._sys_dns is not None and self._sys_dns._applied:
            threading.Thread(target=self._sys_dns.flush_cache, name="ogk-dns-flush", daemon=True).start()

    def set_paused(self, paused: bool) -> None:
        with self._cache_lock:
            self._paused = bool(paused)
        self.clear_cache()

    def verify_system_dns(self) -> bool:
        if self._sys_dns is not None and self.port == 53:
            return self._sys_dns.verify_and_reapply(include_ipv6=(self._udp_server6 is not None))
        return False

    def handle_wire_query(self, raw_query: bytes) -> bytes:
        """Xử lý 1 gói tin DNS thô (wire format) và trả về gói phản hồi (wire format)."""
        try:
            req = dns.message.from_wire(raw_query)
        except Exception:
            return b""

        if not req.question:
            resp = dns.message.make_response(req)
            resp.set_rcode(dns.rcode.FORMERR)
            return resp.to_wire()

        q = req.question[0]
        domain = normalize_domain(q.name.to_text())
        decision = self.blocklist.evaluate(domain)

        # Khi phụ huynh bật chế độ Tạm nghỉ 2 giờ: tạm bỏ qua chặn DNS (F4)
        with self._cache_lock:
            paused = self._paused

        # 1. Nếu bị chặn -> trả NXDOMAIN và ghi sự kiện blocked_domain
        if decision.action == "block" and not paused:
            resp = dns.message.make_response(req)
            resp.set_rcode(dns.rcode.NXDOMAIN)
            if self._on_domain_blocked:
                try:
                    self._on_domain_blocked(domain, decision)
                except Exception as exc:
                    log.debug("Lỗi callback on_domain_blocked: %s", exc)
            return resp.to_wire()

        # Ghi nhận truy vấn hợp lệ (giảm tần suất theo cooldown để tránh ngập log)
        self._notify_allowed(domain, decision.category)

        # 2. Nếu thuộc phạm vi SafeSearch -> viết lại CNAME/VIP
        safe_resp = self.safesearch.build_response(req)
        if safe_resp is not None:
            return safe_resp.to_wire()

        # 3. Kiểm tra cache cục bộ
        cache_key = (domain, int(q.rdtype))
        now = time.monotonic()
        with self._cache_lock:
            hit = self._resp_cache.get(cache_key)
            if hit and hit[0] > now:
                
                return raw_query[:2] + hit[1][2:]

        # 4. Chuyển tiếp lên upstream DNS và ép TTL ngắn để trình duyệt/Windows không giữ cache IP quá lâu
        wire_resp = self._forward_upstream(req)
        if wire_resp:
            try:
                parsed = dns.message.from_wire(wire_resp)
                max_ttl = self.max_response_ttl
                modified = False
                for section in (parsed.answer, parsed.authority, parsed.additional):
                    for rrset in section:
                        if rrset.ttl > max_ttl:
                            rrset.ttl = max_ttl
                            modified = True
                if modified:
                    wire_resp = parsed.to_wire()
                ttls = [rr.ttl for rr in parsed.answer if rr.ttl > 0]
                ttl = max(1, min(max_ttl, min(ttls))) if ttls else max_ttl
                with self._cache_lock:
                    if len(self._resp_cache) > 2000:
                        self._resp_cache.clear()
                    self._resp_cache[cache_key] = (now + ttl, wire_resp)
            except Exception:
                pass
            return wire_resp

        fail = dns.message.make_response(req)
        fail.set_rcode(dns.rcode.SERVFAIL)
        return fail.to_wire()

    def _notify_allowed(self, domain: str, category: str) -> None:
        if not self._on_domain_allowed or not domain:
            return
        now = time.monotonic()
        with self._cache_lock:
            last = self._last_logged.get(domain, 0.0)
            if now - last < self._query_log_cooldown:
                return
            if len(self._last_logged) > 5000:
                self._last_logged.clear()
            self._last_logged[domain] = now
        try:
            self._on_domain_allowed(domain, category)
        except Exception as exc:
            log.debug("Lỗi callback on_domain_allowed: %s", exc)

    def _forward_upstream(self, req: dns.message.Message) -> bytes | None:
        for server in self.upstream_dns:
            try:
                resp = dns.query.udp(req, server, timeout=2.5)
                return resp.to_wire()
            except Exception as exc:
                log.debug("Forward DNS tới %s thất bại: %s", server, exc)
        return None

    def start(self) -> bool:
        """Khởi động máy chủ DNS UDP và TCP trên `self.host:self.port`."""
        proxy = self

        class UDPHandler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                data, sock = self.request
                reply = proxy.handle_wire_query(data)
                if reply:
                    sock.sendto(reply, self.client_address)

        class TCPHandler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                conn: socket.socket = self.request
                conn.settimeout(5.0)
                try:
                    hdr = conn.recv(2)
                    if len(hdr) < 2:
                        return
                    length = struct.unpack("!H", hdr)[0]
                    buf = bytearray()
                    while len(buf) < length:
                        chunk = conn.recv(length - len(buf))
                        if not chunk:
                            break
                        buf.extend(chunk)
                    if len(buf) != length:
                        return
                    reply = proxy.handle_wire_query(bytes(buf))
                    if reply:
                        conn.sendall(struct.pack("!H", len(reply)) + reply)
                except OSError:
                    pass

        try:
            self._udp_server = _ThreadingUDPServer((self.host, self.port), UDPHandler)
            self._tcp_server = _ThreadingTCPServer((self.host, self.port), TCPHandler)
            self.port = self._udp_server.server_address[1]
        except OSError as exc:
            log.error("Không thể mở DNS Proxy tại %s:%s (%s)", self.host, self.port, exc)
            self.stop()
            return False

        t_udp = threading.Thread(target=self._udp_server.serve_forever, name="ogk-dns-udp", daemon=True)
        t_tcp = threading.Thread(target=self._tcp_server.serve_forever, name="ogk-dns-tcp", daemon=True)
        t_udp.start()
        t_tcp.start()
        self._threads = [t_udp, t_tcp]

        # Mở song song DNS Proxy trên IPv6 loopback (::1) để chặn lọt truy vấn qua DNS IPv6 của nhà mạng
        if self.host in ("127.0.0.1", "localhost"):
            try:
                self._udp_server6 = _ThreadingUDPServer6(("::1", self.port), UDPHandler)
                self._tcp_server6 = _ThreadingTCPServer6(("::1", self.port), TCPHandler)
                t_udp6 = threading.Thread(target=self._udp_server6.serve_forever, name="ogk-dns-udp6", daemon=True)
                t_tcp6 = threading.Thread(target=self._tcp_server6.serve_forever, name="ogk-dns-tcp6", daemon=True)
                t_udp6.start()
                t_tcp6.start()
                self._threads.extend([t_udp6, t_tcp6])
                log.info("DNS Proxy IPv6 đã lắng nghe tại [::1]:%d (UDP/TCP)", self.port)
            except OSError as exc:
                log.warning("Không thể mở DNS Proxy IPv6 tại [::1]:%d (%s)", self.port, exc)
                for srv in (self._udp_server6, self._tcp_server6):
                    if srv is not None:
                        try:
                            srv.server_close()
                        except Exception:
                            pass
                self._udp_server6 = None
                self._tcp_server6 = None

        if self._sys_dns and self.port == 53:
            has_v6 = self._udp_server6 is not None
            self._sys_dns.apply(include_ipv6=has_v6)
            if self._dns_guard is not None:
                self._dns_guard.include_ipv6 = has_v6
                self._dns_guard.start(apply_firewall=True)

        log.info("DNS Proxy đã lắng nghe tại %s:%d (UDP/TCP)", self.host, self.port)
        return True

    def stop(self) -> None:
        if self._dns_guard is not None:
            self._dns_guard.stop()
        if self._sys_dns:
            self._sys_dns.restore()
        for srv in (self._udp_server, self._tcp_server, self._udp_server6, self._tcp_server6):
            if srv is not None:
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:
                    pass
        self._udp_server = None
        self._tcp_server = None
        self._udp_server6 = None
        self._tcp_server6 = None
        for t in self._threads:
            t.join(timeout=3.0)
        self._threads.clear()
