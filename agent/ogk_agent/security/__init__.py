"""Module bảo mật phía agent: xác minh chữ ký HMAC policy, certificate pinning và DPAPI."""

from ogk_agent.security.acl import restrict_directory_acl
from ogk_agent.security.cert_pinning import (
    CertificatePinError,
    build_ssl_context,
    extract_cert_pins,
    verify_peer_cert_der,
)
from ogk_agent.security.dpapi import CredentialStore, DeviceCredentials, dpapi_protect, dpapi_unprotect
from ogk_agent.security.hmac_verify import canonical_policy_bytes, compute_policy_hmac, verify_policy_signature

__all__ = [
    "CertificatePinError",
    "CredentialStore",
    "DeviceCredentials",
    "build_ssl_context",
    "canonical_policy_bytes",
    "compute_policy_hmac",
    "dpapi_protect",
    "dpapi_unprotect",
    "extract_cert_pins",
    "restrict_directory_acl",
    "verify_peer_cert_der",
    "verify_policy_signature",
]
