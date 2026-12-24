import os

from sqlalchemy.orm import Session

from app import models, server_rule
from app.config import get_settings
from app.images import ALLOWED as IMAGE_TYPES
from app.images import SIZE_READ_BYTES, read_image_size
from app.links import LINK_ERROR, https_link_or_empty, is_valid_link
from app.providers import (
    get_asset_provider,
    get_deploy_provider,
    get_directory_provider,
    get_url_asset_provider,
)
from app.render import RenderContext, plain_text_fallback, render_signature


def audit(db: Session, org_id: int, action: str, detail: str = "", *, plan_id: int | None = None) -> None:
    db.add(
        models.AuditEvent(
            organization_id=org_id, actor="it-admin", action=action, detail=detail, plan_id=plan_id
        )
    )


def stored_invalid_links(db: Session) -> dict[str, int]:
    """Counts of stored link values that fail the link rule (saved before it existed or was
    tightened). Rendering applies the same rule and leaves them out; startup logs the counts so IT
    can fix them."""
    checks = {
        "org website_url": db.query(models.Organization.website_url),
        "template cta_url": db.query(models.SignatureTemplate.cta_url),
        "person linkedin_url": db.query(models.Employee.linkedin_url),
        "person x_url": db.query(models.Employee.x_url),
        "person photo_url": db.query(models.Employee.photo_url),
    }
    out = {}
    for label, query in checks.items():
        n = sum(1 for (value,) in query if not is_valid_link(value or ""))
        if n:
            out[label] = n
    return out


def get_or_bootstrap_org(db: Session) -> models.Organization:
    org = db.query(models.Organization).order_by(models.Organization.id).first()
    if org:
        return org
    org = models.Organization(name="Acme Corp")
    db.add(org)
    db.flush()
    legal = models.LegalNotice(
        organization_id=org.id,
        title="Confidentiality notice",
        body_html=(
            "This message and any attachments are confidential and intended solely "
            "for the addressee. If you received this in error, please delete it and "
            f"notify {org.name}. Unauthorized use is prohibited."
        ),
        dedup_marker="SIGNOPS-LEGAL",
        apply_external=True,
        apply_internal=False,
        version=1,
        is_active=True,
    )
    db.add(legal)
    db.flush()
    template = models.SignatureTemplate(
        organization_id=org.id,
        name="Company standard",
        layout="classic",
        show_photo=False,
        show_logo=True,
        cta_label="",
        cta_url="",
        social_linkedin=True,
        social_x=False,
        social_website=True,
        locked=True,
        legal_notice_id=legal.id,
        is_default=True,
    )
    db.add(template)
    audit(db, org.id, "bootstrap", "Created default org, legal notice, and template")
    db.commit()
    db.refresh(org)
    return org


def import_csv(db: Session, org: models.Organization, raw: bytes) -> dict:
    provider = get_directory_provider()
    people = provider.import_people(raw)
    default_tpl = (
        db.query(models.SignatureTemplate)
        .filter(
            models.SignatureTemplate.organization_id == org.id,
            models.SignatureTemplate.is_default.is_(True),
        )
        .order_by(models.SignatureTemplate.id)
        .first()
    )
    created = updated = conflicts = 0
    bad_links: list[str] = []
    for person in people:
        emp = (
            db.query(models.Employee)
            .filter(
                models.Employee.organization_id == org.id,
                models.Employee.email == person.email.lower(),
            )
            .first()
        )
        fields = {
            "first_name": person.first_name,
            "last_name": person.last_name,
            "job_title": person.job_title,
            "department": person.department,
            "phone": person.phone,
            "mobile": person.mobile,
            "linkedin_url": person.linkedin_url,
            "x_url": person.x_url,
            "photo_url": person.photo_url,
        }
        if emp and (emp.source or "csv") != "csv":
            # Owned by a directory sync (M365/Google): the directory is the source of truth.
            # Never overwrite its fields or reactivate a leaver from a CSV.
            conflicts += 1
            continue
        for key, label in (("linkedin_url", "LinkedIn"), ("x_url", "X"), ("photo_url", "photo")):
            if is_valid_link(fields[key]):
                fields[key] = fields[key].strip()
            else:
                bad_links.append(f"{person.email} ({label})")
        if bad_links:
            continue  # nothing is written; the whole import is refused below
        if emp:
            for key, value in fields.items():
                setattr(emp, key, value)
            emp.active = True
            updated += 1
        else:
            emp = models.Employee(
                organization_id=org.id,
                email=person.email.lower(),
                template_id=default_tpl.id if default_tpl else None,
                template_source="default",
                template_assigned_at=models.utcnow(),
                **fields,
            )
            db.add(emp)
            created += 1
    if bad_links:
        db.rollback()
        shown = ", ".join(bad_links[:5]) + (f" and {len(bad_links) - 5} more" if len(bad_links) > 5 else "")
        raise ValueError(
            f"CSV not imported: each LinkedIn, X and photo link {LINK_ERROR}. Fix {shown} and import again."
        )
    audit(
        db,
        org.id,
        "csv_import",
        f"provider={provider.name} created={created} updated={updated} conflicts={conflicts}",
    )
    db.commit()
    return {
        "provider": provider.name,
        "created": created,
        "updated": updated,
        "conflicts": conflicts,
        "total": created + updated,
    }


