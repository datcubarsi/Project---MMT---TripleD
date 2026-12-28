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


def test_dns_bypass_guard_blocks_8888_firewall_and_watchdog_recovery(monkeypatch):
    """Nghiệm thu F2 (NÊN CÓ): WFP ưu tiên Permit Loopback (15) > Permit Agent port 53 (14) > Block 53/853/DoH (10) + Watchdog."""
    from ogk_agent.dns_proxy import dns_guard as guard_mod
    from ogk_agent.dns_proxy.dns_guard import BrowserDoHPolicyHelper, DNSBypassGuard
    from ogk_agent.dns_proxy.wfp_guard import build_dns_guard_specs

    monkeypatch.setattr(guard_mod.os, "name", "nt")
    ps_calls: list[str] = []
    tamper_events: list[tuple[str, list[str]]] = []
    wfp_events: list[tuple[str, object]] = []

    class StubWFP:
        def __init__(self) -> None:
            self.closed = False

        def apply(self, exes, *, include_ipv6=True, doh_bootstrap_ips=(), block_dot_and_doh=True):
            specs = build_dns_guard_specs(
                exes,
                include_ipv6=include_ipv6,
                doh_bootstrap_ips=doh_bootstrap_ips,
                block_dot_and_doh=block_dot_and_doh,
            )
            wfp_events.append(("apply", specs))
            return specs

        def close(self) -> None:
            self.closed = True
            wfp_events.append(("close", None))

    guard = DNSBypassGuard(
        proxy_ip="127.0.0.1",
        proxy_ipv6="::1",
        include_ipv6=True,
        agent_executable=r"C:\Python\python.exe",
        on_dns_tamper=lambda name, rogues: tamper_events.append((name, rogues)),
        wfp_factory=StubWFP,
    )

    def fake_ps(script: str) -> str:
        ps_calls.append(script)
        if "ConvertTo-Json" in script:
            return '[{"ifIndex": 7, "Name": "Wi-Fi", "V4": ["8.8.8.8"], "V6": ["::1"]}]'
        return ""

    monkeypatch.setattr(guard, "_run_ps", fake_ps)

    # 1. WFP rules: dọn rule Defender cũ + trọng số Permit Agent (14) > Block port 53/853/DoH (10)
    assert guard.apply_firewall_rules() is True
    assert any("Remove-NetFirewallRule" in c for c in ps_calls)
    applied_specs = next(val for ev, val in wfp_events if ev == "apply")
    loopback_permits = [s for s in applied_specs if s.action == "permit" and ("flags", "IS_LOOPBACK") in s.conditions]
    agent_permits = [s for s in applied_specs if s.action == "permit" and ("remote_port", "53") in s.conditions]
    port53_blocks = [s for s in applied_specs if s.action == "block" and ("remote_port", "53") in s.conditions]
    dot853_blocks = [s for s in applied_specs if s.action == "block" and ("remote_port", "853") in s.conditions]
    doh443_blocks = [s for s in applied_specs if s.action == "block" and ("remote_port", "443") in s.conditions]

    assert loopback_permits and all(s.weight == 15 for s in loopback_permits)
    assert agent_permits and all(s.weight == 14 for s in agent_permits)
    assert any(r"C:\Python\python.exe" in v for s in agent_permits for k, v in s.conditions if k == "app_id")
    assert port53_blocks and all(s.weight == 10 for s in port53_blocks)
    assert dot853_blocks and all(s.weight == 10 for s in dot853_blocks)
    assert any(("remote_addr", "8.8.8.8") in s.conditions for s in doh443_blocks)

    # 2. Watchdog phát hiện trẻ đổi DNS sang 8.8.8.8 -> lập tức ép về 127.0.0.1 + Clear-DnsClientCache + báo tamper
    ps_calls.clear()
    detected = guard.enforce_dns_once()
    assert detected == [("Wi-Fi", ["8.8.8.8"])]
    assert tamper_events == [("Wi-Fi", ["8.8.8.8"])]
    assert any("Set-DnsClientServerAddress -InterfaceIndex 7 -ServerAddresses ('127.0.0.1')" in c for c in ps_calls)
    assert "Clear-DnsClientCache" in ps_calls

    # 3. Gỡ sạch bộ lọc WFP khi dừng Agent
    guard.remove_firewall_rules()
    assert any(ev == "close" for ev, _ in wfp_events)

    # 4. Khuyến nghị & áp dụng chính sách trình duyệt tắt DoH (Chrome / Edge / Firefox)
    recs = BrowserDoHPolicyHelper.get_recommendations()
    assert recs["chrome"]["values"]["DnsOverHttpsMode"] == "off"
    assert recs["edge"]["values"]["DnsOverHttpsMode"] == "off"
    assert recs["firefox"]["canary_domain"] == "use-application-dns.net"

    reg_calls: list[str] = []
    assert BrowserDoHPolicyHelper.apply_windows_policies(runner=lambda s: (reg_calls.append(s), "")[1]) is True
    assert any("Policies\\Google\\Chrome" in c and "DnsOverHttpsMode" in c for c in reg_calls)


