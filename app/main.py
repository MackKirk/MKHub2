import os
import re
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, FileResponse, JSONResponse
from fastapi.exceptions import HTTPException as FastAPIHTTPException, RequestValidationError
from prometheus_fastapi_instrumentator import Instrumentator
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from .config import settings

# GET /files/{uuid} and GET /files/local-inline/… are embedded in LMS iframes / viewers.
_INLINE_FILE_GET_RE = re.compile(
    r"^/files/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _inline_file_response_allows_embedding(request: Request) -> bool:
    if request.method != "GET":
        return False
    path = request.url.path
    if path.startswith("/files/local-inline/"):
        return True
    return _INLINE_FILE_GET_RE.match(path) is not None
from .db import Base, engine, SessionLocal
from sqlalchemy import inspect, text
from .logging import setup_logging, RequestIdMiddleware
from .auth.router import router as auth_router
from .routes.files import router as files_router
from .routes.projects import router as projects_router
from .routes.clients import router as clients_router
from .routes.portal_hub_auth import router as portal_hub_auth_router
from .routes.portal_hub import router as portal_hub_router
from .routes.portal_hub_staff import router as portal_hub_staff_router, share_router as portal_hub_share_router
from .routes.public_metals import router as public_metals_router
from .routes.portal_metals import router as portal_metals_router
from .routes.metals_website import router as metals_website_router
from .routes.metals_catalog import router as metals_catalog_router
from .routes.metals_catalog_libraries import router as metals_catalog_libraries_router
from .routes.employees import router as employees_router
from .routes.calendar import router as calendar_router
from .routes.settings import router as settings_router
from .routes.inventory import router as inventory_router
from .routes.integrations import router as integrations_router
from .routes.vericlock_import import router as vericlock_import_router
from .routes.proposals import router as proposals_router
from .routes.quotes import router as quotes_router
from .routes.users import router as users_router
from .routes.estimate import router as estimate_router
from .routes.reviews import router as reviews_router
from .routes.chat import router as chat_router, ws_router as chat_ws_router
from .routes.notifications import router as notifications_router
from .routes.company_files import router as company_files_router
from .routes.document_creator import router as document_creator_router
from .routes.document_signature_templates import router as document_signature_templates_router
from .routes.document_signature_requests import (
    me_router as document_signature_requests_me_router,
    router as document_signature_requests_router,
)
from .routes.signature_compliance import router as signature_compliance_router
from .routes.signature_admin import router as signature_admin_router
from .auth.hub_access import require_hub_access
from fastapi import Depends
from .routes.orders import router as orders_router
from .routes.task_requests import router as task_requests_router
from .routes.tasks_v2 import router as tasks_router
from .routes.community import router as community_router
from .routes.employee_management import router as employee_management_router
from .routes.permissions import router as permissions_router
from .routes.fleet import router as fleet_router
from .routes.company_credit_cards import router as company_credit_cards_router
from .routes.fuel_cards import router as fuel_cards_router
from .routes.safety import router as safety_router
from .routes.form_templates import router as form_templates_router
from .routes.form_custom_lists import router as form_custom_lists_router
from .routes.fieldwork import router as fieldwork_router
from .routes.work_phases import router as work_phases_router
from .routes.project_workflow import router as project_workflow_router
from .routes.training import router as training_router
from .routes.tutorials import router as tutorials_router
from .routes.bug_report import router as bug_report_router
from .routes.search import router as search_router
from .routes.admin_system import router as admin_system_router
from .routes.onboarding import me_router as onboarding_me_router, router as onboarding_router
from .routes.offboarding import router as offboarding_router
from .routes.print_shop import router as print_shop_router
from .routes.print_shop_supplies import router as print_shop_supplies_router
from .routes.inbound_email import router as inbound_email_router
from .routes.auto_tasks import router as auto_tasks_router
from .routes.properties import router as properties_router


def create_app() -> FastAPI:
    setup_logging()
    app = FastAPI(title=settings.app_name)

    # Middlewares
    app.add_middleware(RequestIdMiddleware)
    env_lower = (settings.environment or "").lower()
    _prod = env_lower in ("prod", "production")
    ao = (settings.allowed_origins or "").strip()
    if _prod:
        if not ao or ao == "*":
            base = (settings.public_base_url or "").strip().rstrip("/")
            origins = [base] if base else []
        else:
            origins = [o.strip() for o in ao.split(",") if o.strip()]
    else:
        origins = [o.strip() for o in settings.allowed_origins.split(",")] if ao else ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    limiter = Limiter(key_func=get_remote_address, default_limits=[settings.rate_limit])
    app.state.limiter = limiter

    def rate_limit_handler(request, exc: RateLimitExceeded):
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests"},
            headers={"Retry-After": "60"},
        )
    app.add_exception_handler(RateLimitExceeded, rate_limit_handler)
    app.add_middleware(SlowAPIMiddleware)

    def _extract_user_id_from_request(request: Request) -> "str | None":
        """Best-effort user id from the request's JWT (Authorization header or ?access_token=).

        Used so permission errors (403) record *who* was denied, even though the
        failing dependency raised before the endpoint stored the user.
        """
        if request is None:
            return None
        try:
            token = None
            auth = request.headers.get("Authorization") or request.headers.get("authorization")
            if auth and auth.lower().startswith("bearer "):
                token = auth.split(" ", 1)[1].strip()
            if not token:
                token = (request.query_params.get("access_token") or "").strip() or None
            if not token:
                return None
            import jwt as _jwt

            payload = _jwt.decode(
                token,
                settings.jwt_secret,
                algorithms=[settings.jwt_algorithm],
                options={"verify_exp": False},
            )
            sub = payload.get("sub")
            if not sub:
                return None
            import uuid as _uuid

            return str(_uuid.UUID(str(sub)))
        except Exception:
            return None

    def _format_request_error_message(
        request: Request | None, status_code: int, detail: str
    ) -> str:
        """Build a useful log message: reason + METHOD path (never just bare 'Forbidden')."""
        base = (detail if isinstance(detail, str) else str(detail or "")).strip()
        if not base:
            base = f"HTTP {status_code}"
        method = request.method if request else None
        path = request.url.path if request else None
        req_label = " ".join(p for p in (method, path) if p).strip() or None
        if not req_label:
            return base
        # Avoid duplicating path if the exception detail already includes it.
        if path and path in base:
            return base
        if base.lower() in ("forbidden", "error", "unauthorized"):
            return f"{base} · {req_label}"
        return f"{base} · {req_label}"

    def _log_request_error(request: Request, status_code: int, detail: str, level: str = "warning"):
        try:
            db = SessionLocal()
            try:
                from .services.system_log import write_system_log
                request_id = getattr(request.state, "request_id", None) if request else None
                user_id = _extract_user_id_from_request(request)
                message = _format_request_error_message(request, status_code, detail)
                extra = None
                if request is not None:
                    qs = str(request.url.query or "")
                    if qs:
                        qs = re.sub(
                            r"(?i)((?:access_token|refresh_token|token|secret)=)[^&]*",
                            r"\1redacted",
                            qs,
                        )
                    client_host = getattr(getattr(request, "client", None), "host", None)
                    extra = {
                        k: v
                        for k, v in (
                            ("query", qs or None),
                            ("client_ip", client_host),
                            ("user_agent", request.headers.get("user-agent")),
                            ("referer", request.headers.get("referer")),
                        )
                        if v
                    } or None
                write_system_log(
                    db,
                    level=level,
                    category="request_error",
                    message=message[:500],
                    request_id=request_id,
                    path=request.url.path if request else None,
                    method=request.method if request else None,
                    user_id=user_id,
                    status_code=status_code,
                    detail=(detail[:500] if detail else None),
                    extra=extra,
                )
            finally:
                db.close()
        except Exception:
            pass

    @app.exception_handler(FastAPIHTTPException)
    async def http_exception_handler(request: Request, exc: FastAPIHTTPException):
        level = "error" if exc.status_code >= 500 else "warning"
        _log_request_error(request, exc.status_code, exc.detail or "", level)
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail or "Error"})

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        if isinstance(exc, RequestValidationError):
            return JSONResponse(status_code=422, content={"detail": exc.errors()})
        _log_request_error(request, 500, str(exc)[:500], "error")
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    # Security headers (X-Frame-Options, X-Content-Type-Options, HSTS when HTTPS)
    @app.middleware("http")
    async def add_security_headers(request, call_next):
        response = await call_next(request)
        embed_ok = _inline_file_response_allows_embedding(request)
        if not embed_ok:
            response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if settings.public_base_url.strip().lower().startswith("https://"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if (settings.environment or "").lower() in ("prod", "production") and not embed_ok:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                "img-src 'self' data: blob: https:; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com data:; "
                "script-src 'self'; "
                "worker-src 'self' blob:; "
                "connect-src 'self'; "
                "media-src 'self' blob: https://*.blob.core.windows.net; "
                "frame-ancestors 'none'; "
                "base-uri 'self'"
            )
        return response

    # Routers — hub access dependency (deny-by-default when SIGNATURE_RESTRICTED_MODE=true)
    _hub = [Depends(require_hub_access)]
    app.include_router(auth_router, dependencies=_hub)
    app.include_router(signature_compliance_router, dependencies=_hub)
    app.include_router(signature_admin_router, dependencies=_hub)
    app.include_router(files_router, dependencies=_hub)
    app.include_router(projects_router, dependencies=_hub)
    app.include_router(clients_router, dependencies=_hub)
    from .routes.metals_clients import router as metals_clients_router

    app.include_router(metals_clients_router, dependencies=_hub)
    # Hub customer portal (no staff hub lock / signature gate)
    app.include_router(portal_hub_auth_router)
    app.include_router(portal_hub_router)
    app.include_router(portal_hub_staff_router, dependencies=_hub)
    app.include_router(portal_hub_share_router, dependencies=_hub)
    app.include_router(public_metals_router)
    app.include_router(portal_metals_router)
    app.include_router(metals_website_router, dependencies=_hub)
    app.include_router(metals_catalog_router, dependencies=_hub)
    app.include_router(metals_catalog_libraries_router, dependencies=_hub)
    app.include_router(employees_router, dependencies=_hub)
    app.include_router(calendar_router, dependencies=_hub)
    app.include_router(auto_tasks_router, dependencies=_hub)
    app.include_router(settings_router, dependencies=_hub)
    app.include_router(integrations_router, dependencies=_hub)
    app.include_router(vericlock_import_router, dependencies=_hub)
    app.include_router(inventory_router, dependencies=_hub)
    from .routes.subcontractors import router as subcontractors_router

    app.include_router(subcontractors_router, dependencies=_hub)
    app.include_router(proposals_router, dependencies=_hub)
    app.include_router(quotes_router, dependencies=_hub)
    app.include_router(users_router, dependencies=_hub)
    app.include_router(estimate_router, dependencies=_hub)
    app.include_router(reviews_router, dependencies=_hub)
    app.include_router(chat_router, dependencies=_hub)
    app.include_router(chat_ws_router)
    app.include_router(notifications_router, dependencies=_hub)
    app.include_router(task_requests_router, dependencies=_hub)
    app.include_router(tasks_router, dependencies=_hub)
    app.include_router(community_router, dependencies=_hub)
    app.include_router(company_files_router, dependencies=_hub)
    app.include_router(document_creator_router, dependencies=_hub)
    app.include_router(document_signature_templates_router, dependencies=_hub)
    app.include_router(document_signature_requests_router, dependencies=_hub)
    app.include_router(document_signature_requests_me_router, dependencies=_hub)
    app.include_router(orders_router, dependencies=_hub)
    app.include_router(employee_management_router, dependencies=_hub)
    app.include_router(permissions_router, dependencies=_hub)
    app.include_router(fleet_router, dependencies=_hub)
    app.include_router(company_credit_cards_router, dependencies=_hub)
    app.include_router(fuel_cards_router, dependencies=_hub)
    app.include_router(properties_router, dependencies=_hub)
    app.include_router(safety_router, dependencies=_hub)
    app.include_router(form_custom_lists_router, dependencies=_hub)
    app.include_router(form_templates_router, dependencies=_hub)
    app.include_router(fieldwork_router, dependencies=_hub)
    app.include_router(work_phases_router, dependencies=_hub)
    app.include_router(project_workflow_router, dependencies=_hub)
    app.include_router(training_router, dependencies=_hub)
    app.include_router(tutorials_router, dependencies=_hub)
    app.include_router(bug_report_router, dependencies=_hub)
    app.include_router(search_router, dependencies=_hub)
    app.include_router(admin_system_router, dependencies=_hub)
    app.include_router(onboarding_router, dependencies=_hub)
    app.include_router(onboarding_me_router, dependencies=_hub)
    app.include_router(offboarding_router, dependencies=_hub)
    app.include_router(print_shop_router, dependencies=_hub)
    app.include_router(print_shop_supplies_router, dependencies=_hub)
    app.include_router(inbound_email_router, dependencies=_hub)
    from .routes import dispatch
    from .routes.shift_note_templates import router as shift_note_templates_router
    app.include_router(dispatch.router, dependencies=_hub)
    app.include_router(shift_note_templates_router, dependencies=_hub)
    # Legacy UI redirects to new React routes (exact paths)
    legacy_map = {
        "/ui/login.html": "/login",
        "/ui/home.html": "/home",
        "/ui/profile.html": "/profile",
        "/ui/customers.html": "/customers",
        "/ui/users.html": "/customers",
        "/ui/inventory.html": "/inventory",
        "/ui/inventory-products.html": "/inventory",
        "/ui/inventory-suppliers.html": "/inventory",
        "/ui/inventory-orders.html": "/inventory",
        "/ui/proposals.html": "/proposals",
    }

    for old_path, new_path in legacy_map.items():
        @app.get(old_path)  # type: ignore[misc]
        def _redir(new_path=new_path):  # default binds current value
            return RedirectResponse(url=new_path)

    # Static UI (legacy)
    app.mount("/ui", StaticFiles(directory="app/ui", html=True), name="ui")
    # React frontend (SPA) - fallback router that serves index.html for unknown paths
    FRONT_DIST = os.path.join("frontend", "dist")
    PORTAL_DIST = os.path.join("portal", "dist")
    WEBSITE_DIST = os.path.join("website", "dist")
    PRIVACY_POLICY_PATH = os.path.join("app", "ui", "privacy.html")

    @app.get("/privacy")
    @app.get("/privacy-policy")
    def privacy_policy():
        return FileResponse(PRIVACY_POLICY_PATH, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})

    # Metrics (disabled in production — avoids public /metrics exposure)
    if (settings.environment or "").lower() not in ("prod", "production"):
        Instrumentator().instrument(app).expose(app)

    # Serve SPA index.html on hard reloads for HTML requests (avoid hitting JSON APIs)
    @app.middleware("http")
    async def spa_html_middle(request, call_next):
        try:
            accept = request.headers.get("accept", "")
            path = request.url.path or "/"
            if "text/html" in accept and request.method == "GET":
                # Customer portal SPA (separate dist)
                if path == "/portal" or path.startswith("/portal/"):
                    if os.path.isdir(PORTAL_DIST):
                        portal_index = os.path.join(PORTAL_DIST, "index.html")
                        if os.path.exists(portal_index):
                            return FileResponse(
                                portal_index,
                                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
                            )
                # MK Metals public website SPA
                elif path == "/website" or path.startswith("/website/"):
                    if os.path.isdir(WEBSITE_DIST):
                        website_index = os.path.join(WEBSITE_DIST, "index.html")
                        if os.path.exists(website_index):
                            return FileResponse(
                                website_index,
                                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
                            )
                # Allowlist actual non-SPA paths (and never steal /portal or /website for hub shell)
                elif not (
                    path.startswith("/api")
                    or path.startswith("/auth")
                    or path.startswith("/files")
                    or path.startswith("/ui")
                    or path.startswith("/assets")
                    or path.startswith("/portal")
                    or path.startswith("/website")
                    or path.startswith("/public/metals")
                    or path in {"/favicon.ico", "/robots.txt", "/metrics", "/privacy", "/privacy-policy"}
                ):
                    if os.path.isdir(FRONT_DIST):
                        index_path = os.path.join(FRONT_DIST, "index.html")
                        if os.path.exists(index_path):
                            return FileResponse(index_path, headers={"Cache-Control":"no-cache, no-store, must-revalidate"})
        except Exception:
            pass
        return await call_next(request)

    def _pg_column_exists(db, table: str, column: str) -> bool:
        row = db.execute(
            text(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = :table_name
                  AND column_name = :column_name
                LIMIT 1
                """
            ),
            {"table_name": table, "column_name": column},
        ).first()
        return row is not None

    def _pg_column_is_nullable(db, table: str, column: str) -> bool:
        row = db.execute(
            text(
                """
                SELECT is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = :table_name
                  AND column_name = :column_name
                LIMIT 1
                """
            ),
            {"table_name": table, "column_name": column},
        ).first()
        if row is None:
            return False
        return str(row[0]).upper() == "YES"

    def _add_column_if_missing(db, table: str, column: str, column_ddl: str) -> bool:
        """ADD COLUMN only when absent. Existing columns must not take AccessExclusiveLock on boot."""
        if _pg_column_exists(db, table, column):
            return False
        db.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {column_ddl}"))
        return True

    @app.on_event("startup")
    def _startup():
        print("[startup] Initializing application...")
        # Production (Render) uses PostgreSQL only. Schema migrations run only for PostgreSQL.
        # Lightweight schema safety checks / migrations (no Alembic in this repo).
        # Keep these idempotent and safe to run on every boot.
        print("[startup] Checking lightweight schema migrations...")
        try:
            from sqlalchemy import text
            from .db import SessionLocal, Base, engine
            db = SessionLocal()
            lock_timeout_set = False
            try:
                dialect = db.bind.dialect.name if getattr(db, "bind", None) is not None else ""
                is_pg = dialect == "postgresql" or "postgresql" in dialect
                if is_pg:
                    # Fail fast if a migration cannot get its lock, instead of queueing every SELECT behind it.
                    try:
                        db.execute(text("SET lock_timeout = '3s'"))
                        db.commit()
                        lock_timeout_set = True
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] lock_timeout (non-critical): {_e}")
                try:
                    if is_pg:
                        if not _pg_column_exists(db, "users", "session_version"):
                            db.execute(
                                text(
                                    "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0"
                                )
                            )
                            db.commit()
                            print("[startup] added users.session_version")
                    else:
                        db.execute(
                            text(
                                "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 0"
                            )
                        )
                        db.commit()
                except Exception as _e:
                    db.rollback()
                    print(f"[startup] users.session_version (non-critical): {_e}")

                # Ensure print shop table on all dialects (SQLite local + PostgreSQL)
                try:
                    from .models.models import (
                        PrintShopRequest,
                        PrintShopRequestFile,
                        PrintShopRequestItem,
                        PrintShopSupplyOrder,
                        PrintShopSupplyOrderFile,
                        PrintShopSupplyOrderItem,
                        PrintShopSupplyProduct,
                    )

                    Base.metadata.create_all(
                        bind=engine,
                        tables=[
                            PrintShopRequest.__table__,
                            PrintShopRequestItem.__table__,
                            PrintShopRequestFile.__table__,
                            PrintShopSupplyProduct.__table__,
                            PrintShopSupplyOrder.__table__,
                            PrintShopSupplyOrderItem.__table__,
                            PrintShopSupplyOrderFile.__table__,
                        ],
                    )
                except Exception as _e:
                    print(f"[startup] print_shop_requests create_all (non-critical): {_e}")

                try:
                    from .models.models import AutoTaskLog, AutoTaskRoute

                    Base.metadata.create_all(
                        bind=engine,
                        tables=[AutoTaskRoute.__table__, AutoTaskLog.__table__],
                    )
                except Exception as _e:
                    print(f"[startup] auto_task tables create_all (non-critical): {_e}")

                try:
                    from .models.models import DevicePushToken, HoursReminderEvent

                    Base.metadata.create_all(
                        bind=engine,
                        tables=[DevicePushToken.__table__, HoursReminderEvent.__table__],
                    )
                except Exception as _e:
                    print(f"[startup] hours reminder tables create_all (non-critical): {_e}")

                try:
                    from .models.models import OpportunityAlertEvent

                    Base.metadata.create_all(bind=engine, tables=[OpportunityAlertEvent.__table__])
                except Exception as _e:
                    print(f"[startup] opportunity alert tables create_all (non-critical): {_e}")

                try:
                    from .models.models import ProjectFavorite

                    Base.metadata.create_all(bind=engine, tables=[ProjectFavorite.__table__])
                except Exception as _e:
                    print(f"[startup] project_favorites create_all (non-critical): {_e}")

                try:
                    from .models.models import ProjectStartReminder, ProjectStartReminderEvent
                    from sqlalchemy import text as _sa_text

                    Base.metadata.create_all(
                        bind=engine,
                        tables=[
                            ProjectStartReminder.__table__,
                            ProjectStartReminderEvent.__table__,
                        ],
                    )
                    # Additive columns if table already existed without them
                    with engine.begin() as _conn:
                        _conn.execute(
                            _sa_text(
                                "ALTER TABLE project_start_reminders "
                                "ADD COLUMN IF NOT EXISTS start_mode VARCHAR(20) "
                                "NOT NULL DEFAULT 'relative'"
                            )
                        )
                        _conn.execute(
                            _sa_text(
                                "ALTER TABLE project_start_reminders "
                                "ADD COLUMN IF NOT EXISTS absolute_start_date DATE"
                            )
                        )
                except Exception as _e:
                    print(f"[startup] project start reminder tables create_all (non-critical): {_e}")

                try:
                    from .models.models import ProjectStatusHistory, ProjectWorkflowAlert

                    Base.metadata.create_all(
                        bind=engine,
                        tables=[ProjectStatusHistory.__table__, ProjectWorkflowAlert.__table__],
                    )
                    from .services.project_workflow import ensure_workflow_statuses

                    ensure_workflow_statuses(db)
                    db.commit()
                except Exception as _e:
                    db.rollback()
                    print(f"[startup] project workflow tables/statuses (non-critical): {_e}")

                try:
                    from .models.models import ClientNote

                    Base.metadata.create_all(bind=engine, tables=[ClientNote.__table__])
                except Exception as _e:
                    print(f"[startup] client_notes create_all (non-critical): {_e}")

                try:
                    from .models import models as _m

                    Base.metadata.create_all(
                        bind=engine,
                        tables=[
                            _m.MetalsClient.__table__,
                            _m.MetalsClientContact.__table__,
                            _m.MetalsClientSite.__table__,
                            _m.MetalsClientFolder.__table__,
                            _m.MetalsClientFile.__table__,
                            _m.MetalsClientDocument.__table__,
                            _m.MetalsClientNote.__table__,
                            _m.MetalsMigrationBatch.__table__,
                            _m.MetalsClientIdMap.__table__,
                            _m.MetalsContactIdMap.__table__,
                            _m.MetalsSiteIdMap.__table__,
                            _m.MetalsFolderIdMap.__table__,
                            _m.MetalsFileIdMap.__table__,
                            _m.MetalsDocumentIdMap.__table__,
                            _m.MetalsNoteIdMap.__table__,
                        ],
                    )
                except Exception as _e:
                    print(f"[startup] metals_* CRM tables create_all (non-critical): {_e}")

                if dialect != "postgresql" and "postgresql" not in dialect:
                    print("[startup] Skipping schema migrations (non-PostgreSQL). Production requires PostgreSQL.")
                else:
                    # Ensure quotes table exists
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'quotes'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import Quote
                        Base.metadata.create_all(bind=engine, tables=[Quote.__table__])
                        db.commit()
                        print("[startup] Created quotes table")

                    # Ensure user_home_dashboard table exists
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'user_home_dashboard'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import UserHomeDashboard
                        Base.metadata.create_all(bind=engine, tables=[UserHomeDashboard.__table__])
                        db.commit()
                        print("[startup] Created user_home_dashboard table")

                    # Ensure user_list_preferences table exists
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'user_list_preferences'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import UserListPreferences
                        Base.metadata.create_all(bind=engine, tables=[UserListPreferences.__table__])
                        db.commit()
                        print("[startup] Created user_list_preferences table")

                    # Ensure user_document_editor_preferences table exists
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'user_document_editor_preferences'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import UserDocumentEditorPreferences
                        Base.metadata.create_all(bind=engine, tables=[UserDocumentEditorPreferences.__table__])
                        db.commit()
                        print("[startup] Created user_document_editor_preferences table")

                    # Hub customer portal tables
                    try:
                        from .models.models import (
                            PortalHubUser,
                            PortalHubMembership,
                            PortalHubInvite,
                            PortalHubRefreshToken,
                        )

                        from .models.models import (
                            PortalMetalsUser,
                            PortalMetalsEmailVerification,
                            PortalMetalsRefreshToken,
                            PortalMetalsPasswordReset,
                            PortalMetalsMembership,
                            MetalsCatalogCategory,
                            MetalsCatalogProduct,
                            MetalsWebsiteSubmission,
                            MetalsWebsiteSubmissionItem,
                            MetalsWebsiteSubmissionFile,
                            MetalsSubmissionCounter,
                            MetalsRateLimitEvent,
                            MetalsNotificationOutbox,
                        )

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                PortalHubUser.__table__,
                                PortalHubMembership.__table__,
                                PortalHubInvite.__table__,
                                PortalHubRefreshToken.__table__,
                                PortalMetalsUser.__table__,
                                PortalMetalsEmailVerification.__table__,
                                PortalMetalsRefreshToken.__table__,
                                PortalMetalsPasswordReset.__table__,
                                PortalMetalsMembership.__table__,
                                MetalsCatalogCategory.__table__,
                                MetalsCatalogProduct.__table__,
                                MetalsWebsiteSubmission.__table__,
                                MetalsWebsiteSubmissionItem.__table__,
                                MetalsWebsiteSubmissionFile.__table__,
                                MetalsSubmissionCounter.__table__,
                                MetalsRateLimitEvent.__table__,
                                MetalsNotificationOutbox.__table__,
                            ],
                        )
                        db.commit()
                        _add_column_if_missing(
                            db, "portal_metals_users", "email_verified_at", "TIMESTAMPTZ NULL"
                        )
                        _add_column_if_missing(
                            db, "portal_metals_password_resets", "token_hash", "VARCHAR(64) NULL"
                        )
                        _add_column_if_missing(
                            db, "client_files", "customer_visible", "BOOLEAN NOT NULL DEFAULT FALSE"
                        )
                        _add_column_if_missing(
                            db, "proposals", "customer_visible", "BOOLEAN NOT NULL DEFAULT FALSE"
                        )
                        _add_column_if_missing(
                            db, "proposals", "shared_with_customer_at", "TIMESTAMPTZ NULL"
                        )
                        _add_column_if_missing(
                            db, "quotes", "customer_visible", "BOOLEAN NOT NULL DEFAULT FALSE"
                        )
                        _add_column_if_missing(
                            db, "quotes", "shared_with_customer_at", "TIMESTAMPTZ NULL"
                        )
                        db.commit()
                        print("[startup] Ensured portal hub tables/columns")
                    except Exception as _portal_e:
                        print(f"[startup] portal hub tables (non-critical): {_portal_e}")

                    # Ensure task_log_entries table exists (Task modal activity log)
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'task_log_entries'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import TaskLogEntry
                        Base.metadata.create_all(bind=engine, tables=[TaskLogEntry.__table__])
                        db.commit()
                        print("[startup] Created task_log_entries table")

                    # Ensure required columns exist (schema drift safe-guard)
                    try:
                        _add_column_if_missing(db, "task_log_entries", "message", "TEXT NOT NULL DEFAULT ''")
                        _add_column_if_missing(db, "task_log_entries", "entry_type", "VARCHAR(50) NOT NULL DEFAULT 'comment'")
                        _add_column_if_missing(db, "task_log_entries", "actor_id", "UUID NULL")
                        _add_column_if_missing(db, "task_log_entries", "actor_name", "VARCHAR(255) NULL")
                        _add_column_if_missing(db, "task_log_entries", "created_at", "TIMESTAMPTZ NOT NULL DEFAULT NOW()")

                        body_exists = db.execute(
                            text(
                                """
                                SELECT 1
                                FROM information_schema.columns
                                WHERE table_name = 'task_log_entries'
                                  AND column_name = 'body'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if body_exists and not _pg_column_is_nullable(db, "task_log_entries", "body"):
                            db.execute(text("UPDATE task_log_entries SET message = body WHERE (message IS NULL OR message = '') AND body IS NOT NULL"))
                            db.execute(text("ALTER TABLE task_log_entries ALTER COLUMN body DROP NOT NULL"))
                        db.commit()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] task_log_entries schema check error (non-critical): {e}")

                    # project_safety_inspections.status (draft | finalized)
                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'project_safety_inspections' LIMIT 1"
                            )
                        ).fetchall():
                            added_status = _add_column_if_missing(
                                db, "project_safety_inspections", "status", "VARCHAR(20) NULL"
                            )
                            if added_status:
                                db.commit()
                            if _pg_column_is_nullable(db, "project_safety_inspections", "status"):
                                db.execute(
                                    text(
                                        "UPDATE project_safety_inspections SET status = 'finalized' WHERE status IS NULL"
                                    )
                                )
                                db.commit()
                                db.execute(
                                    text(
                                        "ALTER TABLE project_safety_inspections ALTER COLUMN status SET DEFAULT 'draft'"
                                    )
                                )
                                db.execute(
                                    text(
                                        "ALTER TABLE project_safety_inspections ALTER COLUMN status SET NOT NULL"
                                    )
                                )
                                db.commit()
                                print("[startup] Ensured project_safety_inspections.status")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] project_safety_inspections.status migration (non-critical): {e}")

                    # Safety inspection: pending_signatures + sign requests + PDF client_file refs
                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'project_safety_inspections' LIMIT 1"
                            )
                        ).fetchall():
                            _add_column_if_missing(
                                db, "project_safety_inspections", "interim_pdf_client_file_id", "UUID NULL"
                            )
                            _add_column_if_missing(
                                db, "project_safety_inspections", "final_pdf_client_file_id", "UUID NULL"
                            )
                            _add_column_if_missing(
                                db, "project_safety_inspections", "first_finalized_at", "TIMESTAMPTZ NULL"
                            )
                            _add_column_if_missing(
                                db,
                                "project_safety_inspections",
                                "first_finalized_by_id",
                                "UUID NULL REFERENCES users(id) ON DELETE SET NULL",
                            )
                            db.commit()
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'project_safety_inspection_sign_requests' LIMIT 1"
                            )
                        ).fetchall():
                            pass
                        else:
                            db.execute(
                                text(
                                    """
                                    CREATE TABLE project_safety_inspection_sign_requests (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        inspection_id UUID NOT NULL REFERENCES project_safety_inspections(id) ON DELETE CASCADE,
                                        signer_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                                        status VARCHAR(20) NOT NULL DEFAULT 'pending',
                                        signature_file_object_id UUID NULL REFERENCES file_objects(id) ON DELETE SET NULL,
                                        signed_at TIMESTAMPTZ NULL,
                                        signer_display_name_snapshot VARCHAR(255) NULL,
                                        signature_meta_signed_at VARCHAR(64) NULL,
                                        signature_location_label VARCHAR(500) NULL,
                                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                                        CONSTRAINT uq_inspection_signer UNIQUE (inspection_id, signer_user_id)
                                    )
                                    """
                                )
                            )
                            db.execute(
                                text(
                                    "CREATE INDEX IF NOT EXISTS idx_sign_req_inspection_status ON project_safety_inspection_sign_requests (inspection_id, status)"
                                )
                            )
                            db.commit()
                            print("[startup] Created project_safety_inspection_sign_requests")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] safety inspection sign requests migration (non-critical): {e}")

                    # project_safety_follow_ups (SiteDocs-style flags)
                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'project_safety_follow_ups' LIMIT 1"
                            )
                        ).fetchall():
                            pass
                        else:
                            db.execute(
                                text(
                                    """
                                    CREATE TABLE project_safety_follow_ups (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                                        source_inspection_id UUID NOT NULL REFERENCES project_safety_inspections(id) ON DELETE CASCADE,
                                        source_field_key VARCHAR(255) NOT NULL,
                                        source_field_label_snapshot VARCHAR(500) NULL,
                                        source_value_snapshot JSONB NULL,
                                        source_inspection_date_snapshot TIMESTAMPTZ NULL,
                                        source_template_name_snapshot VARCHAR(255) NULL,
                                        form_template_id UUID NULL REFERENCES form_templates(id) ON DELETE SET NULL,
                                        form_definition_snapshot JSONB NULL,
                                        form_payload JSONB NULL,
                                        label VARCHAR(255) NULL,
                                        assigned_user_id UUID NULL REFERENCES users(id) ON DELETE SET NULL,
                                        due_date DATE NULL,
                                        status VARCHAR(20) NOT NULL DEFAULT 'pending',
                                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                                        created_by UUID NULL REFERENCES users(id) ON DELETE SET NULL,
                                        updated_at TIMESTAMPTZ NULL,
                                        completed_at TIMESTAMPTZ NULL
                                    )
                                    """
                                )
                            )
                            db.execute(
                                text(
                                    "CREATE INDEX IF NOT EXISTS idx_safety_follow_ups_inspection_field ON project_safety_follow_ups (source_inspection_id, source_field_key)"
                                )
                            )
                            db.execute(
                                text(
                                    "CREATE INDEX IF NOT EXISTS idx_safety_follow_ups_assigned_status ON project_safety_follow_ups (assigned_user_id, status)"
                                )
                            )
                            db.execute(
                                text(
                                    "CREATE INDEX IF NOT EXISTS idx_safety_follow_ups_project_status ON project_safety_follow_ups (project_id, status)"
                                )
                            )
                            db.commit()
                            print("[startup] Created project_safety_follow_ups")
                        # Additive columns for SiteDocs-aligned follow-ups (safe if table already existed)
                        if _add_column_if_missing(
                            db, "project_safety_follow_ups", "label", "VARCHAR(255) NULL"
                        ):
                            db.commit()
                        if _add_column_if_missing(
                            db,
                            "project_safety_follow_ups",
                            "source_inspection_date_snapshot",
                            "TIMESTAMPTZ NULL",
                        ):
                            db.commit()
                        if _add_column_if_missing(
                            db,
                            "project_safety_follow_ups",
                            "source_template_name_snapshot",
                            "VARCHAR(255) NULL",
                        ):
                            db.commit()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] project_safety_follow_ups migration (non-critical): {e}")

                    # Form templates — assignee column only. form_template_version_id is retired
                    # and must not be added again (each add/drop burns a Postgres column slot).
                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'form_templates' LIMIT 1"
                            )
                        ).fetchall():
                            pass
                        else:
                            from .models.models import FormTemplate

                            Base.metadata.create_all(bind=engine, tables=[FormTemplate.__table__])
                            db.commit()
                            print("[startup] Created form_templates")
                        if _add_column_if_missing(
                            db, "project_safety_inspections", "assigned_user_id", "UUID NULL"
                        ):
                            db.commit()
                        try:
                            db.execute(
                                text(
                                    """
                                    DO $ff$
                                    BEGIN
                                        IF NOT EXISTS (
                                            SELECT 1 FROM pg_constraint WHERE conname = 'fk_project_safety_inspections_assigned_user'
                                        ) THEN
                                            ALTER TABLE project_safety_inspections
                                                ADD CONSTRAINT fk_project_safety_inspections_assigned_user
                                                FOREIGN KEY (assigned_user_id)
                                                REFERENCES users(id) ON DELETE SET NULL;
                                        END IF;
                                    END $ff$;
                                    """
                                )
                            )
                            db.commit()
                        except Exception:
                            db.rollback()
                        assigned_idx = db.execute(
                            text(
                                """
                                SELECT 1 FROM pg_indexes
                                WHERE schemaname = 'public'
                                  AND indexname = 'ix_project_safety_inspections_assigned_user'
                                LIMIT 1
                                """
                            )
                        ).first()
                        if not assigned_idx:
                            try:
                                db.execute(
                                    text(
                                        "CREATE INDEX ix_project_safety_inspections_assigned_user ON project_safety_inspections(assigned_user_id)"
                                    )
                                )
                                db.commit()
                            except Exception:
                                db.rollback()
                        print("[startup] Ensured form_templates schema / inspection assignee column")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] form_templates migration (non-critical): {e}")

                    # Single-definition form templates: copy off form_template_versions only while that legacy schema remains.
                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'form_templates' LIMIT 1"
                            )
                        ).fetchall():
                            added_definition = _add_column_if_missing(
                                db, "form_templates", "definition", "JSONB DEFAULT '{}'::jsonb"
                            )
                            added_version_label = _add_column_if_missing(
                                db, "form_templates", "version_label", "VARCHAR(100) DEFAULT ''"
                            )
                            added_definition_version = _add_column_if_missing(
                                db, "form_templates", "definition_version", "INTEGER NOT NULL DEFAULT 1"
                            )
                            if added_definition or _pg_column_is_nullable(db, "form_templates", "definition"):
                                db.execute(text("UPDATE form_templates SET definition = '{}'::jsonb WHERE definition IS NULL"))
                                db.execute(text("ALTER TABLE form_templates ALTER COLUMN definition SET NOT NULL"))
                            if added_version_label or _pg_column_is_nullable(db, "form_templates", "version_label"):
                                db.execute(text("UPDATE form_templates SET version_label = COALESCE(version_label, '')"))
                                db.execute(text("ALTER TABLE form_templates ALTER COLUMN version_label SET NOT NULL"))
                            if added_definition_version:
                                db.execute(
                                    text(
                                        "UPDATE form_templates SET definition_version = 1 WHERE definition_version IS NULL"
                                    )
                                )
                            db.commit()
                            if _add_column_if_missing(
                                db, "project_safety_inspections", "form_template_id", "UUID NULL"
                            ):
                                db.commit()
                            if _add_column_if_missing(
                                db, "project_safety_inspections", "form_definition_snapshot", "JSONB NULL"
                            ):
                                db.commit()
                            legacy_versions = db.execute(
                                text(
                                    "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'form_template_versions' LIMIT 1"
                                )
                            ).fetchall()
                            legacy_version_column = _pg_column_exists(
                                db, "project_safety_inspections", "form_template_version_id"
                            )
                            if legacy_versions and legacy_version_column:
                                db.execute(
                                    text(
                                        """
                                        UPDATE form_templates ft SET definition = v.definition
                                        FROM (
                                            SELECT DISTINCT ON (form_template_id) form_template_id, definition
                                            FROM form_template_versions
                                            ORDER BY form_template_id, is_published DESC, version DESC
                                        ) v
                                        WHERE ft.id = v.form_template_id
                                        """
                                    )
                                )
                                db.execute(
                                    text(
                                        """
                                        UPDATE project_safety_inspections psi
                                        SET form_template_id = ftv.form_template_id,
                                            form_definition_snapshot = ftv.definition
                                        FROM form_template_versions ftv
                                        WHERE psi.form_template_version_id IS NOT NULL
                                          AND psi.form_template_version_id = ftv.id
                                        """
                                    )
                                )
                                db.commit()
                                try:
                                    db.execute(
                                        text(
                                            "ALTER TABLE project_safety_inspections DROP CONSTRAINT IF EXISTS fk_project_safety_inspections_form_template_version"
                                        )
                                    )
                                except Exception:
                                    db.rollback()
                                try:
                                    db.execute(text("DROP INDEX IF EXISTS ix_project_safety_inspections_template_version"))
                                except Exception:
                                    db.rollback()
                                try:
                                    db.execute(
                                        text(
                                            "ALTER TABLE project_safety_inspections DROP COLUMN IF EXISTS form_template_version_id"
                                        )
                                    )
                                    db.commit()
                                except Exception:
                                    db.rollback()
                                try:
                                    db.execute(text("DROP TABLE IF EXISTS form_template_versions CASCADE"))
                                    db.commit()
                                except Exception:
                                    db.rollback()
                                print("[startup] Migrated legacy form_template_versions")
                            elif legacy_versions:
                                try:
                                    db.execute(text("DROP TABLE IF EXISTS form_template_versions CASCADE"))
                                    db.commit()
                                    print("[startup] Dropped leftover form_template_versions")
                                except Exception:
                                    db.rollback()
                            try:
                                db.execute(
                                    text(
                                        """
                                        DO $ff$
                                        BEGIN
                                            IF NOT EXISTS (
                                                SELECT 1 FROM pg_constraint WHERE conname = 'fk_project_safety_inspections_form_template'
                                            ) THEN
                                                ALTER TABLE project_safety_inspections
                                                    ADD CONSTRAINT fk_project_safety_inspections_form_template
                                                    FOREIGN KEY (form_template_id) REFERENCES form_templates(id) ON DELETE SET NULL;
                                            END IF;
                                        END $ff$;
                                        """
                                    )
                                )
                                db.commit()
                            except Exception:
                                db.rollback()
                            template_idx = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM pg_indexes
                                    WHERE schemaname = 'public'
                                      AND indexname = 'ix_project_safety_inspections_form_template'
                                    LIMIT 1
                                    """
                                )
                            ).first()
                            if not template_idx:
                                try:
                                    db.execute(
                                        text(
                                            "CREATE INDEX ix_project_safety_inspections_form_template ON project_safety_inspections(form_template_id)"
                                        )
                                    )
                                    db.commit()
                                except Exception:
                                    db.rollback()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] form_templates unversioned migration (non-critical): {e}")

                    # Form custom lists (global dropdown options). create_all only; never drops tables or deletes rows.
                    try:
                        from .models.models import FormCustomList, FormCustomListItem

                        Base.metadata.create_all(bind=engine, tables=[FormCustomList.__table__, FormCustomListItem.__table__])
                        db.commit()
                        print("[startup] Ensured form_custom_lists / form_custom_list_items")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] form_custom_lists create_all (non-critical): {e}")

                    try:
                        rows_io = db.execute(
                            text(
                                """
                                SELECT 1 FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = 'form_custom_lists'
                                  AND column_name = 'include_other'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows_io:
                            db.execute(
                                text(
                                    "ALTER TABLE form_custom_lists ADD COLUMN include_other BOOLEAN NOT NULL DEFAULT false"
                                )
                            )
                            db.commit()
                            print("[startup] Added form_custom_lists.include_other")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] form_custom_lists include_other migration (non-critical): {e}")
                    try:
                        if db.execute(
                            text(
                                """
                                SELECT 1 FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = 'form_custom_lists'
                                  AND column_name = 'domain'
                                """
                            )
                        ).fetchall():
                            pass
                        else:
                            if db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.tables
                                    WHERE table_schema = 'public' AND table_name = 'form_custom_lists'
                                    """
                                )
                            ).fetchall():
                                db.execute(
                                    text(
                                        "ALTER TABLE form_custom_lists "
                                        "ADD COLUMN domain VARCHAR(40) NOT NULL DEFAULT 'shared'"
                                    )
                                )
                                db.commit()
                                print("[startup] Added form_custom_lists.domain (default shared)")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] form_custom_lists domain migration (non-critical): {e}")

                    try:
                        from .models.models import (
                            FieldworkPhotoObservation,
                            FieldworkRecord,
                            FieldworkRecordEvent,
                        )

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                FieldworkRecord.__table__,
                                FieldworkPhotoObservation.__table__,
                                FieldworkRecordEvent.__table__,
                            ],
                        )
                        db.commit()
                        print("[startup] Ensured fieldwork_records / photos / events")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] fieldwork tables create_all (non-critical): {e}")

                    try:
                        from .services.fieldwork_phrases import ensure_fieldwork_phrase_lists

                        ensure_fieldwork_phrase_lists(db, commit=True)
                        print("[startup] Ensured Fieldwork phrase catalogs")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] Fieldwork phrase catalog seed (non-critical): {e}")

                    try:
                        from .models.models import WorkPhaseTemplate

                        Base.metadata.create_all(bind=engine, tables=[WorkPhaseTemplate.__table__])
                        db.commit()
                        print("[startup] Ensured work_phase_templates")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] work_phase_templates create_all (non-critical): {e}")

                    try:
                        for col, col_type in (
                            ("work_phases", "JSON NULL"),
                            (
                                "work_phase_template_id",
                                "UUID NULL REFERENCES work_phase_templates(id) ON DELETE SET NULL",
                            ),
                        ):
                            rows = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_schema = 'public'
                                      AND table_name = 'projects'
                                      AND column_name = :col
                                    LIMIT 1
                                    """
                                ),
                                {"col": col},
                            ).fetchall()
                            if not rows:
                                db.execute(text(f"ALTER TABLE projects ADD COLUMN {col} {col_type}"))
                                db.commit()
                                print(f"[startup] Added projects.{col}")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] projects work_phases columns (non-critical): {e}")

                    # Employee review: assignment snapshot + review_cycles.form_template_id (additive only)
                    try:
                        if _add_column_if_missing(
                            db, "review_assignments", "form_definition_snapshot", "JSONB NULL"
                        ):
                            db.commit()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] review_assignments.form_definition_snapshot (non-critical): {e}")
                    try:
                        rows_rc_ft = db.execute(
                            text(
                                """
                                SELECT 1 FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = 'review_cycles'
                                  AND column_name = 'form_template_id'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows_rc_ft:
                            _add_column_if_missing(db, "review_cycles", "form_template_id", "UUID NULL")
                            db.commit()
                            print("[startup] Added review_cycles.form_template_id (populate via scripts/migrate_review_templates_to_form_templates.sql if upgrading)")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] review_cycles.form_template_id (non-critical): {e}")
                    try:
                        if _add_column_if_missing(db, "review_cycles", "participant_scope", "JSONB NULL"):
                            db.commit()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] review_cycles.participant_scope (non-critical): {e}")
                    try:
                        if _add_column_if_missing(db, "review_cycles", "template_by_department", "JSONB NULL"):
                            db.commit()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] review_cycles.template_by_department (non-critical): {e}")
                    try:
                        if _add_column_if_missing(db, "review_cycles", "director_1on1_schedule", "JSONB NULL"):
                            db.commit()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] review_cycles.director_1on1_schedule (non-critical): {e}")
                    try:
                        if _add_column_if_missing(db, "review_cycles", "director_1on1_slot_config", "JSONB NULL"):
                            db.commit()
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] review_cycles.director_1on1_slot_config (non-critical): {e}")
                    # ORM uses form_template_id only; legacy NOT NULL template_id breaks INSERTs if the column remains
                    try:
                        rows_legacy_tid = db.execute(
                            text(
                                """
                                SELECT 1 FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = 'review_cycles'
                                  AND column_name = 'template_id'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if rows_legacy_tid:
                            rows_ft2 = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_schema = 'public' AND table_name = 'review_cycles'
                                      AND column_name = 'form_template_id'
                                    LIMIT 1
                                    """
                                )
                            ).fetchall()
                            if rows_ft2:
                                db.execute(
                                    text(
                                        """
                                        UPDATE review_cycles
                                        SET form_template_id = template_id
                                        WHERE form_template_id IS NULL AND template_id IS NOT NULL
                                        """
                                    )
                                )
                            db.execute(
                                text("ALTER TABLE review_cycles DROP COLUMN IF EXISTS template_id CASCADE")
                            )
                            db.commit()
                            print("[startup] Dropped legacy review_cycles.template_id (use form_template_id)")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] review_cycles.template_id legacy drop (non-critical): {e}")

                    # Check for source_attendance_id column in project_time_entries
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'project_time_entries'
                              AND column_name = 'source_attendance_id'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE project_time_entries ADD COLUMN source_attendance_id UUID NULL"))
                        try:
                            db.execute(text("CREATE INDEX IF NOT EXISTS idx_project_time_entries_source_attendance_id ON project_time_entries(source_attendance_id)"))
                        except Exception:
                            pass
                        try:
                            db.execute(
                                text(
                                    """
                                    ALTER TABLE project_time_entries
                                    ADD CONSTRAINT fk_project_time_entries_source_attendance
                                    FOREIGN KEY (source_attendance_id)
                                    REFERENCES attendance(id)
                                    ON DELETE SET NULL
                                    """
                                )
                            )
                        except Exception:
                            pass
                        db.commit()

                    try:
                        from .models.models import WorkType as _WorkType

                        Base.metadata.create_all(bind=engine, tables=[_WorkType.__table__])
                    except Exception as _e:
                        print(f"[startup] work_types create_all (non-critical): {_e}")

                    for _col, _ddl in (
                        ("project_id", "UUID NULL"),
                        ("predefined_job_code", "VARCHAR(20) NULL"),
                        ("work_type_id", "UUID NULL"),
                        ("entry_kind", "VARCHAR(20) NOT NULL DEFAULT 'clock'"),
                        ("declared_hours", "NUMERIC(10, 2) NULL"),
                        ("updated_at", "TIMESTAMPTZ NULL"),
                        ("updated_by", "UUID NULL"),
                        ("sage_state", "VARCHAR(20) NOT NULL DEFAULT 'none'"),
                        ("sage_source_key", "VARCHAR(20) NULL"),
                        ("sage_rec_id", "VARCHAR(40) NULL"),
                        ("sage_error", "TEXT NULL"),
                        ("sage_synced_at", "TIMESTAMPTZ NULL"),
                        ("sage_paid_at", "TIMESTAMPTZ NULL"),
                        ("sage_urgent", "BOOLEAN NOT NULL DEFAULT FALSE"),
                        ("external_ref", "VARCHAR(80) NULL"),
                    ):
                        try:
                            if _add_column_if_missing(db, "attendance", _col, _ddl):
                                db.commit()
                        except Exception as _e:
                            db.rollback()
                            print(f"[startup] attendance.{_col} (non-critical): {_e}")

                    try:
                        db.execute(
                            text(
                                "CREATE INDEX IF NOT EXISTS idx_attendance_project_id ON attendance(project_id)"
                            )
                        )
                        db.execute(
                            text(
                                "CREATE INDEX IF NOT EXISTS idx_attendance_work_type_id ON attendance(work_type_id)"
                            )
                        )
                        db.execute(
                            text(
                                "CREATE INDEX IF NOT EXISTS idx_attendance_predefined_job_code ON attendance(predefined_job_code)"
                            )
                        )
                        db.execute(
                            text(
                                "CREATE INDEX IF NOT EXISTS idx_attendance_sage_state ON attendance(sage_state)"
                            )
                        )
                        db.execute(
                            text(
                                "CREATE UNIQUE INDEX IF NOT EXISTS idx_attendance_external_ref ON attendance(external_ref)"
                            )
                        )
                        db.commit()
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] attendance period indexes (non-critical): {_e}")

                    try:
                        from .models.models import VeriClockEmployeeMap as _VeriClockEmployeeMap

                        Base.metadata.create_all(bind=engine, tables=[_VeriClockEmployeeMap.__table__])
                    except Exception as _e:
                        print(f"[startup] vericlock_employee_maps create_all (non-critical): {_e}")

                    try:
                        from .models.models import VeriClockJobMap as _VeriClockJobMap

                        Base.metadata.create_all(bind=engine, tables=[_VeriClockJobMap.__table__])
                    except Exception as _e:
                        print(f"[startup] vericlock_job_maps create_all (non-critical): {_e}")

                    try:
                        db.execute(
                            text(
                                """
                                DO $$ BEGIN
                                  ALTER TABLE attendance
                                    ADD CONSTRAINT fk_attendance_project_id
                                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL;
                                EXCEPTION WHEN duplicate_object THEN NULL;
                                END $$;
                                """
                            )
                        )
                        db.execute(
                            text(
                                """
                                DO $$ BEGIN
                                  ALTER TABLE attendance
                                    ADD CONSTRAINT fk_attendance_work_type_id
                                    FOREIGN KEY (work_type_id) REFERENCES work_types(id) ON DELETE SET NULL;
                                EXCEPTION WHEN duplicate_object THEN NULL;
                                END $$;
                                """
                            )
                        )
                        db.execute(
                            text(
                                """
                                DO $$ BEGIN
                                  ALTER TABLE attendance
                                    ADD CONSTRAINT fk_attendance_updated_by
                                    FOREIGN KEY (updated_by) REFERENCES users(id) ON DELETE SET NULL;
                                EXCEPTION WHEN duplicate_object THEN NULL;
                                END $$;
                                """
                            )
                        )
                        db.commit()
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] attendance period FKs (non-critical): {_e}")

                    try:
                        db.execute(
                            text(
                                """
                                CREATE UNIQUE INDEX IF NOT EXISTS uq_project_time_entries_source_attendance_id
                                ON project_time_entries(source_attendance_id)
                                """
                            )
                        )
                        db.commit()
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] project_time_entries unique source_attendance_id (non-critical): {_e}")

                    try:
                        from .services.service_items import ensure_service_items_list as _ensure_si

                        _ensure_si(db)
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] work_types seed (non-critical): {_e}")

                    try:
                        from .services.job_types import ensure_job_types_list as _ensure_jt

                        _ensure_jt(db)
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] job_types seed (non-critical): {_e}")

                    # Check for cloth_size and cloth_sizes_custom columns in employee_profiles
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'employee_profiles'
                              AND column_name = 'cloth_size'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE employee_profiles ADD COLUMN cloth_size VARCHAR(50) NULL"))

                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'employee_profiles'
                              AND column_name = 'cloth_sizes_custom'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE employee_profiles ADD COLUMN cloth_sizes_custom JSON NULL"))

                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'employee_profiles'
                              AND column_name = 'bamboo_files_last_sync_at'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(
                            text(
                                "ALTER TABLE employee_profiles ADD COLUMN bamboo_files_last_sync_at TIMESTAMPTZ NULL"
                            )
                        )

                    for _col, _ddl in (
                        ("drivers_license_number", "VARCHAR(100) NULL"),
                        ("drivers_license_jurisdiction", "VARCHAR(10) NULL"),
                        ("drivers_license_class", "VARCHAR(100) NULL"),
                        ("drivers_license_issue_date", "TIMESTAMPTZ NULL"),
                        ("drivers_license_expiry_date", "TIMESTAMPTZ NULL"),
                        ("drivers_license_conditions", "VARCHAR(500) NULL"),
                        ("drivers_license_updated_at", "TIMESTAMPTZ NULL"),
                        ("drivers_license_last_requested_at", "TIMESTAMPTZ NULL"),
                        ("permit_file_id", "UUID NULL"),
                        ("pr_card_file_id", "UUID NULL"),
                    ):
                        rows = db.execute(
                            text(
                                f"""
                                SELECT 1
                                FROM information_schema.columns
                                WHERE table_name = 'employee_profiles'
                                  AND column_name = '{_col}'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows:
                            db.execute(
                                text(f"ALTER TABLE employee_profiles ADD COLUMN {_col} {_ddl}")
                            )

                    for _tbl, _col, _ddl in (
                        ("employee_profiles", "onboarding_document_ids", "JSON NULL"),
                        ("employee_profiles", "invite_additional_documents", "JSON NULL"),
                        ("employee_profiles", "invite_additional_documents_applied_at", "TIMESTAMPTZ NULL"),
                        ("employee_profiles", "invited_by_user_id", "UUID NULL"),
                        ("employee_profiles", "invited_from_ip", "VARCHAR(100) NULL"),
                        ("employee_profiles", "needs_register_hours", "BOOLEAN NOT NULL DEFAULT FALSE"),
                        ("invites", "document_ids", "JSON NULL"),
                        ("invites", "additional_documents", "JSON NULL"),
                        ("invites", "created_from_ip", "VARCHAR(100) NULL"),
                    ):
                        rows = db.execute(
                            text(
                                f"""
                                SELECT 1
                                FROM information_schema.columns
                                WHERE table_name = '{_tbl}'
                                  AND column_name = '{_col}'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows:
                            db.execute(text(f"ALTER TABLE {_tbl} ADD COLUMN {_col} {_ddl}"))
                            print(f"[startup] Added {_tbl}.{_col}")

                    db.commit()

                    try:
                        from .services.employment_type import backfill_employment_pay_split

                        n_employment = backfill_employment_pay_split(db)
                        db.commit()
                        if n_employment:
                            print(f"[startup] split employment type and pay type on {n_employment} rows")
                    except Exception as e:
                        print(f"[startup] employment_type backfill (non-critical): {e}")
                        db.rollback()

                    # Check for project_division_percentages column in projects
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'project_division_percentages'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN project_division_percentages JSON NULL"))
                        db.commit()
                        print("[startup] Added project_division_percentages column to projects table")

                    # Check for estimator_ids column in projects
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'estimator_ids'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN estimator_ids JSON NULL"))
                        db.commit()
                        print("[startup] Added estimator_ids column to projects table")

                    # Check for project_admin_id column in projects
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'project_admin_id'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN project_admin_id UUID NULL"))
                        db.commit()
                        print("[startup] Added project_admin_id column to projects table")

                    # Awarded date (set on opportunity → project conversion; editable via API)
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'date_awarded'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN date_awarded TIMESTAMPTZ NULL"))
                        db.commit()
                        print("[startup] Added date_awarded column to projects table")

                    # First Sent to Customer timestamp for bid follow-up reminders
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'sent_to_customer_at'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN sent_to_customer_at TIMESTAMPTZ NULL"))
                        db.commit()
                        print("[startup] Added sent_to_customer_at column to projects table")

                    # Awarded related customer (bid winner among related_client_ids)
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'awarded_related_client_id'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN awarded_related_client_id UUID NULL"))
                        db.commit()
                        print("[startup] Added awarded_related_client_id column to projects table")

                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'awarded_related_client_ids'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN awarded_related_client_ids JSON NULL"))
                        db.commit()
                        print("[startup] Added awarded_related_client_ids column to projects table")

                    # ACL visibility ownership on projects
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'created_by_user_id'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(
                            text(
                                "ALTER TABLE projects ADD COLUMN created_by_user_id UUID NULL REFERENCES users(id) ON DELETE SET NULL"
                            )
                        )
                        try:
                            db.execute(text("CREATE INDEX IF NOT EXISTS idx_projects_created_by_user_id ON projects(created_by_user_id)"))
                        except Exception:
                            pass
                        db.commit()
                        print("[startup] Added created_by_user_id column to projects table")

                    db.execute(
                        text(
                            """
                            CREATE TABLE IF NOT EXISTS project_members (
                                id UUID PRIMARY KEY,
                                project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                                member_role VARCHAR(50),
                                created_at TIMESTAMPTZ DEFAULT NOW(),
                                added_by_user_id UUID REFERENCES users(id) ON DELETE SET NULL
                            )
                            """
                        )
                    )
                    try:
                        db.execute(
                            text(
                                "CREATE UNIQUE INDEX IF NOT EXISTS uq_project_members_project_user ON project_members(project_id, user_id)"
                            )
                        )
                        db.execute(text("CREATE INDEX IF NOT EXISTS idx_project_members_project_id ON project_members(project_id)"))
                        db.execute(text("CREATE INDEX IF NOT EXISTS idx_project_members_user_id ON project_members(user_id)"))
                    except Exception:
                        pass
                    db.commit()

                    # Business line: Construction vs Repairs & Maintenance
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'projects'
                              AND column_name = 'business_line'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE projects ADD COLUMN business_line VARCHAR(50) NULL"))
                        try:
                            db.execute(text("CREATE INDEX IF NOT EXISTS idx_projects_business_line ON projects(business_line)"))
                        except Exception:
                            pass
                        db.commit()
                        print("[startup] Added business_line column to projects table")
                    try:
                        from .services.business_line import backfill_business_line_column

                        n_null = db.execute(text("SELECT COUNT(*) FROM projects WHERE business_line IS NULL")).scalar() or 0
                        if int(n_null) > 0:
                            backfill_business_line_column(db, do_commit=False)
                            db.execute(text("UPDATE projects SET business_line = 'construction' WHERE business_line IS NULL"))
                        db.execute(text("ALTER TABLE projects ALTER COLUMN business_line SET DEFAULT 'construction'"))
                        try:
                            db.execute(text("ALTER TABLE projects ALTER COLUMN business_line SET NOT NULL"))
                        except Exception:
                            pass
                        try:
                            db.execute(text("CREATE INDEX IF NOT EXISTS idx_projects_business_line ON projects(business_line)"))
                        except Exception:
                            pass
                        db.commit()
                        print("[startup] business_line backfill / constraints OK")
                    except Exception as e:
                        print(f"[startup] business_line migration (non-critical): {e}")
                        db.rollback()

                    try:
                        rows2 = db.execute(
                            text(
                                """
                                SELECT 1
                                FROM information_schema.columns
                                WHERE table_name = 'projects'
                                  AND column_name = 'related_leak_investigation_id'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows2:
                            db.execute(
                                text(
                                    "ALTER TABLE projects ADD COLUMN related_leak_investigation_id UUID NULL REFERENCES projects(id) ON DELETE SET NULL"
                                )
                            )
                            try:
                                db.execute(
                                    text(
                                        "CREATE INDEX IF NOT EXISTS idx_projects_related_leak_investigation_id ON projects(related_leak_investigation_id)"
                                    )
                                )
                            except Exception:
                                pass
                            db.commit()
                            print("[startup] Added related_leak_investigation_id column to projects table")
                    except Exception as e:
                        print(f"[startup] leak investigation columns (non-critical): {e}")
                        db.rollback()

                    try:
                        rows_src = db.execute(
                            text(
                                """
                                SELECT 1
                                FROM information_schema.columns
                                WHERE table_name = 'projects'
                                  AND column_name = 'source_production_project_id'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows_src:
                            db.execute(
                                text(
                                    "ALTER TABLE projects ADD COLUMN source_production_project_id UUID NULL REFERENCES projects(id) ON DELETE SET NULL"
                                )
                            )
                            try:
                                db.execute(
                                    text(
                                        "CREATE INDEX IF NOT EXISTS idx_projects_source_production_project_id ON projects(source_production_project_id)"
                                    )
                                )
                            except Exception:
                                pass
                            db.commit()
                            print("[startup] Added source_production_project_id column to projects table")
                    except Exception as e:
                        print(f"[startup] source_production_project_id migration (non-critical): {e}")
                        db.rollback()

                    # Project geocoding metadata columns
                    try:
                        geocoding_cols = [
                            ("geocoded_address", "VARCHAR(500) NULL"),
                            ("geocoding_status", "VARCHAR(20) NULL"),
                            ("geocoded_at", "TIMESTAMPTZ NULL"),
                            ("geocoding_error", "VARCHAR(500) NULL"),
                        ]
                        for col, col_type in geocoding_cols:
                            rows = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_name = 'projects' AND column_name = :col LIMIT 1
                                    """
                                ),
                                {"col": col},
                            ).fetchall()
                            if not rows:
                                db.execute(text(f"ALTER TABLE projects ADD COLUMN {col} {col_type}"))
                                db.commit()
                                print(f"[startup] Added projects.{col}")
                        try:
                            db.execute(
                                text(
                                    """
                                    CREATE INDEX IF NOT EXISTS ix_projects_lat_lng
                                    ON projects (lat, lng)
                                    WHERE lat IS NOT NULL AND lng IS NOT NULL AND deleted_at IS NULL
                                    """
                                )
                            )
                            db.commit()
                        except Exception:
                            db.rollback()
                    except Exception as e:
                        print(f"[startup] project geocoding columns (non-critical): {e}")
                        db.rollback()

                    # Project + client billing snapshot columns
                    try:
                        client_billing_cols = [
                            ("billing_contact", "VARCHAR(255) NULL"),
                            ("invoice_to", "VARCHAR(255) NULL"),
                        ]
                        for col, col_type in client_billing_cols:
                            rows = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_name = 'clients' AND column_name = :col LIMIT 1
                                    """
                                ),
                                {"col": col},
                            ).fetchall()
                            if not rows:
                                db.execute(text(f"ALTER TABLE clients ADD COLUMN {col} {col_type}"))
                                db.commit()
                                print(f"[startup] Added clients.{col}")

                        project_billing_cols = [
                            ("purchase_order_number", "VARCHAR(100) NULL"),
                            ("billing_contact", "VARCHAR(255) NULL"),
                            ("invoice_to", "VARCHAR(255) NULL"),
                            ("billing_email", "VARCHAR(255) NULL"),
                            ("po_required", "BOOLEAN DEFAULT false"),
                            ("billing_address_line1", "VARCHAR(255) NULL"),
                            ("billing_address_line2", "VARCHAR(255) NULL"),
                            ("billing_city", "VARCHAR(100) NULL"),
                            ("billing_province", "VARCHAR(100) NULL"),
                            ("billing_postal_code", "VARCHAR(50) NULL"),
                            ("billing_country", "VARCHAR(100) NULL"),
                        ]
                        for col, col_type in project_billing_cols:
                            rows = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_name = 'projects' AND column_name = :col LIMIT 1
                                    """
                                ),
                                {"col": col},
                            ).fetchall()
                            if not rows:
                                db.execute(text(f"ALTER TABLE projects ADD COLUMN {col} {col_type}"))
                                db.commit()
                                print(f"[startup] Added projects.{col}")

                        project_field_brief_cols = [
                            ("scope_of_work", "TEXT NULL"),
                            ("job_completion_estimate", "VARCHAR(500) NULL"),
                            ("crew_material_list", "JSON NULL"),
                        ]
                        for col, col_type in project_field_brief_cols:
                            rows = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_name = 'projects' AND column_name = :col LIMIT 1
                                    """
                                ),
                                {"col": col},
                            ).fetchall()
                            if not rows:
                                db.execute(text(f"ALTER TABLE projects ADD COLUMN {col} {col_type}"))
                                db.commit()
                                print(f"[startup] Added projects.{col}")

                        project_number_rows = db.execute(
                            text(
                                """
                                SELECT 1 FROM information_schema.columns
                                WHERE table_name = 'projects' AND column_name = 'project_number' LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not project_number_rows:
                            db.execute(text("ALTER TABLE projects ADD COLUMN project_number VARCHAR(100) NULL"))
                            db.commit()
                            print("[startup] Added projects.project_number")

                        # Backfill active projects (not opportunities / leak investigations)
                        try:
                            from .services.billing_snapshot import billing_snapshot_from_client
                            from .models.models import Client as ClientModel, Project as ProjectModel

                            candidates = (
                                db.query(ProjectModel)
                                .filter(
                                    ProjectModel.deleted_at.is_(None),
                                    ProjectModel.is_bidding.is_(False),
                                    ProjectModel.client_id.isnot(None),
                                    ProjectModel.billing_email.is_(None),
                                    ProjectModel.billing_contact.is_(None),
                                    ProjectModel.invoice_to.is_(None),
                                )
                                .all()
                            )
                            for proj in candidates:
                                client_row = (
                                    db.query(ClientModel).filter(ClientModel.id == proj.client_id).first()
                                )
                                if not client_row:
                                    continue
                                snap = billing_snapshot_from_client(client_row)
                                for k, v in snap.items():
                                    setattr(proj, k, v)
                            if candidates:
                                db.commit()
                                print(f"[startup] Backfilled billing snapshot on {len(candidates)} project(s)")
                        except Exception as e:
                            print(f"[startup] project billing backfill (non-critical): {e}")
                            db.rollback()
                    except Exception as e:
                        print(f"[startup] billing columns migration (non-critical): {e}")
                        db.rollback()

                    # Check for project_id column in user_documents
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'user_documents'
                              AND column_name = 'project_id'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(text("ALTER TABLE user_documents ADD COLUMN project_id UUID NULL REFERENCES projects(id) ON DELETE SET NULL"))
                        try:
                            db.execute(text("CREATE INDEX IF NOT EXISTS idx_user_documents_project_id ON user_documents(project_id)"))
                        except Exception:
                            pass
                        db.commit()
                        print("[startup] Added project_id column to user_documents table")

                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_name = 'user_documents' LIMIT 1"
                            )
                        ).fetchall() and not db.execute(
                            text(
                                "SELECT 1 FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'user_documents' "
                                "AND column_name = 'subject_user_id' LIMIT 1"
                            )
                        ).fetchall():
                            db.execute(
                                text(
                                    "ALTER TABLE user_documents ADD COLUMN subject_user_id UUID NULL "
                                    "REFERENCES users(id) ON DELETE SET NULL"
                                )
                            )
                            try:
                                db.execute(
                                    text(
                                        "CREATE INDEX IF NOT EXISTS idx_user_documents_subject_user_id "
                                        "ON user_documents(subject_user_id)"
                                    )
                                )
                            except Exception:
                                pass
                            db.commit()
                            print("[startup] Added subject_user_id column to user_documents table")
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] user_documents.subject_user_id (non-critical): {_e}")

                    # Create document_types table
                    db.execute(text("""
                        CREATE TABLE IF NOT EXISTS document_types (
                            id UUID PRIMARY KEY,
                            name VARCHAR(255) NOT NULL,
                            description VARCHAR(500),
                            category VARCHAR(100),
                            page_templates JSON,
                            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                        )
                    """))
                    db.commit()
                    try:
                        rows = db.execute(text(
                            "SELECT 1 FROM information_schema.columns WHERE table_name = 'document_types' AND column_name = 'category' LIMIT 1"
                        )).fetchall()
                        if not rows:
                            db.execute(text("ALTER TABLE document_types ADD COLUMN category VARCHAR(100)"))
                            db.commit()
                            print("[startup] Added category column to document_types table")
                    except Exception:
                        pass
                    print("[startup] document_types table ready")
                    try:
                        if not db.execute(
                            text(
                                "SELECT 1 FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'document_types' "
                                "AND column_name = 'signer_roles' LIMIT 1"
                            )
                        ).fetchall():
                            db.execute(text("ALTER TABLE document_types ADD COLUMN signer_roles JSON"))
                            db.commit()
                            print("[startup] Added document_types.signer_roles")
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] document_types.signer_roles (non-critical): {_e}")
                    try:
                        if not db.execute(
                            text(
                                "SELECT 1 FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'document_types' "
                                "AND column_name = 'valid_for_field_report' LIMIT 1"
                            )
                        ).fetchall():
                            db.execute(
                                text(
                                    "ALTER TABLE document_types "
                                    "ADD COLUMN valid_for_field_report BOOLEAN NOT NULL DEFAULT false"
                                )
                            )
                            db.commit()
                            print("[startup] Added document_types.valid_for_field_report")
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] document_types.valid_for_field_report (non-critical): {_e}")

                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_name = 'user_documents' LIMIT 1"
                            )
                        ).fetchall() and not db.execute(
                            text(
                                "SELECT 1 FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'user_documents' "
                                "AND column_name = 'signer_roles' LIMIT 1"
                            )
                        ).fetchall():
                            db.execute(text("ALTER TABLE user_documents ADD COLUMN signer_roles JSON"))
                            db.commit()
                            print("[startup] Added user_documents.signer_roles")
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] user_documents.signer_roles (non-critical): {_e}")

                    rows = db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables WHERE table_name = 'document_signature_templates' LIMIT 1"
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import DocumentSignatureTemplate

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[DocumentSignatureTemplate.__table__],
                        )
                        db.commit()
                        print("[startup] Created document_signature_templates table")

                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_name = 'user_documents' LIMIT 1"
                            )
                        ).fetchall() and not db.execute(
                            text(
                                "SELECT 1 FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'user_documents' "
                                "AND column_name = 'signature_template_id' LIMIT 1"
                            )
                        ).fetchall():
                            db.execute(
                                text(
                                    "ALTER TABLE user_documents ADD COLUMN signature_template_id UUID NULL "
                                    "REFERENCES document_signature_templates(id) ON DELETE SET NULL"
                                )
                            )
                            db.execute(
                                text(
                                    "CREATE INDEX IF NOT EXISTS idx_user_documents_signature_template_id "
                                    "ON user_documents(signature_template_id)"
                                )
                            )
                            db.commit()
                            print("[startup] Added user_documents.signature_template_id")
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] user_documents.signature_template_id (non-critical): {_e}")

                    rows = db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables WHERE table_name = 'document_signature_requests' LIMIT 1"
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import DocumentSignatureRequest

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[DocumentSignatureRequest.__table__],
                        )
                        db.commit()
                        print("[startup] Created document_signature_requests table")

                    if db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables WHERE table_name = 'document_signature_requests' LIMIT 1"
                        )
                    ).fetchall():
                        if not db.execute(
                            text(
                                "SELECT 1 FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'document_signature_requests' "
                                "AND column_name = 'current_pdf_file_id' LIMIT 1"
                            )
                        ).fetchall():
                            db.execute(
                                text(
                                    "ALTER TABLE document_signature_requests "
                                    "ADD COLUMN current_pdf_file_id UUID REFERENCES file_objects(id) ON DELETE SET NULL"
                                )
                            )
                            db.execute(
                                text(
                                    "UPDATE document_signature_requests "
                                    "SET current_pdf_file_id = source_pdf_file_id "
                                    "WHERE current_pdf_file_id IS NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Added document_signature_requests.current_pdf_file_id")

                    if not db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables "
                            "WHERE table_name = 'document_signature_participants' LIMIT 1"
                        )
                    ).fetchall():
                        from .models.models import DocumentSignatureParticipant

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[DocumentSignatureParticipant.__table__],
                        )
                        db.commit()
                        print("[startup] Created document_signature_participants table")
                        # Backfill: one employee participant from legacy signer_user_id
                        try:
                            db.execute(
                                text(
                                    """
                                    INSERT INTO document_signature_participants
                                        (id, request_id, role, signer_user_id, sort_order, status, signed_at, created_at)
                                    SELECT gen_random_uuid(), r.id, 'employee', r.signer_user_id, 0,
                                           CASE WHEN r.status = 'signed' THEN 'signed' ELSE 'ready' END,
                                           r.signed_at, COALESCE(r.created_at, NOW())
                                    FROM document_signature_requests r
                                    WHERE NOT EXISTS (
                                        SELECT 1 FROM document_signature_participants p WHERE p.request_id = r.id
                                    )
                                    """
                                )
                            )
                            db.commit()
                            print("[startup] Backfilled document_signature_participants from signer_user_id")
                        except Exception as _e:
                            db.rollback()
                            print(f"[startup] document_signature_participants backfill (non-critical): {_e}")

                    if db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables "
                            "WHERE table_name = 'document_signature_participants' LIMIT 1"
                        )
                    ).fetchall():
                        try:
                            col = db.execute(
                                text(
                                    "SELECT character_maximum_length FROM information_schema.columns "
                                    "WHERE table_schema = 'public' AND table_name = 'document_signature_participants' "
                                    "AND column_name = 'role' LIMIT 1"
                                )
                            ).fetchone()
                            if col and col[0] is not None and int(col[0]) < 64:
                                db.execute(
                                    text(
                                        "ALTER TABLE document_signature_participants "
                                        "ALTER COLUMN role TYPE VARCHAR(64)"
                                    )
                                )
                                db.commit()
                                print("[startup] Widened document_signature_participants.role to VARCHAR(64)")
                        except Exception as _e:
                            db.rollback()
                            print(f"[startup] widen participants.role (non-critical): {_e}")
                        try:
                            if not db.execute(
                                text(
                                    "SELECT 1 FROM information_schema.columns "
                                    "WHERE table_schema = 'public' AND table_name = 'document_signature_participants' "
                                    "AND column_name = 'role_label' LIMIT 1"
                                )
                            ).fetchall():
                                db.execute(
                                    text(
                                        "ALTER TABLE document_signature_participants "
                                        "ADD COLUMN role_label VARCHAR(120)"
                                    )
                                )
                                db.commit()
                                print("[startup] Added document_signature_participants.role_label")
                        except Exception as _e:
                            db.rollback()
                            print(f"[startup] participants.role_label (non-critical): {_e}")
                        try:
                            if not db.execute(
                                text(
                                    "SELECT 1 FROM information_schema.columns "
                                    "WHERE table_schema = 'public' AND table_name = 'document_signature_participants' "
                                    "AND column_name = 'ip_address' LIMIT 1"
                                )
                            ).fetchall():
                                db.execute(
                                    text(
                                        "ALTER TABLE document_signature_participants "
                                        "ADD COLUMN ip_address VARCHAR(100)"
                                    )
                                )
                                db.commit()
                                print("[startup] Added document_signature_participants.ip_address")
                        except Exception as _e:
                            db.rollback()
                            print(f"[startup] participants.ip_address (non-critical): {_e}")
                        try:
                            if not db.execute(
                                text(
                                    "SELECT 1 FROM information_schema.columns "
                                    "WHERE table_schema = 'public' AND table_name = 'document_signature_participants' "
                                    "AND column_name = 'user_agent' LIMIT 1"
                                )
                            ).fetchall():
                                db.execute(
                                    text(
                                        "ALTER TABLE document_signature_participants "
                                        "ADD COLUMN user_agent VARCHAR(512)"
                                    )
                                )
                                db.commit()
                                print("[startup] Added document_signature_participants.user_agent")
                        except Exception as _e:
                            db.rollback()
                            print(f"[startup] participants.user_agent (non-critical): {_e}")

                    # Signature reform — additive columns only (P.14)
                    if db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables WHERE table_name = 'document_signature_requests' LIMIT 1"
                        )
                    ).fetchall():
                        sig_req_cols = [
                            ("signing_deadline_days", "INTEGER"),
                            ("block_hub_access", "BOOLEAN NOT NULL DEFAULT FALSE"),
                            ("message_to_signers", "VARCHAR(4000)"),
                            ("cancelled_at", "TIMESTAMPTZ"),
                            ("cancelled_by_id", "UUID REFERENCES users(id) ON DELETE SET NULL"),
                            ("origin", "VARCHAR(32)"),
                            ("requester_ip", "VARCHAR(100)"),
                            (
                                "onboarding_base_document_id",
                                "UUID REFERENCES onboarding_base_documents(id) ON DELETE SET NULL",
                            ),
                        ]
                        for col_name, col_type in sig_req_cols:
                            try:
                                if not db.execute(
                                    text(
                                        "SELECT 1 FROM information_schema.columns "
                                        "WHERE table_schema = 'public' AND table_name = 'document_signature_requests' "
                                        f"AND column_name = '{col_name}' LIMIT 1"
                                    )
                                ).fetchall():
                                    db.execute(
                                        text(
                                            f"ALTER TABLE document_signature_requests ADD COLUMN {col_name} {col_type}"
                                        )
                                    )
                                    db.commit()
                                    print(f"[startup] Added document_signature_requests.{col_name}")
                            except Exception as _e:
                                db.rollback()
                                print(f"[startup] document_signature_requests.{col_name} (non-critical): {_e}")

                    if db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables "
                            "WHERE table_name = 'document_signature_participants' LIMIT 1"
                        )
                    ).fetchall():
                        for col_name, col_type in [
                            ("available_at", "TIMESTAMPTZ"),
                            ("deadline_at", "TIMESTAMPTZ"),
                        ]:
                            try:
                                if not db.execute(
                                    text(
                                        "SELECT 1 FROM information_schema.columns "
                                        "WHERE table_schema = 'public' AND table_name = 'document_signature_participants' "
                                        f"AND column_name = '{col_name}' LIMIT 1"
                                    )
                                ).fetchall():
                                    db.execute(
                                        text(
                                            f"ALTER TABLE document_signature_participants ADD COLUMN {col_name} {col_type}"
                                        )
                                    )
                                    db.commit()
                                    print(f"[startup] Added document_signature_participants.{col_name}")
                            except Exception as _e:
                                db.rollback()
                                print(f"[startup] document_signature_participants.{col_name} (non-critical): {_e}")
                        try:
                            if not db.execute(
                                text(
                                    "SELECT 1 FROM pg_indexes WHERE indexname = 'ix_doc_sig_part_signer_ready'"
                                )
                            ).fetchall():
                                db.execute(
                                    text(
                                        "CREATE INDEX ix_doc_sig_part_signer_ready "
                                        "ON document_signature_participants (signer_user_id, status) "
                                        "WHERE status = 'ready'"
                                    )
                                )
                                db.commit()
                                print("[startup] Created ix_doc_sig_part_signer_ready")
                        except Exception as _e:
                            db.rollback()
                            print(f"[startup] ix_doc_sig_part_signer_ready (non-critical): {_e}")

                    # Onboarding (Step 2 documents, packages, signing)
                    rows = db.execute(
                        text(
                            "SELECT 1 FROM information_schema.tables WHERE table_name = 'onboarding_base_documents' LIMIT 1"
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import (
                            OnboardingAssignment,
                            OnboardingAssignmentItem,
                            OnboardingBaseDocument,
                            OnboardingPackage,
                            OnboardingPackageItem,
                            OnboardingSignedDocument,
                            OnboardingTrigger,
                        )

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                OnboardingBaseDocument.__table__,
                                OnboardingPackage.__table__,
                                OnboardingPackageItem.__table__,
                                OnboardingTrigger.__table__,
                                OnboardingAssignment.__table__,
                                OnboardingAssignmentItem.__table__,
                                OnboardingSignedDocument.__table__,
                            ],
                        )
                        db.commit()
                        print("[startup] Created onboarding_* tables")

                    def _onb_col(table: str, col: str) -> bool:
                        return bool(
                            db.execute(
                                text(
                                    "SELECT 1 FROM information_schema.columns "
                                    "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c LIMIT 1"
                                ),
                                {"t": table, "c": col},
                            ).fetchall()
                        )

                    if db.execute(
                        text("SELECT 1 FROM information_schema.tables WHERE table_name = 'onboarding_package_items' LIMIT 1")
                    ).fetchall():
                        for tbl, col, ddl in [
                            ("onboarding_package_items", "display_name", "VARCHAR(255)"),
                            ("onboarding_package_items", "notification_message", "VARCHAR(4000)"),
                            ("onboarding_package_items", "delivery_mode", "VARCHAR(20) NOT NULL DEFAULT 'on_hire'"),
                            ("onboarding_package_items", "delivery_amount", "INTEGER"),
                            ("onboarding_package_items", "delivery_unit", "VARCHAR(16)"),
                            ("onboarding_package_items", "delivery_direction", "VARCHAR(16)"),
                            (
                                "onboarding_package_items",
                                "requires_signature",
                                "BOOLEAN NOT NULL DEFAULT true",
                            ),
                            ("onboarding_package_items", "notification_policy", "JSONB"),
                        ]:
                            if not _onb_col(tbl, col):
                                db.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added {tbl}.{col}")
                        if not _onb_col("onboarding_package_items", "applies_to_mode") and not _onb_col(
                            "onboarding_package_items", "recipient_scope"
                        ):
                            db.execute(text("ALTER TABLE onboarding_package_items ADD COLUMN applies_to_mode VARCHAR(20)"))
                            db.execute(text("ALTER TABLE onboarding_package_items ADD COLUMN applies_to_division_ids JSONB"))
                            db.commit()
                            print("[startup] Added onboarding_package_items applies_to_* (legacy)")
                            import json as _json

                            pkg_rows = db.execute(text("SELECT id FROM onboarding_packages")).fetchall()
                            for (pid,) in pkg_rows:
                                tr = db.execute(
                                    text(
                                        "SELECT condition_type, condition_value FROM onboarding_triggers WHERE package_id = :p"
                                    ),
                                    {"p": pid},
                                ).fetchall()
                                item_rows = db.execute(
                                    text("SELECT id FROM onboarding_package_items WHERE package_id = :p"),
                                    {"p": pid},
                                ).fetchall()
                                if not item_rows:
                                    continue
                                has_all = any((str(t[0] or "").lower() == "all") for t in tr)
                                if has_all:
                                    mode, div_json = "all", "[]"
                                elif tr:
                                    union_ids = []
                                    seen = set()
                                    for t in tr:
                                        if str(t[0] or "").lower() != "division":
                                            continue
                                        cv = t[1]
                                        if isinstance(cv, str):
                                            try:
                                                cv = _json.loads(cv) if cv else {}
                                            except Exception:
                                                cv = {}
                                        elif not isinstance(cv, dict):
                                            cv = {}
                                        for x in cv.get("division_ids") or []:
                                            s = str(x)
                                            if s not in seen:
                                                seen.add(s)
                                                union_ids.append(s)
                                    mode = "division"
                                    div_json = _json.dumps(union_ids)
                                else:
                                    mode = "division"
                                    div_json = "[]"
                                db.execute(
                                    text(
                                        """
                                        UPDATE onboarding_package_items
                                        SET applies_to_mode = :m,
                                            applies_to_division_ids = CAST(:j AS JSONB)
                                        WHERE package_id = :p
                                        """
                                    ),
                                    {"m": mode, "j": div_json, "p": pid},
                                )
                            db.execute(
                                text(
                                    "UPDATE onboarding_package_items SET applies_to_mode = 'all' "
                                    "WHERE applies_to_mode IS NULL"
                                )
                            )
                            db.execute(
                                text(
                                    "UPDATE onboarding_package_items SET applies_to_division_ids = '[]'::jsonb "
                                    "WHERE applies_to_division_ids IS NULL"
                                )
                            )
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_package_items ALTER COLUMN applies_to_mode SET DEFAULT 'all'"
                                )
                            )
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_package_items ALTER COLUMN applies_to_mode SET NOT NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Migrated package item applies_to from triggers (legacy)")
                        if not _onb_col("onboarding_package_items", "recipient_scope"):
                            db.execute(
                                text("ALTER TABLE onboarding_package_items ADD COLUMN recipient_scope VARCHAR(24)")
                            )
                            db.execute(text("ALTER TABLE onboarding_package_items ADD COLUMN recipient_user_ids JSONB"))
                            db.commit()
                            has_applies = _onb_col("onboarding_package_items", "applies_to_mode")
                            has_assign = _onb_col("onboarding_package_items", "assign_to")
                            if has_applies and has_assign:
                                db.execute(
                                    text(
                                        """
                                        UPDATE onboarding_package_items SET
                                          recipient_user_ids = '[]'::jsonb,
                                          recipient_scope = CASE
                                            WHEN LOWER(TRIM(COALESCE(applies_to_mode, 'all'))) = 'division'
                                              THEN 'specific_users'
                                            WHEN LOWER(TRIM(COALESCE(assign_to, 'employee'))) = 'manager'
                                              THEN 'specific_users'
                                            ELSE 'everyone'
                                          END
                                        """
                                    )
                                )
                            elif has_applies:
                                db.execute(
                                    text(
                                        """
                                        UPDATE onboarding_package_items SET
                                          recipient_user_ids = '[]'::jsonb,
                                          recipient_scope = CASE
                                            WHEN LOWER(TRIM(COALESCE(applies_to_mode, 'all'))) = 'division'
                                              THEN 'specific_users'
                                            ELSE 'everyone'
                                          END
                                        """
                                    )
                                )
                            elif has_assign:
                                db.execute(
                                    text(
                                        """
                                        UPDATE onboarding_package_items SET
                                          recipient_user_ids = '[]'::jsonb,
                                          recipient_scope = CASE
                                            WHEN LOWER(TRIM(COALESCE(assign_to, 'employee'))) = 'manager'
                                              THEN 'specific_users'
                                            ELSE 'everyone'
                                          END
                                        """
                                    )
                                )
                            else:
                                db.execute(
                                    text(
                                        "UPDATE onboarding_package_items SET recipient_scope = 'everyone', "
                                        "recipient_user_ids = '[]'::jsonb"
                                    )
                                )
                            db.execute(text("UPDATE onboarding_package_items SET recipient_user_ids = '[]'::jsonb WHERE recipient_user_ids IS NULL"))
                            db.execute(text("UPDATE onboarding_package_items SET recipient_scope = 'everyone' WHERE recipient_scope IS NULL OR recipient_scope = ''"))
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_package_items ALTER COLUMN recipient_scope SET DEFAULT 'everyone'"
                                )
                            )
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_package_items ALTER COLUMN recipient_scope SET NOT NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Migrated onboarding_package_items to recipient_scope / recipient_user_ids")
                        for legacy_col in ("assign_to", "applies_to_mode", "applies_to_division_ids"):
                            if _onb_col("onboarding_package_items", legacy_col):
                                try:
                                    db.execute(
                                        text(f"ALTER TABLE onboarding_package_items DROP COLUMN {legacy_col}")
                                    )
                                    db.commit()
                                    print(f"[startup] Dropped onboarding_package_items.{legacy_col}")
                                except Exception as _e:
                                    print(f"[startup] Could not drop onboarding_package_items.{legacy_col}: {_e}")
                        if not _onb_col("onboarding_package_items", "signing_deadline_days"):
                            db.execute(
                                text("ALTER TABLE onboarding_package_items ADD COLUMN signing_deadline_days INTEGER")
                            )
                            db.commit()
                            db.execute(
                                text(
                                    """
                                    UPDATE onboarding_package_items AS i
                                    SET signing_deadline_days = COALESCE(
                                      (SELECT b.default_deadline_days FROM onboarding_base_documents AS b
                                       WHERE b.id = i.base_document_id),
                                      7
                                    )
                                    """
                                )
                            )
                            db.execute(
                                text(
                                    "UPDATE onboarding_package_items SET signing_deadline_days = 7 "
                                    "WHERE signing_deadline_days IS NULL"
                                )
                            )
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_package_items ALTER COLUMN signing_deadline_days SET DEFAULT 7"
                                )
                            )
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_package_items ALTER COLUMN signing_deadline_days SET NOT NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Added onboarding_package_items.signing_deadline_days")
                    if db.execute(
                        text("SELECT 1 FROM information_schema.tables WHERE table_name = 'onboarding_assignment_items' LIMIT 1")
                    ).fetchall():
                        if not _onb_col("onboarding_assignment_items", "available_at"):
                            db.execute(text("ALTER TABLE onboarding_assignment_items ADD COLUMN available_at TIMESTAMP WITH TIME ZONE"))
                            db.execute(
                                text(
                                    """
                                    UPDATE onboarding_assignment_items AS i
                                    SET available_at = a.assigned_at
                                    FROM onboarding_assignments AS a
                                    WHERE i.assignment_id = a.id AND i.available_at IS NULL
                                    """
                                )
                            )
                            db.execute(text("UPDATE onboarding_assignment_items SET available_at = NOW() WHERE available_at IS NULL"))
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_assignment_items ALTER COLUMN available_at SET NOT NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Added onboarding_assignment_items.available_at")
                        for tbl, col, ddl in [
                            ("onboarding_assignment_items", "display_name", "VARCHAR(255)"),
                            ("onboarding_assignment_items", "user_message", "VARCHAR(4000)"),
                            ("onboarding_assignment_items", "origin", "VARCHAR(32)"),
                        ]:
                            if not _onb_col(tbl, col):
                                db.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added {tbl}.{col}")
                        if not _onb_col("onboarding_assignment_items", "subject_user_id"):
                            db.execute(
                                text(
                                    "ALTER TABLE onboarding_assignment_items ADD COLUMN subject_user_id UUID REFERENCES users(id) ON DELETE SET NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Added onboarding_assignment_items.subject_user_id")

                    # Onboarding base document preferences (per-doc, no package UI)
                    if db.execute(
                        text("SELECT 1 FROM information_schema.tables WHERE table_name = 'onboarding_base_documents' LIMIT 1")
                    ).fetchall():
                        for tbl, col, ddl in [
                            ("onboarding_base_documents", "assignee_type", "VARCHAR(20) NOT NULL DEFAULT 'employee'"),
                            ("onboarding_base_documents", "assignee_user_id", "UUID REFERENCES users(id) ON DELETE SET NULL"),
                            ("onboarding_base_documents", "assignee_user_ids", "JSONB"),
                            ("onboarding_base_documents", "required", "BOOLEAN NOT NULL DEFAULT true"),
                            ("onboarding_base_documents", "employee_visible", "BOOLEAN NOT NULL DEFAULT true"),
                            ("onboarding_base_documents", "sort_order", "INTEGER NOT NULL DEFAULT 0"),
                            ("onboarding_base_documents", "display_name", "VARCHAR(255)"),
                            ("onboarding_base_documents", "notification_message", "VARCHAR(4000)"),
                            ("onboarding_base_documents", "delivery_mode", "VARCHAR(20) NOT NULL DEFAULT 'on_hire'"),
                            ("onboarding_base_documents", "delivery_amount", "INTEGER"),
                            ("onboarding_base_documents", "delivery_unit", "VARCHAR(16)"),
                            ("onboarding_base_documents", "delivery_direction", "VARCHAR(16)"),
                            ("onboarding_base_documents", "requires_signature", "BOOLEAN NOT NULL DEFAULT true"),
                            ("onboarding_base_documents", "notification_policy", "JSONB"),
                            ("onboarding_base_documents", "signing_deadline_days", "INTEGER NOT NULL DEFAULT 7"),
                            ("onboarding_base_documents", "signature_template", "JSONB"),
                            ("onboarding_base_documents", "package_role", "VARCHAR(32) NOT NULL DEFAULT 'hiring_package'"),
                        ]:
                            if not _onb_col(tbl, col):
                                db.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added {tbl}.{col}")
                        try:
                            db.execute(
                                text(
                                    """
                                    UPDATE onboarding_base_documents SET signing_deadline_days = default_deadline_days
                                    WHERE signing_deadline_days IS NOT NULL AND default_deadline_days IS NOT NULL
                                    """
                                )
                            )
                            db.commit()
                        except Exception:
                            pass
                        try:
                            db.execute(
                                text(
                                    """
                                    UPDATE onboarding_base_documents
                                    SET assignee_user_ids = jsonb_build_array(assignee_user_id::text)
                                    WHERE assignee_user_id IS NOT NULL
                                      AND (assignee_user_ids IS NULL OR assignee_user_ids = '[]'::jsonb)
                                    """
                                )
                            )
                            db.commit()
                        except Exception:
                            pass
                        try:
                            rows_pkg = db.execute(
                                text("SELECT 1 FROM onboarding_packages WHERE name = 'HR Onboarding' LIMIT 1")
                            ).fetchall()
                            if not rows_pkg:
                                db.execute(
                                    text(
                                        """
                                        INSERT INTO onboarding_packages (id, name, description, active, created_at)
                                        VALUES (gen_random_uuid(), 'HR Onboarding', 'System package for onboarding base documents', true, NOW())
                                        """
                                    )
                                )
                                db.commit()
                                print("[startup] Seeded HR Onboarding system package")
                        except Exception as _e:
                            print(f"[startup] HR Onboarding package seed skipped: {_e}")
                        try:
                            if not _onb_col("onboarding_packages", "document_delivery_enabled"):
                                db.execute(
                                    text(
                                        "ALTER TABLE onboarding_packages ADD COLUMN document_delivery_enabled BOOLEAN NOT NULL DEFAULT true"
                                    )
                                )
                                db.commit()
                                print("[startup] Added onboarding_packages.document_delivery_enabled")
                        except Exception as _e:
                            print(f"[startup] onboarding_packages.document_delivery_enabled migration: {_e}")

                    # Project folders
                    db.execute(text("""
                        CREATE TABLE IF NOT EXISTS project_folders (
                            id UUID PRIMARY KEY,
                            project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                            category VARCHAR(100) NOT NULL,
                            parent_id UUID REFERENCES project_folders(id) ON DELETE CASCADE,
                            name VARCHAR(255) NOT NULL,
                            sort_index INTEGER NOT NULL DEFAULT 0,
                            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                        )
                    """))
                    db.execute(text("CREATE INDEX IF NOT EXISTS idx_project_folders_project_id ON project_folders(project_id)"))
                    db.commit()
                    try:
                        rows = db.execute(text(
                            "SELECT 1 FROM information_schema.columns WHERE table_name = 'client_files' AND column_name = 'folder_id' LIMIT 1"
                        )).fetchall()
                        if not rows:
                            db.execute(text("ALTER TABLE client_files ADD COLUMN folder_id UUID REFERENCES project_folders(id) ON DELETE SET NULL"))
                            db.commit()
                            print("[startup] Added folder_id column to client_files")
                    except Exception:
                        pass

                    # Soft-delete columns for project/client file rows (removed from UI but kept until admin purges)
                    try:
                        _cf_cols = db.execute(
                            text(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'client_files' "
                                "AND column_name IN ('deleted_at', 'deleted_by_id')"
                            )
                        ).fetchall()
                        _have = {str(r[0]) for r in _cf_cols}
                        if "deleted_at" not in _have:
                            db.execute(text("ALTER TABLE client_files ADD COLUMN deleted_at TIMESTAMPTZ NULL"))
                            db.commit()
                            print("[startup] Added client_files.deleted_at")
                        if "deleted_by_id" not in _have:
                            db.execute(
                                text(
                                    "ALTER TABLE client_files ADD COLUMN deleted_by_id UUID NULL "
                                    "REFERENCES users(id) ON DELETE SET NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Added client_files.deleted_by_id")
                        try:
                            db.execute(text("CREATE INDEX IF NOT EXISTS idx_client_files_deleted_at ON client_files(deleted_at)"))
                            db.commit()
                        except Exception:
                            pass
                    except Exception as _e:
                        print(f"[startup] client_files soft-delete columns (non-critical): {_e}")

                    try:
                        _notes_col = db.execute(
                            text(
                                "SELECT 1 FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'client_files' "
                                "AND column_name = 'notes' LIMIT 1"
                            )
                        ).fetchall()
                        if not _notes_col:
                            db.execute(text("ALTER TABLE client_files ADD COLUMN notes VARCHAR(1000) NULL"))
                            db.commit()
                            print("[startup] Added client_files.notes")
                    except Exception as _e:
                        print(f"[startup] client_files.notes column (non-critical): {_e}")

                    # Site address line 3 + complements (SiteFormModal already sends these)
                    try:
                        for _col in (
                            "site_address_line1_complement",
                            "site_address_line2_complement",
                            "site_address_line3",
                            "site_address_line3_complement",
                        ):
                            _add_column_if_missing(db, "client_sites", _col, "VARCHAR(255) NULL")
                        db.commit()
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] client_sites address line3/complements (non-critical): {_e}")

                    # Soft-delete columns for company file documents (ClientDocument rows)
                    try:
                        _cd_cols = db.execute(
                            text(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'client_documents' "
                                "AND column_name IN ('deleted_at', 'deleted_by')"
                            )
                        ).fetchall()
                        _cd_have = {str(r[0]) for r in _cd_cols}
                        if "deleted_at" not in _cd_have:
                            db.execute(text("ALTER TABLE client_documents ADD COLUMN deleted_at TIMESTAMPTZ NULL"))
                            db.commit()
                            print("[startup] Added client_documents.deleted_at")
                        if "deleted_by" not in _cd_have:
                            db.execute(
                                text(
                                    "ALTER TABLE client_documents ADD COLUMN deleted_by UUID NULL "
                                    "REFERENCES users(id) ON DELETE SET NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Added client_documents.deleted_by")
                        try:
                            db.execute(text("CREATE INDEX IF NOT EXISTS idx_client_documents_deleted_at ON client_documents(deleted_at)"))
                            db.commit()
                        except Exception:
                            pass
                    except Exception as _e:
                        print(f"[startup] client_documents soft-delete columns (non-critical): {_e}")

                    # Ensure permission_templates table exists
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'permission_templates'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import PermissionTemplate
                        Base.metadata.create_all(bind=engine, tables=[PermissionTemplate.__table__])
                        db.commit()
                        print("[startup] Created permission_templates table")

                    # Ensure system_logs table exists
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'system_logs'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import SystemLog
                        Base.metadata.create_all(bind=engine, tables=[SystemLog.__table__])
                        db.commit()
                        print("[startup] Created system_logs table")

                    # Ensure work_order_files table exists (work order file attachments with categories)
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'work_order_files'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import WorkOrderFile
                        Base.metadata.create_all(bind=engine, tables=[WorkOrderFile.__table__])
                        db.commit()
                        print("[startup] Created work_order_files table")

                    # Ensure work_order_activity_logs table exists
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'work_order_activity_logs'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import WorkOrderActivityLog
                        Base.metadata.create_all(bind=engine, tables=[WorkOrderActivityLog.__table__])
                        db.commit()
                        print("[startup] Created work_order_activity_logs table")

                    # Manual HR training records (not LMS)
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'employee_training_records'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import EmployeeTrainingRecord
                        Base.metadata.create_all(bind=engine, tables=[EmployeeTrainingRecord.__table__])
                        db.commit()
                        print("[startup] Created employee_training_records table")

                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_name = 'employee_training_records'
                              AND column_name = 'matrix_training_id'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        db.execute(
                            text(
                                "ALTER TABLE employee_training_records ADD COLUMN matrix_training_id VARCHAR(64) NULL"
                            )
                        )
                        db.commit()
                        print("[startup] Added matrix_training_id to employee_training_records")
                    try:
                        db.execute(
                            text(
                                """
                                CREATE UNIQUE INDEX IF NOT EXISTS uq_employee_training_user_matrix
                                ON employee_training_records (user_id, matrix_training_id)
                                WHERE matrix_training_id IS NOT NULL
                                """
                            )
                        )
                        db.commit()
                    except Exception:
                        pass

                    try:
                        db.execute(
                            text(
                                """
                                UPDATE employee_training_records
                                SET matrix_training_id = NULL
                                WHERE matrix_training_id = 'drivers_licence'
                                """
                            )
                        )
                        db.commit()
                    except Exception:
                        pass

                    # LMS → HR matrix sync fields on training_courses
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_schema = 'public' AND table_name = 'training_courses'
                              AND column_name = 'matrix_training_id'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        try:
                            db.execute(
                                text(
                                    "ALTER TABLE training_courses ADD COLUMN matrix_training_id VARCHAR(64) NULL"
                                )
                            )
                            db.execute(
                                text(
                                    "ALTER TABLE training_courses ADD COLUMN sync_completion_to_employee_record BOOLEAN NOT NULL DEFAULT false"
                                )
                            )
                            db.commit()
                            print("[startup] Added matrix_training_id / sync_completion_to_employee_record to training_courses")
                        except Exception:
                            db.rollback()

                    # LMS certificate PDF: background/logo + wording (align DB with TrainingCourse model)
                    try:
                        if db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'training_courses' LIMIT 1"
                            )
                        ).fetchall():
                            cert_cols = (
                                ("certificate_background_file_id", "UUID NULL REFERENCES file_objects(id) ON DELETE SET NULL"),
                                ("certificate_background_setting_item_id", "UUID NULL REFERENCES setting_items(id) ON DELETE SET NULL"),
                                ("certificate_logo_file_id", "UUID NULL REFERENCES file_objects(id) ON DELETE SET NULL"),
                                ("certificate_logo_setting_item_id", "UUID NULL REFERENCES setting_items(id) ON DELETE SET NULL"),
                                ("certificate_heading_primary", "VARCHAR(200) NULL"),
                                ("certificate_heading_secondary", "VARCHAR(200) NULL"),
                                ("certificate_body_template", "TEXT NULL"),
                                ("certificate_instructor_name", "VARCHAR(255) NULL"),
                                ("certificate_background_preset_key", "VARCHAR(64) NULL"),
                                ("certificate_layout", "JSON NULL"),
                            )
                            added_cert = False
                            for _col, _ddl in cert_cols:
                                if _add_column_if_missing(db, "training_courses", _col, _ddl):
                                    added_cert = True
                            if added_cert:
                                db.commit()
                                print("[startup] Ensured training_courses certificate design/wording columns")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] training_courses certificate columns migration (non-critical): {e}")

                    # LMS: quiz submission limits (max_attempts) + per-user submission counts
                    try:
                        tq = db.execute(
                            text(
                                """
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = 'public' AND table_name = 'training_quizzes'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if tq:
                            _add_column_if_missing(db, "training_quizzes", "max_attempts", "INTEGER NULL")
                            db.execute(
                                text(
                                    """
                                    UPDATE training_quizzes
                                    SET max_attempts = CASE WHEN allow_retry THEN NULL ELSE 1 END
                                    WHERE max_attempts IS NULL
                                    """
                                )
                            )
                            db.commit()
                            from .models.models import TrainingQuizUserAttempt

                            Base.metadata.create_all(bind=engine, tables=[TrainingQuizUserAttempt.__table__])
                            db.commit()
                            print("[startup] Ensured training_quizzes.max_attempts and training_quiz_user_attempts")
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] training_quizzes max_attempts migration (non-critical): {e}")

                    # Hub tutorial media + editable section content
                    try:
                        from .models.models import TutorialMediaItem, TutorialMediaSlot, TutorialSection
                        from .services.tutorial_media_items import copy_legacy_slots

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                TutorialMediaSlot.__table__,
                                TutorialMediaItem.__table__,
                                TutorialSection.__table__,
                            ],
                        )
                        copied = copy_legacy_slots(db)
                        _add_column_if_missing(
                            db, "tutorial_media_items", "frame_x", "DOUBLE PRECISION NOT NULL DEFAULT 50"
                        )
                        _add_column_if_missing(
                            db, "tutorial_media_items", "frame_y", "DOUBLE PRECISION NOT NULL DEFAULT 0"
                        )
                        _add_column_if_missing(
                            db, "tutorial_media_items", "frame_zoom", "DOUBLE PRECISION NOT NULL DEFAULT 1"
                        )
                        db.commit()
                        print(
                            "[startup] Ensured tutorial media tables"
                            + (f" (copied {copied} legacy slots)" if copied else "")
                        )
                    except Exception as e:
                        db.rollback()
                        print(f"[startup] tutorial tables create_all (non-critical): {e}")

                    # Corporate credit card inventory (last four + expiry only; no full PAN)
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'company_credit_cards'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import CompanyCreditCard, CompanyCreditCardAssignment

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                CompanyCreditCard.__table__,
                                CompanyCreditCardAssignment.__table__,
                            ],
                        )
                        db.commit()
                        print("[startup] Created company_credit_cards tables")

                    # Fuel card inventory
                    rows = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'fuel_cards'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows:
                        from .models.models import FuelCard, FuelCardAssignment

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                FuelCard.__table__,
                                FuelCardAssignment.__table__,
                            ],
                        )
                        db.commit()
                        print("[startup] Created fuel_cards tables")
                    else:
                        # Ensure newer fuel card columns exist
                        try:
                            changed_fuel = _add_column_if_missing(db, "fuel_cards", "crew", "VARCHAR(100)")
                            if _pg_column_exists(db, "fuel_cards", "date_issued") and not _pg_column_is_nullable(
                                db, "fuel_cards", "date_issued"
                            ):
                                db.execute(text("ALTER TABLE fuel_cards ALTER COLUMN date_issued DROP NOT NULL"))
                                changed_fuel = True
                            changed_fuel = _add_column_if_missing(db, "fuel_card_assignments", "notes_in", "TEXT") or changed_fuel
                            changed_fuel = _add_column_if_missing(db, "fuel_card_assignments", "reason_out", "VARCHAR(255)") or changed_fuel
                            changed_fuel = _add_column_if_missing(db, "fuel_card_assignments", "reason_in", "VARCHAR(255)") or changed_fuel
                            changed_fuel = _add_column_if_missing(db, "fuel_card_assignments", "attachments_out", "JSONB") or changed_fuel
                            changed_fuel = _add_column_if_missing(db, "fuel_card_assignments", "attachments_in", "JSONB") or changed_fuel
                            if changed_fuel:
                                db.commit()
                        except Exception as e:
                            db.rollback()
                            print(f"[startup] fuel_cards column migrate (non-critical): {e}")

                    # HR Offboarding
                    rows_ob = db.execute(
                        text(
                            """
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_name = 'offboarding_cases'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows_ob:
                        from .models.models import (
                            OffboardingActivityLog,
                            OffboardingAssetLink,
                            OffboardingCase,
                            OffboardingChecklistItem,
                        )

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                OffboardingCase.__table__,
                                OffboardingAssetLink.__table__,
                                OffboardingChecklistItem.__table__,
                                OffboardingActivityLog.__table__,
                            ],
                        )
                        db.commit()
                        print("[startup] Created offboarding_* tables")

                    # Subcontractor companies, workers, attendance
                    rows_sc = db.execute(
                        text(
                            """
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = 'public' AND table_name = 'subcontractor_companies'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows_sc:
                        from .models.models import (
                            SubcontractorAttendance,
                            SubcontractorCompany,
                            SubcontractorWorker,
                        )

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                SubcontractorCompany.__table__,
                                SubcontractorWorker.__table__,
                                SubcontractorAttendance.__table__,
                            ],
                        )
                        db.commit()
                        print("[startup] Created subcontractor_* tables")

                    rows_scc = db.execute(
                        text(
                            """
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = 'public' AND table_name = 'subcontractor_company_contacts'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows_scc:
                        from .models.models import SubcontractorCompanyContact

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[SubcontractorCompanyContact.__table__],
                        )
                        db.commit()
                    rows_scf = db.execute(
                        text(
                            """
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = 'public' AND table_name = 'subcontractor_company_files'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows_scf:
                        from .models.models import SubcontractorCompanyFile

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[SubcontractorCompanyFile.__table__],
                        )
                        db.commit()
                        print("[startup] Created subcontractor_company_files table")

                    rows_swf = db.execute(
                        text(
                            """
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = 'public' AND table_name = 'subcontractor_worker_files'
                            LIMIT 1
                            """
                        )
                    ).fetchall()
                    if not rows_swf:
                        from .models.models import SubcontractorWorkerFile

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[SubcontractorWorkerFile.__table__],
                        )
                        db.commit()
                        print("[startup] Created subcontractor_worker_files table")

                    for col, ddl in [
                        ("first_name", "VARCHAR(255)"),
                        ("last_name", "VARCHAR(255)"),
                        ("middle_name", "VARCHAR(255)"),
                        ("preferred_name", "VARCHAR(255)"),
                        ("gender", "VARCHAR(100)"),
                        ("job_title", "VARCHAR(255)"),
                        ("address_line1", "VARCHAR(255)"),
                        ("address_line2", "VARCHAR(255)"),
                        ("city", "VARCHAR(100)"),
                        ("province", "VARCHAR(100)"),
                        ("postal_code", "VARCHAR(20)"),
                        ("country", "VARCHAR(100)"),
                        ("emergency_contact_name", "VARCHAR(255)"),
                        ("emergency_contact_relationship", "VARCHAR(255)"),
                        ("emergency_contact_phone", "VARCHAR(100)"),
                        ("emergency_contact_home_phone", "VARCHAR(50)"),
                        ("emergency_contact_work_phone", "VARCHAR(50)"),
                        ("emergency_contact_email", "VARCHAR(255)"),
                        ("emergency_contact_address", "TEXT"),
                    ]:
                        try:
                            chk = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_schema = 'public' AND table_name = 'subcontractor_workers' AND column_name = :c
                                    LIMIT 1
                                    """
                                ),
                                {"c": col},
                            ).fetchall()
                            if not chk:
                                db.execute(
                                    text(f"ALTER TABLE subcontractor_workers ADD COLUMN {col} {ddl} NULL")
                                )
                                db.commit()
                                print(f"[startup] Added subcontractor_workers.{col}")
                        except Exception as _e:
                            pass

                    # Print shop requests
                    try:
                        rows = db.execute(
                            text(
                                """
                                SELECT 1
                                FROM information_schema.tables
                                WHERE table_name = 'print_shop_requests'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows:
                            from .models.models import PrintShopRequest, PrintShopRequestFile, PrintShopRequestItem

                            Base.metadata.create_all(
                                bind=engine,
                                tables=[
                                    PrintShopRequest.__table__,
                                    PrintShopRequestItem.__table__,
                                    PrintShopRequestFile.__table__,
                                ],
                            )
                            db.commit()
                            print("[startup] Created print_shop_requests table")
                    except Exception as _e:
                        print(f"[startup] print_shop_requests migration (non-critical): {_e}")

                    try:
                        rows = db.execute(
                            text(
                                """
                                SELECT 1
                                FROM information_schema.tables
                                WHERE table_name = 'print_shop_request_items'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows:
                            from .models.models import PrintShopRequestItem

                            Base.metadata.create_all(
                                bind=engine, tables=[PrintShopRequestItem.__table__]
                            )
                            db.commit()
                            print("[startup] Created print_shop_request_items table")
                    except Exception as _e:
                        print(f"[startup] print_shop_request_items migration (non-critical): {_e}")

                    try:
                        rows = db.execute(
                            text(
                                """
                                SELECT 1
                                FROM information_schema.tables
                                WHERE table_name = 'print_shop_request_files'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not rows:
                            from .models.models import PrintShopRequestFile

                            Base.metadata.create_all(
                                bind=engine, tables=[PrintShopRequestFile.__table__]
                            )
                            db.commit()
                            print("[startup] Created print_shop_request_files table")
                    except Exception as _e:
                        print(f"[startup] print_shop_request_files migration (non-critical): {_e}")

                    try:
                        chk = db.execute(
                            text(
                                """
                                SELECT data_type FROM information_schema.columns
                                WHERE table_schema = 'public'
                                  AND table_name = 'print_shop_request_files'
                                  AND column_name = 'item_id'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if not chk:
                            db.execute(
                                text(
                                    """
                                    ALTER TABLE print_shop_request_files
                                    ADD COLUMN item_id UUID NULL
                                    REFERENCES print_shop_request_items(id) ON DELETE CASCADE
                                    """
                                )
                            )
                            db.commit()
                            print("[startup] Added print_shop_request_files.item_id")
                        elif str(chk[0][0]).lower() != "uuid":
                            db.execute(
                                text(
                                    """
                                    ALTER TABLE print_shop_request_files
                                    ALTER COLUMN item_id TYPE UUID
                                    USING NULLIF(TRIM(item_id::text), '')::uuid
                                    """
                                )
                            )
                            db.commit()
                            print("[startup] Fixed print_shop_request_files.item_id type to UUID")
                    except Exception as _e:
                        print(f"[startup] print_shop_request_files.item_id migration (non-critical): {_e}")

                    for col, ddl in (
                        ("estimated_delivery_date", "DATE"),
                        ("estimate_message", "TEXT"),
                        ("pickup_location", "TEXT"),
                        ("received_emailed_at", "TIMESTAMP WITH TIME ZONE"),
                        ("estimate_emailed_at", "TIMESTAMP WITH TIME ZONE"),
                    ):
                        try:
                            chk = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_schema = 'public'
                                      AND table_name = 'print_shop_requests'
                                      AND column_name = :c
                                    LIMIT 1
                                    """
                                ),
                                {"c": col},
                            ).fetchall()
                            if not chk:
                                db.execute(
                                    text(
                                        f"ALTER TABLE print_shop_requests ADD COLUMN {col} {ddl} NULL"
                                    )
                                )
                                db.commit()
                                print(f"[startup] Added print_shop_requests.{col}")
                        except Exception as _e:
                            print(f"[startup] print_shop_requests.{col} migration (non-critical): {_e}")

                    try:
                        null_chk = db.execute(
                            text(
                                """
                                SELECT is_nullable
                                FROM information_schema.columns
                                WHERE table_schema = 'public'
                                  AND table_name = 'print_shop_requests'
                                  AND column_name = 'artwork_file_id'
                                LIMIT 1
                                """
                            )
                        ).fetchall()
                        if null_chk and str(null_chk[0][0]).upper() == "NO":
                            db.execute(
                                text(
                                    "ALTER TABLE print_shop_requests ALTER COLUMN artwork_file_id DROP NOT NULL"
                                )
                            )
                            db.commit()
                            print("[startup] Made print_shop_requests.artwork_file_id nullable")
                    except Exception as _e:
                        print(f"[startup] print_shop_requests.artwork_file_id nullable (non-critical): {_e}")

                    try:
                        from .models.models import (
                            PrintShopSupplyOrder,
                            PrintShopSupplyOrderFile,
                            PrintShopSupplyOrderItem,
                            PrintShopSupplyProduct,
                        )

                        Base.metadata.create_all(
                            bind=engine,
                            tables=[
                                PrintShopSupplyProduct.__table__,
                                PrintShopSupplyOrder.__table__,
                                PrintShopSupplyOrderItem.__table__,
                                PrintShopSupplyOrderFile.__table__,
                            ],
                        )
                        print("[startup] Ensured print shop supply tables")
                    except Exception as _e:
                        print(f"[startup] print shop supply tables (non-critical): {_e}")

                    for col, ddl in (
                        ("manufacturer", "VARCHAR(255)"),
                        ("supplier_id", "UUID NULL REFERENCES suppliers(id) ON DELETE SET NULL"),
                    ):
                        try:
                            chk = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_schema = 'public'
                                      AND table_name = 'print_shop_supply_products'
                                      AND column_name = :c
                                    LIMIT 1
                                    """
                                ),
                                {"c": col},
                            ).fetchall()
                            if not chk:
                                db.execute(
                                    text(
                                        f"ALTER TABLE print_shop_supply_products ADD COLUMN {col} {ddl}"
                                    )
                                )
                                db.commit()
                                print(f"[startup] Added print_shop_supply_products.{col}")
                        except Exception as _e:
                            print(f"[startup] print_shop_supply_products.{col} (non-critical): {_e}")

                    # Project warranties tables
                    try:
                        rows = db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_name = 'project_warranties' LIMIT 1"
                            )
                        ).fetchall()
                        if not rows:
                            from .models.models import (
                                ProjectWarranty,
                                WarrantyMaintenance,
                                WarrantyClaim,
                                WarrantyActivityLog,
                                WarrantyAlertEvent,
                            )
                            Base.metadata.create_all(
                                bind=engine,
                                tables=[
                                    ProjectWarranty.__table__,
                                    WarrantyMaintenance.__table__,
                                    WarrantyClaim.__table__,
                                    WarrantyActivityLog.__table__,
                                    WarrantyAlertEvent.__table__,
                                ],
                            )
                            db.commit()
                            print("[startup] Created project warranty tables")
                    except Exception as _e:
                        print(f"[startup] project warranty tables (non-critical): {_e}")

                    # Client Notes / Communication Log
                    try:
                        rows = db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_name = 'client_notes' LIMIT 1"
                            )
                        ).fetchall()
                        if not rows:
                            from .models.models import ClientNote

                            Base.metadata.create_all(bind=engine, tables=[ClientNote.__table__])
                            db.commit()
                            print("[startup] Created client_notes table")
                    except Exception as _e:
                        print(f"[startup] client_notes table (non-critical): {_e}")

                    try:
                        rows = db.execute(
                            text(
                                "SELECT 1 FROM information_schema.tables WHERE table_name = 'inspection_schedule_alert_events' LIMIT 1"
                            )
                        ).fetchall()
                        if not rows:
                            from .models.models import InspectionScheduleAlertEvent

                            Base.metadata.create_all(
                                bind=engine,
                                tables=[InspectionScheduleAlertEvent.__table__],
                            )
                            db.commit()
                            print("[startup] Created inspection_schedule_alert_events table")
                    except Exception as _e:
                        print(f"[startup] inspection_schedule_alert_events (non-critical): {_e}")

                    try:
                        for col, ddl in [
                            (
                                "related_warranty_id",
                                "UUID REFERENCES project_warranties(id) ON DELETE SET NULL",
                            ),
                            (
                                "related_warranty_claim_id",
                                "UUID REFERENCES warranty_claims(id) ON DELETE SET NULL",
                            ),
                        ]:
                            exists = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_name = 'client_files' AND column_name = :c
                                    """
                                ),
                                {"c": col},
                            ).fetchall()
                            if not exists:
                                db.execute(text(f"ALTER TABLE client_files ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added client_files.{col}")
                    except Exception as _e:
                        print(f"[startup] client_files warranty columns (non-critical): {_e}")

                    try:
                        for col, ddl in [
                            ("onboarding_requirements", "JSON"),
                            ("job_title", "VARCHAR(255)"),
                            ("hire_date", "VARCHAR(50)"),
                            ("project_division_ids", "JSON"),
                            ("first_name", "VARCHAR(100)"),
                            ("last_name", "VARCHAR(100)"),
                            ("phone", "VARCHAR(100)"),
                            ("work_email", "VARCHAR(255)"),
                            ("work_phone", "VARCHAR(100)"),
                            ("manager_user_id", "VARCHAR(64)"),
                            ("pay_rate", "VARCHAR(100)"),
                            ("pay_type", "VARCHAR(50)"),
                            ("employment_type", "VARCHAR(50)"),
                            ("additional_documents", "JSON"),
                        ]:
                            exists = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_name = 'invites' AND column_name = :c
                                    """
                                ),
                                {"c": col},
                            ).fetchall()
                            if not exists:
                                db.execute(text(f"ALTER TABLE invites ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added invites.{col}")
                    except Exception as _e:
                        print(f"[startup] invites auto-task columns (non-critical): {_e}")

                    try:
                        for col, ddl in [
                            ("task_title", "VARCHAR(255)"),
                            ("task_description", "TEXT"),
                            ("starts_after_key", "VARCHAR(100)"),
                            ("due_anchor", "VARCHAR(32) DEFAULT 'invite_sent'"),
                        ]:
                            exists = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_name = 'auto_task_routes' AND column_name = :c
                                    """
                                ),
                                {"c": col},
                            ).fetchall()
                            if not exists:
                                db.execute(text(f"ALTER TABLE auto_task_routes ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added auto_task_routes.{col}")
                    except Exception as _e:
                        print(f"[startup] auto_task_routes copy columns (non-critical): {_e}")

                    # Soft delete columns (if missing)
                    for table_name, fk_col in [("projects", "deleted_by_id"), ("clients", "deleted_by_id"), ("proposals", "deleted_by_id"), ("quotes", "deleted_by_id")]:
                        try:
                            rows = db.execute(text("""
                                SELECT column_name FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = :t AND column_name = 'deleted_at'
                            """), {"t": table_name}).fetchall()
                            if not rows:
                                db.execute(text(f"ALTER TABLE {table_name} ADD COLUMN deleted_at TIMESTAMP WITH TIME ZONE"))
                                db.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {fk_col} UUID REFERENCES users(id) ON DELETE SET NULL"))
                                db.commit()
                                print(f"[startup] Added soft delete columns to {table_name}")
                        except Exception:
                            pass

                    # Quote commercial outcome columns
                    try:
                        for col, ddl in [
                            ("outcome_status", "VARCHAR(30) NOT NULL DEFAULT 'pending'"),
                            ("outcome_at", "TIMESTAMPTZ NULL"),
                            ("outcome_set_by_id", "UUID NULL REFERENCES users(id) ON DELETE SET NULL"),
                            ("outcome_note", "TEXT NULL"),
                            ("lost_reason", "VARCHAR(50) NULL"),
                            ("outcome_value", "NUMERIC(14, 2) NULL"),
                        ]:
                            exists = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.columns
                                    WHERE table_schema = 'public' AND table_name = 'quotes' AND column_name = :c
                                    LIMIT 1
                                    """
                                ),
                                {"c": col},
                            ).fetchall()
                            if not exists:
                                db.execute(text(f"ALTER TABLE quotes ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added quotes.{col}")
                        db.execute(
                            text(
                                "CREATE INDEX IF NOT EXISTS ix_quotes_outcome_status ON quotes (outcome_status)"
                            )
                        )
                        db.execute(
                            text(
                                "CREATE INDEX IF NOT EXISTS ix_quotes_outcome_at ON quotes (outcome_at)"
                            )
                        )
                        db.commit()
                    except Exception as _e:
                        print(f"[startup] quotes outcome columns migration (non-critical): {_e}")

                    try:
                        ack_columns = [
                            ("notes", "TEXT"),
                            ("ack_status", "VARCHAR(20) NOT NULL DEFAULT 'pending'"),
                            ("ack_viewed_at", "TIMESTAMPTZ" if is_pg else "DATETIME"),
                            ("ack_responded_at", "TIMESTAMPTZ" if is_pg else "DATETIME"),
                            ("ack_note", "TEXT"),
                        ]
                        for col, ddl in ack_columns:
                            exists = False
                            if is_pg:
                                exists = _pg_column_exists(db, "shifts", col)
                            else:
                                info = db.execute(text("PRAGMA table_info(shifts)")).fetchall()
                                exists = any(row[1] == col for row in info)
                            if not exists:
                                db.execute(text(f"ALTER TABLE shifts ADD COLUMN {col} {ddl}"))
                                db.commit()
                                print(f"[startup] Added shifts.{col}")
                                if col == "ack_status":
                                    db.execute(text("UPDATE shifts SET ack_status = 'not_required'"))
                                    db.commit()
                                    print("[startup] Marked existing shifts as not requiring confirmation")
                        if is_pg:
                            table_rows = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.tables
                                    WHERE table_schema = 'public' AND table_name = 'shift_responses'
                                    LIMIT 1
                                    """
                                )
                            ).fetchall()
                        else:
                            table_rows = db.execute(
                                text(
                                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'shift_responses'"
                                )
                            ).fetchall()
                        if not table_rows:
                            from .models.models import ShiftResponse
                            Base.metadata.create_all(bind=engine, tables=[ShiftResponse.__table__])
                            db.commit()
                            print("[startup] Created shift_responses table")
                        if is_pg:
                            note_rows = db.execute(
                                text(
                                    """
                                    SELECT 1 FROM information_schema.tables
                                    WHERE table_schema = 'public' AND table_name = 'shift_note_templates'
                                    LIMIT 1
                                    """
                                )
                            ).fetchall()
                        else:
                            note_rows = db.execute(
                                text(
                                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'shift_note_templates'"
                                )
                            ).fetchall()
                        if not note_rows:
                            from .models.models import ShiftNoteTemplate
                            Base.metadata.create_all(bind=engine, tables=[ShiftNoteTemplate.__table__])
                            db.commit()
                            print("[startup] Created shift_note_templates table")
                    except Exception as _e:
                        db.rollback()
                        print(f"[startup] shift confirmation columns (non-critical): {_e}")

                    print("[startup] Schema migrations check completed")
            except Exception as e:
                print(f"[startup] Schema migrations check error (non-critical): {e}")
            finally:
                if lock_timeout_set:
                    try:
                        db.rollback()
                        db.execute(text("RESET lock_timeout"))
                        db.commit()
                    except Exception:
                        try:
                            db.rollback()
                        except Exception:
                            pass
                db.close()
        except Exception as e:
            print(f"[startup] Could not run schema migrations check (non-critical): {e}")
        
        # Seed permissions if they don't exist
        print("[startup] Checking permissions...")
        try:
            from .models.models import PermissionCategory
            from .db import SessionLocal
            db = SessionLocal()
            try:
                existing_count = db.query(PermissionCategory).count()
                print(f"[startup] Found {existing_count} permission categories")
                if existing_count == 0:
                    # Import and run seed function
                    import sys
                    import os
                    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                    from scripts.seed_permissions import seed_permissions
                    seed_permissions()
                    print("✅ Permissions seeded successfully on startup")
                # Keep Company Assets (equipment / corporate / fuel cards) definitions current
                try:
                    import sys
                    import os
                    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                    from scripts.seed_company_assets_permissions import seed_company_assets_permissions
                    seed_company_assets_permissions()
                except Exception as e:
                    print(f"⚠️  Could not seed company assets permissions on startup: {e}")
                try:
                    import sys
                    import os
                    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                    from scripts.seed_properties_permissions import seed_properties_permissions
                    seed_properties_permissions()
                except Exception as e:
                    print(f"⚠️  Could not seed properties permissions on startup: {e}")
                try:
                    import sys
                    import os
                    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                    from scripts.seed_property_setting_lists import seed_property_setting_lists
                    seed_property_setting_lists()
                except Exception as e:
                    print(f"⚠️  Could not seed property setting lists on startup: {e}")
                try:
                    import sys
                    import os
                    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                    from scripts.seed_settings_permissions import seed_settings_permissions
                    seed_settings_permissions()
                except Exception as e:
                    print(f"⚠️  Could not seed settings permissions on startup: {e}")
            except Exception as e:
                print(f"⚠️  Could not seed permissions on startup: {e}")
            finally:
                db.close()
        except Exception as e:
            print(f"⚠️  Could not check/seed permissions on startup: {e}")

        try:
            from .services.offboarding_revocation_scheduler import start_offboarding_revocation_scheduler

            start_offboarding_revocation_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start offboarding revocation scheduler: {e}")

        try:
            from .services.warranty_alerts_scheduler import start_warranty_alerts_scheduler

            start_warranty_alerts_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start warranty alerts scheduler: {e}")

        try:
            from .services.hours_reminder_scheduler import start_hours_reminder_scheduler

            start_hours_reminder_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start hours reminder scheduler: {e}")

        try:
            from .services.property_alerts_scheduler import start_property_alerts_scheduler

            start_property_alerts_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start property alerts scheduler: {e}")

        try:
            from .services.fleet_inspection_alerts_scheduler import start_fleet_inspection_alerts_scheduler

            start_fleet_inspection_alerts_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start fleet inspection alerts scheduler: {e}")

        try:
            from .services.opportunity_alerts_scheduler import start_opportunity_alerts_scheduler

            start_opportunity_alerts_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start opportunity alerts scheduler: {e}")

        try:
            from .services.project_start_reminders_scheduler import (
                start_project_start_reminders_scheduler,
            )

            start_project_start_reminders_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start project start reminders scheduler: {e}")

        try:
            from .services.project_workflow_scheduler import start_project_workflow_scheduler

            start_project_workflow_scheduler()
        except Exception as e:
            print(f"⚠️  Could not start project workflow scheduler: {e}")

        print("[startup] Application startup complete - server ready!")

    @app.get("/")
    def root():
        # Prefer React app if built; else fallback to legacy UI
        if os.path.isdir(FRONT_DIST):
            index_path = os.path.join(FRONT_DIST, "index.html")
            if os.path.exists(index_path):
                # Serve index.html with no-cache to avoid stale shell after deployments
                return FileResponse(index_path, headers={"Cache-Control":"no-cache, no-store, must-revalidate"})
        return RedirectResponse(url="/ui/index.html")

    # Customer portal SPA under /portal (separate build; assets at /portal/assets)
    if os.path.isdir(PORTAL_DIST):
        PORTAL_INDEX = os.path.join(PORTAL_DIST, "index.html")
        portal_assets = os.path.join(PORTAL_DIST, "assets")
        if os.path.isdir(portal_assets):
            app.mount("/portal/assets", StaticFiles(directory=portal_assets), name="portal_spa_assets")

        @app.get("/portal")
        @app.get("/portal/")
        def portal_root():
            if os.path.exists(PORTAL_INDEX):
                return FileResponse(PORTAL_INDEX, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
            raise FastAPIHTTPException(status_code=404, detail="Portal not built")

        @app.get("/portal/{full_path:path}")
        def portal_spa_fallback(full_path: str):
            if full_path.startswith("assets/") or full_path == "assets":
                raise FastAPIHTTPException(status_code=404, detail="Not found")
            asset_path = os.path.join(PORTAL_DIST, full_path)
            if os.path.isfile(asset_path):
                return FileResponse(asset_path, headers={"Cache-Control": "public, max-age=3600"})
            if os.path.exists(PORTAL_INDEX):
                return FileResponse(PORTAL_INDEX, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
            raise FastAPIHTTPException(status_code=404, detail="Portal not built")

    # MK Metals public website SPA under /website
    if os.path.isdir(WEBSITE_DIST):
        WEBSITE_INDEX = os.path.join(WEBSITE_DIST, "index.html")
        website_assets = os.path.join(WEBSITE_DIST, "assets")
        if os.path.isdir(website_assets):
            app.mount("/website/assets", StaticFiles(directory=website_assets), name="website_spa_assets")

        @app.get("/website")
        @app.get("/website/")
        def website_root():
            if os.path.exists(WEBSITE_INDEX):
                return FileResponse(WEBSITE_INDEX, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
            raise FastAPIHTTPException(status_code=404, detail="Website not built")

        @app.get("/website/{full_path:path}")
        def website_spa_fallback(full_path: str):
            if full_path.startswith("assets/") or full_path == "assets":
                raise FastAPIHTTPException(status_code=404, detail="Not found")
            asset_path = os.path.join(WEBSITE_DIST, full_path)
            if os.path.isfile(asset_path):
                return FileResponse(asset_path, headers={"Cache-Control": "public, max-age=3600"})
            if os.path.exists(WEBSITE_INDEX):
                return FileResponse(WEBSITE_INDEX, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
            raise FastAPIHTTPException(status_code=404, detail="Website not built")

    # After all API routers, serve built JS/CSS with correct MIME types and avoid
    # returning index.html for missing *.js (which breaks dynamic imports with "text/html" MIME).
    if os.path.isdir(FRONT_DIST):
        INDEX_PATH = os.path.join(FRONT_DIST, "index.html")
        assets_dir = os.path.join(FRONT_DIST, "assets")
        if os.path.isdir(assets_dir):
            app.mount("/assets", StaticFiles(directory=assets_dir), name="spa_assets")

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str):
            # Portal / website handled above; never serve hub shell for those prefixes
            if full_path == "portal" or full_path.startswith("portal/"):
                raise FastAPIHTTPException(status_code=404, detail="Portal not built")
            if full_path == "website" or full_path.startswith("website/"):
                raise FastAPIHTTPException(status_code=404, detail="Website not built")
            # If a built file exists under dist (e.g. favicon at root), serve it
            asset_path = os.path.join(FRONT_DIST, full_path)
            if os.path.isfile(asset_path):
                headers = {"Cache-Control":"public, max-age=3600"}
                return FileResponse(asset_path, headers=headers)
            # Missing chunk under /assets: never serve SPA shell (browser expects JS)
            if full_path.startswith("assets/") or full_path == "assets":
                raise FastAPIHTTPException(status_code=404, detail="Not found")
            # For SPA routes like /home, serve index.html with no-cache
            return FileResponse(INDEX_PATH, headers={"Cache-Control":"no-cache, no-store, must-revalidate"})

    # Periodic in-process recovery worker for durable MK Metals notification outbox
    _metals_outbox_task: dict = {"task": None}

    @app.on_event("startup")
    async def _start_metals_outbox_recovery_loop():
        import asyncio
        from .services.metals_notifications import process_due_metals_notifications

        async def _loop():
            # Initial brief delay so startup finishes cleanly before first recovery sweep
            await asyncio.sleep(5)
            while True:
                try:
                    await asyncio.to_thread(process_due_metals_notifications, batch_size=20)
                except asyncio.CancelledError:
                    raise
                except Exception as _outbox_err:
                    # Graceful no-op if Phase 2 migration table is not yet created
                    print(f"[metals-outbox] recovery sweep skipped/failed (non-critical): {type(_outbox_err).__name__}")
                await asyncio.sleep(30)

        _metals_outbox_task["task"] = asyncio.create_task(_loop())

    @app.on_event("shutdown")
    async def _stop_metals_outbox_recovery_loop():
        task = _metals_outbox_task.get("task")
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except Exception:
                pass

    return app


app = create_app()
