"""Ép buộc chế độ SafeSearch / Restricted Mode cho công cụ tìm kiếm phổ biến qua DNS CNAME/VIP."""
from __future__ import annotations

import logging
import threading
import time
from typing import Iterable

import dns.message
import dns.name
import dns.query
import dns.rcode
import dns.rdata
import dns.rdataclass
import dns.rdatatype
import dns.rrset

log = logging.getLogger("ogk_agent.safesearch")

# Các tên miền Google phổ biến (toàn cầu + Việt Nam) -> forcesafesearch.google.com
_GOOGLE_SEARCH_HOSTS = (
    "google.com",
    "www.google.com",
    "google.com.vn",
    "www.google.com.vn",
    "google.co.uk",
    "www.google.co.uk",
)

_BING_HOSTS = (
    "bing.com",
    "www.bing.com",
)

_DUCKDUCKGO_HOSTS = (
    "duckduckgo.com",
    "www.duckduckgo.com",
    "start.duckduckgo.com",
)

_YOUTUBE_HOSTS = (
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtubei.googleapis.com",
    "youtube.googleapis.com",
    "www.youtube-nocookie.com",
)


def build_default_safesearch_map(youtube_moderate: bool = False) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for host in _GOOGLE_SEARCH_HOSTS:
        mapping[host] = "forcesafesearch.google.com"
    for host in _BING_HOSTS:
        mapping[host] = "strict.bing.com"
    for host in _DUCKDUCKGO_HOSTS:
        mapping[host] = "safe.duckduckgo.com"
    yt_target = "restrictmoderate.youtube.com" if youtube_moderate else "restrict.youtube.com"
    for host in _YOUTUBE_HOSTS:
        mapping[host] = yt_target
    return mapping


class SafeSearchEnforcer:
    """Ánh xạ truy vấn công cụ tìm kiếm sang bản ghi SafeSearch VIP và đệm IP ngắn hạn."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        upstream_dns: Iterable[str] = ("8.8.8.8", "1.1.1.1"),
        youtube_moderate: bool = False,
        cache_ttl_sec: int = 300,
    ) -> None:
        self._lock = threading.RLock()
        self._enabled = bool(enabled)
        self._upstream = tuple(upstream_dns) or ("8.8.8.8",)
        self._map = build_default_safesearch_map(youtube_moderate=youtube_moderate)
        self._cache_ttl = cache_ttl_sec
        # (target_domain, rdtype) -> (expires_monotonic, list[str])
        self._ip_cache: dict[tuple[str, int], tuple[float, list[str]]] = {}

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)

    def get_target(self, domain: str) -> str | None:
        """Trả về tên miền đích SafeSearch nếu cần viết lại, ngược lại trả None."""
        clean = (domain or "").strip().lower().rstrip(".")
        with self._lock:
            if not self._enabled:
                return None
            return self._map.get(clean)

    def _resolve_target_ips(self, target: str, rdtype: dns.rdatatype.RdataType) -> list[str]:
        if rdtype not in (dns.rdatatype.A, dns.rdatatype.AAAA):
            return []
        key = (target, int(rdtype))
        now = time.monotonic()
        with self._lock:
            cached = self._ip_cache.get(key)
            if cached and cached[0] > now:
                return list(cached[1])

        ips: list[str] = []
        q = dns.message.make_query(target, rdtype)
        for server in self._upstream:
            try:
                resp = dns.query.udp(q, server, timeout=0.8)
                for rrset in resp.answer:
                    if rrset.rdtype == rdtype:
                        ips.extend(r.to_text() for r in rrset)
                if ips:
                    break
            except Exception as exc:
                log.debug("Không phân giải được SafeSearch target %s qua %s: %s", target, server, exc)

        # Fallback VIP chính thức nếu upstream tạm không phản hồi (hỗ trợ cả IPv4 A và IPv6 AAAA)
        if not ips and rdtype == dns.rdatatype.A:
            fallback_vips = {
                "forcesafesearch.google.com": ["216.239.38.120"],
                "restrict.youtube.com": ["216.239.38.120"],
                "restrictmoderate.youtube.com": ["216.239.38.119"],
                "strict.bing.com": ["204.79.197.220"],
            }
            ips = list(fallback_vips.get(target, []))
        elif not ips and rdtype == dns.rdatatype.AAAA:
            fallback_vips6 = {
                "forcesafesearch.google.com": ["2001:4860:4802:32::78"],
                "restrict.youtube.com": ["2001:4860:4802:32::78"],
                "restrictmoderate.youtube.com": ["2001:4860:4802:32::77"],
            }
            ips = list(fallback_vips6.get(target, []))

        if ips:
            with self._lock:
                self._ip_cache[key] = (now + self._cache_ttl, ips)
        return ips

    def build_response(self, request: dns.message.Message) -> dns.message.Message | None:
        """Tạo gói DNS trả lời CNAME (+ A/AAAA) trỏ về SafeSearch VIP nếu truy vấn khớp."""
        if not request.question:
            return None
        q = request.question[0]
        qname = q.name.to_text().rstrip(".").lower()
        target = self.get_target(qname)
        if not target:
            return None

        response = dns.message.make_response(request)
        response.set_rcode(dns.rcode.NOERROR)
        ttl = 300
        target_fqdn = target + "."

        cname_rr = dns.rrset.from_text(q.name, ttl, dns.rdataclass.IN, dns.rdatatype.CNAME, target_fqdn)
        response.answer.append(cname_rr)

        if q.rdtype in (dns.rdatatype.A, dns.rdatatype.AAAA):
            ips = self._resolve_target_ips(target, q.rdtype)
            if ips:
                ip_rr = dns.rrset.from_text(
                    dns.name.from_text(target_fqdn),
                    ttl,
                    dns.rdataclass.IN,
                    q.rdtype,
                    *ips,
                )
                response.answer.append(ip_rr)

        return response
