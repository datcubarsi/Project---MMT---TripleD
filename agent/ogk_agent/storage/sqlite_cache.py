"""Lớp truy cập SQLite cache cục bộ cho OGK Agent (an toàn đa luồng, chế độ WAL)."""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


@dataclass
class CachedPolicy:
    child_id: str
    version: int
    data: dict[str, Any]
    signature: str
    updated_at: str


@dataclass
class QuotaSnapshot:
    date: str
    used_today_sec: int = 0
    extra_time_sec: int = 0
    category_used_sec: dict[str, int] = field(default_factory=dict)
    locked: bool = False
    lock_reason: str = ""
    manual_lock: bool = False
    warned_levels: list[int] = field(default_factory=list)
    grace_used_sec: int = 0


class SQLiteCache:
    """Quản lý toàn bộ trạng thái bền vững cục bộ của OGK Agent."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            timeout=15.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA foreign_keys=ON;")

            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS policy_cache (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    child_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    data_json TEXT NOT NULL,
                    signature TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS quota_state (
                    date TEXT PRIMARY KEY,
                    used_today_sec INTEGER NOT NULL DEFAULT 0,
                    extra_time_sec INTEGER NOT NULL DEFAULT 0,
                    category_used_json TEXT NOT NULL DEFAULT '{}',
                    locked INTEGER NOT NULL DEFAULT 0,
                    lock_reason TEXT NOT NULL DEFAULT '',
                    manual_lock INTEGER NOT NULL DEFAULT 0,
                    warned_levels_json TEXT NOT NULL DEFAULT '[]',
                    grace_used_sec INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS processed_commands (
                    command_id TEXT PRIMARY KEY,
                    command_type TEXT NOT NULL,
                    processed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS event_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS ix_event_queue_id ON event_queue(id);

                CREATE TABLE IF NOT EXISTS recent_blocks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    reason TEXT NOT NULL
                );
                """
            )
            # Migration an toàn cho DB cục bộ cũ chưa có cột grace_used_sec
            cols = {r["name"] for r in cur.execute("PRAGMA table_info(quota_state)").fetchall()}
            if "grace_used_sec" not in cols:
                cur.execute("ALTER TABLE quota_state ADD COLUMN grace_used_sec INTEGER NOT NULL DEFAULT 0")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------- Key-Value metadata ----------

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv_meta WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv_meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    def get_clock_skew_sec(self) -> int:
        raw = self.get_meta("clock_skew_sec", "0")
        try:
            return int(raw or 0)
        except ValueError:
            return 0

    def set_clock_skew_sec(self, skew_sec: int) -> None:
        self.set_meta("clock_skew_sec", str(int(skew_sec)))

    def get_last_online_at(self) -> datetime | None:
        raw = self.get_meta("last_online_at")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw.rstrip("Z")).replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    def touch_online(self, server_time_iso: str | None = None) -> None:
        self.set_meta("last_online_at", server_time_iso or _utcnow_iso())

    def get_trusted_utc(self) -> datetime | None:
        raw = self.get_meta("last_trusted_utc")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw.rstrip("Z")).replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    def set_trusted_utc(self, dt: datetime) -> None:
        utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        self.set_meta("last_trusted_utc", utc_dt.replace(tzinfo=None).isoformat() + "Z")

    def get_max_seen_date(self) -> str | None:
        return self.get_meta("max_seen_date")

    def set_max_seen_date(self, day_str: str) -> None:
        cur = self.get_max_seen_date()
        if cur is None or day_str > cur:
            self.set_meta("max_seen_date", day_str)

    # ---------- Policy Cache ----------

    def save_policy(self, child_id: str, version: int, data: dict[str, Any], signature: str) -> CachedPolicy:
        now = _utcnow_iso()
        data_json = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO policy_cache(id, child_id, version, data_json, signature, updated_at)
                VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    child_id = excluded.child_id,
                    version = excluded.version,
                    data_json = excluded.data_json,
                    signature = excluded.signature,
                    updated_at = excluded.updated_at
                """,
                (child_id, int(version), data_json, signature, now),
            )
            self._conn.commit()
        return CachedPolicy(child_id=child_id, version=int(version), data=data, signature=signature, updated_at=now)

    def load_policy(self) -> CachedPolicy | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT child_id, version, data_json, signature, updated_at FROM policy_cache WHERE id = 1"
            ).fetchone()
            if row is None:
                return None
            return CachedPolicy(
                child_id=row["child_id"],
                version=int(row["version"]),
                data=json.loads(row["data_json"]),
                signature=row["signature"],
                updated_at=row["updated_at"],
            )

    def clear_policy(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM policy_cache")
            self._conn.commit()

    # ---------- Quota State ----------

    def load_quota(self, day_str: str) -> QuotaSnapshot:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT date, used_today_sec, extra_time_sec, category_used_json,
                       locked, lock_reason, manual_lock, warned_levels_json, grace_used_sec
                FROM quota_state WHERE date = ?
                """,
                (day_str,),
            ).fetchone()
            if row is None:
                return QuotaSnapshot(date=day_str)
            return QuotaSnapshot(
                date=row["date"],
                used_today_sec=int(row["used_today_sec"]),
                extra_time_sec=int(row["extra_time_sec"]),
                category_used_sec={str(k): int(v) for k, v in json.loads(row["category_used_json"]).items()},
                locked=bool(row["locked"]),
                lock_reason=row["lock_reason"] or "",
                manual_lock=bool(row["manual_lock"]),
                warned_levels=[int(x) for x in json.loads(row["warned_levels_json"])],
                grace_used_sec=int(row["grace_used_sec"] or 0),
            )

    def save_quota(self, snap: QuotaSnapshot) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO quota_state(
                    date, used_today_sec, extra_time_sec, category_used_json,
                    locked, lock_reason, manual_lock, warned_levels_json, grace_used_sec
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(date) DO UPDATE SET
                    used_today_sec = excluded.used_today_sec,
                    extra_time_sec = excluded.extra_time_sec,
                    category_used_json = excluded.category_used_json,
                    locked = excluded.locked,
                    lock_reason = excluded.lock_reason,
                    manual_lock = excluded.manual_lock,
                    warned_levels_json = excluded.warned_levels_json,
                    grace_used_sec = excluded.grace_used_sec
                """,
                (
                    snap.date,
                    int(snap.used_today_sec),
                    int(snap.extra_time_sec),
                    json.dumps(snap.category_used_sec),
                    1 if snap.locked else 0,
                    snap.lock_reason,
                    1 if snap.manual_lock else 0,
                    json.dumps(sorted(set(snap.warned_levels))),
                    max(0, int(snap.grace_used_sec)),
                ),
            )
            self._conn.commit()

    # ---------- Processed Commands (Idempotency) ----------

    def is_command_processed(self, command_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM processed_commands WHERE command_id = ?",
                (command_id,),
            ).fetchone()
            return row is not None

    def mark_command_processed(self, command_id: str, command_type: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO processed_commands(command_id, command_type, processed_at)
                VALUES (?, ?, ?)
                """,
                (command_id, command_type, _utcnow_iso()),
            )
            self._conn.commit()

    def prune_processed_commands(self, keep_days: int = 7) -> int:
        cutoff = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=keep_days)).isoformat() + "Z"
        with self._lock:
            cur = self._conn.execute("DELETE FROM processed_commands WHERE processed_at < ?", (cutoff,))
            self._conn.commit()
            return cur.rowcount

    # ---------- Offline Event Queue ----------

    def enqueue_event(self, event_id: str, payload: dict[str, Any], max_queue: int = 10000) -> bool:
        now = _utcnow_iso()
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT OR IGNORE INTO event_queue(event_id, payload_json, created_at) VALUES (?, ?, ?)",
                    (event_id, raw, now),
                )
            except sqlite3.Error:
                return False
            # Giữ kích thước hàng đợi không vượt quá giới hạn (xóa sự kiện cũ nhất nếu offline quá lâu)
            count = self._conn.execute("SELECT COUNT(*) FROM event_queue").fetchone()[0]
            if count > max_queue:
                excess = count - max_queue
                self._conn.execute(
                    "DELETE FROM event_queue WHERE id IN (SELECT id FROM event_queue ORDER BY id ASC LIMIT ?)",
                    (excess,),
                )
            self._conn.commit()
            return True

    def peek_events(self, limit: int = 500) -> list[tuple[int, dict[str, Any]]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, payload_json FROM event_queue ORDER BY id ASC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [(int(r["id"]), json.loads(r["payload_json"])) for r in rows]

    def delete_events(self, row_ids: list[int]) -> int:
        if not row_ids:
            return 0
        with self._lock:
            placeholders = ",".join("?" for _ in row_ids)
            cur = self._conn.execute(f"DELETE FROM event_queue WHERE id IN ({placeholders})", row_ids)
            self._conn.commit()
            return cur.rowcount

    def pending_event_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM event_queue").fetchone()[0])

    def prune_stale_events(self, device_id: str, child_id: str) -> int:
        """Xóa các sự kiện cũ trong hàng đợi không khớp device_id/child_id hiện tại (tránh kẹt lỗi 403 sau khi ghép đôi lại)."""
        stale_ids: list[int] = []
        with self._lock:
            rows = self._conn.execute("SELECT id, payload_json FROM event_queue").fetchall()
            for r in rows:
                try:
                    payload = json.loads(r["payload_json"])
                except Exception:
                    stale_ids.append(int(r["id"]))
                    continue
                if payload.get("device_id") != device_id or payload.get("child_id") != child_id:
                    stale_ids.append(int(r["id"]))
            if not stale_ids:
                return 0
            placeholders = ",".join("?" for _ in stale_ids)
            cur = self._conn.execute(f"DELETE FROM event_queue WHERE id IN ({placeholders})", stale_ids)
            self._conn.commit()
            return int(cur.rowcount)

    # ---------- Recent Blocks (cho màn hình minh bạch NT3/NT5) ----------

    def record_block(self, kind: str, subject: str, reason: str, max_rows: int = 100) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO recent_blocks(ts, kind, subject, reason) VALUES (?, ?, ?, ?)",
                (_utcnow_iso(), kind, subject, reason),
            )
            self._conn.execute(
                "DELETE FROM recent_blocks WHERE id NOT IN (SELECT id FROM recent_blocks ORDER BY id DESC LIMIT ?)",
                (int(max_rows),),
            )
            self._conn.commit()

    def list_recent_blocks(self, limit: int = 30) -> list[dict[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, kind, subject, reason FROM recent_blocks ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]

    def purge_child_activity(self) -> dict[str, int]:
        """Xóa toàn bộ bộ đệm hoạt động của trẻ trên thiết bị ('Xóa toàn bộ dữ liệu của con tôi' — F3)."""
        with self._lock:
            ev_count = self._conn.execute("DELETE FROM event_queue").rowcount
            blk_count = self._conn.execute("DELETE FROM recent_blocks").rowcount
            q_count = self._conn.execute("DELETE FROM quota_state").rowcount
            self._conn.commit()
            return {
                "events": max(0, int(ev_count)),
                "blocks": max(0, int(blk_count)),
                "quota_rows": max(0, int(q_count)),
            }
