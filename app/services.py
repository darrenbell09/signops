import json
import os

from sqlalchemy import func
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
from app.schemas import (
    DEFAULT_ACCENT_COLOR,
    DEFAULT_PRIMARY_COLOR,
    HEX_COLOR_RE,
    normalize_internal_domain,
    parse_stored_internal_domains,
)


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


def resolve_employee_template(
    db: Session,
    org: models.Organization,
    employee: models.Employee,
    *,
    template_override: models.SignatureTemplate | None = None,
) -> models.SignatureTemplate:
    """The template that would render for this employee (same rules as build_render_context)."""
    template = None
    if template_override is not None:
        if template_override.organization_id != org.id:
            raise ValueError("No signature template configured")
        return template_override
    if employee.template_id:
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
    return template


def signature_variant_for_compose(
    template: models.SignatureTemplate | None,
    compose_type: str,
) -> str:
    """Map Outlook compose_type to render variant. Unknown compose types behave as new/full."""
    kind = (compose_type or "new").strip().lower()
    if kind in ("reply", "forward") and template is not None and bool(template.compact_reply_enabled):
        return "compact"
    return "full"


def _same_org_brand_kit(
    db: Session, org: models.Organization, kit_id: int | None
) -> models.BrandKit | None:
    """Load a brand kit only when it belongs to this org; dangling / cross-org → unset."""
    if kit_id is None:
        return None
    kit = db.get(models.BrandKit, kit_id)
    if kit is None or kit.organization_id != org.id:
        return None
    return kit


def _kit_email_domains(kit: models.BrandKit) -> list[str]:
    """Re-normalize stored domains at render time; drop anything that no longer validates."""
    raw = parse_stored_internal_domains(kit.email_domains)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        try:
            domain = normalize_internal_domain(item)
        except (ValueError, TypeError):
            continue
        if domain in seen:
            continue
        seen.add(domain)
        out.append(domain)
    return out


def _sender_domain(sender_email: str | None) -> str | None:
    """Exact lowercase punycode domain from an email, or None when it cannot be normalized."""
    email = (sender_email or "").strip().lower()
    if "@" not in email:
        return None
    raw_domain = email.rsplit("@", 1)[1]
    try:
        return normalize_internal_domain(raw_domain)
    except (ValueError, TypeError):
        return None


def resolve_brand_kit(
    db: Session,
    org: models.Organization,
    employee: models.Employee,
    template: models.SignatureTemplate,
    *,
    sender_email: str | None = None,
) -> models.BrandKit | None:
    """Deterministic brand-kit precedence (fail closed to Organization fields).

    1. Effective employee's ``brand_kit_id`` (same-org only).
    2. Exact sender email-domain match against a same-org kit's ``email_domains``.
    3. Resolved template's ``brand_kit_id`` (same-org only).
    4. Organization fields (implicit fallback; no auto-created default kit).
    """
    kit = _same_org_brand_kit(db, org, getattr(employee, "brand_kit_id", None))
    if kit is not None:
        return kit

    domain = _sender_domain(sender_email if sender_email is not None else employee.email)
    if domain is not None:
        kits = (
            db.query(models.BrandKit)
            .filter(models.BrandKit.organization_id == org.id)
            .order_by(models.BrandKit.id)
            .all()
        )
        for candidate in kits:
            if domain in _kit_email_domains(candidate):
                return candidate

    return _same_org_brand_kit(db, org, getattr(template, "brand_kit_id", None))


def _safe_hex_color(value: object, fallback: object, default: str) -> str:
    """Render-time color defense: kit → org → hard default."""
    if isinstance(value, str) and HEX_COLOR_RE.fullmatch(value):
        return value
    if isinstance(fallback, str) and HEX_COLOR_RE.fullmatch(fallback):
        return fallback
    return default


def _resolve_logo(
    db: Session, org: models.Organization, logo_asset_id: int | None
) -> tuple[str, int | None, int | None]:
    """Same-org logo URL + optional intrinsic size; cross-org / bad URL → empty."""
    if not logo_asset_id:
        return "", None, None
    logo = db.get(models.Asset, logo_asset_id)
    if not logo or logo.organization_id != org.id:
        return "", None, None
    if logo.provider != "url":
        w, h = _local_logo_pixel_size(logo)
        return logo.public_url, w, h
    if url_logo_ok(logo):
        return https_link_or_empty(logo.public_url), None, None
    return "", None, None