def test_local_http_proxy_filters_url_paths_and_https_connect():
    """Nghiệm thu F2 (CÓ THÌ TỐT): LocalHTTPProxy lọc đường dẫn HTTP (trả trang HTML giải thích) và HTTPS CONNECT."""
    import socket
    from ogk_agent.dns_proxy.http_proxy import LocalHTTPProxy
    from tests.conftest import find_free_port

    bl = BlocklistManager(categories_csv=DATA_DIR / "categories.csv", block_doh=True)
    bl.update_policy({"blocked_categories": ["social_media"], "blocked_domains": [], "allowed_domains": []})

    blocked_hits: list[tuple[str, str]] = []
    proxy = LocalHTTPProxy(
        bl,
        host="127.0.0.1",
        port=find_free_port(),
        blocked_url_paths=("example.com/games", "/shorts"),
        on_blocked=lambda h, dec: blocked_hits.append((h, dec.reason)),
    )
    assert proxy.evaluate_url("example.com", "/study/math").action == "allow"
    assert proxy.evaluate_url("example.com", "/games/mario").action == "block"
    assert proxy.evaluate_url("tongdai111.vn", "/shorts").action == "allow"  # NT6 luôn miễn chặn

    assert proxy.start() is True
    try:
        # 1. HTTP path bị chặn -> 403 Forbidden kèm trang HTML giải thích OpenPact
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3.0) as s:
            s.sendall(b"GET http://example.com/games/play HTTP/1.1\r\nHost: example.com\r\n\r\n")
            resp = s.recv(4096).decode("utf-8", errors="replace")
        assert "403 Forbidden" in resp and "OpenPact" in resp

        # 2. HTTPS CONNECT tới miền social_media (tiktok.com) -> 403 Forbidden không cần giải mã TLS
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3.0) as s:
            s.sendall(b"CONNECT tiktok.com:443 HTTP/1.1\r\nHost: tiktok.com:443\r\n\r\n")
            resp_tls = s.recv(4096).decode("utf-8", errors="replace")
        assert "403 Forbidden" in resp_tls and "category:social_media" in resp_tls
        assert any(h == "tiktok.com" for h, _ in blocked_hits)
    finally:
        proxy.stop()


def test_dns_proxy_clamps_long_upstream_ttl_and_exhausted_clears_cache(tmp_path, make_agent_config):
    """Phản hồi upstream có TTL dài (VD: 3600s) phải bị ép xuống <= max_response_ttl (10s) để browser/Windows hết cache nhanh."""
    from ogk_agent.service import AgentRuntime

    bl = BlocklistManager(categories_csv=DATA_DIR / "categories.csv", block_doh=True)
    ss = SafeSearchEnforcer(enabled=False)
    proxy = LocalDNSProxy(bl, ss, host="127.0.0.1", port=5353, max_response_ttl=10)

    def fake_forward(req: dns.message.Message) -> bytes:
        r = dns.message.make_response(req)
        r.set_rcode(dns.rcode.NOERROR)
        r.answer.append(dns.rrset.from_text(req.question[0].name, 3600, "IN", "A", "93.184.216.34"))
        return r.to_wire()

    proxy._forward_upstream = fake_forward

    q1 = dns.message.make_query("olm.vn", dns.rdatatype.A).to_wire()
    r1 = dns.message.from_wire(proxy.handle_wire_query(q1))
    assert r1.rcode() == dns.rcode.NOERROR
    assert r1.answer[0].ttl == 10

    # Gọi lần 2 lấy từ cache nội bộ cũng vẫn có TTL <= 10
    q2 = dns.message.make_query("olm.vn", dns.rdatatype.A).to_wire()
    r2 = dns.message.from_wire(proxy.handle_wire_query(q2))
    assert r2.answer[0].ttl == 10

    # Khi danh mục hết ngân sách (_on_exhausted_categories), cache DNS proxy bị xóa ngay
    rt = AgentRuntime(make_agent_config(enable_dns_proxy=False))
    try:
        rt.dns_proxy._resp_cache[("youtube.com", int(dns.rdatatype.A))] = (9e12, b"cached")
        rt._on_exhausted_categories({"entertainment"})
        assert rt.dns_proxy._resp_cache == {}
    finally:
        rt.stop()
