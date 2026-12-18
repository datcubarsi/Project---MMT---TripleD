"""Module DNS Proxy cục bộ (127.0.0.1:53) để lọc tên miền và bật SafeSearch."""

from ogk_agent.dns_proxy.blocklist import BlocklistManager, DomainDecision
from ogk_agent.dns_proxy.proxy import LocalDNSProxy, WindowsDNSConfigurator
from ogk_agent.dns_proxy.safesearch import SafeSearchEnforcer

__all__ = [
    "BlocklistManager",
    "DomainDecision",
    "LocalDNSProxy",
    "SafeSearchEnforcer",
    "WindowsDNSConfigurator",
]
