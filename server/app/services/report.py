"""Tổng hợp báo cáo cho phụ huynh và trẻ (cùng một bộ số liệu, NT5), xuất CSV/PDF.

Quy ước: ngày tính theo UTC. Thời lượng dùng ứng dụng = tổng duration_sec của sự kiện app_stop;
top tên miền = số lượt truy vấn domain_query; lượt chặn = blocked_app + blocked_domain.
"""
import csv
import io
import os
import unicodedata
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.child import Child
from app.models.command import ChildRequest
from app.models.event import Event

BLOCK_TYPES = ("blocked_app", "blocked_domain")


def date_range(range_: str, end: date) -> tuple[date, date]:
    return (end, end) if range_ == "day" else (end - timedelta(days=6), end)


def build_summary(db: Session, child: Child, start: date, end: date) -> dict:
    lo = datetime.combine(start, datetime.min.time())
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time())
    in_range = (Event.child_id == child.id, Event.ts >= lo, Event.ts < hi)

    day_col = func.date(Event.ts)
    per_day = {
        str(d): int(s or 0)
        for d, s in db.execute(
            select(day_col, func.sum(Event.duration_sec)).where(*in_range, Event.type == "app_stop").group_by(day_col)
        )
    }
    daily, cur = [], start
    while cur <= end:
        sec = per_day.get(cur.isoformat(), 0)
        daily.append({"date": cur.isoformat(), "seconds": sec, "minutes": round(sec / 60, 1)})
        cur += timedelta(days=1)

    total = func.sum(Event.duration_sec)
    top_apps = [
        {"name": n, "seconds": int(s or 0), "minutes": round((s or 0) / 60, 1)}
        for n, s in db.execute(
            select(Event.subject, total).where(*in_range, Event.type == "app_stop")
            .group_by(Event.subject).order_by(desc(total)).limit(10)
        )
    ]
    queries = func.count(Event.id)
    top_domains = [
        {"name": n, "queries": int(c)}
        for n, c in db.execute(
            select(Event.subject, queries).where(*in_range, Event.type == "domain_query")
            .group_by(Event.subject).order_by(desc(queries)).limit(10)
        )
    ]
    blocks = {t: int(c) for t, c in db.execute(
        select(Event.type, queries).where(*in_range, Event.type.in_(BLOCK_TYPES)).group_by(Event.type))}

    reqs = db.scalars(
        select(ChildRequest).where(
            ChildRequest.child_id == child.id, ChildRequest.created_at >= lo, ChildRequest.created_at < hi
        ).order_by(desc(ChildRequest.created_at)).limit(50)
    ).all()

    return {
        "child": {"id": child.id, "display_name": child.display_name},
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "daily": daily,
        "total_minutes": round(sum(d["seconds"] for d in daily) / 60, 1),
        "top_apps": top_apps,
        "top_domains": top_domains,
        "blocks": {"total": sum(blocks.values()), "apps": blocks.get("blocked_app", 0),
                   "domains": blocks.get("blocked_domain", 0)},
        "requests": [
            {"id": r.id, "type": r.type, "subject": r.subject, "minutes": r.minutes, "status": r.status,
             "created_at": r.created_at.isoformat() + "Z"}
            for r in reqs
        ],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------- CSV ----------

def _safe(cell) -> str:
    """Chống CSV injection: subject đến từ máy trẻ nên không được tin."""
    s = str(cell)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def render_csv(summary: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "key", "value"])
    w.writerow(["range", summary["range"]["start"], summary["range"]["end"]])
    for d in summary["daily"]:
        w.writerow(["daily_minutes", d["date"], d["minutes"]])
    for a in summary["top_apps"]:
        w.writerow(["top_app_minutes", _safe(a["name"]), a["minutes"]])
    for d in summary["top_domains"]:
        w.writerow(["top_domain_queries", _safe(d["name"]), d["queries"]])
    w.writerow(["blocks", "apps", summary["blocks"]["apps"]])
    w.writerow(["blocks", "domains", summary["blocks"]["domains"]])
    for r in summary["requests"]:
        w.writerow(["request", f'{r["type"]}:{_safe(r["subject"] or "")}', r["status"]])
    return buf.getvalue()


# ---------- PDF ----------

_FONT_CANDIDATES = (
    os.getenv("OGK_PDF_FONT", ""),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)


def _ascii(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def render_pdf(summary: dict) -> bytes:
    """Cần `pip install reportlab`. Phông Helvetica mặc định không có dấu tiếng Việt nên ưu tiên phông TTF
    (DejaVu/Arial hoặc đường dẫn trong OGK_PDF_FONT); không có thì bỏ dấu."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    font, accent_ok = "Helvetica", False
    for path in _FONT_CANDIDATES:
        if path and os.path.isfile(path):
            try:
                pdfmetrics.registerFont(TTFont("OGKFont", path))
                font, accent_ok = "OGKFont", True
                break
            except Exception:
                continue
    t = (lambda s: s) if accent_ok else _ascii

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = [800.0]

    def line(text: str, size: int = 10, gap: int = 15) -> None:
        if y[0] < 60:
            c.showPage()
            y[0] = 800.0
        c.setFont(font, size)
        c.drawString(50, y[0], t(text)[:100])
        y[0] -= gap

    line(f"Bao cao hoat dong - {summary['child']['display_name']}" if not accent_ok
         else f"Báo cáo hoạt động - {summary['child']['display_name']}", 16, 24)
    line(f"Từ {summary['range']['start']} đến {summary['range']['end']}  |  Tổng: {summary['total_minutes']} phút", 11, 22)
    line("Thời lượng theo ngày", 12, 18)
    for d in summary["daily"]:
        line(f"  {d['date']}: {d['minutes']} phút")
    line("Top ứng dụng", 12, 18)
    for a in summary["top_apps"]:
        line(f"  {a['name']}: {a['minutes']} phút")
    line("Top tên miền (số lượt truy vấn)", 12, 18)
    for d in summary["top_domains"]:
        line(f"  {d['name']}: {d['queries']}")
    b = summary["blocks"]
    line(f"Số lần bị chặn: {b['total']} (ứng dụng {b['apps']}, tên miền {b['domains']})", 12, 18)
    line("Yêu cầu của trẻ", 12, 18)
    for r in summary["requests"]:
        line(f"  {r['created_at'][:16]}  {r['type']}  {r['subject'] or ''}  -> {r['status']}")
    c.save()
    return buf.getvalue()
