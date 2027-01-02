import json
import logging
import os
import re
import stat
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import BinaryIO

from fastapi import Body, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import (
    directory_sync,
    gmail_push,
    google_server_rule,
    install_key,
    models,
    rules,
    scheduler,
    schemas,
    server_rule,
    services,
)
from app.auth import (
    admin_gate,
    admin_required,
    require_admin,
    require_session_admin_role,
)
from app.config import ASSETS_DIR, get_settings
import app.db as dbmod
from app.db import get_db, init_db
from app.deliverability import check_deliverability, html_img_srcs
from app.hosts import HostAllowlistMiddleware
from app.providers.directory_http import DirectoryError
from app.providers.directory_m365 import Microsoft365DirectoryProvider
from app.images import ALLOWED, ALLOWED_TYPES_TEXT, HEADER_BYTES, detect_image_type, safe_filename
from app.security_headers import ASSET_CSP, SecurityHeadersMiddleware, header_pairs, want_hsts
from app.upload_limit import MAX_CSV_UPLOAD_BYTES, MAX_UPLOAD_BYTES, TOO_LARGE, TOO_LARGE_CSV, UploadLimitMiddleware
from app import visual as visual_mod
from app.visual_v2_html import hosted_image_base
from app import sso  # slice 2e: IT sign-in (OIDC), off unless SSO_PROVIDERS is set
from app import outlook_addin  # slice 2d: Outlook add-in, off unless OUTLOOK_ADDIN_ENABLED
from app import setup_wizard
from app import connect_guide

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("signops.main")
STATIC = ROOT / "static"

_startup_lock = threading.Lock()
_startup_done = False
_scheduler = None


def defer_startup() -> bool:
    """Vercel runs lifespan during cold start. Open the database on the first request instead."""
    return bool(os.environ.get("VERCEL"))


def ensure_started() -> None:
    """Create the schema and sample data once, before the first request is handled."""
    global _startup_done, _scheduler
    if _startup_done:
        return
    with _startup_lock:
        if _startup_done:
            return
        on_startup()
        _scheduler = scheduler.start(dbmod.SessionLocal)
        _startup_done = True


def on_startup() -> None:
    init_db()
    from app.config import get_settings as cached_settings

    cached_settings.cache_clear()
    setup_wizard._load_signin_overlay_into_env()
    setup_wizard.apply_setup_overlay(cached_settings())
    connect_guide.apply_connect_overlay(cached_settings())
    install_key.startup_check()  # raises on a relative SIGNOPS_INSTALL_KEY_FILE
    sso.startup_check()
    outlook_addin.startup_check()
    setup_wizard.reset_runtime_state()
    setup_wizard.warn_legacy_env()
    db = next(get_db())
    try:
        setup_wizard.migrate_phase6(db)
        db.commit()
        # S-a: pre-2c code (after a downgrade) can leave template_id NULL. Pin those rows to the
        # default they render now, so a later default flip cannot move them without a plan.
        for org in db.query(models.Organization).order_by(models.Organization.id):
            rules.fill_null_templates(db, org.id)
        db.commit()
        services.get_or_bootstrap_org(db)
        bad = services.stored_invalid_links(db)
        if bad:
            # Saved before the link rule (app.links) existed or was tightened. Rendering applies the
            # same rule and leaves these links out; the next save of that org, template or person
            # asks for a valid https:// link (or empty).
            log.warning("stored links that fail the link rule (left out of signatures): %s",
                        ", ".join(f"{label}={n}" for label, n in bad.items()))
        unservable = _unservable_asset_counts(db)
        if unservable:
            # Stored before assets were checked: local files answer 404 at /assets/*, and URL
            # logos are left out of signatures (services.url_logo_ok).
            log.warning("stored assets that fail the image rules: %s", ", ".join(
                f"{label}={n} ({'not served' if label == 'local' else 'not rendered as a logo'})"
                for label, n in unservable.items()))
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Same work as the former @app.on_event("startup") hook (sync, run once before serving).
    # On Vercel that work waits for the first request, so a cold start does not open the database.
    global _startup_done, _scheduler
    if not defer_startup():
        ensure_started()
    try:
        yield
    finally:
        if _scheduler is not None:
            _scheduler.stop()
            _scheduler = None
        # The next lifespan in this process (tests start the app once per case) must boot again.
        _startup_done = False
        install_key.flush_held_back()  # held-back log counts aren't lost at shutdown


