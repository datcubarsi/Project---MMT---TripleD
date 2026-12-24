"""Báo cáo: phụ huynh và trẻ xem CÙNG một bộ số liệu (NT5). Xuất CSV/PDF. Xóa toàn bộ dữ liệu của một trẻ."""
from datetime import date as date_type
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.models.device import Device
from app.models.user import User
from app.security.deps import client_ip, require_csrf, require_role
from app.security.ownership import child_for_parent, child_for_reader
from app.services import report as report_svc
from app.services.audit import write_audit
from app.services.Retention_job import delete_child_data
from app.services.ws_manager import push_from_sync

from sqlalchemy import select

router = APIRouter(prefix="/reports", tags=["reports"])


def _summary(db: Session, user: User, child_id: str, range_: str, on: date_type | None):
    child = child_for_reader(db, user, child_id)  # lọc quyền sở hữu ở tầng truy vấn
    end = on or utcnow().date()
    start, end = report_svc.date_range(range_, end)
    return child, report_svc.build_summary(db, child, start, end)


@router.get("/children/{child_id}/summary")
def summary(child_id: str, range_: Literal["day", "week"] = Query("week", alias="range"),
            on: date_type | None = Query(None, alias="date"),
            user: User = Depends(require_role("parent", "child-view")), db: Session = Depends(get_db)):
    return _summary(db, user, child_id, range_, on)[1]


@router.get("/children/{child_id}/export.csv")
def export_csv(child_id: str, request: Request, on: date_type | None = Query(None, alias="date"),
               user: User = Depends(require_role("parent", "child-view")), db: Session = Depends(get_db)):
    child, data = _summary(db, user, child_id, "week", on)
    write_audit(db, action="report.export", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}",
                new={"format": "csv"})
    db.commit()
    name = f"ogk-{child.id[:8]}-{data['range']['end']}.csv"
    return Response(report_svc.render_csv(data), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/children/{child_id}/export.pdf")
def export_pdf(child_id: str, request: Request, on: date_type | None = Query(None, alias="date"),
               user: User = Depends(require_role("parent", "child-view")), db: Session = Depends(get_db)):
    child, data = _summary(db, user, child_id, "week", on)
    try:
        pdf = report_svc.render_pdf(data)
    except ImportError:
        raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, "Chưa cài reportlab (pip install reportlab).")
    write_audit(db, action="report.export", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}",
                new={"format": "pdf"})
    db.commit()
    name = f"ogk-{child.id[:8]}-{data['range']['end']}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.delete("/children/{child_id}/data", dependencies=[Depends(require_csrf)])
def delete_all_data(child_id: str, request: Request, user: User = Depends(require_role("parent")),
                    db: Session = Depends(get_db)):
    """'Xóa toàn bộ dữ liệu của con tôi'. Server xóa ngay; đồng thời đẩy lệnh purge_cache để agent xóa bộ đệm cục bộ."""
    child = child_for_parent(db, user, child_id)
    now = utcnow()
    counts = delete_child_data(db, child.id)
    child.data_purged_at = now
    write_audit(db, action="data.delete_all", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}",
                new=counts)
    device_ids = db.scalars(select(Device.id).where(Device.child_id == child.id, Device.status == "active")).all()
    db.commit()
    purged_iso = now.isoformat() + "Z"
    notified = sum(push_from_sync(i, {"type": "purge_cache", "purged_at": purged_iso}) for i in device_ids)
    return {"deleted": counts, "devices_notified": notified, "devices_total": len(device_ids), "purged_at": purged_iso}
