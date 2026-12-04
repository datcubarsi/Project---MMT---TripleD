"""
OpenPact — FastAPI + Jinja2 Demo Server (tương thích FastAPI / Starlette 1.0+)
Chạy thử ngay toàn bộ cấu trúc dashboard/templates/ (parent/, child/, auth/) và dashboard/static/.

Cách chạy:
    pip install -r requirements.txt
    uvicorn run_demo:app --reload
Hoặc chạy trực tiếp trong Visual Studio:
    python run_demo.py
Sau đó mở: http://127.0.0.1:8000
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_DIR = BASE_DIR / "dashboard"

app = FastAPI(title="OpenPact Dashboard (Jinja2)")
app.mount("/static", StaticFiles(directory=str(DASHBOARD_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(DASHBOARD_DIR / "templates"))


def render(request: Request, name: str, context: dict[str, Any]) -> HTMLResponse:
    """Wrapper chuẩn Starlette 1.0+: truyền request tách riêng khỏi context."""
    return templates.TemplateResponse(request=request, name=name, context=context)


def redirect_with_error(path: str, message: str) -> RedirectResponse:
    """URL-encode thông báo tiếng Việt để tránh lỗi latin-1 trong HTTP Location header."""
    return RedirectResponse(f"{path}?error={quote(message)}", status_code=303)


# ==============================================================================
# IN-MEMORY DEMO STORE (Thay bằng SQLite repository trong module data/ của bạn)
# ==============================================================================
PRESET_LABELS = {"strict": "Chặt chẽ", "balanced": "Cân bằng", "guided": "Nới dần"}


def fmt_min(m: int) -> str:
    h, r = divmod(max(0, int(m)), 60)
    return f"{h}g {r:02d}p" if h else f"{r}p"


def make_child(
    cid: str,
    name: str,
    age: int,
    device: str,
    color: str,
    pin: str,
    preset: str,
    used: int,
    limit: int,
    online: bool,
) -> dict[str, Any]:
    initials = "".join(w[0].upper() for w in name.split()[-2:]) or "C"
    return {
        "id": cid,
        "name": name,
        "initials": initials,
        "age": age,
        "device_name": device,
        "color": color,
        "pin": pin,
        "preset": preset,
        "online": online,
        "used_today_min": used,
        "daily_limit_min": limit,
        "entertainment_left_min": 20 if preset == "balanced" else (10 if preset == "strict" else 45),
        "entertainment_limit_min": 60 if preset != "strict" else 30,
        "safesearch": True,
        "consent_date": "02/12/2026",
        "active_remote_notice": None,
        "reflection": {
            "mood": "Tập trung tốt",
            "note": "Hôm nay con làm xong bài tập Toán và nghỉ mắt đúng giờ.",
        },
        "schedules": [
            {"label": "Học tập", "window": "Cả ngày · 08:00–21:00", "status": "Đang mở"},
            {"label": "Giải trí", "window": "Tối đa 60 phút / ngày", "status": "Còn 20p"},
            {"label": "Game", "window": "Chỉ T7–CN · 10:00–20:00", "status": "Ngoài giờ"},
        ],
        "apps": [
            {"id": "math", "name": "Phần mềm học Toán", "category": "Học tập", "schedule": "08:00–21:00", "hash_short": "8a91f0c2", "allowed": True},
            {"id": "browser", "name": "Trình duyệt (đã lọc web)", "category": "Trình duyệt", "schedule": "Cả ngày, SafeSearch bật", "hash_short": "4d2e77b1", "allowed": True},
            {"id": "video", "name": "Trình xem video", "category": "Giải trí", "schedule": "Tối đa 60p/ngày", "hash_short": "9f10c4a8", "allowed": True},
            {"id": "puzzle", "name": "Game xếp hình", "category": "Game", "schedule": "Chỉ T7–CN", "hash_short": "3b7c21e0", "allowed": preset != "strict"},
            {"id": "unknown", "name": "App nhắn tin lạ", "category": "Chưa rõ nguồn", "schedule": "Bị chặn (không rõ chữ ký)", "hash_short": "unverified", "allowed": False},
        ],
        "web_filters": [
            {"id": "adult", "name": "Nội dung người lớn", "state": "block"},
            {"id": "gambling", "name": "Cờ bạc & cá cược", "state": "block"},
            {"id": "violence", "name": "Bạo lực cực đoan", "state": "block"},
            {"id": "social", "name": "Mạng xã hội", "state": "limit" if preset != "strict" else "block"},
            {"id": "edu", "name": "Giáo dục & học liệu", "state": "allow"},
        ],
        "weekly_bars": [
            {"day": "T2", "total_label": "1g20", "height_pct": 58, "study_pct": 62, "web_pct": 24, "fun_pct": 14},
            {"day": "T3", "total_label": "1g10", "height_pct": 50, "study_pct": 65, "web_pct": 22, "fun_pct": 13},
            {"day": "T4", "total_label": "1g45", "height_pct": 74, "study_pct": 55, "web_pct": 25, "fun_pct": 20},
            {"day": "T5", "total_label": "1g05", "height_pct": 46, "study_pct": 70, "web_pct": 20, "fun_pct": 10},
            {"day": "T6", "total_label": "1g35", "height_pct": 68, "study_pct": 56, "web_pct": 24, "fun_pct": 20},
            {"day": "T7", "total_label": "2g05", "height_pct": 90, "study_pct": 45, "web_pct": 25, "fun_pct": 30},
            {"day": "CN", "total_label": "1g50", "height_pct": 80, "study_pct": 50, "web_pct": 22, "fun_pct": 28},
        ],
        "top_apps": [
            {"name": "Phần mềm học Toán", "category": "Học tập", "duration": "4g 20p"},
            {"name": "Trình duyệt (học tập)", "category": "Trình duyệt", "duration": "3g 05p"},
            {"name": "Trình xem video", "category": "Giải trí", "duration": "2g 40p"},
            {"name": "Game xếp hình", "category": "Game", "duration": "1g 10p"},
        ],
        "category_split": [
            {"label": "Học tập", "pct": 58, "color_class": "bg-emerald-500"},
            {"label": "Trình duyệt", "pct": 22, "color_class": "bg-indigo-500"},
            {"label": "Giải trí", "pct": 14, "color_class": "bg-amber-400"},
            {"label": "Game", "pct": 6, "color_class": "bg-rose-400"},
        ],
    }


FAMILY: dict[str, Any] = {
    "parent_name": "Gia đình Anh Minh",
    "email": "parent@openpact.app",
    "pairing_code": "OP-8492",
    "children": [
        make_child("khoi", "Minh Khôi", 11, "PC Phòng học", "#4f46e5", "1234", "balanced", 105, 120, True),
        make_child("han", "Gia Hân", 8, "iPad Học Tập", "#059669", "2468", "strict", 50, 75, True),
        make_child("bao", "Quốc Bảo", 14, "Laptop Cá Nhân", "#0284c7", "5678", "guided", 130, 180, False),
    ],
}

REQUESTS: list[dict[str, Any]] = [
    {
        "id": "req-1",
        "child_id": "khoi",
        "title": "Xin thêm 20 phút",
        "reason": "Con cần hoàn thành bài thuyết trình nhóm môn Khoa học.",
        "status": "pending",
        "parent_note": "",
        "created_at": "10 phút trước",
    },
    {
        "id": "req-2",
        "child_id": "han",
        "title": "Xin mở Game xếp hình",
        "reason": "Con đã làm xong bài tập Tiếng Việt rồi ạ.",
        "status": "pending",
        "parent_note": "",
        "created_at": "25 phút trước",
    },
    {
        "id": "req-3",
        "child_id": "khoi",
        "title": "Xin mở trang web học tập",
        "reason": "Tìm hình ảnh Hệ Mặt Trời cho bài tập.",
        "status": "approved",
        "parent_note": "Bố đã duyệt, học xong nhớ nghỉ mắt nhé!",
        "created_at": "Hôm qua",
    },
]

CSRF_SECRET = secrets.token_hex(16)


def enrich_family():
    """Tính sẵn các chuỗi hiển thị và đếm yêu cầu chờ cho Jinja2."""
    total_pending = 0
    pending_list = []
    for c in FAMILY["children"]:
        c["used_today_str"] = fmt_min(c["used_today_min"])
        c["daily_limit_str"] = fmt_min(c["daily_limit_min"])
        c["preset_label"] = PRESET_LABELS.get(c["preset"], "Cân bằng")
        c_reqs = [r for r in REQUESTS if r["child_id"] == c["id"]]
        c["requests"] = c_reqs
        c["pending_count"] = sum(1 for r in c_reqs if r["status"] == "pending")
        total_pending += c["pending_count"]
        for r in c_reqs:
            if r["status"] == "pending":
                pending_list.append({
                    **r,
                    "child_name": c["name"],
                    "child_initials": c["initials"],
                    "child_color": c["color"],
                })
    return FAMILY, total_pending, pending_list


def get_child_by_id(child_id: Optional[str], fallback_first: bool = False):
    if child_id:
        for c in FAMILY["children"]:
            if c["id"] == child_id:
                return c
    if fallback_first and FAMILY["children"]:
        return FAMILY["children"][0]
    return None


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)


# ==============================================================================
# AUTH ROUTES
# ==============================================================================
@app.get("/", response_class=HTMLResponse)
@app.get("/auth/login", response_class=HTMLResponse)
async def login_page(request: Request, error: Optional[str] = None):
    return render(
        request,
        "auth/login.html",
        {
            "csrf_token": CSRF_SECRET,
            "demo_family_code": FAMILY["pairing_code"],
            "error": error,
        },
    )


@app.post("/auth/login/parent")
async def login_parent(email: str = Form(...), password: str = Form(...)):
    resp = RedirectResponse("/parent/overview", status_code=303)
    resp.set_cookie("openpact_role", "parent", httponly=True)
    return resp


@app.post("/auth/login/child")
async def login_child(pairing_code: str = Form(...), pin: str = Form(...)):
    if pairing_code.strip().upper() != FAMILY["pairing_code"]:
        return redirect_with_error("/auth/login", "Mã ghép nối không đúng")
    for c in FAMILY["children"]:
        if c["pin"] == pin.strip():
            resp = RedirectResponse("/child/focus", status_code=303)
            resp.set_cookie("openpact_role", "child", httponly=True)
            resp.set_cookie("openpact_child_id", c["id"], httponly=True)
            return resp
    return redirect_with_error("/auth/login", "Mã PIN không khớp với hồ sơ con nào")


@app.post("/auth/register")
async def register_family(
    parent_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    child_name: str = Form(...),
    child_age: int = Form(...),
):
    FAMILY["parent_name"] = parent_name.strip()
    FAMILY["email"] = email.strip()
    FAMILY["pairing_code"] = f"OP-{secrets.randbelow(9000) + 1000}"
    preset = "strict" if child_age <= 8 else ("balanced" if child_age <= 11 else "guided")
    cid = f"child-{secrets.token_hex(3)}"
    pin = str(secrets.randbelow(9000) + 1000)
    FAMILY["children"].insert(
        0,
        make_child(cid, child_name.strip(), child_age, "Máy của con", "#4f46e5", pin, preset, 15, 120, True),
    )
    resp = RedirectResponse(f"/parent/overview?child_id={cid}", status_code=303)
    resp.set_cookie("openpact_role", "parent", httponly=True)
    return resp


@app.get("/auth/demo/parent")
async def demo_parent():
    resp = RedirectResponse("/parent/overview", status_code=303)
    resp.set_cookie("openpact_role", "parent", httponly=True)
    return resp


@app.get("/auth/demo/child/{child_id}")
async def demo_child(child_id: str):
    c = get_child_by_id(child_id, fallback_first=True)
    resp = RedirectResponse("/child/focus", status_code=303)
    resp.set_cookie("openpact_role", "child", httponly=True)
    if c:
        resp.set_cookie("openpact_child_id", c["id"], httponly=True)
    return resp


@app.get("/auth/logout")
async def logout():
    resp = RedirectResponse("/auth/login", status_code=303)
    resp.delete_cookie("openpact_role")
    resp.delete_cookie("openpact_child_id")
    return resp


# ==============================================================================
# PARENT ROUTES (Jinja2: templates/parent/*)
# ==============================================================================
@app.get("/parent/overview", response_class=HTMLResponse)
async def parent_overview(request: Request, child_id: Optional[str] = None):
    family, total_pending, pending_list = enrich_family()
    selected = get_child_by_id(child_id, fallback_first=False)
    return render(
        request,
        "parent/overview.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "selected_child": selected,
            "active_tab": "overview",
            "total_pending_requests": total_pending,
            "pending_requests": pending_list,
        },
    )


@app.get("/parent/rules", response_class=HTMLResponse)
async def parent_rules(request: Request, child_id: Optional[str] = None):
    family, total_pending, _ = enrich_family()
    selected = get_child_by_id(child_id, fallback_first=True)
    return render(
        request,
        "parent/rules.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "selected_child": selected,
            "active_tab": "rules",
            "total_pending_requests": total_pending,
        },
    )


@app.get("/parent/reports", response_class=HTMLResponse)
async def parent_reports(request: Request, child_id: Optional[str] = None):
    family, total_pending, _ = enrich_family()
    selected = get_child_by_id(child_id, fallback_first=True)
    return render(
        request,
        "parent/reports.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "selected_child": selected,
            "active_tab": "reports",
            "total_pending_requests": total_pending,
        },
    )


@app.get("/parent/pact", response_class=HTMLResponse)
async def parent_pact(request: Request, child_id: Optional[str] = None):
    family, total_pending, _ = enrich_family()
    selected = get_child_by_id(child_id, fallback_first=True)
    return render(
        request,
        "parent/pact.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "selected_child": selected,
            "active_tab": "pact",
            "total_pending_requests": total_pending,
        },
    )


@app.post("/parent/children/add")
async def add_child(
    name: str = Form(...),
    age: int = Form(...),
    device_name: str = Form(...),
    color: str = Form("#4f46e5"),
):
    preset = "strict" if age <= 8 else ("balanced" if age <= 11 else "guided")
    limit = 75 if preset == "strict" else (120 if preset == "balanced" else 180)
    cid = f"child-{secrets.token_hex(3)}"
    pin = str(secrets.randbelow(9000) + 1000)
    FAMILY["children"].append(
        make_child(cid, name.strip(), age, device_name.strip(), color, pin, preset, 0, limit, True)
    )
    return RedirectResponse(f"/parent/overview?child_id={cid}", status_code=303)


# ==============================================================================
# CHILD ROUTES (Jinja2: templates/child/*)
# ==============================================================================
def get_active_child(request: Request):
    cid = request.cookies.get("openpact_child_id", "khoi")
    return get_child_by_id(cid, fallback_first=True)


@app.get("/child/focus", response_class=HTMLResponse)
async def child_focus(request: Request):
    family, total_pending, _ = enrich_family()
    child = get_active_child(request)
    return render(
        request,
        "child/focus.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "current_child": child,
            "active_tab": "focus",
            "total_pending_requests": total_pending,
        },
    )


@app.get("/child/requests", response_class=HTMLResponse)
async def child_requests(request: Request):
    family, total_pending, _ = enrich_family()
    child = get_active_child(request)
    return render(
        request,
        "child/requests.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "current_child": child,
            "active_tab": "requests",
            "total_pending_requests": total_pending,
        },
    )


@app.post("/child/requests/create")
async def child_create_request(request: Request, title: str = Form(...), reason: str = Form(...)):
    child = get_active_child(request)
    REQUESTS.insert(
        0,
        {
            "id": f"req-{secrets.token_hex(3)}",
            "child_id": child["id"],
            "title": title.strip(),
            "reason": reason.strip(),
            "status": "pending",
            "parent_note": "",
            "created_at": "Vừa xong",
        },
    )
    return RedirectResponse("/child/requests", status_code=303)


@app.get("/child/journal", response_class=HTMLResponse)
async def child_journal(request: Request):
    family, total_pending, _ = enrich_family()
    child = get_active_child(request)
    return render(
        request,
        "child/journal.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "current_child": child,
            "active_tab": "journal",
            "total_pending_requests": total_pending,
        },
    )


@app.post("/child/reflection")
async def child_save_reflection(request: Request, mood: str = Form(...), note: str = Form(...)):
    child = get_active_child(request)
    child["reflection"] = {"mood": mood.strip(), "note": note.strip()}
    return RedirectResponse("/child/journal", status_code=303)


@app.get("/child/transparency", response_class=HTMLResponse)
async def child_transparency(request: Request):
    family, total_pending, _ = enrich_family()
    child = get_active_child(request)
    return render(
        request,
        "child/transparency.html",
        {
            "csrf_token": CSRF_SECRET,
            "family": family,
            "current_child": child,
            "active_tab": "transparency",
            "total_pending_requests": total_pending,
        },
    )


# ==============================================================================
# JSON APIs (Interactive toggles, filters, budget, remote commands, decisions)
# ==============================================================================
@app.post("/api/parent/children/{child_id}/apps/{app_id}/toggle")
async def api_toggle_app(child_id: str, app_id: str, payload: dict):
    c = get_child_by_id(child_id)
    if not c:
        raise HTTPException(404, "Không tìm thấy hồ sơ con")
    for a in c["apps"]:
        if a["id"] == app_id:
            a["allowed"] = bool(payload.get("allowed"))
            return {"ok": True, "app_name": a["name"], "allowed": a["allowed"]}
    raise HTTPException(404, "Không tìm thấy ứng dụng")


@app.post("/api/parent/children/{child_id}/filters/{cat_id}")
async def api_web_filter(child_id: str, cat_id: str, payload: dict):
    c = get_child_by_id(child_id)
    if not c:
        raise HTTPException(404, "Không tìm thấy hồ sơ con")
    state = payload.get("state")
    if state not in ("block", "limit", "allow"):
        raise HTTPException(400, "Trạng thái không hợp lệ")
    for f in c["web_filters"]:
        if f["id"] == cat_id:
            f["state"] = state
            return {"ok": True}
    raise HTTPException(404, "Không tìm thấy danh mục")


@app.post("/api/parent/children/{child_id}/safesearch")
async def api_safesearch(child_id: str, payload: dict):
    c = get_child_by_id(child_id)
    if not c:
        raise HTTPException(404, "Không tìm thấy hồ sơ con")
    c["safesearch"] = bool(payload.get("enabled"))
    return {"ok": True}


@app.post("/api/parent/children/{child_id}/budget")
async def api_budget(child_id: str, payload: dict):
    c = get_child_by_id(child_id)
    if not c:
        raise HTTPException(404, "Không tìm thấy hồ sơ con")
    mins = int(payload.get("daily_limit_minutes", 120))
    c["daily_limit_min"] = max(30, min(360, mins))
    return {"ok": True}


@app.post("/api/parent/children/{child_id}/remote")
async def api_remote(child_id: str, payload: dict):
    c = get_child_by_id(child_id)
    if not c:
        raise HTTPException(404, "Không tìm thấy hồ sơ con")
    cmd = payload.get("command")
    notices = {
        "break_15": "Bố/Mẹ gửi lời nhắc: Nghỉ mắt thư giãn 15 phút nhé!",
        "pause_limit": "Bố/Mẹ đã tạm dừng giới hạn thời gian hôm nay cho con.",
        "lock_now": "Bố/Mẹ đã gửi lệnh khóa máy sau 60 giây — hãy lưu bài đang làm nhé!",
        "clear": None,
    }
    c["active_remote_notice"] = notices.get(cmd)
    return {"ok": True}


@app.post("/api/parent/requests/{req_id}/decide")
async def api_decide_request(req_id: str, payload: dict):
    decision = payload.get("decision")
    note = str(payload.get("parent_note", "")).strip()
    for r in REQUESTS:
        if r["id"] == req_id:
            r["status"] = "approved" if decision == "approved" else "rejected"
            r["parent_note"] = note
            if r["status"] == "approved":
                c = get_child_by_id(r["child_id"])
                if c and "phút" in r["title"]:
                    c["daily_limit_min"] += 20
            return {"ok": True}
    raise HTTPException(404, "Không tìm thấy yêu cầu")


@app.post("/api/parent/children/{child_id}/preset")
async def api_preset(child_id: str, payload: dict):
    c = get_child_by_id(child_id)
    if not c:
        raise HTTPException(404, "Không tìm thấy hồ sơ con")
    preset = payload.get("preset")
    if preset not in PRESET_LABELS:
        raise HTTPException(400, "Gói không hợp lệ")
    c["preset"] = preset
    c["daily_limit_min"] = 75 if preset == "strict" else (120 if preset == "balanced" else 180)
    return {"ok": True}


@app.post("/api/parent/children/{child_id}/delete")
async def api_delete_child(child_id: str):
    if len(FAMILY["children"]) <= 1:
        raise HTTPException(400, "Cần giữ lại ít nhất 1 hồ sơ con")
    FAMILY["children"] = [c for c in FAMILY["children"] if c["id"] != child_id]
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("run_demo:app", host="127.0.0.1", port=8000, reload=True)
