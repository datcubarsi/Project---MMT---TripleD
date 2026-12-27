"""Bộ lọc mức nhân Windows Filtering Platform (WFP — `fwpuclnt.dll`) cho DNSBypassGuard (F2).

Vì sao dùng WFP thay cho `New-NetFirewallRule Allow + Block`?
- Trong Windows Defender Firewall, rule `Block` LUÔN ghi đè rule `Allow` bất kể thứ tự tạo,
  khiến chính tiến trình `OGK Agent` (`python.exe`) cũng bị chặn khi forward DNS ra upstream (8.8.8.8:53).
- Trên WFP cùng một SubLayer riêng, filter `FWP_ACTION_PERMIT` có `weight` cao hơn (14-15)
  sẽ thắng tuyệt đối filter `FWP_ACTION_BLOCK` có `weight` thấp hơn (10).
- Dùng `FWPM_SESSION_FLAG_DYNAMIC` giúp Windows BFE tự động dọn sạch toàn bộ filter
  ngay cả khi Agent dừng đột ngột hoặc crash, tránh làm mất DNS vĩnh viễn của máy.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import ipaddress
import logging
import os
import sys
import uuid
from dataclasses import dataclass
from typing import Iterable

log = logging.getLogger("ogk_agent.wfp_guard")

# Hằng số chuẩn từ Windows SDK 10.0.26100.0 (fwptypes.h / fwpmtypes.h / fwpmu.h)
_RPC_C_AUTHN_DEFAULT = 0xFFFFFFFF
_FWPM_SESSION_FLAG_DYNAMIC = 0x00000001

_FWP_UINT8 = 1
_FWP_UINT16 = 2
_FWP_UINT32 = 3
_FWP_BYTE_ARRAY16_TYPE = 11
_FWP_BYTE_BLOB_TYPE = 12

_FWP_MATCH_EQUAL = 0
_FWP_MATCH_FLAGS_ALL_SET = 6

_FWP_ACTION_BLOCK = 0x00001001
_FWP_ACTION_PERMIT = 0x00001002
_FWP_CONDITION_FLAG_IS_LOOPBACK = 0x00000001

_GUID_LAYER_ALE_AUTH_CONNECT_V4 = "c38d57d1-05a7-4c33-904f-7fbceee60e82"
_GUID_LAYER_ALE_AUTH_CONNECT_V6 = "4a72393b-319f-44bc-84c3-ba54dcb3b6b4"
_GUID_COND_IP_REMOTE_ADDRESS = "b235ae9a-1d64-49b8-a44c-5ff3d9095045"
_GUID_COND_IP_REMOTE_PORT = "c35a604d-d22b-4e1a-91b4-68f674ee674b"
_GUID_COND_FLAGS = "632ce23b-5167-435c-86d7-e903684aa80c"
_GUID_COND_ALE_APP_ID = "d78e1e87-8644-4ea5-9437-d809ecefc971"
_GUID_SUBLAYER_OGK = "9a4f8b20-5e1c-4d3b-9e6a-0f1c2d3e4a5b"


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_uint8 * 8),
    ]


def _guid(uuid_str: str) -> _GUID:
    return _GUID.from_buffer_copy(uuid.UUID(uuid_str).bytes_le)


class _FWPM_DISPLAY_DATA0(ctypes.Structure):
    _fields_ = [
        ("name", wt.LPWSTR),
        ("description", wt.LPWSTR),
    ]


class _FWP_BYTE_BLOB(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("data", ctypes.POINTER(ctypes.c_uint8)),
    ]


class _FWP_BYTE_ARRAY16(ctypes.Structure):
    _fields_ = [
        ("byteArray16", ctypes.c_uint8 * 16),
    ]


class _FWP_VALUE0_UNION(ctypes.Union):
    _fields_ = [
        ("uint8", ctypes.c_uint8),
        ("uint16", ctypes.c_uint16),
        ("uint32", ctypes.c_uint32),
        ("uint64", ctypes.POINTER(ctypes.c_uint64)),
        ("byteBlob", ctypes.POINTER(_FWP_BYTE_BLOB)),
        ("unicodeString", wt.LPWSTR),
        ("ptr", ctypes.c_void_p),
    ]


class _FWP_VALUE0(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("val", _FWP_VALUE0_UNION),
    ]


class _FWP_COND_VALUE0_UNION(ctypes.Union):
    _fields_ = [
        ("uint8", ctypes.c_uint8),
        ("uint16", ctypes.c_uint16),
        ("uint32", ctypes.c_uint32),
        ("uint64", ctypes.POINTER(ctypes.c_uint64)),
        ("byteArray16", ctypes.POINTER(_FWP_BYTE_ARRAY16)),
        ("byteBlob", ctypes.POINTER(_FWP_BYTE_BLOB)),
        ("unicodeString", wt.LPWSTR),
        ("ptr", ctypes.c_void_p),
    ]


class _FWP_CONDITION_VALUE0(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("val", _FWP_COND_VALUE0_UNION),
    ]


class _FWPM_SESSION0(ctypes.Structure):
    _fields_ = [
        ("sessionKey", _GUID),
        ("displayData", _FWPM_DISPLAY_DATA0),
        ("flags", ctypes.c_uint32),
        ("txnWaitTimeoutInMSec", ctypes.c_uint32),
        ("processId", wt.DWORD),
        ("sid", ctypes.c_void_p),
        ("username", wt.LPWSTR),
        ("kernelMode", wt.BOOL),
    ]


class _FWPM_SUBLAYER0(ctypes.Structure):
    _fields_ = [
        ("subLayerKey", _GUID),
        ("displayData", _FWPM_DISPLAY_DATA0),
        ("flags", ctypes.c_uint32),
        ("providerKey", ctypes.POINTER(_GUID)),
        ("providerData", _FWP_BYTE_BLOB),
        ("weight", ctypes.c_uint16),
    ]


class _FWPM_ACTION0_UNION(ctypes.Union):
    _fields_ = [
        ("filterType", _GUID),
        ("calloutKey", _GUID),
    ]


class _FWPM_ACTION0(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("val", _FWPM_ACTION0_UNION),
    ]


class _FWPM_FILTER_CONDITION0(ctypes.Structure):
    _fields_ = [
        ("fieldKey", _GUID),
        ("matchType", ctypes.c_uint32),
        ("conditionValue", _FWP_CONDITION_VALUE0),
    ]


class _FWPM_FILTER0_CTX(ctypes.Union):
    _fields_ = [
        ("rawContext", ctypes.c_uint64),
        ("providerContextKey", _GUID),
    ]


class _FWPM_FILTER0(ctypes.Structure):
    _fields_ = [
        ("filterKey", _GUID),
        ("displayData", _FWPM_DISPLAY_DATA0),
        ("flags", ctypes.c_uint32),
        ("providerKey", ctypes.POINTER(_GUID)),
        ("providerData", _FWP_BYTE_BLOB),
        ("layerKey", _GUID),
        ("subLayerKey", _GUID),
        ("weight", _FWP_VALUE0),
        ("numFilterConditions", ctypes.c_uint32),
        ("filterCondition", ctypes.POINTER(_FWPM_FILTER_CONDITION0)),
        ("action", _FWPM_ACTION0),
        ("context", _FWPM_FILTER0_CTX),
        ("reserved", ctypes.POINTER(_GUID)),
        ("filterId", ctypes.c_uint64),
        ("effectiveWeight", _FWP_VALUE0),
    ]


@dataclass(frozen=True)
class WFPFilterSpec:
    """Mô tả 1 rule WFP phục vụ kiểm thử đơn vị và ghi log minh bạch."""

    name: str
    layer: str  # "v4" | "v6"
    action: str  # "permit" | "block"
    weight: int
    conditions: tuple[tuple[str, str], ...]


def resolve_agent_executables(extra_paths: Iterable[str | None] = ()) -> list[str]:
    """Liệt kê đường dẫn file `.exe` thực tế của tiến trình Python đang chạy (bao gồm cả base Python ngoài venv shim)."""
    paths: list[str] = []
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(2048)
            if ctypes.windll.kernel32.GetModuleFileNameW(None, buf, len(buf)):
                paths.append(buf.value)
        except Exception:
            pass
    for p in (getattr(sys, "_base_executable", None), sys.executable, *extra_paths):
        if p:
            paths.append(str(p))

    seen: set[str] = set()
    unique: list[str] = []
    for p in paths:
        norm = os.path.normpath(p)
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            unique.append(norm)
    return unique


def build_dns_guard_specs(
    agent_executables: Iterable[str],
    *,
    include_ipv6: bool = True,
    doh_bootstrap_ips: Iterable[str] = (),
    block_dot_and_doh: bool = True,
) -> list[WFPFilterSpec]:
    """Tạo danh sách filter theo thứ tự trọng số: Permit loopback (15) > Permit Agent port 53 (14) > Block bypass (10)."""
    layers = ("v4", "v6") if include_ipv6 else ("v4",)
    specs: list[WFPFilterSpec] = []

    # Weight 15: Luôn cho phép loopback (127.0.0.1 / ::1) để trình duyệt & stub resolver hỏi LocalDNSProxy
    for lyr in layers:
        specs.append(
            WFPFilterSpec(
                name=f"Permit-Loopback-{lyr.upper()}",
                layer=lyr,
                action="permit",
                weight=15,
                conditions=(("flags", "IS_LOOPBACK"),),
            )
        )

    # Weight 14: Cho phép riêng tiến trình OGK Agent chuyển tiếp truy vấn UDP/TCP port 53 lên upstream DNS
    for exe in agent_executables:
        for lyr in layers:
            specs.append(
                WFPFilterSpec(
                    name=f"Permit-Agent-DNS53-{lyr.upper()}",
                    layer=lyr,
                    action="permit",
                    weight=14,
                    conditions=(("app_id", exe), ("remote_port", "53")),
                )
            )

    # Weight 10: Chặn mọi ứng dụng khác gọi trực tiếp DNS port 53 ra ngoài (chống đổi sang 8.8.8.8)
    for lyr in layers:
        specs.append(
            WFPFilterSpec(
                name=f"Block-Outbound-DNS53-{lyr.upper()}",
                layer=lyr,
                action="block",
                weight=10,
                conditions=(("remote_port", "53"),),
            )
        )

    if block_dot_and_doh:
        # Weight 10: Chặn DNS-over-TLS cổng 853
        for lyr in layers:
            specs.append(
                WFPFilterSpec(
                    name=f"Block-Outbound-DoT853-{lyr.upper()}",
                    layer=lyr,
                    action="block",
                    weight=10,
                    conditions=(("remote_port", "853"),),
                )
            )
        # Weight 10: Chặn IP bootstrap DoH (8.8.8.8, 1.1.1.1...) cổng 443
        for raw_ip in doh_bootstrap_ips:
            try:
                ip_obj = ipaddress.ip_address(raw_ip)
            except ValueError:
                continue
            lyr = "v6" if ip_obj.version == 6 else "v4"
            if lyr not in layers:
                continue
            specs.append(
                WFPFilterSpec(
                    name=f"Block-Outbound-DoH443-{ip_obj}",
                    layer=lyr,
                    action="block",
                    weight=10,
                    conditions=(("remote_addr", str(ip_obj)), ("remote_port", "443")),
                )
            )
    return specs


class WFPFirewallSession:
    """Phiên WFP động (`FWPM_SESSION_FLAG_DYNAMIC`) cài và gỡ filter mức nhân trên Windows."""

    def __init__(self) -> None:
        self._engine: wt.HANDLE | None = None
        self._fwpu: ctypes.WinDLL | None = None
        self._keepalive: list[object] = []
        self._app_blobs: list[ctypes.POINTER(_FWP_BYTE_BLOB)] = []
        self.applied_specs: list[WFPFilterSpec] = []

    def _load_dll(self) -> ctypes.WinDLL:
        if self._fwpu is not None:
            return self._fwpu
        fwpu = ctypes.WinDLL("fwpuclnt")
        fwpu.FwpmEngineOpen0.argtypes = [wt.LPCWSTR, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(_FWPM_SESSION0), ctypes.POINTER(wt.HANDLE)]
        fwpu.FwpmEngineOpen0.restype = wt.DWORD
        fwpu.FwpmEngineClose0.argtypes = [wt.HANDLE]
        fwpu.FwpmEngineClose0.restype = wt.DWORD
        fwpu.FwpmSubLayerAdd0.argtypes = [wt.HANDLE, ctypes.POINTER(_FWPM_SUBLAYER0), ctypes.c_void_p]
        fwpu.FwpmSubLayerAdd0.restype = wt.DWORD
        fwpu.FwpmFilterAdd0.argtypes = [wt.HANDLE, ctypes.POINTER(_FWPM_FILTER0), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
        fwpu.FwpmFilterAdd0.restype = wt.DWORD
        fwpu.FwpmGetAppIdFromFileName0.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.POINTER(_FWP_BYTE_BLOB))]
        fwpu.FwpmGetAppIdFromFileName0.restype = wt.DWORD
        fwpu.FwpmFreeMemory0.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        fwpu.FwpmFreeMemory0.restype = None
        self._fwpu = fwpu
        return fwpu

    def apply(
        self,
        agent_executables: Iterable[str],
        *,
        include_ipv6: bool = True,
        doh_bootstrap_ips: Iterable[str] = (),
        block_dot_and_doh: bool = True,
    ) -> list[WFPFilterSpec]:
        if os.name != "nt":
            raise RuntimeError("WFP chỉ hỗ trợ trên Windows.")
        self.close()
        fwpu = self._load_dll()

        sess = _FWPM_SESSION0()
        sess.sessionKey = _guid(str(uuid.uuid4()))
        sess.displayData = _FWPM_DISPLAY_DATA0("OpenPact DNS Guard", "Dynamic WFP DNS bypass protection")
        sess.flags = _FWPM_SESSION_FLAG_DYNAMIC

        engine = wt.HANDLE()
        rc = fwpu.FwpmEngineOpen0(None, _RPC_C_AUTHN_DEFAULT, None, ctypes.byref(sess), ctypes.byref(engine))
        if rc != 0:
            raise OSError(rc, f"FwpmEngineOpen0 failed with error {rc}")
        self._engine = engine

        try:
            sublayer_key = _guid(_GUID_SUBLAYER_OGK)
            sublayer = _FWPM_SUBLAYER0()
            sublayer.subLayerKey = sublayer_key
            sublayer.displayData = _FWPM_DISPLAY_DATA0("OGKAgent DNS Guard SubLayer", "Permit Agent DNS, block bypass")
            sublayer.weight = 0xFFFF
            rc = fwpu.FwpmSubLayerAdd0(engine, ctypes.byref(sublayer), None)
            if rc != 0:
                raise OSError(rc, f"FwpmSubLayerAdd0 failed with error {rc}")

            # Lấy AppID blob cho mọi binary hợp lệ của tiến trình OGK Agent
            app_blob_map: dict[str, ctypes.POINTER(_FWP_BYTE_BLOB)] = {}
            for exe in agent_executables:
                blob_ptr = ctypes.POINTER(_FWP_BYTE_BLOB)()
                arc = fwpu.FwpmGetAppIdFromFileName0(exe, ctypes.byref(blob_ptr))
                if arc == 0 and blob_ptr:
                    app_blob_map[exe] = blob_ptr
                    self._app_blobs.append(blob_ptr)
                else:
                    log.debug("Bỏ qua đường dẫn app không lấy được AppID (%s, rc=%s)", exe, arc)

            if not app_blob_map:
                raise RuntimeError("Không xác định được AppID của tiến trình OGK Agent; hủy cài bộ lọc WFP để tránh khóa DNS.")

            specs = build_dns_guard_specs(
                list(app_blob_map.keys()),
                include_ipv6=include_ipv6,
                doh_bootstrap_ips=doh_bootstrap_ips,
                block_dot_and_doh=block_dot_and_doh,
            )

            for spec in specs:
                if not spec.conditions:
                    continue
                cond_arr = (_FWPM_FILTER_CONDITION0 * len(spec.conditions))()
                for idx, (kind, val) in enumerate(spec.conditions):
                    cond = cond_arr[idx]
                    cond.matchType = _FWP_MATCH_EQUAL
                    if kind == "flags" and val == "IS_LOOPBACK":
                        cond.fieldKey = _guid(_GUID_COND_FLAGS)
                        cond.matchType = _FWP_MATCH_FLAGS_ALL_SET
                        cond.conditionValue.type = _FWP_UINT32
                        cond.conditionValue.val.uint32 = _FWP_CONDITION_FLAG_IS_LOOPBACK
                    elif kind == "app_id":
                        cond.fieldKey = _guid(_GUID_COND_ALE_APP_ID)
                        cond.conditionValue.type = _FWP_BYTE_BLOB_TYPE
                        cond.conditionValue.val.byteBlob = app_blob_map[val]
                    elif kind == "remote_port":
                        cond.fieldKey = _guid(_GUID_COND_IP_REMOTE_PORT)
                        cond.conditionValue.type = _FWP_UINT16
                        cond.conditionValue.val.uint16 = int(val)
                    elif kind == "remote_addr":
                        cond.fieldKey = _guid(_GUID_COND_IP_REMOTE_ADDRESS)
                        ip_obj = ipaddress.ip_address(val)
                        if ip_obj.version == 4:
                            cond.conditionValue.type = _FWP_UINT32
                            cond.conditionValue.val.uint32 = int(ip_obj)
                        else:
                            arr16 = _FWP_BYTE_ARRAY16()
                            for bi, bval in enumerate(ip_obj.packed):
                                arr16.byteArray16[bi] = bval
                            self._keepalive.append(arr16)
                            cond.conditionValue.type = _FWP_BYTE_ARRAY16_TYPE
                            cond.conditionValue.val.byteArray16 = ctypes.pointer(arr16)

                flt = _FWPM_FILTER0()
                flt.displayData = _FWPM_DISPLAY_DATA0(spec.name, "OGK DNS Guard Filter")
                flt.layerKey = _guid(_GUID_LAYER_ALE_AUTH_CONNECT_V6 if spec.layer == "v6" else _GUID_LAYER_ALE_AUTH_CONNECT_V4)
                flt.subLayerKey = sublayer_key
                flt.weight.type = _FWP_UINT8
                flt.weight.val.uint8 = int(spec.weight)
                flt.numFilterConditions = len(spec.conditions)
                flt.filterCondition = cond_arr
                flt.action.type = _FWP_ACTION_PERMIT if spec.action == "permit" else _FWP_ACTION_BLOCK

                fid = ctypes.c_uint64(0)
                frc = fwpu.FwpmFilterAdd0(engine, ctypes.byref(flt), None, ctypes.byref(fid))
                if frc != 0:
                    raise OSError(frc, f"FwpmFilterAdd0({spec.name}) failed with error {frc}")

            self.applied_specs = list(specs)
            return list(specs)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        fwpu = self._fwpu
        for blob in self._app_blobs:
            if fwpu is not None and blob:
                try:
                    ptr = ctypes.c_void_p(ctypes.cast(blob, ctypes.c_void_p).value)
                    fwpu.FwpmFreeMemory0(ctypes.byref(ptr))
                except Exception:
                    pass
        self._app_blobs.clear()
        self._keepalive.clear()
        if self._engine is not None and fwpu is not None:
            try:
                fwpu.FwpmEngineClose0(self._engine)
            except Exception:
                pass
        self._engine = None
        self.applied_specs.clear()