def build_render_context(
    db: Session,
    org: models.Organization,
    employee: models.Employee,
    *,
    include_legal: bool = True,
    template_override: models.SignatureTemplate | None = None,
    sender_email: str | None = None,
) -> RenderContext:
    template = resolve_employee_template(
        db, org, employee, template_override=template_override
    )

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

    kit = resolve_brand_kit(db, org, employee, template, sender_email=sender_email)

    if kit is None:
        # Zero kits / no match: Organization fields only (byte-identical to pre-kit installs).
        org_name = org.name
        primary = org.primary_color
        accent = org.accent_color
        font = server_rule.safe_font_stack(org.font_stack)  # stored rows may predate the check
        website = org.website_url
        logo_url, logo_src_width, logo_src_height = _resolve_logo(db, org, org.logo_asset_id)
    else:
        # Kit overrides only fields it sets; NULL font/logo inherit from Organization.
        # Render-time re-check colors/fonts/domains/logo against direct DB writes.
        org_name = kit.brand_name
        primary = _safe_hex_color(kit.primary_color, org.primary_color, DEFAULT_PRIMARY_COLOR)
        accent = _safe_hex_color(kit.accent_color, org.accent_color, DEFAULT_ACCENT_COLOR)
        font = server_rule.safe_font_stack(
            kit.font_stack if kit.font_stack is not None else org.font_stack
        )
        website = kit.website_url or ""  # empty kit website = no website (does not inherit)
        logo_id = kit.logo_asset_id if kit.logo_asset_id is not None else org.logo_asset_id
        logo_url, logo_src_width, logo_src_height = _resolve_logo(db, org, logo_id)

    first = employee.first_name or ("" if employee.last_name else (employee.display_name or ""))
    last = employee.last_name
    display = " ".join(p for p in [first, last] if p).strip() or (employee.display_name or employee.email or "")
    return RenderContext(
        org_name=org_name,
        primary_color=primary,
        accent_color=accent,
        font_stack=font,
        website_url=website,
        logo_url=logo_url,
        show_logo=template.show_logo,
        show_photo=template.show_photo,
        cta_label=template.cta_label,
        cta_url=template.cta_url,
        social_linkedin=template.social_linkedin,
        social_x=template.social_x,
        social_website=template.social_website,
        first_name=first,
        last_name=last,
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
        compact_include_legal=bool(getattr(template, "compact_include_legal", False)),
        logo_src_width=logo_src_width,
        logo_src_height=logo_src_height,
        office=getattr(employee, "office", "") or "",
        company=getattr(employee, "company", "") or "",
        display_name=display,
    )


def brand_kit_audit_snapshot(kit: models.BrandKit) -> dict:
    """Compact before/after payload for brand-kit audit events (no HTML)."""
    return {
        "id": kit.id,
        "name": kit.name,
        "brand_name": kit.brand_name,
        "website_url": kit.website_url,
        "primary_color": kit.primary_color,
        "accent_color": kit.accent_color,
        "font_stack": kit.font_stack,
        "logo_asset_id": kit.logo_asset_id,
        "email_domains": parse_stored_internal_domains(kit.email_domains),
    }


def find_brand_kit_by_name(
    db: Session, org_id: int, name: str, *, exclude_id: int | None = None
) -> models.BrandKit | None:
    """Case-insensitive name lookup within an org (uniqueness enforced in API code)."""
    q = db.query(models.BrandKit).filter(
        models.BrandKit.organization_id == org_id,
        func.lower(models.BrandKit.name) == name.strip().lower(),
    )
    if exclude_id is not None:
        q = q.filter(models.BrandKit.id != exclude_id)
    return q.first()


def find_domain_owner_kit(
    db: Session, org_id: int, domains: list[str], *, exclude_id: int | None = None
) -> tuple[models.BrandKit, str] | None:
    """If any domain is already claimed by another same-org kit, return (kit, domain)."""
    if not domains:
        return None
    wanted = {d.lower() for d in domains}
    kits = (
        db.query(models.BrandKit)
        .filter(models.BrandKit.organization_id == org_id)
        .order_by(models.BrandKit.id)
        .all()
    )
    for kit in kits:
        if exclude_id is not None and kit.id == exclude_id:
            continue
        for domain in _kit_email_domains(kit):
            if domain in wanted:
                return kit, domain
    return None


