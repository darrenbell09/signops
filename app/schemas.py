import ipaddress
import json
import re
import unicodedata
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool, StrictInt, field_validator

from app.links import https_link_or_empty
from app.server_rule import valid_font_stack
from app.signature_html import sanitize_signature
from app.visual import normalized_visual_json

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
HEX_COLOR_ERROR = "must be a 6-digit hex color (for example #0B3D2E)"
DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
INTERNAL_SIGNATURE_MODES = frozenset({"same", "compact", "none"})
MAX_INTERNAL_DOMAINS = 50
MAX_DOMAIN_CHARS = 253
MAX_BRAND_KITS = 50
MAX_BRAND_KIT_DOMAINS = 50
DEFAULT_PRIMARY_COLOR = "#0B3D2E"
DEFAULT_ACCENT_COLOR = "#C45C26"


def _not_null(value):
    # Omit a field to leave it unchanged. An explicit null for a NOT NULL column used to reach
    # the database and 500 on IntegrityError; it is a validation error (422) instead.
    if value is None:
        raise ValueError("may be omitted but not null")
    return value


def _link(value: str | None) -> str | None:
    # None (field omitted / explicit null) is handled by each model's own rules.
    return None if value is None else https_link_or_empty(value)


def _hex_color(value: str | None) -> str | None:
    if value is None:
        return None
    if not HEX_COLOR_RE.fullmatch(value):
        raise ValueError(HEX_COLOR_ERROR)
    return value


def _font(value: str | None) -> str | None:
    # Font stacks go into style attributes (signatures and the server-side notice): family names
    # only, never url(, semicolons, braces or anything else that can end the declaration.
    if value is not None and not valid_font_stack(value):
        raise ValueError("font stack: comma-separated family names (letters, digits, spaces, "
                         "hyphens, optionally quoted), at most 200 characters")
    return value


