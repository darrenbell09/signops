from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    primary_color: Mapped[str] = mapped_column(String(20), default="#0B3D2E")
    accent_color: Mapped[str] = mapped_column(String(20), default="#C45C26")
    font_stack: Mapped[str] = mapped_column(
        String(200), default="Arial, Helvetica, sans-serif"
    )
    website_url: Mapped[str] = mapped_column(String(500), default="")
    logo_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    # Slice 3a: per-org legal marker (SIGNOPSLEGAL + 16 of A-Z/2-9), generated and rotated in the
    # server-side panel. Null on older installs: rendering then keeps the notice's legacy marker.
    legal_marker: Mapped[str | None] = mapped_column(String(28), nullable=True)
    # Internal vs. external signature rules (Outlook add-in): JSON array of exact lowercase
    # punycode domains, and how to sign when every To/Cc/Bcc recipient is on those domains.
    # "same" (default) keeps today's external signature for everyone; "compact" / "none" only
    # apply when the list is non-empty. Additive: server_default upgrades existing DBs.
    internal_domains: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    internal_signature_mode: Mapped[str] = mapped_column(
        String(10), nullable=False, default="same", server_default="same"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    templates: Mapped[list["SignatureTemplate"]] = relationship(back_populates="organization")
    employees: Mapped[list["Employee"]] = relationship(back_populates="organization")
    legal_notices: Mapped[list["LegalNotice"]] = relationship(back_populates="organization")
    assets: Mapped[list["Asset"]] = relationship(
        back_populates="organization",
        foreign_keys="Asset.organization_id",
    )
    brand_kits: Mapped[list["BrandKit"]] = relationship(back_populates="organization")


class BrandKit(Base):
    """Per-subsidiary / per-domain brand kit inside a single organization (tenant).

    Organization fields remain the implicit fallback when an org has zero kits, or when a
    kit leaves font_stack / logo_asset_id NULL (inherit). No is_default flag and no
    auto-created kit: existing installs stay byte-identical until IT adds a kit.
    """

    __tablename__ = "brand_kits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)  # internal label
    brand_name: Mapped[str] = mapped_column(String(200), nullable=False)  # logo alt text
    website_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    primary_color: Mapped[str] = mapped_column(String(20), nullable=False, default="#0B3D2E")
    accent_color: Mapped[str] = mapped_column(String(20), nullable=False, default="#C45C26")
    # NULL = inherit Organization.font_stack. Validated with valid_font_stack when set.
    font_stack: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Plain int (no FK): same-org asset required in API/render. NULL = inherit org logo.
    logo_asset_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # JSON text array of exact lowercase punycode email domains (max 50); unique across kits/org.
    email_domains: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    organization: Mapped["Organization"] = relationship(back_populates="brand_kits")


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), default="local")
    provider_ref: Mapped[str] = mapped_column(String(500), default="")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), default="image/png")
    public_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    organization: Mapped["Organization"] = relationship(
        back_populates="assets", foreign_keys=[organization_id]
    )


class LegalNotice(Base):
    __tablename__ = "legal_notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="Legal notice")
    body_html: Mapped[str] = mapped_column(Text, nullable=False)
    dedup_marker: Mapped[str] = mapped_column(String(100), default="SIGNOPS-LEGAL")
    apply_external: Mapped[bool] = mapped_column(Boolean, default=True)
    apply_internal: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    organization: Mapped["Organization"] = relationship(back_populates="legal_notices")


class SignatureTemplate(Base):
    __tablename__ = "signature_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    layout: Mapped[str] = mapped_column(String(50), default="classic")
    show_photo: Mapped[bool] = mapped_column(Boolean, default=False)
    show_logo: Mapped[bool] = mapped_column(Boolean, default=True)
    cta_label: Mapped[str] = mapped_column(String(120), default="")
    cta_url: Mapped[str] = mapped_column(String(500), default="")
    social_linkedin: Mapped[bool] = mapped_column(Boolean, default=True)
    social_x: Mapped[bool] = mapped_column(Boolean, default=False)
    social_website: Mapped[bool] = mapped_column(Boolean, default=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=True)
    legal_notice_id: Mapped[int | None] = mapped_column(
        ForeignKey("legal_notices.id"), nullable=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    # Opt-in compact signature on Outlook reply/forward. Defaults keep full signature behaviour.
    compact_reply_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", nullable=False
    )
    # When compact replies are on: include the visible legal notice (marker always kept if active).
    compact_include_legal: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", nullable=False
    )
    # Brand kit override for this template (precedence after employee + sender domain).
    # Plain int, no FK (S10); same-org check in API/render. NULL = unset.
    brand_kit_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Phase 5 Visual Signature Designer (additive; classic path unchanged).
    # editor_mode: classic | visual | raw_html
    editor_mode: Mapped[str] = mapped_column(
        String(16), default="classic", server_default="classic", nullable=False
    )
    visual_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    visual_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    compact_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    organization: Mapped["Organization"] = relationship(back_populates="templates")