def brand_kit_reference_counts(
    db: Session, org_id: int, kit_id: int
) -> tuple[int, int]:
    """Employees and templates in this org that still reference the kit."""
    employees = (
        db.query(func.count(models.Employee.id))
        .filter(
            models.Employee.organization_id == org_id,
            models.Employee.brand_kit_id == kit_id,
        )
        .scalar()
        or 0
    )
    templates = (
        db.query(func.count(models.SignatureTemplate.id))
        .filter(
            models.SignatureTemplate.organization_id == org_id,
            models.SignatureTemplate.brand_kit_id == kit_id,
        )
        .scalar()
        or 0
    )
    return int(employees), int(templates)


class BrandKitInUse(Exception):
    """Raised when DELETE cannot remove a kit that employees or templates still reference."""

    def __init__(self, employees: int, templates: int) -> None:
        self.employees = employees
        self.templates = templates
        super().__init__("brand_kit_in_use")


def delete_brand_kit(db: Session, org: models.Organization, kit: models.BrandKit) -> dict:
    """Delete a kit under a write lock; raise BrandKitInUse while still referenced.

    On SQLite takes ``BEGIN IMMEDIATE`` when the connection is not already in a write
    transaction (same pattern as SSO pending-login cap checks).
    """
    from app.db import begin_immediate

    conn = db.connection()
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:
        begin_immediate(conn)
    employees, templates = brand_kit_reference_counts(db, org.id, kit.id)
    if employees or templates:
        raise BrandKitInUse(employees, templates)
    snapshot = brand_kit_audit_snapshot(kit)
    db.delete(kit)
    audit(db, org.id, "brand_kit_delete", json.dumps({"before": snapshot}))
    return snapshot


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


def normalize_email(value: str | None) -> str:
    """Lowercase trimmed email, or empty when missing/blank."""
    return (value or "").strip().lower()


def env_allowed_shared_mailboxes() -> frozenset[str]:
    """Emails listed in OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES (comma-separated, lowercased)."""
    from app.sso import EMAIL_RE

    raw = get_settings().outlook_addin_allow_shared_mailboxes or ""
    out: set[str] = set()
    for part in raw.split(","):
        email = normalize_email(part)
        if email and EMAIL_RE.match(email) and "." in email.split("@", 1)[1]:
            out.add(email)
    return frozenset(out)


def find_active_employee_by_email(
    db: Session, org: models.Organization, email: str
) -> models.Employee | None:
    """Exactly one active same-org employee with this email, else None (unknown or ambiguous)."""
    email = normalize_email(email)
    if not email:
        return None
    rows = (
        db.query(models.Employee)
        .filter(
            models.Employee.organization_id == org.id,
            models.Employee.active.is_(True),
            func.lower(models.Employee.email) == email,
        )
        .order_by(models.Employee.id)
        .limit(2)
        .all()
    )
    return rows[0] if len(rows) == 1 else None


def caller_may_use_shared_mailbox(
    db: Session,
    org: models.Organization,
    caller: models.Employee,
    target: models.Employee,
) -> bool:
    """Fail-closed: True only when target is an authorized mailbox for this caller.

    Authorization is either:
    - target.email is in OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES (any authenticated licensed
      caller in the same org), or
    - an explicit shared_mailbox_delegates row maps caller → target (same org, both active).

    The target may be a shared mailbox (is_shared_mailbox) or a regular licensed user
    mailbox with Send As / Send on Behalf delegates (for example an executive + EA).
    Without an env allowlist entry or an explicit delegate row, return False.
    """
    if caller.organization_id != org.id or target.organization_id != org.id:
        return False
    if not caller.active or not target.active:
        return False
    if caller.id == target.id:
        return True
    target_email = normalize_email(target.email)
    if target_email and target_email in env_allowed_shared_mailboxes():
        return True
    row = (
        db.query(models.SharedMailboxDelegate.id)
        .filter(
            models.SharedMailboxDelegate.organization_id == org.id,
            models.SharedMailboxDelegate.shared_employee_id == target.id,
            models.SharedMailboxDelegate.delegate_employee_id == caller.id,
        )
        .first()
    )
    return row is not None


def list_shared_mailbox_delegates(
    db: Session, org: models.Organization, shared: models.Employee
) -> list[models.Employee]:
    rows = (
        db.query(models.Employee)
        .join(
            models.SharedMailboxDelegate,
            models.SharedMailboxDelegate.delegate_employee_id == models.Employee.id,
        )
        .filter(
            models.SharedMailboxDelegate.organization_id == org.id,
            models.SharedMailboxDelegate.shared_employee_id == shared.id,
            models.Employee.organization_id == org.id,
        )
        .order_by(models.Employee.last_name, models.Employee.first_name, models.Employee.id)
        .all()
    )
    return rows


