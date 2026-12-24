"""Quản lý danh sách tên miền chặn/cho phép cho DNS Proxy.

Thứ tự ưu tiên (khớp hoàn toàn với NT6 & `server/app/services/policy_service.py`):
1. Danh sách miễn chặn bắt buộc (NT6: tổng đài 111, cổng giáo dục, chính phủ...) & `allowed_domains`.
2. Chặn endpoint DNS-over-HTTPS (DoH) và canary domain để ngăn trình duyệt vượt lọc DNS.
3. Tên miền nằm trong `blocked_domains`.
4. Danh mục nằm trong `blocked_categories` (tra cứu từ `categories.csv`).
5. Danh mục đã vượt quá ngân sách trong ngày (`category_budgets_min`).
Hỗ trợ khớp cả tên miền gốc lẫn mọi tên miền con (subdomain) và cập nhật nóng an toàn đa luồng.
"""
from __future__ import annotations

import csv
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger("ogk_agent.blocklist")

# NT6: Miễn chặn vĩnh viễn (phòng thủ nhiều lớp — khớp server/app/services/policy_service.py)
MANDATORY_ALWAYS_ALLOWED: frozenset[str] = frozenset(
    {
        "tongdai111.vn",
        "treem.gov.vn",
        "moet.gov.vn",
        "moh.gov.vn",
        "chinhphu.vn",
        "hcm.edu.vn",
        "hanoi.edu.vn",
        "danang.edu.vn",
        "vnedu.vn",
        "smas.edu.vn",
    }
)

# Danh sách DoH mặc định phòng khi không tìm thấy file `doh_endpoints.txt`
DEFAULT_DOH_ENDPOINTS: frozenset[str] = frozenset(
    {
        "use-application-dns.net",
        "mask.icloud.com",
        "mask-h2.icloud.com",
        "_dns.resolver.arpa",
        "dns.google",
        "dns.google.com",
        "dns64.dns.google",
        "cloudflare-dns.com",
        "mozilla.cloudflare-dns.com",
        "one.one.one.one",
        "security.cloudflare-dns.com",
        "family.cloudflare-dns.com",
        "dns.quad9.net",
        "dns9.quad9.net",
        "doh.opendns.com",
        "doh.familyshield.opendns.com",
        "dns.adguard-dns.com",
        "dns.adguard.com",
        "dns.nextdns.io",
        "doh.cleanbrowsing.org",
        "chrome.cloudflare-dns.com",
        "doh.google",
        "doh.dns.sb",
        "doh.mullvad.net",
    }
)


def normalize_domain(domain: str) -> str:
    return (domain or "").strip().lower().rstrip(".")


def _iter_domain_suffixes(domain: str) -> Iterable[str]:
    """Sinh lần lượt tên miền đầy đủ và các tên miền cha: a.b.c -> a.b.c, b.c, c."""
    parts = domain.split(".")
    for i in range(len(parts)):
        yield ".".join(parts[i:])


@dataclass(frozen=True)
class DomainDecision:
    action: str          # "allow" | "block"
    reason: str          # "mandatory_allow" | "allowed_domain" | "doh_bypass" | "blocked_domain" | "category:<cat>" | "budget_exceeded:<cat>" | "default_allow"
    category: str        # "education" | "entertainment" | "social_media" | "games" | "inappropriate" | "uncategorized"


