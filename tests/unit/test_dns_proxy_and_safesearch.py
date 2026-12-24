"""Unit tests cho DNS Proxy cục bộ, Blocklist 6 nhóm, bộ kiểm thử F2/Phụ lục, DoH và SafeSearch."""
from __future__ import annotations

import csv
from pathlib import Path

import dns.message
import dns.rcode
import dns.rdatatype
import dns.rrset
import pytest

from ogk_agent.dns_proxy.blocklist import BlocklistManager
from ogk_agent.dns_proxy.proxy import LocalDNSProxy, WindowsDNSConfigurator
from ogk_agent.dns_proxy.safesearch import SafeSearchEnforcer

pytestmark = pytest.mark.unit

DATA_DIR = Path(__file__).resolve().parents[2] / "server" / "app" / "data"
TEST_DOMAINS_DIR = DATA_DIR / "test_domains"


def _load_domain_lines(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def test_categories_dataset_has_at_least_200_domains_and_6_groups():
    """Hạ tầng phân loại gồm đủ 6 nhóm và tối thiểu 200 mục (F2)."""
    csv_path = DATA_DIR / "categories.csv"
    with csv_path.open("r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) >= 200
    cats = {r["category"] for r in rows}
    assert cats == {"education", "entertainment", "social_media", "games", "inappropriate", "uncategorized"}


def test_f2_zero_false_positives_on_20_edu_and_over_95_percent_block_rate():
    """Tiêu chí F2: 0 dương tính giả trên 20 miền giáo dục & chặn >= 95% trên 50 miền kiểm thử."""
    bl = BlocklistManager(
        categories_csv=DATA_DIR / "categories.csv",
        doh_endpoints_txt=DATA_DIR / "doh_endpoints.txt",
        block_doh=True,
    )
    # Chế độ mặc định 6-11 tuổi + khi games bị chặn (giờ học / hết ngân sách game)
    bl.update_policy({
        "blocked_categories": ["social_media", "inappropriate", "games"],
        "blocked_domains": [],
        "allowed_domains": [],
    })

    edu_domains = _load_domain_lines(TEST_DOMAINS_DIR / "education.txt")
    assert len(edu_domains) == 20
    false_positives = [d for d in edu_domains if bl.evaluate(d).action != "allow"]
    assert false_positives == []

    strict_50 = _load_domain_lines(TEST_DOMAINS_DIR / "block_50_strict.txt")
    assert len(strict_50) == 50
    blocked_cnt = sum(1 for d in strict_50 if bl.evaluate(d).action == "block")
    assert blocked_cnt / len(strict_50) >= 0.95


def test_appendix_60_domain_suite_normal_and_study_modes():
    """Đối chiếu toàn bộ 60 tên miền trong Phụ lục (test_suite.csv) ở chế độ bình thường & giờ học."""
    bl = BlocklistManager(
        categories_csv=DATA_DIR / "categories.csv",
        doh_endpoints_txt=DATA_DIR / "doh_endpoints.txt",
        block_doh=True,
    )
    with (TEST_DOMAINS_DIR / "test_suite.csv").open("r", encoding="utf-8-sig") as f:
        suite = list(csv.DictReader(f))
    assert len(suite) == 60

    # 1. Chế độ mặc định 6-11 (chưa hết ngân sách game)
    bl.update_policy({"blocked_categories": ["social_media", "inappropriate"], "blocked_domains": [], "allowed_domains": []})
    for row in suite:
        dec = bl.evaluate(row["domain"])
        exp = row["expected_6_11_normal"]
        if exp in ("allow", "limit"):
            assert dec.action == "allow", f"{row['domain']} expected allow/limit, got {dec}"
        elif exp == "nxdomain":
            assert dec.action == "block" and dec.reason == "doh_bypass"
        else:
            assert dec.action == "block", f"{row['domain']} expected block, got {dec}"

    # 2. Chế độ giờ học / hết ngân sách games
    bl.set_exhausted_categories({"games"})
    for row in suite:
        dec = bl.evaluate(row["domain"])
        exp = row["expected_study_mode"]
        if exp == "allow":
            assert dec.action == "allow", f"{row['domain']} study expected allow, got {dec}"
        else:
            assert dec.action == "block", f"{row['domain']} study expected block, got {dec}"


def test_subdomain_blocking_and_allowed_override():
    """Chặn tên miền phải chặn cả toàn bộ subdomain; allowed_domains mở lại miền chặn nhầm (F2, NT3)."""
    bl = BlocklistManager(categories_csv=DATA_DIR / "categories.csv", block_doh=True)
    bl.update_policy({
        "blocked_categories": ["social_media"],
        "blocked_domains": ["game-example.test"],
        "allowed_domains": ["scratch.mit.edu"],
    })

    assert bl.evaluate("m.facebook.com").action == "block"
    assert bl.evaluate("sub.a.game-example.test").action == "block"
    assert bl.evaluate("scratch.mit.edu").action == "allow"
    assert bl.evaluate("use-application-dns.net").reason == "doh_bypass"


def test_safesearch_enforcer_rewrites_search_engines_with_fallback_ip():
    """SafeSearch ánh xạ Google/Bing/DuckDuckGo/YouTube sang CNAME + VIP ngay cả khi upstream lỗi (F2)."""
    ss = SafeSearchEnforcer(enabled=True, upstream_dns=("127.0.0.1",))
    # Giả lập không gọi ra internet thật
    ss._resolve_target_ips = lambda target, rdtype: ["216.239.38.120"] if rdtype == dns.rdatatype.A else []

    for host, expected_cname in [
        ("google.com", "forcesafesearch.google.com."),
        ("www.google.com.vn", "forcesafesearch.google.com."),
        ("www.bing.com", "strict.bing.com."),
        ("duckduckgo.com", "safe.duckduckgo.com."),
        ("www.youtube.com", "restrict.youtube.com."),
    ]:
        q = dns.message.make_query(host, dns.rdatatype.A)
        resp = ss.build_response(q)
        assert resp is not None
        assert resp.rcode() == dns.rcode.NOERROR
        cnames = [rr.to_text() for rr in resp.answer if rr.rdtype == dns.rdatatype.CNAME]
        assert any(expected_cname in c for c in cnames)

    ss.set_enabled(False)
    assert ss.build_response(dns.message.make_query("google.com", dns.rdatatype.A)) is None


def test_local_dns_proxy_wire_query_nxdomain_safesearch_and_cache():
    """DNS Proxy trả NXDOMAIN khi chặn/DoH, CNAME SafeSearch, và đệm kết quả upstream hợp lệ (F2)."""
    bl = BlocklistManager(categories_csv=DATA_DIR / "categories.csv", block_doh=True)
    ss = SafeSearchEnforcer(enabled=True)
    ss._resolve_target_ips = lambda target, rdtype: ["216.239.38.120"] if rdtype == dns.rdatatype.A else []

    allowed_events: list[tuple[str, str]] = []
    blocked_events: list[str] = []
    proxy = LocalDNSProxy(
        bl,
        ss,
        on_domain_allowed=lambda dom, cat: allowed_events.append((dom, cat)),
        on_domain_blocked=lambda dom, _dec: blocked_events.append(dom),
    )

    upstream_calls = 0

    def fake_forward(req: dns.message.Message) -> bytes:
        nonlocal upstream_calls
        upstream_calls += 1
        r = dns.message.make_response(req)
        r.set_rcode(dns.rcode.NOERROR)
        r.answer.append(dns.rrset.from_text(req.question[0].name, 60, "IN", "A", "93.184.216.34"))
        return r.to_wire()

    proxy._forward_upstream = fake_forward

    # 1. Miền mạng xã hội -> NXDOMAIN
    q_fb = dns.message.make_query("www.facebook.com", dns.rdatatype.A)
    r_fb = dns.message.from_wire(proxy.handle_wire_query(q_fb.to_wire()))
    assert r_fb.rcode() == dns.rcode.NXDOMAIN
    assert "www.facebook.com" in blocked_events

    # 2. DoH canary -> NXDOMAIN
    q_doh = dns.message.make_query("use-application-dns.net", dns.rdatatype.A)
    r_doh = dns.message.from_wire(proxy.handle_wire_query(q_doh.to_wire()))
    assert r_doh.rcode() == dns.rcode.NXDOMAIN

    # 3. Google -> SafeSearch CNAME
    q_g = dns.message.make_query("www.google.com", dns.rdatatype.A)
    r_g = dns.message.from_wire(proxy.handle_wire_query(q_g.to_wire()))
    assert r_g.rcode() == dns.rcode.NOERROR
    assert any(rr.rdtype == dns.rdatatype.CNAME for rr in r_g.answer)

    # 4. Miền hợp lệ -> forward 1 lần rồi lấy từ cache ở lần 2
    q_edu = dns.message.make_query("olm.vn", dns.rdatatype.A)
    r_edu1 = dns.message.from_wire(proxy.handle_wire_query(q_edu.to_wire()))
    q_edu2 = dns.message.make_query("olm.vn", dns.rdatatype.A)
    r_edu2 = dns.message.from_wire(proxy.handle_wire_query(q_edu2.to_wire()))
    assert r_edu1.rcode() == dns.rcode.NOERROR
    assert r_edu2.id == q_edu2.id
    assert upstream_calls == 1
    assert ("olm.vn", "education") in allowed_events


def test_windows_dns_configurator_ipv4_ipv6_backup_restore_and_flush(monkeypatch):
    """WindowsDNSConfigurator sao lưu IPv4/IPv6 tĩnh, đổi sang loopback, xóa cache và khôi phục sạch (F2)."""
    from ogk_agent.dns_proxy import proxy as proxy_mod
    from ogk_agent.dns_proxy.proxy import WindowsDNSConfigurator

    assert WindowsDNSConfigurator._split_nameservers("127.0.0.1, 8.8.8.8 1.1.1.1", {"127.0.0.1", "::1"}) == [
        "8.8.8.8",
        "1.1.1.1",
    ]
    assert WindowsDNSConfigurator._split_nameservers("::1, 2001:4860:4860::8888", {"127.0.0.1", "::1"}) == [
        "2001:4860:4860::8888"
    ]

    cfg = WindowsDNSConfigurator(proxy_ip="127.0.0.1", proxy_ipv6="::1")
    ps_calls: list[str] = []

    def fake_run_ps(script: str) -> str:
        ps_calls.append(script)
        if "ConvertTo-Json" in script:
            return '[{"ifIndex": 9, "Name": "Wi-Fi", "StaticV4": "8.8.8.8", "StaticV6": "::1,2001:4860:4860::8888"}]'
        return ""

    monkeypatch.setattr(proxy_mod.os, "name", "nt")
    monkeypatch.setattr(cfg, "_run_ps", fake_run_ps)

    assert cfg.apply(include_ipv6=True) is True
    assert any("127.0.0.1" in c for c in ps_calls)
    assert any("::1" in c for c in ps_calls)
    assert "Clear-DnsClientCache" in ps_calls

    ps_calls.clear()
    cfg.restore()
    assert any("-ResetServerAddresses" in c for c in ps_calls)
    assert any("'8.8.8.8'" in c for c in ps_calls)
    assert any("'2001:4860:4860::8888'" in c for c in ps_calls)
    assert not any("'::1'" in c for c in ps_calls)
    assert "Clear-DnsClientCache" in ps_calls


def test_local_dns_proxy_ipv6_loopback_and_tcp_udp():
    """LocalDNSProxy khởi động song song IPv4 và IPv6 (::1) để tránh lọt truy vấn qua DNS IPv6 (F2)."""
    from tests.conftest import find_free_port

    bl = BlocklistManager(categories_csv=DATA_DIR / "categories.csv", block_doh=True)
    ss = SafeSearchEnforcer(enabled=True)
    proxy = LocalDNSProxy(bl, ss, host="127.0.0.1", port=find_free_port())

    def fake_forward(req: dns.message.Message) -> bytes:
        r = dns.message.make_response(req)
        r.set_rcode(dns.rcode.NOERROR)
        r.answer.append(dns.rrset.from_text(req.question[0].name, 60, "IN", "A", "203.0.113.55"))
        return r.to_wire()

    proxy._forward_upstream = fake_forward
    assert proxy.start() is True
    try:
        r4 = dns.query.udp(dns.message.make_query("tiktok.com", dns.rdatatype.A), "127.0.0.1", port=proxy.port, timeout=2.0)
        assert r4.rcode() == dns.rcode.NXDOMAIN

        if proxy._udp_server6 is not None:
            r6_blk = dns.query.udp(
                dns.message.make_query("tiktok.com", dns.rdatatype.A), "::1", port=proxy.port, timeout=2.0
            )
            r6_ok = dns.query.tcp(
                dns.message.make_query("tongdai111.vn", dns.rdatatype.A), "::1", port=proxy.port, timeout=2.0
            )
            assert r6_blk.rcode() == dns.rcode.NXDOMAIN
            assert r6_ok.rcode() == dns.rcode.NOERROR
    finally:
        proxy.stop()


def test_dns_proxy_parent_pause_and_verify_reapply_dns(monkeypatch):
    """Tạm nghỉ 2h bỏ qua chặn DNS tạm thời (F4), và verify_and_reapply phát hiện & khôi phục DNS bị đổi thủ công (F2)."""
    bl = BlocklistManager(categories_csv=DATA_DIR / "categories.csv", block_doh=True)
    ss = SafeSearchEnforcer(enabled=True)
    proxy = LocalDNSProxy(bl, ss, host="127.0.0.1", port=5353)

    def fake_forward(req: dns.message.Message) -> bytes:
        r = dns.message.make_response(req)
        r.set_rcode(dns.rcode.NOERROR)
        r.answer.append(dns.rrset.from_text(req.question[0].name, 60, "IN", "A", "203.0.113.55"))
        return r.to_wire()

    proxy._forward_upstream = fake_forward

    raw_q = dns.message.make_query("tiktok.com", dns.rdatatype.A).to_wire()
    assert dns.message.from_wire(proxy.handle_wire_query(raw_q)).rcode() == dns.rcode.NXDOMAIN

    proxy.set_paused(True)
    assert dns.message.from_wire(proxy.handle_wire_query(raw_q)).rcode() == dns.rcode.NOERROR

    proxy.set_paused(False)
    assert dns.message.from_wire(proxy.handle_wire_query(raw_q)).rcode() == dns.rcode.NXDOMAIN

    # Giả lập adapter đang trỏ bị trẻ sửa DNS thành 8.8.8.8 -> verify_and_reapply ép về 127.0.0.1 & ::1
    import ogk_agent.dns_proxy.proxy as proxy_mod

    if proxy_mod.os.name == "nt":
        ps_cmds: list[str] = []
        cfg = WindowsDNSConfigurator(proxy_ip="127.0.0.1", proxy_ipv6="::1")
        cfg._applied = True
        cfg._backup = [{"ifIndex": 12, "Name": "Wi-Fi", "StaticV4": "", "StaticV6": ""}]

        def fake_ps(cmd: str) -> str:
            ps_cmds.append(cmd)
            if "Get-DnsClientServerAddress" in cmd:
                return "8.8.8.8"
            return ""

        monkeypatch.setattr(cfg, "_run_ps", fake_ps)
        assert cfg.verify_and_reapply(include_ipv6=True) is True
        assert any("127.0.0.1" in c for c in ps_cmds)
        assert any("::1" in c for c in ps_cmds)
        assert "Clear-DnsClientCache" in ps_cmds
