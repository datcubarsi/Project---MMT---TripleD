"""Chống vượt lọc DNS (F2): chặn đổi DNS thủ công sang 8.8.8.8, chặn cổng 53/853/DoH bootstrap và chính sách trình duyệt.

Phòng thủ nhiều lớp trên Windows:
1. Windows Firewall:
   - Cho phép duy nhất tiến trình OGK Agent gửi truy vấn DNS UDP/TCP 53 ra ngoài (`OGKAgent-Allow-Proxy-Upstream`).
   - Chặn mọi ứng dụng/trình duyệt khác gọi trực tiếp UDP/TCP 53 ra ngoài (VD: đổi DNS sang `8.8.8.8` hay `nslookup ... 8.8.8.8`).
   - Chặn DNS-over-TLS cổng TCP 853 (`OGKAgent-Block-Outbound-DoT-853`).
   - Chặn kết nối HTTPS/QUIC cổng 443 tới các IP bootstrap DoH phổ biến của Google/Cloudflare/Quad9 (`OGKAgent-Block-Outbound-DoH-Bootstrap`).
2. DNS Watchdog:
   - Quét định kỳ cấu hình DNS các adapter đang Up (mặc định mỗi 5 giây).
   - Nếu phát hiện DNS bị đổi khỏi `127.0.0.1` / `::1` (VD: trẻ đổi thủ công sang `8.8.8.8`), tự động ép lại về loopback,
     xóa cache DNS Windows và phát cảnh báo `on_dns_tamper`.
3. Browser DoH Policy Helper:
   - Khuyến nghị và hỗ trợ áp dụng Group Policy Registry tắt Secure DNS (DoH) trên Chrome & Edge.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from typing import Callable

log = logging.getLogger("ogk_agent.dns_guard")

# Các IP máy chủ DoH bootstrap phổ biến bị Chrome/Edge hardcode khi bật Secure DNS
DOH_BOOTSTRAP_IPS: tuple[str, ...] = (
    "8.8.8.8",
    "8.8.4.4",
    "1.1.1.1",
    "1.0.0.1",
    "9.9.9.9",
    "149.112.112.112",
    "208.67.222.222",
    "208.67.220.220",
    "94.140.14.14",
    "94.140.15.15",
)

FIREWALL_RULE_PREFIX = "OGKAgent-DNSGuard-"


class BrowserDoHPolicyHelper:
    """Khuyến nghị và hỗ trợ thiết lập chính sách trình duyệt tắt DNS-over-HTTPS (Chrome, Edge, Firefox)."""

    CHROME_POLICY_PATH = r"HKLM:\SOFTWARE\Policies\Google\Chrome"
    EDGE_POLICY_PATH = r"HKLM:\SOFTWARE\Policies\Microsoft\Edge"

    @classmethod
    def get_recommendations(cls) -> dict[str, dict[str, object]]:
        """Trả về cấu hình chính sách trình duyệt chuẩn để vô hiệu hóa vượt lọc DoH (F2)."""
        return {
            "chrome": {
                "registry_path": cls.CHROME_POLICY_PATH,
                "values": {
                    "DnsOverHttpsMode": "off",
                    "BuiltInDnsClientEnabled": 0,
                },
                "note": "Ngăn Chrome dùng Secure DNS (kể cả IP bootstrap 8.8.8.8/1.1.1.1) bỏ qua DNS Proxy cục bộ.",
            },
            "edge": {
                "registry_path": cls.EDGE_POLICY_PATH,
                "values": {
                    "DnsOverHttpsMode": "off",
                    "BuiltInDnsClientEnabled": 0,
                },
                "note": "Ngăn Microsoft Edge dùng Secure DNS bỏ qua 127.0.0.1:53.",
            },
            "firefox": {
                "canary_domain": "use-application-dns.net",
                "dns_response": "NXDOMAIN",
                "policies_json": {"policies": {"DNSOverHTTPS": {"Enabled": False, "Locked": True}}},
                "note": "Firefox tự tắt TRR khi use-application-dns.net trả NXDOMAIN; policies.json khóa cứng lựa chọn này.",
            },
        }

    @classmethod
    def build_powershell_apply_script(cls) -> str:
        """Tạo script PowerShell thiết lập Group Policy tắt DoH cho Chrome & Edge (cần quyền Admin)."""
        lines = []
        for path in (cls.CHROME_POLICY_PATH, cls.EDGE_POLICY_PATH):
            lines.append(f"New-Item -Path '{path}' -Force | Out-Null")
            lines.append(f"Set-ItemProperty -Path '{path}' -Name 'DnsOverHttpsMode' -Value 'off' -Type String")
            lines.append(f"Set-ItemProperty -Path '{path}' -Name 'BuiltInDnsClientEnabled' -Value 0 -Type DWord")
        return "; ".join(lines)

    @classmethod
    def apply_windows_policies(cls, runner: Callable[[str], str] | None = None) -> bool:
        if os.name != "nt":
            return False
        script = cls.build_powershell_apply_script()
        try:
            if runner is not None:
                runner(script)
            else:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(proc.stderr.strip() or f"exit {proc.returncode}")
            log.info("Đã áp dụng chính sách Registry tắt DoH cho Chrome & Edge.")
            return True
        except Exception as exc:
            log.warning("Không áp dụng được chính sách DoH trình duyệt (cần quyền Admin): %s", exc)
            return False


class DNSBypassGuard:
    """Chặn cấu hình lại DNS thủ công sang 8.8.8.8 và chặn lưu lượng DNS/DoT/DoH đi vòng qua proxy."""

    def __init__(
        self,
        *,
        proxy_ip: str = "127.0.0.1",
        proxy_ipv6: str = "::1",
        include_ipv6: bool = True,
        agent_executable: str | None = None,
        watchdog_interval_sec: float = 5.0,
        on_dns_tamper: Callable[[str, list[str]], None] | None = None,
    ) -> None:
        self.proxy_ip = proxy_ip
        self.proxy_ipv6 = proxy_ipv6
        self.include_ipv6 = include_ipv6
        self.agent_executable = agent_executable or sys.executable
        self.watchdog_interval_sec = max(1.0, float(watchdog_interval_sec))
        self._on_dns_tamper = on_dns_tamper

        self._firewall_applied = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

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

    # ---------- Lớp 1: Windows Firewall chặn DNS 53 / DoT 853 / DoH Bootstrap ----------

    def apply_firewall_rules(self) -> bool:
        """Tạo quy tắc Windows Firewall chặn DNS đi thẳng ra 8.8.8.8:53, DoT:853 và IP bootstrap DoH:443."""
        if os.name != "nt":
            return False
        exe_escaped = self.agent_executable.replace("'", "''")
        doh_ips_ps = ",".join(f"'{ip}'" for ip in DOH_BOOTSTRAP_IPS)
        scripts = [
            # Xóa rule cũ nếu còn sót từ phiên trước
            f"Get-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule",
            # 1. Cho phép chính tiến trình OGK Agent gửi truy vấn DNS UDP/TCP 53 lên upstream
            (
                f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}Allow-Agent-UDP53' "
                f"-Direction Outbound -Action Allow -Protocol UDP -RemotePort 53 -Program '{exe_escaped}' | Out-Null"
            ),
            (
                f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}Allow-Agent-TCP53' "
                f"-Direction Outbound -Action Allow -Protocol TCP -RemotePort 53 -Program '{exe_escaped}' | Out-Null"
            ),
            # 2. Chặn toàn bộ truy vấn DNS cổng 53 ra ngoài (loại trừ loopback 127.0.0.1 & ::1)
            (
                f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}Block-Outbound-UDP53' "
                "-Direction Outbound -Action Block -Protocol UDP -RemotePort 53 "
                "-RemoteAddress 0.0.0.0-126.255.255.255,128.0.0.0-255.255.255.255 | Out-Null"
            ),
            (
                f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}Block-Outbound-TCP53' "
                "-Direction Outbound -Action Block -Protocol TCP -RemotePort 53 "
                "-RemoteAddress 0.0.0.0-126.255.255.255,128.0.0.0-255.255.255.255 | Out-Null"
            ),
            # 3. Chặn DNS-over-TLS (cổng TCP 853)
            (
                f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}Block-Outbound-DoT853' "
                "-Direction Outbound -Action Block -Protocol TCP -RemotePort 853 | Out-Null"
            ),
            # 4. Chặn IP bootstrap DoH phổ biến (TCP & UDP/QUIC cổng 443 tới 8.8.8.8, 1.1.1.1, 9.9.9.9...)
            (
                f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}Block-Outbound-DoH-TCP443' "
                f"-Direction Outbound -Action Block -Protocol TCP -RemotePort 443 -RemoteAddress @({doh_ips_ps}) | Out-Null"
            ),
            (
                f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}Block-Outbound-DoH-UDP443' "
                f"-Direction Outbound -Action Block -Protocol UDP -RemotePort 443 -RemoteAddress @({doh_ips_ps}) | Out-Null"
            ),
        ]
        try:
            for sc in scripts:
                self._run_ps(sc)
            self._firewall_applied = True
            log.info("Đã kích hoạt quy tắc Windows Firewall chống vượt lọc DNS (53/853/DoH bootstrap).")
            return True
        except Exception as exc:
            log.warning("Không áp dụng được Windows Firewall DNSGuard (cần quyền Admin): %s", exc)
            return False

    def remove_firewall_rules(self) -> None:
        """Gỡ toàn bộ quy tắc Windows Firewall do DNSBypassGuard tạo khi Agent dừng."""
        if os.name != "nt" or not self._firewall_applied:
            return
        try:
            self._run_ps(
                f"Get-NetFirewallRule -DisplayName '{FIREWALL_RULE_PREFIX}*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule"
            )
            self._firewall_applied = False
            log.info("Đã gỡ quy tắc Windows Firewall DNSGuard.")
        except Exception as exc:
            log.warning("Không gỡ được quy tắc Firewall DNSGuard: %s", exc)

    # ---------- Lớp 2: Watchdog giám sát & tự khôi phục khi DNS bị đổi sang 8.8.8.8 ----------

    def enforce_dns_once(self) -> list[tuple[str, list[str]]]:
        """Kiểm tra DNS các card mạng đang Up; nếu bị đổi sang IP lạ (VD: 8.8.8.8) -> ép lại về loopback ngay.

        Trả về danh sách `(adapter_name, rogue_dns_servers)` đã phát hiện và sửa chữa.
        """
        if os.name != "nt":
            return []
        allowed = {self.proxy_ip}
        if self.include_ipv6 and self.proxy_ipv6:
            allowed.add(self.proxy_ipv6)

        try:
            raw = self._run_ps(
                "Get-NetAdapter | Where-Object {$_.Status -eq 'Up'} | ForEach-Object {"
                "  $idx = $_.ifIndex;"
                "  $s4 = (Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses;"
                "  $s6 = (Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv6 -ErrorAction SilentlyContinue).ServerAddresses;"
                "  [PSCustomObject]@{ifIndex=$idx; Name=$_.Name; V4=@($s4); V6=@($s6)}"
                "} | ConvertTo-Json -Compress"
            )
            if not raw:
                return []
            parsed = json.loads(raw)
            adapters = parsed if isinstance(parsed, list) else [parsed]
        except Exception as exc:
            log.debug("Watchdog không đọc được DNS adapter: %s", exc)
            return []

        tampered: list[tuple[str, list[str]]] = []
        for ad in adapters:
            idx = int(ad["ifIndex"])
            name = str(ad.get("Name") or f"if{idx}")
            v4 = [str(x).strip() for x in (ad.get("V4") or []) if str(x).strip()]
            v6 = [str(x).strip() for x in (ad.get("V6") or []) if str(x).strip()]

            rogue_v4 = [ip for ip in v4 if ip != self.proxy_ip]
            rogue_v6 = [ip for ip in v6 if self.include_ipv6 and ip != self.proxy_ipv6]
            missing_v4 = self.proxy_ip not in v4

            if rogue_v4 or rogue_v6 or missing_v4:
                rogues = rogue_v4 + rogue_v6
                try:
                    self._run_ps(f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{self.proxy_ip}')")
                    if self.include_ipv6 and self.proxy_ipv6:
                        try:
                            self._run_ps(
                                f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{self.proxy_ipv6}')"
                            )
                        except Exception:
                            pass
                    self._run_ps("Clear-DnsClientCache")
                    tampered.append((name, rogues or ["missing_loopback"]))
                    log.warning(
                        "Phát hiện DNS của adapter '%s' bị đổi sang %s -> đã ép lại về %s & xóa cache!",
                        name,
                        rogues,
                        self.proxy_ip,
                    )
                    if self._on_dns_tamper:
                        try:
                            self._on_dns_tamper(name, rogues or ["missing_loopback"])
                        except Exception as cb_exc:
                            log.debug("Lỗi callback on_dns_tamper: %s", cb_exc)
                except Exception as exc:
                    log.warning("Watchdog không khôi phục được DNS adapter %s: %s", name, exc)
        return tampered

    def start(self, *, apply_firewall: bool = True) -> None:
        if apply_firewall:
            self.apply_firewall_rules()
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ogk-dns-guard", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        self.remove_firewall_rules()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(timeout=self.watchdog_interval_sec)
            if self._stop.is_set():
                break
            try:
                self.enforce_dns_once()
            except Exception as exc:
                log.debug("Lỗi trong vòng lặp DNS watchdog: %s", exc)