def replace_shared_mailbox_delegates(
    db: Session,
    org: models.Organization,
    shared: models.Employee,
    delegate_ids: list[int],
) -> list[models.Employee]:
    """Replace the delegate set for a mailbox. Raises ValueError on bad input.

    Works for shared mailboxes and for regular licensed user mailboxes (Send As /
    Send on Behalf). Shared mailboxes cannot be assigned as delegates.
    """
    if shared.organization_id != org.id:
        raise ValueError("mailbox not found")
    if not shared.active:
        raise ValueError("mailbox is inactive")
    unique_ids = sorted({int(i) for i in delegate_ids})
    if any(i == shared.id for i in unique_ids):
        raise ValueError("a mailbox cannot be its own delegate")
    delegates: list[models.Employee] = []
    if unique_ids:
        found = (
            db.query(models.Employee)
            .filter(
                models.Employee.organization_id == org.id,
                models.Employee.id.in_(unique_ids),
                models.Employee.active.is_(True),
            )
            .all()
        )
        by_id = {e.id: e for e in found}
        missing = [i for i in unique_ids if i not in by_id]
        if missing:
            raise ValueError("one or more delegates were not found or are inactive")
        if any(e.is_shared_mailbox for e in found):
            raise ValueError("a shared mailbox cannot be assigned as a delegate")
        delegates = [by_id[i] for i in unique_ids]
    (
        db.query(models.SharedMailboxDelegate)
        .filter(
            models.SharedMailboxDelegate.organization_id == org.id,
            models.SharedMailboxDelegate.shared_employee_id == shared.id,
        )
        .delete(synchronize_session=False)
    )
    for emp in delegates:
        db.add(
            models.SharedMailboxDelegate(
                organization_id=org.id,
                shared_employee_id=shared.id,
                delegate_employee_id=emp.id,
            )
        )
    audit(
        db,
        org.id,
        "shared_mailbox_delegates_set",
        f"mailbox={shared.email} is_shared_mailbox={bool(shared.is_shared_mailbox)} "
        f"delegates={len(delegates)}",
    )
    return delegates


def clear_shared_mailbox_delegates(db: Session, org: models.Organization, shared: models.Employee) -> None:
    (
        db.query(models.SharedMailboxDelegate)
        .filter(
            models.SharedMailboxDelegate.organization_id == org.id,
            models.SharedMailboxDelegate.shared_employee_id == shared.id,
        )
        .delete(synchronize_session=False)
    )


def render_employee(
    db: Session,
    org: models.Organization,
    employee: models.Employee,
    *,
    include_legal: bool = True,
    variant: str = "full",
    deploy: bool = True,
    audience: str = "external",
    template_override: models.SignatureTemplate | None = None,
    sender_email: str | None = None,
) -> dict:
    """Unified signature render for classic, visual, and raw_html templates.

    All deploy paths (GET signature, Outlook add-in, Gmail push, export) use this entrypoint.
    """
    from app.signature_html import sanitize_signature
    from app import visual as visual_mod

    kind = "compact" if (variant or "").strip().lower() == "compact" else "full"
    audience_norm = "internal" if (audience or "").strip().lower() == "internal" else "external"
    ctx = build_render_context(
        db, org, employee, include_legal=include_legal,
        template_override=template_override, sender_email=sender_email,
    )
    template = resolve_employee_template(
        db, org, employee, template_override=template_override
    )
    mode = (getattr(template, "editor_mode", None) or "classic").strip().lower()
    settings = get_settings()
    missing: list[str] = []

    if mode == "classic":
        # Byte-identical classic path: Python table renderer only.
        raw_html = render_signature(ctx, variant=kind)
    else:
        raw_html, missing = _render_visual_or_raw(
            db, org, template, ctx, kind=kind, audience=audience_norm,
        )

    # Re-sanitize after merge at every render (S1 / S4 / S11).
    clean = sanitize_signature(
        raw_html,
        block_http_links=settings.gmail_block_http_links,
    )
    html = clean.html
    plain = plain_text_fallback(ctx, variant=kind)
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
        "variant": kind,
        "missing_fields": missing,
    }