# admin_gate: every management API route needs an IT sign-in session
# (public: /login, /setup, /static/*, /assets/*, /api/health). See app/auth.py.
app = FastAPI(
    lifespan=lifespan,
    title="SignOps",
    version="0.1.0",
    dependencies=[Depends(admin_gate)],
    docs_url=None,  # served by the guarded routes below instead
    redoc_url=None,
    openapi_url=None,
)
class StartOnFirstRequestMiddleware:
    """Open the database on the first Vercel request without wrapping the body stream.

    BaseHTTPMiddleware reads the request body itself, which breaks the chunked upload cap.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and defer_startup():
            ensure_started()
        await self.app(scope, receive, send)


app.add_middleware(StartOnFirstRequestMiddleware)
app.add_middleware(UploadLimitMiddleware)  # 413 while the body streams in, before parsing
app.add_middleware(HostAllowlistMiddleware)
app.add_middleware(SecurityHeadersMiddleware)  # outermost: every response, incl. host refusals
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(sso.router)  # /auth/* sign-in flow and /api/admins (console users)
app.include_router(outlook_addin.router)  # slice 2d; every route 404s unless the add-in is on
app.include_router(setup_wizard.router)
app.include_router(connect_guide.router)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> PlainTextResponse:
    """Starlette runs this handler in ServerErrorMiddleware, which sits outside every middleware
    we add, so the security headers are set here directly. The body is generic: no exception
    type, message or traceback reaches the client (Starlette still re-raises for the server log)."""
    https = want_hsts(scheme=request.url.scheme, public_base_url=get_settings().public_base_url)
    return PlainTextResponse("Internal Server Error", status_code=500,
                             headers=dict(header_pairs(request.url.path, https=https)))


def _org(db: Session) -> models.Organization:
    return services.get_or_bootstrap_org(db)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def index(request: Request):
    # SupportUrl in the Outlook add-in manifest. Integrated apps probes with HEAD and GET.
    # HEAD stays an empty 200. Unauthenticated GET redirects to the public login page.
    from fastapi.responses import RedirectResponse, Response

    if request.method.upper() == "HEAD":
        return Response(status_code=200)
    if setup_wizard.wizard_active() and not (sso.sso_enabled() and not sso.config_errors()):
        return RedirectResponse("/setup", status_code=303)
    try:
        sso.authenticate_session(request)
        return FileResponse(STATIC / "index.html")
    except HTTPException:
        return RedirectResponse("/login", status_code=303)


@app.get("/directory")
def directory_page(request: Request):
    from fastapi.responses import RedirectResponse

    try:
        sso.authenticate_session(request)
        return FileResponse(STATIC / "directory.html")
    except HTTPException:
        return RedirectResponse("/login", status_code=303)


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "app": get_settings().app_name,
        "admin_required": admin_required(),
        # IT sign-in. Provider names only; never IDs, tenants or secrets.
        "sso_enabled": sso.sso_enabled(),
        # Slice 2d: "off", "on" or "misconfigured". Never IDs.
        "outlook_addin": outlook_addin.status(),
        "setup_required": setup_wizard.wizard_blocks_console(),
    }


def _api_docs_allowed(request: Request) -> None:
    """API docs only when ENABLE_API_DOCS=true; the admin gate already authenticated the caller."""
    if not get_settings().enable_api_docs:
        raise HTTPException(404, "Not Found")


@app.get("/openapi.json", include_in_schema=False)
def openapi_schema(request: Request) -> dict:
    _api_docs_allowed(request)
    return app.openapi()


@app.get("/docs", include_in_schema=False)
def swagger_docs(request: Request):
    _api_docs_allowed(request)
    return get_swagger_ui_html(openapi_url="/openapi.json", title="SignOps API")


@app.get("/redoc", include_in_schema=False)
def redoc_docs(request: Request):
    _api_docs_allowed(request)
    return get_redoc_html(openapi_url="/openapi.json", title="SignOps API")


@app.get("/api/providers", response_model=schemas.ProvidersOut)
def providers() -> schemas.ProvidersOut:
    s = get_settings()
    return schemas.ProvidersOut(
        directory=s.directory_provider,
        assets=s.asset_provider,
        deploy=s.deploy_provider,
        planned_adapters=[
            "url-assets (live)",
            "sharepoint-assets",
            "s3-assets",
            "google-drive-assets",
            "m365-directory (2a, read-only sync)",
            "google-directory (2a, read-only sync)",
            "scim-directory",
            "gmail-push (2b, preview + confirm, gmail.settings.basic via DWD)",
            "m365-deploy",
            "server-side-relay",
        ],
    )


def _check_asset(db: Session, org_id: int, asset_id: int | None) -> None:
    """An org may only use one of its own assets as its logo (null clears the logo)."""
    if asset_id is None:
        return
    asset = db.get(models.Asset, asset_id)
    if not asset or asset.organization_id != org_id:
        raise HTTPException(400, {"code": "unknown_asset", "message": "Organization references an unknown asset"})


@app.get("/api/org", response_model=schemas.OrgOut)
def get_org(db: Session = Depends(get_db)) -> models.Organization:
    return _org(db)


@app.patch("/api/org", response_model=schemas.OrgOut)
def patch_org(payload: schemas.OrgUpdate, db: Session = Depends(get_db)) -> models.Organization:
    org = _org(db)
    data = payload.model_dump(exclude_unset=True)
    if "logo_asset_id" in data:
        _check_asset(db, org.id, data["logo_asset_id"])
    # API speaks list[str]; the column stores a JSON text array for SQLite/Postgres portability.
    if "internal_domains" in data:
        data["internal_domains"] = json.dumps(data["internal_domains"])
    for key, value in data.items():
        setattr(org, key, value)
    services.audit(db, org.id, "org_update", ", ".join(data.keys()))
    db.commit()
    db.refresh(org)
    return org


@app.get("/api/legal", response_model=list[schemas.LegalOut])
def list_legal(db: Session = Depends(get_db)) -> list[models.LegalNotice]:
    org = _org(db)
    return (
        db.query(models.LegalNotice)
        .filter(models.LegalNotice.organization_id == org.id)
        .order_by(models.LegalNotice.id.desc())
        .all()
    )


@app.post("/api/legal", response_model=schemas.LegalOut)
def create_legal(payload: schemas.LegalCreate, db: Session = Depends(get_db)) -> models.LegalNotice:
    org = _org(db)
    active = (
        db.query(models.LegalNotice)
        .filter(
            models.LegalNotice.organization_id == org.id,
            models.LegalNotice.is_active.is_(True),
        )
        .all()
    )
    version = (max((n.version for n in active), default=0) + 1) if active else 1
    for notice in active:
        notice.is_active = False
    notice = models.LegalNotice(
        organization_id=org.id,
        title=payload.title,
        body_html=payload.body_html,
        dedup_marker=payload.dedup_marker,
        apply_external=payload.apply_external,
        apply_internal=payload.apply_internal,
        version=version,
        is_active=True,
    )
    db.add(notice)
    db.flush()
    for tpl in (
        db.query(models.SignatureTemplate)
        .filter(models.SignatureTemplate.organization_id == org.id)
        .all()
    ):
        tpl.legal_notice_id = notice.id
    services.audit(db, org.id, "legal_create", f"v{version}")
    db.commit()
    db.refresh(notice)
    return notice


@app.get("/api/templates", response_model=list[schemas.TemplateOut])
def list_templates(db: Session = Depends(get_db)) -> list[models.SignatureTemplate]:
    org = _org(db)
    return (
        db.query(models.SignatureTemplate)
        .filter(models.SignatureTemplate.organization_id == org.id)
        .order_by(models.SignatureTemplate.id)
        .all()
    )


def _check_legal_notice(db: Session, org_id: int, legal_notice_id: int | None) -> None:
    """A template may only point at a legal notice of its own organization."""
    if legal_notice_id is None:
        return
    notice = db.get(models.LegalNotice, legal_notice_id)
    if not notice or notice.organization_id != org_id:
        raise HTTPException(400, {"code": "unknown_legal_notice",
                                  "message": "Template references an unknown legal notice"})


def _check_brand_kit(db: Session, org_id: int, brand_kit_id: int | None) -> None:
    """An employee/template may only point at a brand kit of its own organization."""
    if brand_kit_id is None:
        return
    kit = db.get(models.BrandKit, brand_kit_id)
    if not kit or kit.organization_id != org_id:
        raise HTTPException(400, {"code": "unknown_brand_kit",
                                  "message": "References an unknown brand kit"})


def _brand_kit_or_404(db: Session, org: models.Organization, kit_id: int) -> models.BrandKit:
    kit = db.get(models.BrandKit, kit_id)
    if not kit or kit.organization_id != org.id:
        raise HTTPException(404, "Brand kit not found")
    return kit


@app.get("/api/brand-kits", response_model=list[schemas.BrandKitOut])
def list_brand_kits(db: Session = Depends(get_db)) -> list[models.BrandKit]:
    org = _org(db)
    return (
        db.query(models.BrandKit)
        .filter(models.BrandKit.organization_id == org.id)
        .order_by(models.BrandKit.id)
        .all()
    )


@app.post("/api/brand-kits", response_model=schemas.BrandKitOut)
def create_brand_kit(
    payload: schemas.BrandKitCreate, db: Session = Depends(get_db)
) -> models.BrandKit:
    org = _org(db)
    count = (
        db.query(func.count(models.BrandKit.id))
        .filter(models.BrandKit.organization_id == org.id)
        .scalar()
        or 0
    )
    if count >= schemas.MAX_BRAND_KITS:
        raise HTTPException(
            400,
            {"code": "brand_kit_limit",
             "message": f"An organization may have at most {schemas.MAX_BRAND_KITS} brand kits"},
        )
    if services.find_brand_kit_by_name(db, org.id, payload.name) is not None:
        raise HTTPException(
            409,
            {"code": "name_in_use", "message": "A brand kit with this name already exists"},
        )
    clash = services.find_domain_owner_kit(db, org.id, payload.email_domains)
    if clash is not None:
        owner, domain = clash
        raise HTTPException(
            409,
            {"code": "domain_in_use",
             "message": f"Email domain already used by brand kit {owner.name!r}",
             "domain": domain,
             "brand_kit_id": owner.id},
        )
    _check_asset(db, org.id, payload.logo_asset_id)
    data = payload.model_dump()
    data["email_domains"] = json.dumps(data["email_domains"])
    kit = models.BrandKit(organization_id=org.id, **data)
    db.add(kit)
    db.flush()
    after = services.brand_kit_audit_snapshot(kit)
    services.audit(db, org.id, "brand_kit_create", json.dumps({"after": after}))
    db.commit()
    db.refresh(kit)
    return kit


@app.get("/api/brand-kits/{kit_id}", response_model=schemas.BrandKitOut)
def get_brand_kit(kit_id: int, db: Session = Depends(get_db)) -> models.BrandKit:
    return _brand_kit_or_404(db, _org(db), kit_id)


@app.patch("/api/brand-kits/{kit_id}", response_model=schemas.BrandKitOut)
def patch_brand_kit(
    kit_id: int, payload: schemas.BrandKitUpdate, db: Session = Depends(get_db)
) -> models.BrandKit:
    org = _org(db)
    kit = _brand_kit_or_404(db, org, kit_id)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and services.find_brand_kit_by_name(
        db, org.id, data["name"], exclude_id=kit.id
    ) is not None:
        raise HTTPException(
            409,
            {"code": "name_in_use", "message": "A brand kit with this name already exists"},
        )
    if "email_domains" in data:
        clash = services.find_domain_owner_kit(
            db, org.id, data["email_domains"], exclude_id=kit.id
        )
        if clash is not None:
            owner, domain = clash
            raise HTTPException(
                409,
                {"code": "domain_in_use",
                 "message": f"Email domain already used by brand kit {owner.name!r}",
                 "domain": domain,
                 "brand_kit_id": owner.id},
            )
        data["email_domains"] = json.dumps(data["email_domains"])
    if "logo_asset_id" in data:
        _check_asset(db, org.id, data["logo_asset_id"])
    before = services.brand_kit_audit_snapshot(kit)
    for key, value in data.items():
        setattr(kit, key, value)
    kit.updated_at = models.utcnow()
    after = services.brand_kit_audit_snapshot(kit)
    services.audit(
        db, org.id, "brand_kit_update",
        json.dumps({"before": before, "after": after, "fields": sorted(data.keys())}),
    )
    db.commit()
    db.refresh(kit)
    return kit


@app.delete("/api/brand-kits/{kit_id}", status_code=204)
def delete_brand_kit(kit_id: int, db: Session = Depends(get_db)) -> Response:
    org = _org(db)
    kit = _brand_kit_or_404(db, org, kit_id)
    try:
        services.delete_brand_kit(db, org, kit)
    except services.BrandKitInUse as exc:
        raise HTTPException(
            409,
            {
                "code": "brand_kit_in_use",
                "message": "Brand kit is still assigned to employees or templates",
                "employees": exc.employees,
                "templates": exc.templates,
            },
        ) from exc
    db.commit()
    return Response(status_code=204)


def _visual_http_error(exc: Exception) -> HTTPException:
    from app.visual import VisualValidationError

    if isinstance(exc, VisualValidationError):
        return HTTPException(422, {"code": exc.code, "message": exc.message})
    return HTTPException(422, {"code": "visual_error", "message": str(exc)})


@app.post("/api/templates", response_model=schemas.TemplateOut)
def create_template(
    payload: schemas.TemplateCreate, db: Session = Depends(get_db)
) -> models.SignatureTemplate:
    org = _org(db)
    _check_legal_notice(db, org.id, payload.legal_notice_id)
    _check_brand_kit(db, org.id, payload.brand_kit_id)
    if payload.is_default:
        # S-a: pin NULL rows to the default they render today BEFORE it changes.
        rules.fill_null_templates(db, org.id)
        db.flush()
        for tpl in (
            db.query(models.SignatureTemplate)
            .filter(models.SignatureTemplate.organization_id == org.id)
            .all()
        ):
            tpl.is_default = False
    data = payload.model_dump()
    # Phase 5 fields applied after the row exists so legal_notice_id is available for compile.
    phase5_keys = (
        "editor_mode", "visual_json", "html_body", "compact_html",
        "restore_visual", "starter_layout", "confirm_detach",
    )
    phase5 = {k: data.pop(k) for k in phase5_keys if k in data}
    tpl = models.SignatureTemplate(organization_id=org.id, **data)
    if not tpl.legal_notice_id:
        legal = (
            db.query(models.LegalNotice)
            .filter(
                models.LegalNotice.organization_id == org.id,
                models.LegalNotice.is_active.is_(True),
            )
            .order_by(models.LegalNotice.id.desc())
            .first()
        )
        if legal:
            tpl.legal_notice_id = legal.id
    db.add(tpl)
    db.flush()
    audit_action = "template_create"
    if phase5.get("editor_mode", "classic") != "classic" or phase5.get("visual_json") or phase5.get("starter_layout"):
        try:
            action = services.apply_template_visual_fields(
                db, org, tpl, phase5, creating=True,
            )
            for key, value in phase5.items():
                if key in ("html_body", "compact_html", "visual_json") and value is not None:
                    setattr(tpl, key, value)
            if action:
                audit_action = action
        except (ValueError, Exception) as exc:
            from app.visual import VisualValidationError
            if isinstance(exc, (VisualValidationError, ValueError)):
                raise _visual_http_error(exc) from exc
            raise
    services.audit(db, org.id, audit_action, tpl.name)
    db.flush()
    # B3: a new default only fills employees that have no template at all; everyone else
    # keeps their stored template and shows up as pending drift for review.
    rules.fill_null_templates(db, org.id)
    db.commit()
    db.refresh(tpl)
    return tpl


@app.patch("/api/templates/{template_id}", response_model=schemas.TemplateOut)
def patch_template(
    template_id: int, payload: schemas.TemplateUpdate, db: Session = Depends(get_db)
) -> models.SignatureTemplate:
    org = _org(db)
    tpl = db.get(models.SignatureTemplate, template_id)
    if not tpl or tpl.organization_id != org.id:
        raise HTTPException(404, "Template not found")
    data = payload.model_dump(exclude_unset=True)
    if "legal_notice_id" in data:
        _check_legal_notice(db, org.id, data["legal_notice_id"])
    if "brand_kit_id" in data:
        _check_brand_kit(db, org.id, data["brand_kit_id"])
    if "is_default" in data and bool(data["is_default"]) != bool(tpl.is_default):
        # S-a: setting OR clearing the default changes what NULL rows render; pin them to
        # the default they render today first.
        rules.fill_null_templates(db, org.id)
        db.flush()
    if data.get("is_default"):
        for other in (
            db.query(models.SignatureTemplate)
            .filter(models.SignatureTemplate.organization_id == org.id)
            .all()
        ):
            other.is_default = False
    phase5_keys = (
        "editor_mode", "visual_json", "html_body", "compact_html",
        "restore_visual", "starter_layout", "confirm_detach",
    )
    phase5 = {k: data.pop(k) for k in phase5_keys if k in data}
    for key, value in data.items():
        setattr(tpl, key, value)
    audit_action = "template_update"
    if phase5:
        try:
            action = services.apply_template_visual_fields(db, org, tpl, phase5, creating=False)
            for key, value in phase5.items():
                if key in ("html_body", "compact_html", "visual_json") and key in phase5:
                    if value is not None or key in payload.model_fields_set:
                        setattr(tpl, key, value)
            if action:
                audit_action = action
        except (ValueError, Exception) as exc:
            from app.visual import VisualValidationError
            if isinstance(exc, (VisualValidationError, ValueError)):
                raise _visual_http_error(exc) from exc
            raise
    services.audit(db, org.id, audit_action, tpl.name)
    db.flush()
    rules.fill_null_templates(db, org.id)
    db.commit()
    db.refresh(tpl)
    return tpl


@app.get("/api/employees", response_model=list[schemas.EmployeeOut])
def list_employees(db: Session = Depends(get_db)) -> list[models.Employee]:
    org = _org(db)
    return (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id)
        .order_by(models.Employee.last_name, models.Employee.first_name)
        .all()
    )


@app.patch("/api/employees/{employee_id}", response_model=schemas.EmployeeOut)
def patch_employee(
    employee_id: int, payload: schemas.EmployeeUpdate, db: Session = Depends(get_db)
) -> models.Employee:
    org = _org(db)
    emp = db.get(models.Employee, employee_id)
    if not emp or emp.organization_id != org.id:
        raise HTTPException(404, "Employee not found")
    data = payload.model_dump(exclude_unset=True)
    changes = []
    for key, value in data.items():
        if getattr(emp, key) != value:
            changes.append(key)
            if key == "active":  # B3: active is a resolver input; audit from -> to
                services.audit(db, org.id, "employee_active_changed", f"email={emp.email} active={emp.active}->{value}")
            if key == "is_shared_mailbox":
                # Flag/badge only; explicit delegates are managed via
                # PUT /api/employees/{id}/shared-mailbox-delegates and are not cleared here.
                emp.shared_mailbox_flag_source = "manual"
                services.audit(
                    db,
                    org.id,
                    "shared_mailbox_flag_changed",
                    f"email={emp.email} is_shared_mailbox={emp.is_shared_mailbox}->{value} "
                    f"delegates_preserved=true flag_source=manual",
                )
            if key == "shared_mailbox_sync":
                services.audit(
                    db,
                    org.id,
                    "shared_mailbox_sync_changed",
                    f"email={emp.email} shared_mailbox_sync={emp.shared_mailbox_sync}->{value}",
                )
        setattr(emp, key, value)
    services.audit(db, org.id, "employee_update", f"{emp.email} fields={','.join(sorted(changes)) or 'none'}")
    db.commit()
    db.refresh(emp)
    return emp


@app.put("/api/employees/{employee_id}/brand-kit", response_model=schemas.EmployeeOut)
def put_employee_brand_kit(
    employee_id: int, payload: schemas.EmployeeBrandKitBody, db: Session = Depends(get_db)
) -> models.Employee:
    """Assign or clear an employee's brand kit (not via EmployeeUpdate)."""
    org = _org(db)
    emp = db.get(models.Employee, employee_id)
    if not emp or emp.organization_id != org.id:
        raise HTTPException(404, "Employee not found")
    _check_brand_kit(db, org.id, payload.brand_kit_id)
    before = emp.brand_kit_id
    emp.brand_kit_id = payload.brand_kit_id
    services.audit(
        db,
        org.id,
        "employee_brand_kit",
        json.dumps(
            {"email": emp.email, "before": before, "after": payload.brand_kit_id}
        ),
    )
    db.commit()
    db.refresh(emp)
    return emp