class BlocklistManager:
    """Bộ phân loại và quyết định chặn/cho phép tên miền cho DNS Proxy."""

    def __init__(
        self,
        *,
        categories_csv: Path | str | None = None,
        doh_endpoints_txt: Path | str | None = None,
        block_doh: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._block_doh: bool = block_doh

        self._category_map: dict[str, str] = {}
        self._csv_always_allow: set[str] = set()
        self._doh_domains: set[str] = set(DEFAULT_DOH_ENDPOINTS)

        self._allowed_domains: set[str] = set(MANDATORY_ALWAYS_ALLOWED)
        self._blocked_domains: set[str] = set()
        self._blocked_categories: set[str] = {"social_media", "inappropriate"}
        self._exhausted_categories: set[str] = set()

        if categories_csv:
            self.load_categories(Path(categories_csv))
        if doh_endpoints_txt:
            self.load_doh_endpoints(Path(doh_endpoints_txt))

    def load_categories(self, path: Path) -> int:
        if not path.is_file():
            log.warning("Không tìm thấy file categories.csv tại %s", path)
            return 0
        cmap: dict[str, str] = {}
        always_allow: set[str] = set()
        with path.open("r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                dom = normalize_domain(row.get("domain") or "")
                cat = (row.get("category") or "uncategorized").strip()
                if not dom:
                    continue
                cmap[dom] = cat
                if (row.get("always_allow") or "").strip().lower() == "true":
                    always_allow.add(dom)
        with self._lock:
            self._category_map = cmap
            self._csv_always_allow = always_allow
            self._allowed_domains |= always_allow
        log.info("Đã nạp %d tên miền phân loại từ %s", len(cmap), path)
        return len(cmap)

    def load_doh_endpoints(self, path: Path) -> int:
        if not path.is_file():
            log.warning("Không tìm thấy file doh_endpoints.txt tại %s (dùng danh sách mặc định)", path)
            return len(self._doh_domains)
        loaded: set[str] = set()
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            clean = normalize_domain(line.split("#", 1)[0])
            if clean:
                loaded.add(clean)
        if loaded:
            with self._lock:
                self._doh_domains = loaded
        log.info("Đã nạp %d tên miền DoH canary từ %s", len(loaded), path)
        return len(loaded)

    def update_policy(self, policy_data: dict[str, Any]) -> None:
        """Cập nhật danh sách chặn/cho phép từ bản chính sách mới đã xác thực HMAC."""
        allowed = {normalize_domain(d) for d in policy_data.get("allowed_domains", []) if normalize_domain(d)}
        blocked = {normalize_domain(d) for d in policy_data.get("blocked_domains", []) if normalize_domain(d)}
        blocked_cats = {str(c).strip() for c in policy_data.get("blocked_categories", []) if str(c).strip()}

        with self._lock:
            self._allowed_domains = set(MANDATORY_ALWAYS_ALLOWED) | self._csv_always_allow | allowed
            self._blocked_domains = blocked
            self._blocked_categories = blocked_cats

    def set_exhausted_categories(self, categories: Iterable[str]) -> None:
        """Cập nhật các danh mục đã hết ngân sách thời gian trong ngày (`category_budgets_min`)."""
        with self._lock:
            self._exhausted_categories = {str(c).strip() for c in categories if str(c).strip()}

    def set_block_doh(self, enabled: bool) -> None:
        with self._lock:
            self._block_doh = bool(enabled)

    def categorize(self, domain: str) -> str:
        """Xác định danh mục của tên miền (khớp chính xác hoặc theo tên miền cha)."""
        dom = normalize_domain(domain)
        if not dom:
            return "uncategorized"
        with self._lock:
            for suffix in _iter_domain_suffixes(dom):
                cat = self._category_map.get(suffix)
                if cat:
                    return cat
        return "uncategorized"

    def _matches_any(self, domain: str, rule_set: set[str]) -> bool:
        for suffix in _iter_domain_suffixes(domain):
            if suffix in rule_set:
                return True
        return False

    def evaluate(self, domain: str) -> DomainDecision:
        """Đánh giá một tên miền và trả về quyết định cho phép hay chặn kèm lý do cụ thể."""
        dom = normalize_domain(domain)
        if not dom:
            return DomainDecision(action="allow", reason="empty", category="uncategorized")

        with self._lock:
            category = self.categorize(dom)

            # 1. NT6: Danh sách miễn chặn vĩnh viễn có ưu tiên tuyệt đối
            if self._matches_any(dom, set(MANDATORY_ALWAYS_ALLOWED) | self._csv_always_allow):
                return DomainDecision(action="allow", reason="mandatory_allow", category=category)

            # 2. Danh sách cho phép của phụ huynh (kể cả trang vừa được duyệt false_block)
            if self._matches_any(dom, self._allowed_domains):
                return DomainDecision(action="allow", reason="allowed_domain", category=category)

            # 3. Chặn DoH endpoints & canary domain để ngăn trình duyệt vượt lọc DNS
            if self._block_doh and self._matches_any(dom, self._doh_domains):
                return DomainDecision(action="block", reason="doh_bypass", category="uncategorized")

            # 4. Danh sách chặn đích danh
            if self._matches_any(dom, self._blocked_domains):
                return DomainDecision(action="block", reason="blocked_domain", category=category)

            # 5. Danh mục bị chặn bởi policy
            if category in self._blocked_categories:
                return DomainDecision(action="block", reason=f"category:{category}", category=category)

            # 6. Danh mục đã dùng hết ngân sách thời gian trong ngày
            if category in self._exhausted_categories:
                return DomainDecision(action="block", reason=f"budget_exceeded:{category}", category=category)

            return DomainDecision(action="allow", reason="default_allow", category=category)