def _render_visual_or_raw(
    db: Session,
    org: models.Organization,
    template: models.SignatureTemplate,
    ctx: RenderContext,
    *,
    kind: str,
    audience: str,
) -> tuple[str, list[str]]:
    """Compile/merge visual or raw_html template bodies. Returns (html, missing_fields)."""
    from app import visual as visual_mod

    mode = (template.editor_mode or "classic").strip().lower()
    legal_html = ctx.legal_html if ctx.include_legal else ""
    values = visual_mod.merge_values_from_context(ctx)

    # Reuse stored compact_html only when it matches the requested audience.
    # Visual + audience=internal must recompile so external_only blocks are stripped (S9).
    if (
        kind == "compact"
        and template.compact_html
        and not (mode == "visual" and audience == "internal")
    ):
        merged, missing = visual_mod.merge_tokens(template.compact_html, values, unknown="empty")
        return merged, missing

    if mode == "visual":
        doc = visual_mod.parse_visual_json(template.visual_json)
        if kind == "full" and audience == "external" and template.html_body:
            compiled = template.html_body
        else:
            compiled = visual_mod.compile_visual_html(
                doc,
                audience=audience,
                include_legal_html=legal_html,
                legal_marker=ctx.legal_marker,
                compact=(kind == "compact"),
            )
        merged, missing = visual_mod.merge_tokens(compiled, values, unknown="empty")
        return merged, missing

    # raw_html
    body = template.html_body or ""
    if kind == "compact":
        body = template.compact_html or template.html_body or ""
    if audience == "internal" and template.visual_snapshot_json:
        try:
            doc = visual_mod.parse_visual_json(template.visual_snapshot_json)
            body = visual_mod.compile_visual_html(
                doc,
                audience="internal",
                include_legal_html=legal_html,
                legal_marker=ctx.legal_marker,
                compact=(kind == "compact"),
            )
        except visual_mod.VisualValidationError:
            pass
    merged, missing = visual_mod.merge_tokens(body, values, unknown="empty")
    return merged, missing