def normalize_internal_domain(raw: object) -> str:
    """Validate one domain to exact lowercase ASCII punycode, or raise ValueError.

    Exact-match only (never suffix): ``evil-acme.com`` must not match ``acme.com``. Rejects
    wildcards, ``@``, schemes, ports, paths, whitespace, Unicode format (Cf) chars, trailing
    dots, and IP literals.
    """
    if not isinstance(raw, str):
        raise ValueError("each internal domain must be a string")
    value = raw.strip()
    if not value:
        raise ValueError("internal domain must not be empty")
    if any(ch.isspace() or unicodedata.category(ch) == "Cf" for ch in value):
        raise ValueError("internal domain must not contain whitespace or format characters")
    if value.endswith("."):
        raise ValueError("internal domain must not end with a dot")
    lowered = value.lower()
    if any(ch in lowered for ch in ("@", "*", "/", "\\", "?", "#", "[", "]")):
        raise ValueError("internal domain must not contain @, wildcards, paths, or brackets")
    if "://" in lowered or lowered.startswith(("http:", "https:", "mailto:")):
        raise ValueError("internal domain must not include a scheme")
    # Ports look like host:port; also refuse any other colon (IPv6 without brackets is covered below).
    if ":" in lowered:
        raise ValueError("internal domain must not include a port or colon")
    if "." not in lowered:
        raise ValueError("internal domain must contain at least one dot")
    if len(lowered) > MAX_DOMAIN_CHARS:
        raise ValueError(f"internal domain must be at most {MAX_DOMAIN_CHARS} characters")
    try:
        ascii_domain = lowered.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("internal domain is not a valid IDN") from exc
    if len(ascii_domain) > MAX_DOMAIN_CHARS:
        raise ValueError(f"internal domain must be at most {MAX_DOMAIN_CHARS} characters")
    try:
        ipaddress.ip_address(ascii_domain)
        raise ValueError("internal domain must not be an IP literal")
    except ValueError as exc:
        if "IP literal" in str(exc):
            raise
        # not an IP address — continue
    labels = ascii_domain.split(".")
    if len(labels) < 2 or any(not label or not DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        raise ValueError("internal domain has an invalid DNS label")
    return ascii_domain


def normalize_internal_domains(value: object) -> list[str]:
    """Validate a list of domains; dedupe preserving order; at most 50 entries."""
    if not isinstance(value, list):
        raise ValueError("internal_domains must be a list of strings")
    if len(value) > MAX_INTERNAL_DOMAINS:
        raise ValueError(f"internal_domains accepts at most {MAX_INTERNAL_DOMAINS} entries")
    seen: set[str] = set()
    out: list[str] = []
    for item in value:
        domain = normalize_internal_domain(item)
        if domain in seen:
            continue  # dedupe cleanly after normalization
        seen.add(domain)
        out.append(domain)
    return out


def parse_stored_internal_domains(raw: object) -> list[str]:
    """Parse the Text JSON column (or a list already) into a list of strings for OrgOut."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
        return []
    return []


class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    primary_color: str = "#0B3D2E"
    accent_color: str = "#C45C26"
    font_stack: str = "Arial, Helvetica, sans-serif"
    website_url: str = ""

    @field_validator("website_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)

    @field_validator("primary_color", "accent_color")
    @classmethod
    def _hex_colors(cls, value):
        return _hex_color(value)

    @field_validator("font_stack")
    @classmethod
    def _font_stack(cls, value):
        return _font(value)


class OrgUpdate(BaseModel):
    name: str | None = None
    primary_color: str | None = None
    accent_color: str | None = None
    font_stack: str | None = None
    website_url: str | None = None
    logo_asset_id: StrictInt | None = None  # nullable column: null removes the logo; "1", true and 1.0 -> 422
    internal_domains: list[str] | None = None
    internal_signature_mode: Literal["same", "compact", "none"] | None = None

    @field_validator(
        "name", "primary_color", "accent_color", "font_stack", "website_url",
        "internal_domains", "internal_signature_mode",
    )
    @classmethod
    def _no_null(cls, value):
        return _not_null(value)

    @field_validator("font_stack")
    @classmethod
    def _font_stack(cls, value):
        return _font(value)

    @field_validator("primary_color", "accent_color")
    @classmethod
    def _hex_colors(cls, value):
        return _hex_color(value)

    @field_validator("website_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)

    @field_validator("internal_domains")
    @classmethod
    def _internal_domains(cls, value):
        if value is None:
            return None
        return normalize_internal_domains(value)

    @field_validator("internal_signature_mode")
    @classmethod
    def _internal_mode(cls, value):
        if value is None:
            return None
        if value not in INTERNAL_SIGNATURE_MODES:
            raise ValueError('internal_signature_mode must be "same", "compact", or "none"')
        return value


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    primary_color: str
    accent_color: str
    font_stack: str
    website_url: str
    logo_asset_id: int | None
    internal_domains: list[str] = []
    internal_signature_mode: str = "same"
    created_at: datetime

    @field_validator("internal_domains", mode="before")
    @classmethod
    def _parse_domains(cls, value):
        return parse_stored_internal_domains(value)

    @field_validator("internal_signature_mode", mode="before")
    @classmethod
    def _mode_default(cls, value):
        if value is None or value == "":
            return "same"
        return value


class LegalCreate(BaseModel):
    title: str = "Legal notice"
    body_html: str = Field(min_length=1)
    dedup_marker: str = "SIGNOPS-LEGAL"
    apply_external: bool = True
    apply_internal: bool = False

    @field_validator("body_html")
    @classmethod
    def _sanitize_body(cls, value: str) -> str:
        # Same allowlist as signature push / Copy HTML: scripts, handlers and unsafe links never
        # persist. Empty after sanitization is refused so IT cannot save a blank notice by mistake.
        result = sanitize_signature(value or "", block_http_links=True)
        if not result.html.strip():
            raise ValueError("body_html must contain some allowed content after sanitization")
        return result.html


class LegalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    title: str
    body_html: str
    dedup_marker: str
    apply_external: bool
    apply_internal: bool
    version: int
    is_active: bool
    created_at: datetime


EDITOR_MODES = frozenset({"classic", "visual", "raw_html"})


def _editor_mode(value: str | None) -> str | None:
    if value is None:
        return None
    mode = (value or "").strip().lower()
    if mode not in EDITOR_MODES:
        raise ValueError('editor_mode must be "classic", "visual", or "raw_html"')
    return mode


def _sanitize_template_html(value: str | None) -> str | None:
    """Sanitize client-submitted html_body / compact_html on every save (S1/S4).

    Allows ``{{merge_tokens}}`` in href/src so Visual/Raw template bodies can be stored
    before employee merge; scripts, handlers, data:/http: images still fail closed.
    """
    if value is None:
        return None
    result = sanitize_signature(value or "", block_http_links=True, allow_merge_tokens=True)
    if not result.ok or not result.html.strip():
        raise ValueError(
            "html must be non-empty after sanitization "
            f"(errors: {', '.join(result.errors) or 'empty'})"
        )
    return result.html


class TemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    layout: str = "classic"
    show_photo: bool = False
    show_logo: bool = True
    cta_label: str = ""
    cta_url: str = ""
    social_linkedin: bool = True
    social_x: bool = False
    social_website: bool = True
    locked: bool = True
    legal_notice_id: StrictInt | None = None  # "1", true and 1.0 are refused (422)
    is_default: bool = False
    compact_reply_enabled: bool = False
    compact_include_legal: bool = False
    brand_kit_id: StrictInt | None = None  # same-org kit; null = unset
    # Phase 5 (optional; default classic keeps existing clients byte-identical).
    editor_mode: str = "classic"
    visual_json: str | None = None
    html_body: str | None = None
    compact_html: str | None = None
    # Client may request detach/restore; server owns visual_snapshot_json.
    restore_visual: bool = False
    starter_layout: str | None = None

    @field_validator("cta_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)

    @field_validator("editor_mode")
    @classmethod
    def _mode(cls, value):
        return _editor_mode(value) or "classic"

    @field_validator("html_body", "compact_html")
    @classmethod
    def _html(cls, value):
        return _sanitize_template_html(value)


class TemplateUpdate(BaseModel):
    name: str | None = None
    layout: str | None = None
    show_photo: bool | None = None
    show_logo: bool | None = None
    cta_label: str | None = None
    cta_url: str | None = None
    social_linkedin: bool | None = None
    social_x: bool | None = None
    social_website: bool | None = None
    locked: bool | None = None
    legal_notice_id: StrictInt | None = None  # "1", true and 1.0 are refused (422)
    is_default: bool | None = None
    compact_reply_enabled: bool | None = None
    compact_include_legal: bool | None = None
    brand_kit_id: StrictInt | None = None  # null clears the kit assignment
    editor_mode: str | None = None
    visual_json: str | None = None
    html_body: str | None = None
    compact_html: str | None = None
    restore_visual: bool | None = None
    starter_layout: str | None = None
    confirm_detach: bool | None = None  # required true when Visual → Raw HTML edit

    # Omit a field to leave it unchanged. An explicit null for a NOT NULL column used to reach
    # the database and 500 on IntegrityError; reject it as a validation error (422) instead.
    # legal_notice_id / brand_kit_id / visual_json / html bodies may be null.
    @field_validator(
        "name", "layout", "show_photo", "show_logo", "cta_label", "cta_url", "social_linkedin",
        "social_x", "social_website", "locked", "is_default",
        "compact_reply_enabled", "compact_include_legal", "editor_mode",
    )
    @classmethod
    def _no_null(cls, v):
        return _not_null(v)

    @field_validator("cta_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)

    @field_validator("editor_mode")
    @classmethod
    def _mode(cls, value):
        return _editor_mode(value)

    @field_validator("html_body", "compact_html")
    @classmethod
    def _html(cls, value):
        return _sanitize_template_html(value)


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    name: str
    layout: str
    show_photo: bool
    show_logo: bool
    cta_label: str
    cta_url: str
    social_linkedin: bool
    social_x: bool
    social_website: bool
    locked: bool
    legal_notice_id: int | None
    is_default: bool
    compact_reply_enabled: bool = False
    compact_include_legal: bool = False
    brand_kit_id: int | None = None
    editor_mode: str = "classic"
    visual_json: str | None = None
    visual_snapshot_json: str | None = None
    html_body: str | None = None
    compact_html: str | None = None
    created_at: datetime

    @field_validator("visual_json", "visual_snapshot_json")
    @classmethod
    def _schema2(cls, value):
        return normalized_visual_json(value)


class TemplateDraftPreview(BaseModel):
    """Unsaved template fields for the live sample-person preview (no persist)."""

    name: str = "Draft"
    layout: str = "classic"
    show_photo: bool = False
    show_logo: bool = True
    cta_label: str = ""
    cta_url: str = ""
    social_linkedin: bool = True
    social_x: bool = False
    social_website: bool = True
    locked: bool = True
    legal_notice_id: StrictInt | None = None
    brand_kit_id: StrictInt | None = None
    include_legal: bool = True
    compact_reply_enabled: bool = False
    compact_include_legal: bool = False
    variant: Literal["full", "compact"] = "full"
    # Phase 5 preview context
    editor_mode: str = "classic"
    visual_json: str | None = None
    html_body: str | None = None
    compact_html: str | None = None
    employee_id: StrictInt | None = None
    audience: Literal["external", "internal"] = "external"
    compose: Literal["new", "reply"] = "new"
    width: Literal["desktop", "narrow"] = "desktop"

    @field_validator("cta_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)

    @field_validator("editor_mode")
    @classmethod
    def _mode(cls, value):
        return _editor_mode(value) or "classic"

    @field_validator("html_body", "compact_html")
    @classmethod
    def _html(cls, value):
        return _sanitize_template_html(value)


class EmployeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    email: str
    first_name: str
    last_name: str
    job_title: str
    department: str
    phone: str
    mobile: str
    linkedin_url: str
    x_url: str
    photo_url: str
    template_id: int | None
    active: bool
    display_name: str = ""
    office: str = ""
    company: str = ""
    source: str = "csv"
    external_id: str = ""
    template_source: str | None = "default"
    template_rule_id: int | None = None
    template_assigned_at: datetime | None = None
    is_shared_mailbox: bool = False
    shared_mailbox_sync: str = "auto"
    shared_mailbox_flag_source: str = "sync"
    brand_kit_id: int | None = None


class EmployeeUpdate(BaseModel):
    # B3: template_id is not editable here. A template change goes through a one-user
    # override preview and confirm (POST /api/employees/{id}/template-override/preview).
    # brand_kit_id is assigned via PUT /api/employees/{id}/brand-kit (not this schema).
    model_config = ConfigDict(extra="forbid")

    first_name: str | None = None
    last_name: str | None = None
    job_title: str | None = None
    department: str | None = None
    phone: str | None = None
    mobile: str | None = None
    linkedin_url: str | None = None
    x_url: str | None = None
    photo_url: str | None = None
    active: bool | None = None
    is_shared_mailbox: bool | None = None
    shared_mailbox_sync: Literal["auto", "exclude", "force"] | None = None

    # Every column behind these fields is NOT NULL; "" still clears a text field.
    @field_validator(
        "first_name", "last_name", "job_title", "department", "phone", "mobile", "linkedin_url",
        "x_url", "photo_url", "active", "is_shared_mailbox", "shared_mailbox_sync",
    )
    @classmethod
    def _no_null(cls, value):
        return _not_null(value)

    @field_validator("linkedin_url", "x_url", "photo_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)


class EmployeeBrandKitBody(BaseModel):
    """PUT body for assigning an employee's brand kit (not a row PATCH schema)."""

    model_config = ConfigDict(extra="forbid")

    brand_kit_id: StrictInt | None  # null clears the assignment


class BrandKitCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    brand_name: str = Field(min_length=1, max_length=200)
    website_url: str = ""
    primary_color: str = DEFAULT_PRIMARY_COLOR
    accent_color: str = DEFAULT_ACCENT_COLOR
    font_stack: str | None = None  # null / omit = inherit org font stack
    logo_asset_id: StrictInt | None = None  # null = inherit org logo
    email_domains: list[str] = []

    @field_validator("name", "brand_name", "website_url", "primary_color", "accent_color", "email_domains")
    @classmethod
    def _no_null(cls, value):
        return _not_null(value)

    @field_validator("name", "brand_name")
    @classmethod
    def _strip_names(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned

    @field_validator("primary_color", "accent_color")
    @classmethod
    def _hex_colors(cls, value):
        return _hex_color(value)

    @field_validator("website_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)

    @field_validator("font_stack")
    @classmethod
    def _font_stack(cls, value):
        if value is None:
            return None
        return _font(value)

    @field_validator("email_domains")
    @classmethod
    def _email_domains(cls, value):
        # Reuse exact punycode domain rules (no wildcards / @ / ports / IPs); cap at 50.
        if value is None:
            raise ValueError("may be omitted but not null")
        if not isinstance(value, list):
            raise ValueError("email_domains must be a list of strings")
        if len(value) > MAX_BRAND_KIT_DOMAINS:
            raise ValueError(f"email_domains accepts at most {MAX_BRAND_KIT_DOMAINS} entries")
        return normalize_internal_domains(value)


class BrandKitUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    brand_name: str | None = None
    website_url: str | None = None
    primary_color: str | None = None
    accent_color: str | None = None
    font_stack: str | None = None  # null clears to inherit org font stack
    logo_asset_id: StrictInt | None = None  # null clears to inherit org logo
    email_domains: list[str] | None = None

    @field_validator("name", "brand_name", "website_url", "primary_color", "accent_color", "email_domains")
    @classmethod
    def _no_null(cls, value):
        return _not_null(value)

    @field_validator("name", "brand_name")
    @classmethod
    def _strip_names(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned

    @field_validator("primary_color", "accent_color")
    @classmethod
    def _hex_colors(cls, value):
        return _hex_color(value)

    @field_validator("website_url")
    @classmethod
    def _https_links(cls, value):
        return _link(value)

    @field_validator("font_stack")
    @classmethod
    def _font_stack(cls, value):
        # Nullable column: explicit null inherits the org font stack.
        if value is None:
            return None
        return _font(value)

    @field_validator("email_domains")
    @classmethod
    def _email_domains(cls, value):
        if value is None:
            return None
        if not isinstance(value, list):
            raise ValueError("email_domains must be a list of strings")
        if len(value) > MAX_BRAND_KIT_DOMAINS:
            raise ValueError(f"email_domains accepts at most {MAX_BRAND_KIT_DOMAINS} entries")
        return normalize_internal_domains(value)


class BrandKitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    name: str
    brand_name: str
    website_url: str
    primary_color: str
    accent_color: str
    font_stack: str | None
    logo_asset_id: int | None
    email_domains: list[str] = []
    created_at: datetime
    updated_at: datetime

    @field_validator("email_domains", mode="before")
    @classmethod
    def _parse_domains(cls, value):
        return parse_stored_internal_domains(value)


class SharedMailboxDelegateOut(BaseModel):
    employee_id: int
    email: str
    first_name: str = ""
    last_name: str = ""
    display_name: str = ""


class SharedMailboxDelegatesOut(BaseModel):
    shared_employee_id: int
    is_shared_mailbox: bool
    delegates: list[SharedMailboxDelegateOut]


class SharedMailboxDelegatesBody(BaseModel):
    """PUT body for replacing shared-mailbox delegates (not a row PATCH schema)."""

    model_config = ConfigDict(extra="forbid")

    delegate_ids: list[StrictInt]


GUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class LinkM365Body(BaseModel):
    """Link a CSV-only employee row to a Microsoft 365 directory object id."""

    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(min_length=36, max_length=36)

    @field_validator("external_id")
    @classmethod
    def _external_id_guid(cls, value: str) -> str:
        v = value.strip().lower()
        if not GUID_RE.fullmatch(v):
            raise ValueError("external_id must be a GUID (Microsoft 365 object id)")
        return v


class SharedMailboxCreateBody(BaseModel):
    """Dedicated admin create for M365 shared mailboxes (manual delegate script)."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    external_id: str = Field(min_length=36, max_length=36)
    display_name: str = Field(default="", max_length=200)

    @field_validator("external_id")
    @classmethod
    def _external_id_guid(cls, value: str) -> str:
        v = value.strip().lower()
        if not GUID_RE.fullmatch(v):
            raise ValueError("external_id must be a GUID (Microsoft 365 object id)")
        return v


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    provider: str
    provider_ref: str
    filename: str
    content_type: str
    public_url: str
    content_hash: str


class AssetUrlCreate(BaseModel):
    public_url: str = Field(min_length=8, max_length=1000)
    filename: str = ""
    content_type: str = "image/png"
    set_as_logo: bool = False


class AssignByDepartment(BaseModel):
    department: str = Field(min_length=1, max_length=200)
    template_id: int


class DeliverabilityWarningOut(BaseModel):
    code: str
    severity: str
    message: str


class RenderOut(BaseModel):
    employee_id: int
    email: EmailStr | str
    html: str
    plain_text: str
    deploy: dict
    preview_html: str | None = None  # Rewritten for preview iframe only; html is for Copy HTML
    variant: Literal["full", "compact"] = "full"
    missing_fields: list[str] = []  # Phase 5: empty employee fields after merge
    # Phase 5 advisory deliverability (preview only; never blocks save).
    deliverability_warnings: list[DeliverabilityWarningOut] = []


class ProvidersOut(BaseModel):
    directory: str
    assets: str
    deploy: str
    planned_adapters: list[str]


class DirectoryProviderStatus(BaseModel):
    provider: str
    label: str
    configured: bool
    auth_method: str | None
    credential_mode: str | None = None  # Google only: "keyless" or "key_file"
    missing: list[str]
    permissions: list[str]
    warnings: list[str]
    last_run: "DirectorySyncRunOut | None" = None


class DirectorySyncRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: str
    status: str
    created: int
    updated: int
    unchanged: int
    deactivated: int
    skipped: int
    conflicts: int
    groups: int
    error: str
    started_at: datetime
    finished_at: datetime | None
    trigger: str = "manual"
    exchange_status: str = "off"
    shared_created: int = 0
    skipped_unknown_delegates: int = 0


class DirectoryScheduleOut(BaseModel):
    enabled: bool
    minutes: int  # 0 when off
    providers: list[str]
    disabled_reason: str | None = None
    next_due: dict[str, datetime | None] = {}  # provider -> next run time (None = due now)


class DirectoryStatusOut(BaseModel):
    admin_guard: str  # "token" | "sso" | "sso+token" (IT sign-in with the break-glass token allowed)
    providers: list[DirectoryProviderStatus]
    synced_people: int
    groups: int
    schedule: DirectoryScheduleOut | None = None


class DirectoryGroupOut(BaseModel):
    id: int
    external_id: str = ""
    source: str
    kind: str
    name: str
    email: str
    member_count: int


DirectoryProviderStatus.model_rebuild()


# ---- Slice 2b: Gmail signature push ------------------------------------------


class GmailPushStatusOut(BaseModel):
    provider: str
    label: str
    configured: bool
    auth_method: str | None
    credential_mode: str | None = None  # "keyless" or "key_file"
    key_env: str | None
    missing: list[str]
    permissions: list[str]
    warnings: list[str]
    eligible_users: int
    concurrency: int
    max_failure_pct: float
    max_signature_chars: int


class GmailPreviewIn(BaseModel):
    target: Literal["all", "group", "user"]
    group_id: int | None = None
    employee_id: int | None = None


class GmailPushIn(BaseModel):
    confirm: int = Field(ge=0)


class GmailPushRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: str
    target_kind: str
    target_ref: str
    status: str
    targeted: int
    planned_updates: int
    unchanged: int
    blocked: int
    read_errors: int
    updated: int
    failed: int
    skipped: int
    not_attempted: int
    error_code: str
    error: str
    created_at: datetime
    expires_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


class GmailPreviewItemOut(BaseModel):
    employee_id: int
    email: str
    action: str
    error_code: str = ""
    message: str = ""
    warnings: list[str] = []
    diff: list[str] = []


class GmailPreviewOut(BaseModel):
    run: GmailPushRunOut
    confirm_required: int
    items: list[GmailPreviewItemOut]


class GmailPushResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    employee_id: int
    email: str
    action: str
    outcome: str
    error_code: str
    warnings: str
    finished_at: datetime | None


class GmailPushRunDetailOut(BaseModel):
    run: GmailPushRunOut
    results: list[GmailPushResultOut]


# ---- Slice 2c: assignment rules ----------------------------------------------------------


class RuleApplyIn(BaseModel):
    confirm: int


class OverridePreviewIn(BaseModel):
    template_id: int | None  # null clears the override


# ---- Slice 3a: server-side legal notice (Microsoft 365 mail flow rule scripts) --------------


class ServerRuleMarkerIn(BaseModel):
    rotate: StrictBool = False  # true replaces an existing marker; false only creates a missing one


class ServerRuleScriptsIn(BaseModel):
    group: str = Field(..., max_length=256)  # pilot or all-staff group (FromMemberOf)
    priority: StrictInt = Field(0, ge=0, le=999)
    expiry: str | None = Field(None, max_length=12)  # digits only, yyyyMMddHHmm
    clear_expiry: StrictBool = False
    # Also except the legacy SIGNOPS-LEGAL marker (signatures rendered before the per-org marker
    # still carry it). Turn off once every signature has been redeployed.
    legacy_marker_exception: StrictBool = True