def store_asset(
    db: Session,
    org: models.Organization,
    *,
    filename: str,
    content: bytes,
    content_type: str,
) -> models.Asset:
    settings = get_settings()
    provider = get_asset_provider()
    stored = provider.store(
        organization_id=org.id,
        filename=filename,
        content=content,
        content_type=content_type,
        public_base_url=settings.public_base_url,
    )
    return _persist_asset(db, org, stored, action="asset_upload")


def register_asset_url(
    db: Session,
    org: models.Organization,
    *,
    public_url: str,
    filename: str = "",
    content_type: str = "image/png",
) -> models.Asset:
    stored = get_url_asset_provider().register(
        organization_id=org.id,
        public_url=public_url,
        filename=filename,
        content_type=content_type,
    )
    return _persist_asset(db, org, stored, action="asset_url_register")


def _persist_asset(db: Session, org: models.Organization, stored, *, action: str) -> models.Asset:
    asset = models.Asset(
        organization_id=org.id,
        provider=stored.provider,
        provider_ref=stored.provider_ref,
        filename=stored.filename,
        content_type=stored.content_type,
        public_url=stored.public_url,
        content_hash=stored.content_hash,
    )
    db.add(asset)
    audit(db, org.id, action, f"{stored.provider}:{stored.filename}")
    db.commit()
    db.refresh(asset)
    return asset


def assign_template_by_department(
    db: Session,
    org: models.Organization,
    *,
    department: str,
    template_id: int,
) -> dict:
    tpl = db.get(models.SignatureTemplate, template_id)
    if not tpl or tpl.organization_id != org.id:
        raise ValueError("Template not found")
    dept = (department or "").strip()
    if not dept:
        raise ValueError("department is required")
    q = db.query(models.Employee).filter(
        models.Employee.organization_id == org.id,
        models.Employee.department == dept,
        models.Employee.active.is_(True),
    )
    # B3: a department bulk-assign pins each person (an override), audited per user, so it
    # can never be undone silently by rules. Rule plans opened before this become stale.
    updated = 0
    now = models.utcnow()
    for emp in q.all():
        old_tpl, old_src = emp.template_id, emp.template_source or "default"
        emp.template_id = template_id
        emp.template_source = "override"
        emp.template_rule_id = None
        emp.template_assigned_at = now
        updated += 1
        audit(
            db,
            org.id,
            "template_override_set",
            f"email={emp.email} from={old_tpl}({old_src}) to={template_id}(override) via=department:{dept}",
        )
    audit(
        db,
        org.id,
        "assign_by_department",
        f"department={dept} template_id={template_id} count={updated}",
    )
    db.commit()
    return {"department": dept, "template_id": template_id, "updated": updated}


def url_logo_ok(asset: models.Asset) -> bool:
    """A registered-URL asset (provider "url") is rendered only when its URL passes the link rule
    and its declared type is PNG, JPEG, GIF or WebP; rows stored before those checks (http://,
    javascript:, user@host, SVG, …) are left out of signatures. Local assets are served by us and
    checked at /assets/* instead."""
    return bool((asset.public_url or "").strip()) and is_valid_link(asset.public_url) and (
        asset.content_type in IMAGE_TYPES
    )


def url_logo_left_out(db: Session, org: models.Organization) -> bool:
    """True when the org's logo is its own registered-URL asset that url_logo_ok leaves out of
    signatures (shown as a warning in the Gmail push preview)."""
    if not org.logo_asset_id:
        return False
    logo = db.get(models.Asset, org.logo_asset_id)
    return bool(logo and logo.organization_id == org.id and logo.provider == "url" and not url_logo_ok(logo))