def apply_template_visual_fields(
    db: Session,
    org: models.Organization,
    tpl: models.SignatureTemplate,
    data: dict,
    *,
    creating: bool = False,
) -> str | None:
    """Apply Phase 5 editor fields with detach/restore rules. Returns audit action or None.

    Mutates ``tpl`` and may pop keys from ``data``. Raises VisualValidationError / ValueError.
    """
    from app import visual as visual_mod
    from app.signature_html import sanitize_signature

    audit_action: str | None = None
    new_mode = data.pop("editor_mode", None)
    restore = bool(data.pop("restore_visual", False) or False)
    confirm_detach = bool(data.pop("confirm_detach", False) or False)
    starter = data.pop("starter_layout", None)
    data.pop("visual_snapshot_json", None)  # server-managed only

    current = (tpl.editor_mode or "classic").strip().lower()
    target = (new_mode or current).strip().lower()

    visual_json = data.pop("visual_json", None) if "visual_json" in data or creating else None
    html_body = data.get("html_body") if "html_body" in data else None
    # html_body/compact_html already sanitized by schema when present.

    if starter and target == "visual":
        doc = visual_mod.starter_layout(str(starter))
        visual_json = visual_mod.dumps_visual_json(doc)
        data["visual_json"] = visual_json

    if target == "classic":
        tpl.editor_mode = "classic"
        # Leave visual fields as-is (additive; classic ignores them).
        return audit_action

    if current == "visual" and target == "raw_html":
        # One-way detach: retain snapshot of visual_json. Require explicit confirm (UI + API).
        if not confirm_detach and not creating:
            raise visual_mod.VisualValidationError(
                "confirm_detach_required",
                "confirm_detach=true is required to switch from Visual to Raw HTML",
            )
        if tpl.visual_json:
            tpl.visual_snapshot_json = tpl.visual_json
        # Ensure html_body exists: compile from visual if client did not send it.
        if not data.get("html_body") and tpl.visual_json:
            doc = visual_mod.parse_visual_json(tpl.visual_json)
            legal = ""
            marker = "SIGNOPS-LEGAL"
            if tpl.legal_notice_id:
                notice = db.get(models.LegalNotice, tpl.legal_notice_id)
                if notice and notice.organization_id == org.id and notice.is_active:
                    legal = notice.body_html
                    marker = notice.dedup_marker
            compiled = visual_mod.compile_visual_html(
                doc, audience="external", include_legal_html=legal, legal_marker=marker,
            )
            clean = sanitize_signature(compiled, block_http_links=True, allow_merge_tokens=True)
            if not clean.ok:
                raise visual_mod.VisualValidationError("html_sanitize", "compiled HTML failed sanitization")
            data["html_body"] = clean.html
        tpl.editor_mode = "raw_html"
        tpl.visual_json = None
        audit_action = "template_detach_raw"
        return audit_action

    if current == "raw_html" and target == "visual":
        if restore and tpl.visual_snapshot_json:
            doc = visual_mod.parse_visual_json(tpl.visual_snapshot_json)
            tpl.visual_json = visual_mod.dumps_visual_json(doc)
            tpl.editor_mode = "visual"
            # Recompile html_body from restored snapshot.
            legal = ""
            marker = "SIGNOPS-LEGAL"
            if tpl.legal_notice_id:
                notice = db.get(models.LegalNotice, tpl.legal_notice_id)
                if notice and notice.organization_id == org.id and notice.is_active:
                    legal = notice.body_html
                    marker = notice.dedup_marker
            compiled = visual_mod.compile_visual_html(
                doc, audience="external", include_legal_html=legal, legal_marker=marker,
            )
            clean = sanitize_signature(compiled, block_http_links=True, allow_merge_tokens=True)
            if not clean.ok:
                raise visual_mod.VisualValidationError("html_sanitize", "compiled HTML failed sanitization")
            data["html_body"] = clean.html
            audit_action = "template_restore_visual"
            return audit_action
        if starter or visual_json:
            # Fresh visual from starter or provided JSON.
            pass
        else:
            raise visual_mod.VisualValidationError(
                "restore_required",
                "Raw HTML → Visual requires restore_visual, starter_layout, or visual_json",
            )

    if target == "visual":
        raw = visual_json if visual_json is not None else tpl.visual_json
        if starter and not visual_json:
            doc = visual_mod.starter_layout(str(starter))
        else:
            doc = visual_mod.parse_visual_json(raw)
        # Reject cross-org brand_kit_id / logo_asset_id if present in props (S6).
        _reject_cross_org_refs(db, org, doc)
        tpl.visual_json = visual_mod.dumps_visual_json(doc)
        tpl.editor_mode = "visual"
        legal = ""
        marker = "SIGNOPS-LEGAL"
        if tpl.legal_notice_id:
            notice = db.get(models.LegalNotice, tpl.legal_notice_id)
            if notice and notice.organization_id == org.id and notice.is_active:
                legal = notice.body_html
                marker = notice.dedup_marker
        compiled = visual_mod.compile_visual_html(
            doc, audience="external", include_legal_html=legal, legal_marker=marker,
        )
        clean = sanitize_signature(compiled, block_http_links=True, allow_merge_tokens=True)
        if not clean.ok:
            raise visual_mod.VisualValidationError(
                "html_sanitize",
                f"compiled HTML failed sanitization ({', '.join(clean.errors)})",
            )
        data["html_body"] = clean.html
        # Auto-compile compact when the client omitted it or sent null (create model_dump
        # always includes compact_html=None).
        if not data.get("compact_html"):
            compact = visual_mod.compile_visual_html(
                doc, audience="external", include_legal_html=legal if tpl.compact_include_legal else "",
                legal_marker=marker, compact=True,
            )
            cclean = sanitize_signature(compact, block_http_links=True, allow_merge_tokens=True)
            if cclean.ok:
                data["compact_html"] = cclean.html
        audit_action = audit_action or "template_visual_save"
        return audit_action

    if target == "raw_html":
        tpl.editor_mode = "raw_html"
        if "html_body" in data and data["html_body"] is not None:
            # already sanitized by schema
            pass
        elif not tpl.html_body:
            raise visual_mod.VisualValidationError("html_required", "raw_html mode requires html_body")
        return audit_action or "template_visual_save"

    return audit_action


def _reject_cross_org_refs(db: Session, org: models.Organization, doc: dict) -> None:
    """Ignore or refuse brand_kit_id / logo_asset_id that are not same-org (S6)."""
    for block in (doc.get("blocks") or {}).values():
        props = block.get("props") or {}
        for key in ("brand_kit_id", "logo_asset_id"):
            if key not in props:
                continue
            val = props[key]
            if val is None:
                continue
            try:
                iid = int(val)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid {key}") from exc
            if key == "brand_kit_id":
                kit = db.get(models.BrandKit, iid)
                if not kit or kit.organization_id != org.id:
                    raise ValueError("unknown_brand_kit")
            else:
                asset = db.get(models.Asset, iid)
                if not asset or asset.organization_id != org.id:
                    raise ValueError("unknown_asset")

