
from pathlib import Path

from fastapi import FastAPI, Request, Depends
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.api import auth
from app.db import Base, engine

# Import models để SQLAlchemy nhận diện và tạo các bảng
import app.models.audit
import app.models.child
import app.models.command
import app.models.device
import app.models.event
import app.models.policy
import app.models.user

from app.security.deps import require_role


# =====================================================
# 1. CONFIGURATION
# =====================================================

# Cấu trúc thư mục:
#
# Project/
# ├── dashboard/
# │   ├── static/
# │   └── templates/
# │
# └── server/
#     └── app/
#         └── main.py

PROJECT_DIR = Path(__file__).resolve().parents[2]

DASHBOARD_DIR = PROJECT_DIR / "dashboard"
TEMPLATE_DIR = DASHBOARD_DIR / "templates"
STATIC_DIR = DASHBOARD_DIR / "static"


# =====================================================
# 2. DATABASE
# =====================================================

Base.metadata.create_all(bind=engine)


# =====================================================
# 3. CREATE FASTAPI APP
# =====================================================

app = FastAPI(
    title="OGK-Server", 
    description="Backend API for OpenPact",
    version="1.0.0"
)


# =====================================================
# 4. CONNECT FRONTEND STATIC FILES
# =====================================================

templates = Jinja2Templates(
    directory=str(TEMPLATE_DIR)
)

app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR),
                check_dir=True),
    name="static"
)


# =====================================================
# 5. CONNECT AUTH API
# =====================================================

app.include_router(auth.router)


# =====================================================
# 6. COMMON TEMPLATE CONTEXT
# =====================================================

def get_common_context(
    request: Request,
    role: str,
    active_tab: str
):
    return {
        "request": request,
        "role": role,
        "active_tab": active_tab,

        # Dữ liệu giao diện mặc định
        "family": {},
        "selected_child": {},
        "current_child": {},
        "children": [],

        "pending_requests": [],
        "total_pending_requests": 0,

        "notifications": [],
    }


# =====================================================
# 7. HOME AND LOGIN PAGE
# =====================================================

@app.get("/", include_in_schema=False)
async def home():
    return RedirectResponse(url="/login")


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(
        "auth/login.html",
        {
            "request": request
        }
    )


# =====================================================
# 8. PARENT PAGES
# =====================================================

@app.get(
    "/parent/overview",
    response_class=HTMLResponse
)
async def parent_overview(
    request: Request,
    user=Depends(require_role("parent"))
):
    context = get_common_context(
        request,
        role="parent",
        active_tab="overview"
    )

    return templates.TemplateResponse(
        "parent/overview.html",
        context
    )


@app.get(
    "/parent/pact",
    response_class=HTMLResponse
)
async def parent_pact(
    request: Request,
    user=Depends(require_role("parent"))
):
    context = get_common_context(
        request,
        role="parent",
        active_tab="pact"
    )

    return templates.TemplateResponse(
        "parent/pact.html",
        context
    )


@app.get(
    "/parent/reports",
    response_class=HTMLResponse
)
async def parent_reports(
    request: Request,
    user=Depends(require_role("parent"))
):
    context = get_common_context(
        request,
        role="parent",
        active_tab="reports"
    )

    return templates.TemplateResponse(
        "parent/reports.html",
        context
    )


@app.get(
    "/parent/rules",
    response_class=HTMLResponse
)
async def parent_rules(
    request: Request,
    user=Depends(require_role("parent"))
):
    context = get_common_context(
        request,
        role="parent",
        active_tab="rules"
    )

    return templates.TemplateResponse(
        "parent/rules.html",
        context
    )


# =====================================================
# 9. CHILD PAGES
# =====================================================

# Tạm thời chỉ phục vụ giao diện.
# Chưa có API xác thực tài khoản trẻ nên chưa bảo vệ
# các route này bằng role child.

@app.get(
    "/child/focus",
    response_class=HTMLResponse
)
async def child_focus(request: Request):
    context = get_common_context(
        request,
        role="child",
        active_tab="focus"
    )

    return templates.TemplateResponse(
        "child/focus.html",
        context
    )


@app.get(
    "/child/journal",
    response_class=HTMLResponse
)
async def child_journal(request: Request):
    context = get_common_context(
        request,
        role="child",
        active_tab="journal"
    )

    return templates.TemplateResponse(
        "child/journal.html",
        context
    )


@app.get(
    "/child/requests",
    response_class=HTMLResponse
)
async def child_requests(request: Request):
    context = get_common_context(
        request,
        role="child",
        active_tab="requests"
    )

    return templates.TemplateResponse(
        "child/requests.html",
        context
    )


@app.get(
    "/child/transparency",
    response_class=HTMLResponse
)
async def child_transparency(request: Request):
    context = get_common_context(
        request,
        role="child",
        active_tab="transparency"
    )

    return templates.TemplateResponse(
        "child/transparency.html",
        context
    )


# =====================================================
# 10. HEALTH CHECK
# =====================================================

@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "message": "OGK Server is running"
    }