@app.get(
    "/api/employees/{employee_id}/shared-mailbox-delegates",
    response_model=schemas.SharedMailboxDelegatesOut,
    dependencies=[Depends(require_admin)],
)
def get_shared_mailbox_delegates(employee_id: int, db: Session = Depends(get_db)) -> schemas.SharedMailboxDelegatesOut:
    org = _org(db)
    emp = db.get(models.Employee, employee_id)
    if not emp or emp.organization_id != org.id:
        raise HTTPException(404, "Employee not found")
    delegates = services.list_shared_mailbox_delegates(db, org, emp)
    return schemas.SharedMailboxDelegatesOut(
        shared_employee_id=emp.id,
        is_shared_mailbox=bool(emp.is_shared_mailbox),
        delegates=[
            schemas.SharedMailboxDelegateOut(
                employee_id=d.id,
                email=d.email,
                first_name=d.first_name,
                last_name=d.last_name,
                display_name=d.display_name,
            )
            for d in delegates
        ],
    )


def _verify_m365_object_matches_email(external_id: str, email: str) -> None:
    """When Microsoft 365 is configured, require Graph mail or UPN to match email.

    Empty Graph mail and UPN is rejected (fail closed). Lookup is skipped only when
    Microsoft 365 directory settings are not configured.
    """
    provider = Microsoft365DirectoryProvider()
    try:
        if provider.missing_settings():
            return
        found = provider.lookup_user(external_id)
        if found is None:
            raise HTTPException(400, "That Microsoft 365 object id was not found")
        graph_mail = (found.get("mail") or found.get("user_principal_name") or "").strip().lower()
        if not graph_mail:
            raise HTTPException(400, "That Microsoft 365 object id has no mail or user principal name")
        if graph_mail != email:
            raise HTTPException(400, "That Microsoft 365 object id does not match this email")
    except DirectoryError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        provider.close()


@app.post(
    "/api/employees/shared-mailbox",
    response_model=schemas.EmployeeOut,
    dependencies=[Depends(require_admin)],
)
def create_shared_mailbox_employee(
    payload: schemas.SharedMailboxCreateBody,
    db: Session = Depends(get_db),
) -> models.Employee:
    """Create a shared mailbox employee row tied to a Microsoft 365 object id."""
    org = _org(db)
    email = str(payload.email).strip().lower()
    external_id = payload.external_id.strip().lower()
    _verify_m365_object_matches_email(external_id, email)
    clash = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.email == email)
        .first()
    )
    if clash is not None:
        raise HTTPException(409, "An employee with this email already exists")
    ext_clash = (
        db.query(models.Employee)
        .filter(
            models.Employee.organization_id == org.id,
            models.Employee.source == "m365",
            models.Employee.external_id == external_id,
        )
        .first()
    )
    if ext_clash is not None:
        raise HTTPException(409, "This Microsoft 365 object id is already linked")
    default_tpl = (
        db.query(models.SignatureTemplate)
        .filter(
            models.SignatureTemplate.organization_id == org.id,
            models.SignatureTemplate.is_default.is_(True),
        )
        .order_by(models.SignatureTemplate.id)
        .first()
    )
    try:
        with directory_sync.directory_lock(directory_sync._engine_of(db)) as _lease:
            emp = models.Employee(
                organization_id=org.id,
                email=email,
                source="m365",
                external_id=external_id,
                display_name=payload.display_name.strip(),
                active=True,
                is_shared_mailbox=True,
                shared_mailbox_sync="auto",
                shared_mailbox_flag_source="manual",
                template_id=default_tpl.id if default_tpl else None,
                template_source="default",
                template_assigned_at=models.utcnow(),
            )
            db.add(emp)
            db.flush()
            rules.assign_joiners(db, org.id, [emp])
            services.audit(
                db,
                org.id,
                "shared_mailbox_created",
                f"email={email} external_id={external_id} source=m365",
            )
            db.commit()
            db.refresh(emp)
            return emp
    except directory_sync.SyncInProgress as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post(
    "/api/employees/{employee_id}/link-m365",
    response_model=schemas.EmployeeOut,
    dependencies=[Depends(require_admin)],
)
def link_employee_to_m365(
    employee_id: int,
    payload: schemas.LinkM365Body,
    db: Session = Depends(get_db),
) -> models.Employee:
    """Attach a CSV/email-only row to Microsoft 365 by object id (shared mailboxes imported before auto-sync)."""
    org = _org(db)
    emp = db.get(models.Employee, employee_id)
    if not emp or emp.organization_id != org.id:
        raise HTTPException(404, "Employee not found")
    src = (emp.source or "csv").strip().lower()
    if not emp.is_shared_mailbox:
        raise HTTPException(400, "Only shared mailbox rows can be linked to Microsoft 365")
    if src not in ("csv", "", "m365"):
        raise HTTPException(400, "Only CSV-imported rows can be linked")
    external_id = payload.external_id
    clash = (
        db.query(models.Employee)
        .filter(
            models.Employee.organization_id == org.id,
            models.Employee.source == "m365",
            models.Employee.external_id == external_id,
            models.Employee.id != emp.id,
        )
        .first()
    )
    if clash is not None:
        raise HTTPException(409, "This Microsoft 365 object id is already linked to another person")
    _verify_m365_object_matches_email(external_id, emp.email.lower())
    try:
        with directory_sync.directory_lock(directory_sync._engine_of(db)) as _lease:
            emp.source = "m365"
            emp.external_id = external_id
            if emp.is_shared_mailbox:
                emp.shared_mailbox_flag_source = "manual"
            services.audit(
                db,
                org.id,
                "employee_linked_m365",
                f"email={emp.email} external_id={external_id} is_shared_mailbox={emp.is_shared_mailbox}",
            )
            db.flush()
            db.commit()
            db.refresh(emp)
            return emp
    except directory_sync.SyncInProgress as exc:
        raise HTTPException(409, str(exc)) from exc