def build_render_context(
    db: Session,
    org: models.Organization,
    employee: models.Employee,
    *,
    include_legal: bool = True,
    template_override: models.SignatureTemplate | None = None,
) -> RenderContext:
    template = None
    if template_override is not None:
        # Draft / sample preview: never render another org's template.
        if template_override.organization_id != org.id:
            raise ValueError("No signature template configured")
        template = template_override
    elif employee.template_id:
        template = db.get(models.SignatureTemplate, employee.template_id)
        if template is not None and template.organization_id != org.id:
            template = None  # never render another org's template (same rule as the 2c backfill)
    if not template:
        template = (
            db.query(models.SignatureTemplate)
            .filter(
                models.SignatureTemplate.organization_id == org.id,
                models.SignatureTemplate.is_default.is_(True),
            )
            .order_by(models.SignatureTemplate.id)
            .first()
        )
    if not template:
        raise ValueError("No signature template configured")

    legal_html = ""
    legal_marker = "SIGNOPS-LEGAL"
    if template.legal_notice_id:
        legal = db.get(models.LegalNotice, template.legal_notice_id)
        # Same rule as the template lookup above: never render another org's legal notice
        # (rows stored before the API check could still point at one).
        if legal and legal.is_active and legal.organization_id == org.id:
            legal_html = legal.body_html
            legal_marker = legal.dedup_marker
            # Slice 3a: the per-org marker wins once it exists (the server rule's exception
            # matches it). Older installs keep the notice's legacy marker until IT generates one.
            if server_rule.valid_marker(org.legal_marker):
                legal_marker = org.legal_marker

    logo_url = ""
    logo_src_width = logo_src_height = None
    if org.logo_asset_id:
        logo = db.get(models.Asset, org.logo_asset_id)
        # Same rule as templates and legal notices: never another org's asset (a row stored
        # before the API check, or written directly, could still point at one).
        if logo and logo.organization_id == org.id:
            if logo.provider != "url":
                logo_url = logo.public_url
                logo_src_width, logo_src_height = _local_logo_pixel_size(logo)
            elif url_logo_ok(logo):
                logo_url = https_link_or_empty(logo.public_url)  # the trimmed value that was checked

    return RenderContext(
        org_name=org.name,
        primary_color=org.primary_color,
        accent_color=org.accent_color,
        font_stack=server_rule.safe_font_stack(org.font_stack),  # stored rows may predate the check
        website_url=org.website_url,
        logo_url=logo_url,
        show_logo=template.show_logo,
        show_photo=template.show_photo,
        cta_label=template.cta_label,
        cta_url=template.cta_url,
        social_linkedin=template.social_linkedin,
        social_x=template.social_x,
        social_website=template.social_website,
        first_name=employee.first_name
        or ("" if employee.last_name else (employee.display_name or "")),
        last_name=employee.last_name,
        job_title=employee.job_title,
        department=employee.department,
        email=employee.email,
        phone=employee.phone,
        mobile=employee.mobile,
        linkedin_url=employee.linkedin_url,
        x_url=employee.x_url,
        photo_url=employee.photo_url,
        legal_html=legal_html,
        legal_marker=legal_marker,
        include_legal=include_legal,
        logo_src_width=logo_src_width,
        logo_src_height=logo_src_height,
    )


def _local_logo_pixel_size(asset: models.Asset) -> tuple[int | None, int | None]:
    """Read intrinsic pixel size from a local asset file header; ``(None, None)`` if unavailable."""
    if asset.provider != "local" or not asset.provider_ref:
        return None, None
    # Resolve ASSETS_DIR at call time so tests (and SIGNOPS_DATA_DIR) can relocate it.
    from app.config import ASSETS_DIR

    root = os.path.realpath(ASSETS_DIR)
    path = os.path.join(root, *asset.provider_ref.split("/"))
    if os.path.realpath(path) != path or os.path.commonpath([root, path]) != root:
        return None, None
    try:
        with open(path, "rb") as fh:
            head = fh.read(SIZE_READ_BYTES)
    except OSError:
        return None, None
    size = read_image_size(head)
    if not size:
        return None, None
    return size


def render_employee(
    db: Session,
    org: models.Organization,
    employee: models.Employee,
    *,
    include_legal: bool = True,
    deploy: bool = True,
) -> dict:
    from app.signature_html import sanitize_signature

    ctx = build_render_context(db, org, employee, include_legal=include_legal)
    # Always sanitize before Copy HTML / bulk export so stored legal HTML and any other markup
    # never emit scripts, handlers or unsafe schemes on those paths.
    settings = get_settings()
    clean = sanitize_signature(
        render_signature(ctx),
        block_http_links=settings.gmail_block_http_links,
    )
    html = clean.html
    plain = plain_text_fallback(ctx)
    deploy_info = {}
    if deploy:
        result = get_deploy_provider().deploy_html(email=employee.email, html=html)
        deploy_info = {
            "provider": result.provider,
            "mode": result.mode,
            "detail": result.detail,
        }
    return {
        "employee_id": employee.id,
        "email": employee.email,
        "html": html,
        "plain_text": plain,
        "deploy": deploy_info,
    }