class Employee(Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    first_name: Mapped[str] = mapped_column(String(120), default="")
    last_name: Mapped[str] = mapped_column(String(120), default="")
    job_title: Mapped[str] = mapped_column(String(200), default="")
    department: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(80), default="")
    mobile: Mapped[str] = mapped_column(String(80), default="")
    linkedin_url: Mapped[str] = mapped_column(String(500), default="")
    x_url: Mapped[str] = mapped_column(String(500), default="")
    photo_url: Mapped[str] = mapped_column(String(1000), default="")
    template_id: Mapped[int | None] = mapped_column(
        ForeignKey("signature_templates.id"), nullable=True
    )
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Phase 2a directory-sync fields. server_default lets init_db add them to existing DBs.
    display_name: Mapped[str] = mapped_column(String(256), default="", server_default="")
    office: Mapped[str] = mapped_column(String(200), default="", server_default="")
    company: Mapped[str] = mapped_column(String(200), default="", server_default="")
    source: Mapped[str] = mapped_column(String(20), default="csv", server_default="csv")
    external_id: Mapped[str] = mapped_column(String(128), default="", server_default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Slice 2c: why template_id is what it is. override | legacy | rule | default.
    # Added to existing DBs by init_db; nullable with a constant default only (no FK, S10).
    template_source: Mapped[str | None] = mapped_column(
        String(10), nullable=True, default="default", server_default="default"
    )
    template_rule_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # TemplateRule.id
    template_assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Outlook add-in badge: true for Exchange SharedMailbox rows. Explicit delegates (Send As /
    # Send on Behalf) live in shared_mailbox_delegates and may apply to shared or user mailboxes.
    is_shared_mailbox: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", nullable=False
    )
    # Directory sync policy for shared-mailbox heuristic: auto | exclude | force (IT override).
    shared_mailbox_sync: Mapped[str] = mapped_column(
        String(10), default="auto", server_default="auto", nullable=False
    )
    # Who last set is_shared_mailbox: sync (Graph), manual (IT PATCH), exchange (read step).
    shared_mailbox_flag_source: Mapped[str] = mapped_column(
        String(10), default="sync", server_default="sync", nullable=False
    )
    # Highest-precedence brand kit assignment. Plain int, no FK (S10); same-org in API/render.
    brand_kit_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    organization: Mapped["Organization"] = relationship(back_populates="employees")


class SharedMailboxDelegate(Base):
    """IT-managed mapping: which licensed users may fetch another mailbox's Outlook signature.

    Fail-closed for the add-in: a caller may only obtain from_email's signature when this row
    authorizes the caller (or the mailbox is listed in OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES).
    Covers shared mailboxes and delegated user mailboxes (executive + EA). Shared mailboxes
    themselves cannot be assigned as delegates.
    """

    __tablename__ = "shared_mailbox_delegates"
    __table_args__ = (
        UniqueConstraint("shared_employee_id", "delegate_employee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False, index=True)
    shared_employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    delegate_employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    actor: Mapped[str] = mapped_column(String(200), default="it-admin")
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Slice 2c: rule plan this event belongs to (filterable audit). Plain int, no FK.
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)


class AppMeta(Base):
    """Key/value markers, e.g. one-off data migrations that must run exactly once."""

    __tablename__ = "app_meta"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AppLease(Base):
    """Cross-process lease lock (app/leases.py): one row per lock name. Times are epoch seconds."""

    __tablename__ = "app_leases"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner: Mapped[str] = mapped_column(String(200), default="")
    token: Mapped[str] = mapped_column(String(64), default="")
    acquired_at: Mapped[float] = mapped_column(Float, default=0.0)
    renewed_at: Mapped[float] = mapped_column(Float, default=0.0)
    expires_at: Mapped[float] = mapped_column(Float, default=0.0)
    generation: Mapped[int] = mapped_column(Integer, default=0)


class TemplateRule(Base):
    """Slice 2c: a group or OU -> template rule. Keyed on the directory's stable id, not on
    DirectoryGroup.id, because mirror rows are deleted and recreated as groups come and go."""

    __tablename__ = "template_rules"
    __table_args__ = (
        UniqueConstraint("organization_id", "source", "kind", "group_external_id"),
        # Group rules have a unique priority; OU rules leave it NULL (NULLs never collide).
        UniqueConstraint("organization_id", "kind", "priority"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # group | orgunit
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # google | m365
    group_external_id: Mapped[str] = mapped_column(String(256), nullable=False)
    group_label: Mapped[str] = mapped_column(String(500), default="")
    group_email: Mapped[str] = mapped_column(String(320), default="")
    template_id: Mapped[int] = mapped_column(ForeignKey("signature_templates.id"), nullable=False)
    priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    include_sub_ous: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(200), default="it-admin")


class RulePlan(Base):
    """A previewed change to stored template assignments; applied at most once."""

    __tablename__ = "rule_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="rules")  # rules | drift | override | release_legacy
    scope_employee_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # previewed -> applying -> applied; or expired | stale
    status: Mapped[str] = mapped_column(String(20), default="previewed")
    proposed_json: Mapped[str] = mapped_column(Text, default="")
    previous_rules_json: Mapped[str] = mapped_column(Text, default="")
    base_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    rules_changed: Mapped[bool] = mapped_column(Boolean, default=False)
    evaluated: Mapped[int] = mapped_column(Integer, default=0)
    changes: Mapped[int] = mapped_column(Integer, default=0)
    reassignments: Mapped[int] = mapped_column(Integer, default=0)
    conflicts: Mapped[int] = mapped_column(Integer, default=0)
    orphaned_rules: Mapped[int] = mapped_column(Integer, default=0)
    legacy_pinned: Mapped[int] = mapped_column(Integer, default=0)
    warnings_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RulePlanItem(Base):
    """One user whose stored assignment a plan changes. Names and ids only, never HTML."""

    __tablename__ = "rule_plan_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("rule_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[int] = mapped_column(Integer, nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    name: Mapped[str] = mapped_column(String(300), default="")
    source: Mapped[str] = mapped_column(String(20), default="")
    # change: template_id changes (counted in the confirm number); reassign: same template,
    # different reason (override/legacy/rule/default or rule), applied but not counted.
    item_kind: Mapped[str] = mapped_column(String(10), default="change")
    from_template_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_template_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    from_source: Mapped[str] = mapped_column(String(10), default="")
    to_source: Mapped[str] = mapped_column(String(10), default="")
    from_rule_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_rule_key: Mapped[str] = mapped_column(String(300), default="")
    reason: Mapped[str] = mapped_column(String(600), default="")
    flags: Mapped[str] = mapped_column(String(200), default="")  # comma-separated
    gmail_eligible: Mapped[bool] = mapped_column(Boolean, default=False)


class DirectoryGroup(Base):
    """Group or OU read from a directory (read-only mirror for group -> template rules)."""

    __tablename__ = "directory_groups"
    __table_args__ = (UniqueConstraint("organization_id", "source", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    external_id: Mapped[str] = mapped_column(String(256), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="group")
    name: Mapped[str] = mapped_column(String(500), default="")
    email: Mapped[str] = mapped_column(String(320), default="")
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    members: Mapped[list["DirectoryGroupMember"]] = relationship(
        back_populates="group", cascade="all, delete-orphan"
    )


class DirectoryGroupMember(Base):
    __tablename__ = "directory_group_members"
    __table_args__ = (UniqueConstraint("group_id", "employee_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("directory_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )

    group: Mapped["DirectoryGroup"] = relationship(back_populates="members")


class DirectorySyncRun(Base):
    __tablename__ = "directory_sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|success|failed
    created: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    deactivated: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    conflicts: Mapped[int] = mapped_column(Integer, default=0)
    groups: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")  # admin-safe message only
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # manual (admin API, incl. an external cron calling it) | schedule (in-app scheduler)
    trigger: Mapped[str] = mapped_column(String(20), default="manual", server_default="manual", nullable=False)
    # Exchange delegate step (B); Graph-only runs stay "off".
    exchange_status: Mapped[str] = mapped_column(
        String(32), default="off", server_default="off", nullable=False
    )
    shared_created: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    skipped_unknown_delegates: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )


class SignaturePushRun(Base):
    """One previewed (and possibly confirmed) signature push. Bodies are never stored."""

    __tablename__ = "signature_push_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), default="gmail")
    target_kind: Mapped[str] = mapped_column(String(10), default="all")  # all|group|user
    target_ref: Mapped[str] = mapped_column(String(64), default="")
    # previewed -> running -> completed|stopped; or expired/failed
    status: Mapped[str] = mapped_column(String(20), default="previewed")
    targeted: Mapped[int] = mapped_column(Integer, default=0)
    planned_updates: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    blocked: Mapped[int] = mapped_column(Integer, default=0)
    read_errors: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    not_attempted: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str] = mapped_column(String(64), default="")
    error: Mapped[str] = mapped_column(Text, default="")  # admin-safe message only
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SignaturePushResult(Base):
    """Per-user plan and outcome for a push run (hashes and codes only, no HTML)."""

    __tablename__ = "signature_push_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("signature_push_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    # Preview decision: update|unchanged|blocked|error
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    desired_hash: Mapped[str] = mapped_column(String(64), default="")
    # Outcome: planned|updated|unchanged|failed|skipped|not_attempted ("" when not pushed)
    outcome: Mapped[str] = mapped_column(String(20), default="")
    error_code: Mapped[str] = mapped_column(String(120), default="")
    warnings: Mapped[str] = mapped_column(String(500), default="")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SignaturePushState(Base):
    """Last signature SignOps pushed per mailbox, to detect 'unchanged' after Gmail sanitizes."""

    __tablename__ = "signature_push_state"
    __table_args__ = (UniqueConstraint("organization_id", "provider", "send_as_email"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), default="gmail")
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), nullable=False)
    send_as_email: Mapped[str] = mapped_column(String(320), nullable=False)
    desired_hash: Mapped[str] = mapped_column(String(64), default="")  # what SignOps sent
    stored_hash: Mapped[str] = mapped_column(String(64), default="")  # what Gmail saved
    pushed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---- Slice 2e: IT sign-in (OIDC). Times are epoch seconds (float): no naive/aware datetime
# round-trip through SQLite. See docs/phase2-it-signin.md.


class SsoLoginState(Base):
    """One pending sign-in: single use, short-lived, bound to the browser that started it."""

    __tablename__ = "sso_login_states"

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    nonce: Mapped[str] = mapped_column(String(100), nullable=False)
    code_verifier: Mapped[str] = mapped_column(String(128), nullable=False)
    browser_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    # Keyed pseudonym (HMAC-SHA256, sso._pending_partition) of the widest rate-limit bucket that
    # started it (IPv4 address or IPv6 /48), never the raw address or a plain hash of it. When the pending cap is full, the oldest login of the partition holding
    # the most pending logins is evicted (sso.start_login), so a flood evicts its own first.
    client_bucket: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    # Allowlisted console destination after sign-in (Phase 6). Empty = "/".
    return_to: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    # When set, this login is the setup wizard's administrator test sign-in (no console session).
    setup_test: Mapped[str] = mapped_column(String(1), nullable=False, default="", server_default="")
    # SHA-256 of the setup session cookie that started the test sign-in (empty when not a setup test).
    setup_session_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")


class ConsoleSession(Base):
    """Server-side console session. Only the SHA-256 of the cookie value is stored."""

    __tablename__ = "console_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    idp_role: Mapped[str] = mapped_column(String(20), default="")  # Entra app role at sign-in
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    last_seen_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)


class ConsoleUser(Base):
    """Console role granted in the console (environment admins are not stored here)."""

    __tablename__ = "console_users"

    email: Mapped[str] = mapped_column(String(320), primary_key=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # admin | viewer
    added_by: Mapped[str] = mapped_column(String(320), default="")
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


class SsoIdentity(Base):
    """Email pinned to the IdP's immutable subject (Entra oid, Google sub) at first sign-in."""

    __tablename__ = "sso_identities"

    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    email: Mapped[str] = mapped_column(String(320), primary_key=True)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