@app.put(
    "/api/employees/{employee_id}/shared-mailbox-delegates",
    response_model=schemas.SharedMailboxDelegatesOut,
    dependencies=[Depends(require_admin)],
)
def put_shared_mailbox_delegates(
    employee_id: int,
    payload: schemas.SharedMailboxDelegatesBody,
    db: Session = Depends(get_db),
) -> schemas.SharedMailboxDelegatesOut:
    org = _org(db)
    emp = db.get(models.Employee, employee_id)
    if not emp or emp.organization_id != org.id:
        raise HTTPException(404, "Employee not found")
    try:
        delegates = services.replace_shared_mailbox_delegates(db, org, emp, payload.delegate_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return schemas.SharedMailboxDelegatesOut(
        shared_employee_id=emp.id,
        is_shared_mailbox=bool(emp.is_shared_mailbox),
        delegates=[
            schemas.SharedMailboxDelegateOut(
                employee_id=d.id,
                email=d.email,
                first_name=d.first_name,
                last_name=d.last_name,
                display_name=d.display_name,
            )
            for d in delegates
        ],
    )


@app.post("/api/employees/import")
async def import_employees(
    file: UploadFile = File(...), db: Session = Depends(get_db)
) -> dict:
    org = _org(db)
    content = bytearray()
    while chunk := await file.read(64 * 1024):
        content += chunk
        if len(content) > MAX_CSV_UPLOAD_BYTES:
            raise HTTPException(413, TOO_LARGE_CSV)
    raw = bytes(content)
    if not raw:
        raise HTTPException(400, "Empty CSV")
    try:
        return await run_in_threadpool(services.import_csv, db, org, raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/assets", response_model=list[schemas.AssetOut])
def list_assets(db: Session = Depends(get_db)) -> list[models.Asset]:
    org = _org(db)
    return (
        db.query(models.Asset)
        .filter(models.Asset.organization_id == org.id)
        .order_by(models.Asset.id.desc())
        .all()
    )


@app.post("/api/assets", response_model=schemas.AssetOut)
async def upload_asset(
    file: UploadFile = File(...),
    set_as_logo: bool = False,
    db: Session = Depends(get_db),
) -> models.Asset:
    org = _org(db)
    content = bytearray()
    while chunk := await file.read(64 * 1024):  # never more than the cap (+ one chunk) in memory
        content += chunk
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, TOO_LARGE)
    content = bytes(content)
    if not content:
        raise HTTPException(400, "Empty file")
    # The bytes decide the type: the declared Content-Type and the filename are not trusted.
    mime = detect_image_type(content)
    if mime is None:
        raise HTTPException(400, f"Only {ALLOWED_TYPES_TEXT} images can be uploaded (checked by file content)")
    filename = safe_filename(file.filename or "logo", mime)  # extension forced to the detected type

    def _store() -> models.Asset:
        asset = services.store_asset(
            db, org, filename=filename, content=content, content_type=mime,
        )
        if set_as_logo:
            org.logo_asset_id = asset.id
            services.audit(db, org.id, "logo_set", str(asset.id))
            db.commit()
        return asset

    return await run_in_threadpool(_store)


@app.post("/api/assets/url", response_model=schemas.AssetOut)
def register_asset_url(
    payload: schemas.AssetUrlCreate, db: Session = Depends(get_db)
) -> models.Asset:
    """Register an email-safe absolute URL (SharePoint guest link, CDN, etc.)."""
    org = _org(db)
    try:
        asset = services.register_asset_url(
            db,
            org,
            public_url=payload.public_url,
            filename=payload.filename,
            content_type=payload.content_type,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if payload.set_as_logo:
        org.logo_asset_id = asset.id
        services.audit(db, org.id, "logo_set", str(asset.id))
        db.commit()
        db.refresh(asset)
    return asset


@app.post("/api/employees/assign-department")
def assign_department(
    payload: schemas.AssignByDepartment, db: Session = Depends(get_db)
) -> dict:
    org = _org(db)
    try:
        return services.assign_template_by_department(
            db,
            org,
            department=payload.department,
            template_id=payload.template_id,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# O_NOFOLLOW: a symlink as the file itself fails to open (ELOOP). O_NONBLOCK: a FIFO cannot hang
# the open (only regular files are served). Both are 0 where the OS lacks them.
_ASSET_OPEN_FLAGS = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_BINARY", 0))
_CHUNK = 64 * 1024


def _open_servable(asset: models.Asset) -> tuple[BinaryIO, str, int] | None:
    """Open a stored local asset for serving: (unbuffered file, type, size), or None when it is
    not served.

    Served only when its stored type is PNG/JPEG/GIF/WebP; its real path is exactly
    ASSETS_DIR/<provider_ref> with no symlink anywhere below ASSETS_DIR (so never outside it);
    the file opens with O_NOFOLLOW as a regular file that is the same file as that real path; and
    its bytes match the stored type. The caller serves from the returned file, so the checked file
    and the served file are the same open file. The caller owns the file and must close it; on
    every refusal or error here it is already closed."""
    if asset.content_type not in ALLOWED:
        return None
    root = os.path.realpath(ASSETS_DIR)
    path = os.path.join(root, *asset.provider_ref.split("/"))
    if os.path.realpath(path) != path or os.path.commonpath([root, path]) != root:
        return None  # a symlink in the way, or a ref that leaves ASSETS_DIR
    try:
        fd = os.open(path, _ASSET_OPEN_FLAGS)
    except OSError:
        return None
    try:
        fh = os.fdopen(fd, "rb", buffering=0)  # from here on, closing fh closes fd (also on GC)
    except BaseException:
        os.close(fd)
        raise
    try:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or not os.path.samestat(st, os.stat(path, follow_symlinks=False)):
            fh.close()
            return None
        head = fh.read(HEADER_BYTES + 1)
        if detect_image_type(head) != asset.content_type:
            fh.close()
            return None
        fh.seek(0)
        return fh, asset.content_type, st.st_size
    except OSError:
        fh.close()
        return None
    except BaseException:
        fh.close()
        raise


def _read_file(fh: BinaryIO) -> Iterator[bytes]:
    with fh:
        while chunk := fh.read(_CHUNK):
            yield chunk


class _FileStreamingResponse(StreamingResponse):
    """Streams an already-open file and always closes it once the response is done, including
    when the client disconnects (or sending fails) before the body iterator ever runs: the
    iterator's own `with` cannot cover that case, because a generator that never started never
    runs its cleanup."""

    def __init__(self, fh: BinaryIO, **kwargs) -> None:
        self._fh = fh
        super().__init__(_read_file(fh), **kwargs)

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._fh.close()


def _unservable_asset_counts(db: Session) -> dict[str, int]:
    """Counts only (no names or URLs) of stored assets that fail today's image rules."""
    out: dict[str, int] = {}
    for asset in db.query(models.Asset):
        if asset.provider == "local":
            opened = _open_servable(asset)
            if opened is None:
                out["local"] = out.get("local", 0) + 1
            else:
                opened[0].close()
        elif not services.url_logo_ok(asset):
            out["url"] = out.get("url", 0) + 1
    return out


@app.get("/assets/{org_id}/{filename}")
@app.head("/assets/{org_id}/{filename}", include_in_schema=False)
def serve_asset(org_id: int, filename: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """Public (email recipients load these images). Only a file that is a stored local asset of
    the org named in the path is served (no stray files, never a row of another org, never
    through a symlink), only as a PNG/JPEG/GIF/WebP whose bytes match its stored type, and never
    with a type guessed from the filename. Anything else is a 404. HEAD: same headers, no body."""
    ref = f"{org_id}/{filename}"
    asset = (
        db.query(models.Asset)
        .filter(models.Asset.provider == "local", models.Asset.provider_ref == ref,
                models.Asset.organization_id == org_id)
        .first()
    )
    opened = _open_servable(asset) if asset is not None else None
    if opened is None:
        raise HTTPException(404, "Asset not found")
    fh, mime, size = opened
    try:
        headers = {
            "Content-Length": str(size),
            "Content-Disposition": f'inline; filename="{safe_filename(asset.filename, mime)}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": ASSET_CSP,  # the middleware sets the same for /assets/*
        }
        if request.method == "HEAD":
            fh.close()
            return Response(b"", media_type=mime, headers=headers)
        return _FileStreamingResponse(fh, media_type=mime, headers=headers)  # closes fh when done
    except BaseException:
        fh.close()
        raise


def _rewrite_asset_urls_for_preview(html: str) -> str:
    """Rewrite local asset URLs from absolute to relative for server-rendered preview iframes.

    When PUBLIC_BASE_URL host doesn't match the actual serving host (common in tests),
    sandboxed preview iframes can't load cross-host images due to CSP img-src 'self'.
    Relative URLs resolve against the parent and work in these cases.

    Only rewrites URLs matching PUBLIC_BASE_URL + /assets/{org_id}/ pattern.
    External CDN URLs (https://cdn.example.com/assets/...) are preserved.

    Used for preview_html on template preview and employee signature APIs.
    Those responses keep absolute URLs in html for Copy HTML / paste into Gmail/Outlook.
    """
    settings = get_settings()
    base_url = settings.public_base_url.rstrip("/")
    # Match only URLs that start with our PUBLIC_BASE_URL followed by /assets/{org_id}/
    # or the bundled social icons. Visual templates use the https form of a local base.
    for base in dict.fromkeys((base_url, hosted_image_base(base_url))):
        if base:
            pattern = re.escape(base) + r'(/(?:assets/\d+|static/designer/social)/[^"]+)'
            html = re.sub(f'(src="){pattern}', r'\1\2', html)
    return html


@app.get("/api/employees/{employee_id}/signature", response_model=schemas.RenderOut)
def employee_signature(
    employee_id: int,
    include_legal: bool = True,
    variant: str = "full",
    db: Session = Depends(get_db),
) -> schemas.RenderOut:
    org = _org(db)
    emp = db.get(models.Employee, employee_id)
    if not emp or emp.organization_id != org.id:
        raise HTTPException(404, "Employee not found")
    kind = "compact" if (variant or "").strip().lower() == "compact" else "full"
    try:
        result = services.render_employee(
            db, org, emp, include_legal=include_legal, variant=kind, deploy=True
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    # html: absolute URLs for Copy HTML button (IT pastes into Gmail/Outlook/Apple Mail)
    # preview_html: rewritten for preview iframe (scoped to PUBLIC_BASE_URL)
    result["preview_html"] = _rewrite_asset_urls_for_preview(result["html"])
    return schemas.RenderOut(**result)


@app.get("/api/export/all")
def export_all(db: Session = Depends(get_db)) -> dict:
    org = _org(db)
    employees = (
        db.query(models.Employee)
        .filter(
            models.Employee.organization_id == org.id,
            models.Employee.active.is_(True),
        )
        .all()
    )
    items = []
    for emp in employees:
        try:
            items.append(
                services.render_employee(db, org, emp, include_legal=True, deploy=True)
            )
        except ValueError:
            continue
    services.audit(db, org.id, "bulk_export", f"count={len(items)}")
    db.commit()
    return {"count": len(items), "signatures": items}


AUDIT_CATEGORIES = {
    "rules": set(rules.RULE_ACTIONS),
    "overrides": set(rules.OVERRIDE_ACTIONS),
    "gmail": {"gmail_push_preview", "gmail_signature_push"},
    "directory": {"directory_sync"},
    "server_rule": {"server_rule_marker", "server_rule_scripts", "server_rule_google"},
    "templates": {"template_create", "template_update", "legal_create", "org_update", "logo_set",
                  "asset_upload", "asset_url_register",
                  "brand_kit_create", "brand_kit_update", "brand_kit_delete", "employee_brand_kit"},
}


def _audit_query(db: Session, org_id: int, category: str, plan_id: int | None, q: str):
    query = db.query(models.AuditEvent).filter(models.AuditEvent.organization_id == org_id)
    if category and category != "all":
        if category == "other":
            known = set().union(*AUDIT_CATEGORIES.values())
            query = query.filter(models.AuditEvent.action.notin_(known))
        elif category in AUDIT_CATEGORIES:
            query = query.filter(models.AuditEvent.action.in_(AUDIT_CATEGORIES[category]))
        else:
            raise HTTPException(400, "Unknown audit category")
    if plan_id is not None:
        query = query.filter(models.AuditEvent.plan_id == plan_id)
    if q:
        like = f"%{q.lower()}%"
        query = query.filter(func.lower(models.AuditEvent.detail).like(like))
    return query.order_by(models.AuditEvent.id.desc())


def _audit_json(e: models.AuditEvent) -> dict:
    return {
        "id": e.id,
        "actor": e.actor,
        "action": e.action,
        "detail": e.detail,
        "plan_id": e.plan_id,
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


@app.get("/api/audit")
def audit_log(
    category: str = "",
    plan_id: int | None = None,
    q: str = Query("", max_length=200),
    before_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict]:
    org = _org(db)
    query = _audit_query(db, org.id, category, plan_id, q)
    if before_id is not None:
        query = query.filter(models.AuditEvent.id < before_id)
    return [_audit_json(e) for e in query.limit(limit).all()]


@app.get("/api/audit.csv")
def audit_csv(
    category: str = "",
    plan_id: int | None = None,
    q: str = Query("", max_length=200),
    db: Session = Depends(get_db),
) -> Response:
    import csv
    import io

    org = _org(db)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["time", "actor", "action", "plan_id", "detail"])
    for e in _audit_query(db, org.id, category, plan_id, q).limit(100000):
        w.writerow([rules.safe_csv_cell(x) for x in (
            e.created_at.isoformat() if e.created_at else "", e.actor, e.action, e.plan_id or "", e.detail,
        )])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="signops-audit.csv"'})


# ---- Phase 2a: read-only directory sync (admin token required) -----------------


def _sync_provider(name: str):
    providers = directory_sync.get_sync_providers()
    if name not in providers:
        raise HTTPException(404, "Unknown directory provider")
    return providers[name]


def _last_run(db: Session, org_id: int, provider: str) -> models.DirectorySyncRun | None:
    return (
        db.query(models.DirectorySyncRun)
        .filter(
            models.DirectorySyncRun.organization_id == org_id,
            models.DirectorySyncRun.provider == provider,
        )
        .order_by(models.DirectorySyncRun.id.desc())
        .first()
    )


def _admin_guard() -> str:
    """How the directory endpoints are guarded: "sso" when IT sign-in is configured, else "closed"."""
    if sso.sso_enabled() and not sso.config_errors():
        return "sso"
    return "closed"


@app.get(
    "/api/directory/status",
    response_model=schemas.DirectoryStatusOut,
    dependencies=[Depends(require_admin)],
)
def directory_status(db: Session = Depends(get_db)) -> schemas.DirectoryStatusOut:
    org = _org(db)
    statuses = []
    for name, provider in directory_sync.get_sync_providers().items():
        info = provider.status()
        last = _last_run(db, org.id, name)
        info["last_run"] = schemas.DirectorySyncRunOut.model_validate(last) if last else None
        statuses.append(schemas.DirectoryProviderStatus(**info))
    synced = (
        db.query(models.Employee)
        .filter(
            models.Employee.organization_id == org.id,
            models.Employee.source != "csv",
            models.Employee.active.is_(True),
        )
        .count()
    )
    groups = (
        db.query(models.DirectoryGroup)
        .filter(models.DirectoryGroup.organization_id == org.id)
        .count()
    )
    reason = scheduler.disabled_reason()
    minutes = scheduler.schedule_minutes()
    names = scheduler.schedule_providers()
    schedule = schemas.DirectoryScheduleOut(
        enabled=reason is None, minutes=minutes if reason is None else 0, providers=names,
        disabled_reason=reason,
        next_due={n: scheduler.next_due(db, org.id, n, minutes) for n in names} if reason is None else {},
    )
    return schemas.DirectoryStatusOut(
        admin_guard=_admin_guard(), providers=statuses, synced_people=synced, groups=groups, schedule=schedule
    )


@app.post(
    "/api/directory/sync/{provider_name}",
    response_model=schemas.DirectorySyncRunOut,
    dependencies=[Depends(require_admin)],
)
def directory_sync_now(
    provider_name: str,
    allow_deactivations: int = Query(0, ge=0, le=100000),
    allow_shared_creates: int = Query(0, ge=0, le=100000),
    allow_delegate_removals: int = Query(0, ge=0, le=100000),
    confirm_exchange_delegates: int = Query(0, ge=0, le=1),
    exchange_preview_fingerprint: str | None = Query(None, max_length=128),
    db: Session = Depends(get_db),
) -> models.DirectorySyncRun:
    org = _org(db)
    provider = _sync_provider(provider_name)
    missing = provider.status()["missing"]
    if missing:
        raise HTTPException(400, "Provider not configured. Missing: " + ", ".join(missing))
    # M1/L4: dialog Confirm must match the stored preview and the live plan being applied.
    if confirm_exchange_delegates and exchange_preview_fingerprint is not None:
        from app.providers import exchange_m365_readonly as exo

        stale = {
            "code": "preview_stale",
            "message": "The Exchange preview you reviewed is no longer current. "
            "Open Review delegates again, then Confirm.",
        }
        if not exo.reviewed_fingerprint_matches_stored(db, exchange_preview_fingerprint):
            raise HTTPException(409, stale)
        st = exo.status()
        if st.enabled and st.configured:
            try:
                payload = exo.fetch_delegates()
                live = exo.live_delegate_preview_fingerprint(db, org, payload)
            except exo.ExchangeSyncError:
                live = ""
            if live and not exo.reviewed_fingerprint_matches_live(
                exchange_preview_fingerprint, live
            ):
                exo.store_delegate_preview(db, live)
                db.commit()
                raise HTTPException(409, stale)
    try:
        return directory_sync.run_sync(
            db,
            org,
            provider,
            allow_deactivations=allow_deactivations,
            allow_shared_creates=allow_shared_creates,
            allow_delegate_removals=allow_delegate_removals,
            confirm_exchange_delegates=bool(confirm_exchange_delegates),
            exchange_preview_fingerprint=exchange_preview_fingerprint,
        )
    except directory_sync.SyncInProgress as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get(
    "/api/directory/runs",
    response_model=list[schemas.DirectorySyncRunOut],
    dependencies=[Depends(require_admin)],
)
def directory_runs(db: Session = Depends(get_db)) -> list[models.DirectorySyncRun]:
    org = _org(db)
    return (
        db.query(models.DirectorySyncRun)
        .filter(models.DirectorySyncRun.organization_id == org.id)
        .order_by(models.DirectorySyncRun.id.desc())
        .limit(20)
        .all()
    )


@app.get(
    "/api/directory/exchange/preview",
    dependencies=[Depends(require_admin), Depends(require_session_admin_role)],
)
def directory_exchange_preview(db: Session = Depends(get_db)) -> dict:
    """Live Exchange delegate preview for Review delegates. Does not apply changes."""
    from app.providers import exchange_m365_readonly as exo

    org = _org(db)
    st = exo.status()
    if not st.enabled:
        raise HTTPException(400, "Exchange delegate sync is disabled (M365_EXCHANGE_DELEGATE_SYNC=0).")
    if not st.configured:
        raise HTTPException(400, "Exchange delegate sync is not configured.")
    try:
        payload = exo.fetch_delegates()
        return exo.preview_exchange_delegate_changes(db, org, payload)
    except exo.ExchangeSyncError as exc:
        raise HTTPException(400, f"exchange: {exc}") from exc


@app.get(
    "/api/directory/groups",
    response_model=list[schemas.DirectoryGroupOut],
    dependencies=[Depends(require_admin)],
)
def directory_groups(db: Session = Depends(get_db)) -> list[schemas.DirectoryGroupOut]:
    org = _org(db)
    rows = (
        db.query(models.DirectoryGroup)
        .filter(models.DirectoryGroup.organization_id == org.id)
        .order_by(models.DirectoryGroup.source, models.DirectoryGroup.kind, models.DirectoryGroup.name)
        .all()
    )
    return [
        schemas.DirectoryGroupOut(
            id=g.id,
            external_id=g.external_id,
            source=g.source,
            kind=g.kind,
            name=g.name,
            email=g.email,
            member_count=len(g.members),
        )
        for g in rows
    ]


# ---- Slice 2b: Gmail signature push (admin token required) ---------------------
# Preview first (reads current signatures, records a plan), then push with an explicit
# confirmation count. Only active Google-synced users are eligible.


def _gmail_error(exc: gmail_push.GmailPushError, run_id: int | None = None) -> HTTPException:
    status = {"dwd_not_authorized": 403, "config_error": 400, "deadline_exceeded": 504}.get(exc.code, 502)
    detail = {"code": exc.code, "message": str(exc)}
    if run_id is not None:
        detail["run_id"] = run_id
    return HTTPException(status, detail)


def _gmail_provider_ready():
    provider = gmail_push.get_gmail_provider()
    missing = provider.missing_settings()
    if missing:
        raise HTTPException(400, "Gmail push not configured. Missing: " + ", ".join(missing))
    return provider


@app.get(
    "/api/gmail/status",
    response_model=schemas.GmailPushStatusOut,
    dependencies=[Depends(require_admin)],
)
def gmail_status(db: Session = Depends(get_db)) -> schemas.GmailPushStatusOut:
    org = _org(db)
    s = get_settings()
    info = gmail_push.get_gmail_provider().status()
    return schemas.GmailPushStatusOut(
        **info,
        eligible_users=gmail_push._eligible(db, org).count(),
        concurrency=gmail_push.concurrency(),
        max_failure_pct=s.gmail_push_max_failure_pct,
        max_signature_chars=min(s.gmail_signature_max_chars, 10000),
    )


@app.post(
    "/api/gmail/preview",
    response_model=schemas.GmailPreviewOut,
    dependencies=[Depends(require_admin)],
)
def gmail_preview(payload: schemas.GmailPreviewIn, db: Session = Depends(get_db)) -> schemas.GmailPreviewOut:
    org = _org(db)
    provider = _gmail_provider_ready()
    try:
        try:
            run, items = gmail_push.preview(
                db, org, provider, payload.target, group_id=payload.group_id, employee_id=payload.employee_id
            )
        except gmail_push.PushRequestError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except gmail_push.GmailPushError as exc:
            raise _gmail_error(exc) from exc
        return schemas.GmailPreviewOut(
            run=schemas.GmailPushRunOut.model_validate(run),
            confirm_required=run.planned_updates,
            items=[schemas.GmailPreviewItemOut(**i) for i in items],
        )
    finally:
        provider.close()


@app.post(
    "/api/gmail/runs/{run_id}/push",
    response_model=schemas.GmailPushRunDetailOut,
    dependencies=[Depends(require_admin)],
)
def gmail_push_run(
    run_id: int, payload: schemas.GmailPushIn, db: Session = Depends(get_db)
) -> schemas.GmailPushRunDetailOut:
    org = _org(db)
    provider = _gmail_provider_ready()
    try:
        try:
            run = gmail_push.push(db, org, provider, run_id, confirm=payload.confirm)
        except gmail_push.PushRequestError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except gmail_push.PushInProgress as exc:
            raise HTTPException(409, str(exc)) from exc
        if run.error_code == "dwd_not_authorized":
            raise _gmail_error(gmail_push.GmailPushError(run.error_code, run.error, fatal=True), run.id)
        return _gmail_run_detail(db, run)
    finally:
        provider.close()


def _gmail_run_detail(db: Session, run: models.SignaturePushRun) -> schemas.GmailPushRunDetailOut:
    results = (
        db.query(models.SignaturePushResult)
        .filter(models.SignaturePushResult.run_id == run.id)
        .order_by(models.SignaturePushResult.email)
        .all()
    )
    return schemas.GmailPushRunDetailOut(
        run=schemas.GmailPushRunOut.model_validate(run),
        results=[schemas.GmailPushResultOut.model_validate(r) for r in results],
    )


@app.get(
    "/api/gmail/runs",
    response_model=list[schemas.GmailPushRunOut],
    dependencies=[Depends(require_admin)],
)
def gmail_runs(db: Session = Depends(get_db)) -> list[models.SignaturePushRun]:
    org = _org(db)
    return (
        db.query(models.SignaturePushRun)
        .filter(models.SignaturePushRun.organization_id == org.id)
        .order_by(models.SignaturePushRun.id.desc())
        .limit(20)
        .all()
    )


@app.get(
    "/api/gmail/runs/{run_id}",
    response_model=schemas.GmailPushRunDetailOut,
    dependencies=[Depends(require_admin)],
)
def gmail_run(run_id: int, db: Session = Depends(get_db)) -> schemas.GmailPushRunDetailOut:
    org = _org(db)
    run = db.get(models.SignaturePushRun, run_id)
    if not run or run.organization_id != org.id:
        raise HTTPException(404, "Push run not found")
    return _gmail_run_detail(db, run)


# ---- Slice 2c: group / OU -> template assignment rules (admin token required) -----------
# Rules choose which template each licensed user gets. Every change is a previewed plan
# (exact list of users, from -> to, why) applied once with a confirm count; nothing here
# contacts Gmail or Graph. Directory drift waits for IT review.


def _rule_error(exc: rules.RuleError) -> HTTPException:
    return HTTPException(exc.status, {"code": exc.code, "message": str(exc)})


def _plan_json(db: Session, plan: models.RulePlan, *, page: int = 1, page_size: int = 100, **filters) -> dict:
    import json

    templates = {t.id: t.name for t in db.query(models.SignatureTemplate).filter(
        models.SignatureTemplate.organization_id == plan.organization_id)}
    query = rules.plan_items_query(db, plan.id, **filters)
    total = query.count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()
    by_pair, by_source = rules.breakdowns(db, plan.id, templates)
    return {
        "plan": {
            "id": plan.id, "kind": plan.kind, "status": plan.status,
            "scope_employee_id": plan.scope_employee_id,
            "evaluated": plan.evaluated, "changes": plan.changes, "reassignments": plan.reassignments,
            "conflicts": plan.conflicts, "orphaned_rules": plan.orphaned_rules,
            "legacy_pinned": plan.legacy_pinned, "rules_changed": plan.rules_changed,
            "warnings": json.loads(plan.warnings_json or "[]"),
            "created_at": plan.created_at.isoformat() if plan.created_at else None,
            "expires_at": plan.expires_at.isoformat() if plan.expires_at else None,
            "applied_at": plan.applied_at.isoformat() if plan.applied_at else None,
            "applicable": bool(plan.changes or plan.reassignments or plan.rules_changed),
        },
        "confirm_required": plan.changes,
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": [
            {
                "employee_id": i.employee_id, "name": i.name, "email": i.email, "source": i.source,
                "kind": i.item_kind,
                "from_template_id": i.from_template_id, "from_template_name": templates.get(i.from_template_id),
                "from_source": i.from_source,
                "to_template_id": i.to_template_id, "to_template_name": templates.get(i.to_template_id),
                "to_source": i.to_source, "reason": i.reason,
                "flags": [f for f in (i.flags or "").split(",") if f],
                "gmail_eligible": i.gmail_eligible,
            }
            for i in items
        ],
        "breakdown_by_pair": by_pair,
        "breakdown_by_source": by_source,
    }


def _own_plan(db: Session, org: models.Organization, plan_id: int) -> models.RulePlan:
    plan = db.get(models.RulePlan, plan_id)
    if not plan or plan.organization_id != org.id:
        raise HTTPException(404, {"code": "not_found", "message": "Plan not found"})
    return plan


@app.get("/api/rules", dependencies=[Depends(require_admin)])
def get_rules(db: Session = Depends(get_db)) -> dict:
    org = _org(db)
    return rules.rules_overview(db, org.id)


@app.post("/api/rules/preview", dependencies=[Depends(require_admin)])
def preview_rules(body: dict | None = Body(default=None), db: Session = Depends(get_db)) -> dict:
    """Body: the full proposed rule set; omit it to re-evaluate the current rules (drift)."""
    org = _org(db)
    try:
        plan = rules.preview_rules(db, org, body)
    except rules.RuleError as exc:
        raise _rule_error(exc) from exc
    return _plan_json(db, plan)


@app.post("/api/rules/release-legacy/preview", dependencies=[Depends(require_admin)])
def preview_release_legacy(db: Session = Depends(get_db)) -> dict:
    org = _org(db)
    return _plan_json(db, rules.preview_release_legacy(db, org))


@app.get("/api/rules/plans/{plan_id}", dependencies=[Depends(require_admin)])
def get_rule_plan(
    plan_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    q: str = Query("", max_length=200),
    from_template_id: int | None = None,
    to_template_id: int | None = None,
    source: str = Query("", max_length=20),
    flag: str = Query("", max_length=40),
    db: Session = Depends(get_db),
) -> dict:
    org = _org(db)
    plan = _own_plan(db, org, plan_id)
    return _plan_json(db, plan, page=page, page_size=page_size, q=q, from_template_id=from_template_id,
                      to_template_id=to_template_id, source=source, flag=flag)


@app.get("/api/rules/plans/{plan_id}/items.csv", dependencies=[Depends(require_admin)])
def rule_plan_csv(plan_id: int, db: Session = Depends(get_db)) -> Response:
    org = _org(db)
    plan = _own_plan(db, org, plan_id)
    templates = {t.id: t.name for t in db.query(models.SignatureTemplate).filter(
        models.SignatureTemplate.organization_id == org.id)}
    return Response(
        rules.plan_items_csv(db, plan.id, templates),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="signops-rule-plan-{plan.id}.csv"'},
    )


@app.post("/api/rules/plans/{plan_id}/apply", dependencies=[Depends(require_admin)])
def apply_rule_plan(plan_id: int, payload: schemas.RuleApplyIn, db: Session = Depends(get_db)) -> dict:
    org = _org(db)
    try:
        applied_id = rules.apply_plan(org, plan_id, payload.confirm, dbmod.SessionLocal)
    except rules.RuleError as exc:
        raise _rule_error(exc) from exc
    db.expire_all()
    return _plan_json(db, db.get(models.RulePlan, applied_id))


@app.get("/api/employees/{employee_id}/template-explain", dependencies=[Depends(require_admin)])
def template_explain(employee_id: int, db: Session = Depends(get_db)) -> dict:
    org = _org(db)
    try:
        return rules.explain(db, org.id, employee_id)
    except rules.RuleError as exc:
        raise _rule_error(exc) from exc


@app.post("/api/employees/{employee_id}/template-override/preview", dependencies=[Depends(require_admin)])
def preview_template_override(
    employee_id: int, payload: schemas.OverridePreviewIn, db: Session = Depends(get_db)
) -> dict:
    """One-user plan: set (template_id) or clear (null) an override. Apply it with
    POST /api/rules/plans/{id}/apply like any other plan."""
    org = _org(db)
    try:
        plan = rules.preview_override(db, org, employee_id, payload.template_id)
    except rules.RuleError as exc:
        raise _rule_error(exc) from exc
    return _plan_json(db, plan)


SAMPLE_PERSON = dict(
    email="julia@brightharbor.example", first_name="Julia", last_name="Tan", job_title="Head of Partnerships",
    department="Partnerships", phone="+1 555 010 0142", mobile="+1 555 010 0143",
    linkedin_url="https://www.linkedin.com/in/example",
    x_url="https://x.com/example", photo_url="/static/designer/assets/people/julia-tan.jpg",
    company="Bright Harbor",
)


def _preview_person(
    db: Session,
    org: models.Organization,
    *,
    employee_id: int | None,
) -> models.Employee:
    """Same-org active employee for preview, or the fixed sample person. Cross-org → 404 (S5)."""
    if employee_id is not None:
        emp = db.get(models.Employee, employee_id)
        if not emp or emp.organization_id != org.id or not emp.active:
            raise HTTPException(404, "Employee not found")
        return emp
    person = models.Employee(organization_id=org.id, **{k: v for k, v in SAMPLE_PERSON.items() if k != "photo_url"})
    from app.sample_assets import sample_public_url
    person.photo_url = sample_public_url(db, org, SAMPLE_PERSON["photo_url"])
    return person


def _match_local_asset(src: str, assets: list[models.Asset], public_base_url: str) -> models.Asset | None:
    """Return the same-org local asset whose stored URL matches ``src``, or None.

    Matching is exact against the asset's public URL, its ``/assets/{provider_ref}``
    path, or that path joined to ``PUBLIC_BASE_URL``. Other hosts are ignored.
    """
    value = (src or "").strip()
    if not value:
        return None
    base = (public_base_url or "").rstrip("/")
    for asset in assets:
        ref = (asset.provider_ref or "").strip()
        if not ref or ".." in ref or ref.startswith("/") or "\\" in ref:
            continue
        path = "/assets/" + ref
        url = (asset.public_url or "").strip()
        if value == url or value == path or (base and value == base + path):
            return asset
    return None


def _read_local_asset_bytes(asset: models.Asset) -> bytes | None:
    """Read a stored local asset with the same path checks as ``/assets/*``. Cap at 2 MB."""
    opened = _open_servable(asset)
    if opened is None:
        return None
    fh, _mime, size = opened
    try:
        if size > MAX_UPLOAD_BYTES:
            return None
        data = fh.read(MAX_UPLOAD_BYTES + 1)
    except OSError:
        return None
    finally:
        fh.close()
    if not data or len(data) > MAX_UPLOAD_BYTES:
        return None
    return data


def _local_images_for_deliverability(
    db: Session,
    org: models.Organization,
    html: str,
) -> dict[str, bytes]:
    """Bytes of same-org uploaded images referenced in ``html``. Never fetches a URL."""
    try:
        srcs = html_img_srcs(html)
    except Exception:
        return {}
    if not srcs:
        return {}
    assets = (
        db.query(models.Asset)
        .filter(
            models.Asset.organization_id == org.id,
            models.Asset.provider == "local",
        )
        .all()
    )
    if not assets:
        return {}
    base = get_settings().public_base_url
    by_id: dict[int, bytes | None] = {}
    out: dict[str, bytes] = {}
    for src in srcs[:20]:
        asset = _match_local_asset(src, assets, base)
        if asset is None:
            continue
        if asset.id not in by_id:
            by_id[asset.id] = _read_local_asset_bytes(asset)
        blob = by_id[asset.id]
        if blob is not None:
            out[src] = blob
    return out


def _sample_render(
    db: Session,
    org: models.Organization,
    template: models.SignatureTemplate,
    *,
    include_legal: bool = True,
    variant: str = "full",
    employee_id: int | None = None,
    audience: str = "external",
) -> schemas.RenderOut:
    """Render a person against a template (saved or unbound draft)."""
    from app.schemas import parse_stored_internal_domains

    kind = "compact" if (variant or "").strip().lower() == "compact" else "full"
    person = _preview_person(db, org, employee_id=employee_id)
    if getattr(person, "id", None) is None:
        person.template_id = getattr(template, "id", None)
    try:
        result = services.render_employee(
            db, org, person,
            include_legal=include_legal,
            variant=kind,
            deploy=False,
            audience=audience,
            template_override=template,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        from app.visual import VisualValidationError
        if isinstance(exc, VisualValidationError):
            raise _visual_http_error(exc) from exc
        raise
    emp_id = int(getattr(person, "id", 0) or 0)
    # Advisory only: never blocks save. Uses org website + internal_domains for image host advice.
    ctx = services.build_render_context(
        db, org, person, include_legal=include_legal, template_override=template,
    )
    try:
        local_images = _local_images_for_deliverability(db, org, result["html"])
    except Exception:
        local_images = {}
    warnings = check_deliverability(
        result["html"],
        website_url=ctx.website_url or org.website_url,
        internal_domains=parse_stored_internal_domains(getattr(org, "internal_domains", None)),
        compact_reply_enabled=bool(getattr(template, "compact_reply_enabled", False)),
        local_images=local_images,
    )
    return schemas.RenderOut(
        employee_id=emp_id,
        email=person.email,
        html=result["html"],
        plain_text=result["plain_text"],
        deploy={},
        preview_html=_rewrite_asset_urls_for_preview(result["html"]),
        variant=kind,
        missing_fields=result.get("missing_fields") or [],
        deliverability_warnings=warnings,
    )


@app.get("/api/templates/{template_id}/preview", response_model=schemas.RenderOut)
def template_preview(
    template_id: int,
    include_legal: bool = True,
    variant: str = "full",
    employee_id: int | None = None,
    audience: str = "external",
    compose: str = "new",
    db: Session = Depends(get_db),
) -> schemas.RenderOut:
    """Render a saved template (sample person or same-org employee). Phase 5 preview context."""
    org = _org(db)
    tpl = db.get(models.SignatureTemplate, template_id)
    if not tpl or tpl.organization_id != org.id:
        raise HTTPException(404, "Template not found")
    kind = "compact" if (variant or "").strip().lower() == "compact" else "full"
    if (compose or "").strip().lower() == "reply":
        kind = "compact" if tpl.compact_reply_enabled else kind
    aud = "internal" if (audience or "").strip().lower() == "internal" else "external"
    return _sample_render(
        db, org, tpl, include_legal=include_legal, variant=kind,
        employee_id=employee_id, audience=aud,
    )


@app.post("/api/templates/preview", response_model=schemas.RenderOut)
def template_draft_preview(
    payload: schemas.TemplateDraftPreview,
    db: Session = Depends(get_db),
) -> schemas.RenderOut:
    """Render unsaved template fields for the sample person or a same-org employee."""
    org = _org(db)
    legal_id = payload.legal_notice_id
    if legal_id is None and payload.include_legal:
        active = (
            db.query(models.LegalNotice)
            .filter(
                models.LegalNotice.organization_id == org.id,
                models.LegalNotice.is_active.is_(True),
            )
            .order_by(models.LegalNotice.version.desc())
            .first()
        )
        legal_id = active.id if active else None
    mode = payload.editor_mode or "classic"
    draft = models.SignatureTemplate(
        organization_id=org.id,
        name=payload.name or "Draft",
        layout=payload.layout,
        show_photo=payload.show_photo,
        show_logo=payload.show_logo,
        cta_label=payload.cta_label,
        cta_url=payload.cta_url,
        social_linkedin=payload.social_linkedin,
        social_x=payload.social_x,
        social_website=payload.social_website,
        locked=payload.locked,
        legal_notice_id=legal_id,
        brand_kit_id=payload.brand_kit_id,
        is_default=False,
        compact_reply_enabled=bool(payload.compact_reply_enabled),
        compact_include_legal=payload.compact_include_legal,
        editor_mode=mode,
        visual_json=payload.visual_json,
        html_body=payload.html_body,
        compact_html=payload.compact_html,
    )
    if mode == "visual" and payload.visual_json:
        from app import visual as visual_mod
        try:
            raw_doc = json.loads(payload.visual_json) if isinstance(payload.visual_json, str) else payload.visual_json
            if isinstance(raw_doc, dict):
                from app.sample_assets import rewrite_sample_images
                raw_doc = rewrite_sample_images(db, org, raw_doc)
            doc = visual_mod.parse_visual_json(raw_doc)
            services._reject_cross_org_refs(db, org, doc)
            services.compile_template_bodies(db, org, draft, doc)
        except Exception as exc:
            from app.visual import VisualValidationError
            if isinstance(exc, (VisualValidationError, ValueError)):
                raise _visual_http_error(exc) from exc
            raise
    kind = payload.variant
    if payload.compose == "reply":
        kind = "compact"
    return _sample_render(
        db, org, draft, include_legal=payload.include_legal, variant=kind,
        employee_id=payload.employee_id, audience=payload.audience,
    )


# ---- Slice 3a: server-side legal notice (Microsoft 365 mail flow rule scripts) -----------------
# SignOps only writes PowerShell text here; it never connects to Exchange and requests no new
# permission. Off by default (SERVER_RULE_ENABLED): while it's off, a signed-in admin gets 404.
# The console gate (middleware) runs before any route dependency, so a caller without valid
# auth gets the gate's 401 either way and learns nothing about which features are on.
# Admin-only: require_admin (session or strong token; disabled when neither exists) plus the
# console admin role, so a viewer can't read the scripts or the marker either. Unsafe methods
# get the gate's CSRF check like every other admin route.


def _server_rule_flag() -> None:
    if not get_settings().server_rule_enabled:
        raise HTTPException(404, "Not Found")


SERVER_RULE_GUARDS = [Depends(_server_rule_flag), Depends(require_admin), Depends(sso.require_console_admin)]


def _active_legal(db: Session, org: models.Organization) -> models.LegalNotice | None:
    return (
        db.query(models.LegalNotice)
        .filter(models.LegalNotice.organization_id == org.id, models.LegalNotice.is_active.is_(True))
        .order_by(models.LegalNotice.id.desc())
        .first()
    )


def _marker_hint(marker: str | None) -> str:
    return f"\u2026{marker[-4:]}" if server_rule.valid_marker(marker) else ""


def _server_rule_error(exc: server_rule.RuleError) -> HTTPException:
    return HTTPException(400, {"code": exc.code, "message": exc.message})


def _notice_input(notice: models.LegalNotice) -> server_rule.NoticeInput:
    return server_rule.NoticeInput(
        notice_id=notice.id, version=notice.version or 1, body_html=notice.body_html or "",
        apply_external=bool(notice.apply_external), apply_internal=bool(notice.apply_internal),
    )


@app.get("/api/server-rule/status", dependencies=SERVER_RULE_GUARDS)
def server_rule_status(db: Session = Depends(get_db)) -> dict:
    org = _org(db)
    notice = _active_legal(db, org)
    marker_ok = server_rule.valid_marker(org.legal_marker)
    preview_html, preview_error = None, None
    if notice is None:
        preview_error = {"code": "no_notice", "message": "There is no active legal notice."}
    elif not marker_ok:
        preview_error = {"code": "bad_marker",
                         "message": "Generate the organization's legal marker first."}
    else:
        try:
            preview_html = server_rule.disclaimer_html(notice.body_html, org.legal_marker,
                                                       server_rule.safe_font_stack(org.font_stack))
        except server_rule.RuleError as exc:
            preview_error = {"code": exc.code, "message": exc.message}
    return {
        "rule_name": server_rule.RULE_NAME,
        "marker": {"state": "set" if marker_ok else "missing", "hint": _marker_hint(org.legal_marker)},
        "notice": None if notice is None else {
            "id": notice.id, "title": notice.title, "version": notice.version,
            "apply_external": notice.apply_external, "apply_internal": notice.apply_internal,
        },
        "preview_html": preview_html,
        "preview_error": preview_error,
        # A stored font stack that fails today's check is replaced by the default, not an error.
        "font_stack_default_used": not server_rule.valid_font_stack(org.font_stack),
        "scripts": list(server_rule.SCRIPT_ORDER),
    }


@app.post("/api/server-rule/marker", dependencies=SERVER_RULE_GUARDS)
def server_rule_marker(payload: schemas.ServerRuleMarkerIn, db: Session = Depends(get_db)) -> dict:
    """Generate the per-org legal marker, or rotate it (rotate=true). After a rotation, run the
    update script so the rule's exception matches the new marker."""
    org = _org(db)
    had = server_rule.valid_marker(org.legal_marker)
    if had and not payload.rotate:
        raise HTTPException(409, {"code": "marker_exists",
                                  "message": "The marker already exists. Rotate it only if it leaked."})
    org.legal_marker = server_rule.new_marker()
    action = "rotated" if had else "generated"
    services.audit(db, org.id, "server_rule_marker", f"{action} {_marker_hint(org.legal_marker)}")
    db.commit()
    return {"state": "set", "hint": _marker_hint(org.legal_marker), "action": action}


@app.post("/api/server-rule/scripts", dependencies=SERVER_RULE_GUARDS)
def server_rule_scripts(payload: schemas.ServerRuleScriptsIn, db: Session = Depends(get_db)) -> dict:
    """The seven scripts, in run order, as text for IT to download and run. Nothing is sent to
    Microsoft."""
    org = _org(db)
    notice = _active_legal(db, org)
    if notice is None:
        raise HTTPException(400, {"code": "no_notice", "message": "There is no active legal notice."})
    try:
        expiry = server_rule.parse_expiry(payload.expiry)
        req = server_rule.RuleRequest(
            org_id=org.id, marker=org.legal_marker or "", notice=_notice_input(notice),
            font_stack=server_rule.safe_font_stack(org.font_stack), group=payload.group,
            priority=server_rule.parse_priority(payload.priority), expiry=expiry,
            clear_expiry=payload.clear_expiry, legacy_exception=payload.legacy_marker_exception,
        )
        files = server_rule.generate(req)
    except server_rule.RuleError as exc:
        raise _server_rule_error(exc) from exc
    expiry_note = "set" if expiry else ("cleared" if payload.clear_expiry else "none")
    services.audit(db, org.id, "server_rule_scripts",
                   f"notice={notice.id} v{notice.version} priority={req.priority} expiry={expiry_note}"
                   f" legacy_exception={'on' if req.legacy_exception else 'off'}")
    db.commit()
    return {
        "notice_version": notice.version,
        "files": [{"name": name, "content": content} for name, content in files.items()],
    }


def _google_footer_request(
    org: models.Organization,
    notice: models.LegalNotice,
    *,
    pilot_ou: str | None,
    legacy_marker_exception: bool,
) -> google_server_rule.GoogleFooterRequest:
    return google_server_rule.GoogleFooterRequest(
        org_id=org.id,
        marker=org.legal_marker or "",
        notice=_notice_input(notice),
        font_stack=server_rule.safe_font_stack(org.font_stack),
        pilot_ou=google_server_rule.clean_pilot_ou(pilot_ou),
        legacy_exception=legacy_marker_exception,
    )


def _google_preview_payload(
    org: models.Organization,
    notice: models.LegalNotice | None,
    *,
    pilot_ou: str | None,
    legacy_marker_exception: bool,
) -> dict:
    """Shared status/preview for Google Workspace 3b. Never echoes a missing marker value."""
    marker_ok = server_rule.valid_marker(org.legal_marker)
    base = {
        "platform": "google_workspace",
        "rule_description": google_server_rule.RULE_DESCRIPTION,
        "marker": {"state": "set" if marker_ok else "missing", "hint": _marker_hint(org.legal_marker)},
        "notice": None if notice is None else {
            "id": notice.id, "title": notice.title, "version": notice.version,
            "apply_external": notice.apply_external, "apply_internal": notice.apply_internal,
        },
        "footer_max_chars": google_server_rule.GOOGLE_FOOTER_MAX_CHARS,
        "bundle_filename": google_server_rule.BUNDLE_FILENAME,
        "zero_extra_permissions": True,
    }
    if notice is None:
        return {
            **base,
            "preview_error": {"code": "no_notice", "message": "There is no active legal notice."},
            "footer_html": None,
            "footer_plain": None,
            "dedup_expressions": [],
            "scope": None,
            "warnings": [],
            "checklist": [],
            "rollback": [],
            "pilot_ou": google_server_rule.clean_pilot_ou(pilot_ou),
        }
    if not marker_ok:
        return {
            **base,
            "preview_error": {"code": "bad_marker",
                              "message": "Generate the organization's legal marker first."},
            "footer_html": None,
            "footer_plain": None,
            "dedup_expressions": [],
            "scope": None,
            "warnings": [],
            "checklist": [],
            "rollback": [],
            "pilot_ou": google_server_rule.clean_pilot_ou(pilot_ou),
        }
    try:
        result = google_server_rule.build(_google_footer_request(
            org, notice, pilot_ou=pilot_ou, legacy_marker_exception=legacy_marker_exception,
        ))
    except server_rule.RuleError as exc:
        return {
            **base,
            "preview_error": {"code": exc.code, "message": exc.message},
            "footer_html": None,
            "footer_plain": None,
            "dedup_expressions": [],
            "scope": None,
            "warnings": [],
            "checklist": [],
            "rollback": [],
            "pilot_ou": google_server_rule.clean_pilot_ou(pilot_ou),
        }
    return {
        **base,
        "preview_error": None,
        "footer_html": result.footer_html,
        "footer_plain": result.footer_plain,
        "dedup_expressions": [
            {"location": e.location, "match_type": e.match_type, "content": e.content,
             "label": e.label}
            for e in result.dedup_expressions
        ],
        "scope": {
            "outbound": result.scope.outbound,
            "internal_outbound": result.scope.internal_outbound,
            "append_footer_internal": result.scope.append_footer_internal,
            "label": result.scope.label,
        },
        "warnings": list(result.warnings),
        "checklist": list(result.checklist),
        "rollback": list(result.rollback),
        "pilot_ou": result.pilot_ou,
        "footer_html_length": len(result.footer_html),
        "footer_plain_length": len(result.footer_plain),
    }


@app.get("/api/server-rule/google", dependencies=SERVER_RULE_GUARDS)
def server_rule_google(
    pilot_ou: str | None = None,
    legacy_marker_exception: bool = True,
    db: Session = Depends(get_db),
) -> dict:
    """Preview the Google Workspace Append footer / Content compliance payload. Nothing is sent
    to Google. Uses the same per-org marker as Microsoft 365 slice 3a."""
    org = _org(db)
    notice = _active_legal(db, org)
    try:
        return _google_preview_payload(
            org, notice, pilot_ou=pilot_ou, legacy_marker_exception=legacy_marker_exception,
        )
    except server_rule.RuleError as exc:
        raise _server_rule_error(exc) from exc


@app.get("/api/server-rule/google/bundle", dependencies=SERVER_RULE_GUARDS)
def server_rule_google_bundle(
    pilot_ou: str | None = None,
    legacy_marker_exception: bool = True,
    db: Session = Depends(get_db),
) -> Response:
    """Downloadable Markdown runbook for Google Admin console. Audited; nothing is sent to Google."""
    org = _org(db)
    notice = _active_legal(db, org)
    if notice is None:
        raise HTTPException(400, {"code": "no_notice", "message": "There is no active legal notice."})
    try:
        bundle = google_server_rule.generate_bundle(_google_footer_request(
            org, notice, pilot_ou=pilot_ou, legacy_marker_exception=legacy_marker_exception,
        ))
    except server_rule.RuleError as exc:
        raise _server_rule_error(exc) from exc
    result = bundle["result"]
    services.audit(
        db, org.id, "server_rule_google",
        f"notice={notice.id} v{notice.version} "
        f"legacy_exception={'on' if legacy_marker_exception else 'off'} "
        f"pilot_ou={'set' if result.pilot_ou else 'root'}",
    )
    db.commit()
    return Response(
        content=bundle["markdown"],
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{google_server_rule.BUNDLE_FILENAME}"',
        },
    )
