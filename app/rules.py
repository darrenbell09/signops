"""Slice 2c: group / OU -> template assignment rules.

Rules choose WHICH template a user gets; templates define WHAT the signature contains.
The resolved template is stored on the employee only when IT applies a reviewed plan, so
renderers (preview, export, Gmail push, the future Outlook add-in) never change silently.

Precedence, first match wins: override > legacy pin > group rule > OU rule > org default.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable

from sqlalchemy import update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import models
from app.models import utcnow

log = logging.getLogger("signops.rules")

SOURCES = ("google", "m365")
PLAN_TTL = timedelta(minutes=15)
LARGE_CHANGE_PCT = 25
LARGE_CHANGE_USERS = 50
APPLY_BUSY_TIMEOUT_MS = 2000
ACTOR = "it-admin"

RULE_ACTIONS = (
    "rules_previewed",
    "rules_applied",
    "rules_apply_refused",
    "template_assignment_changed",
    "template_assignment_reason_changed",
    "rule_assignment_on_join",
    "rule_drift_detected",
    "rule_drift_failed",
    "template_default_filled",
)
OVERRIDE_ACTIONS = ("template_override_set", "template_override_cleared", "assign_by_department")

# Test hooks (regression probes for apply atomicity).
_after_claim: Callable[[Session], None] | None = None
_after_fingerprint: Callable[[Session], None] | None = None


class RuleError(Exception):
    """Admin-safe error with an HTTP status and a stable code for the console."""

    def __init__(self, message: str, status: int = 400, code: str = "invalid") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


# ---- resolver inputs ------------------------------------------------------------------


@dataclass(frozen=True)
class RuleSpec:
    kind: str  # group | orgunit
    source: str
    external_id: str
    template_id: int
    priority: int | None
    include_sub_ous: bool = True
    enabled: bool = True
    rule_id: int | None = None
    label: str = ""
    email: str = ""

    @property
    def key(self) -> str:
        return rule_key(self.kind, self.source, self.external_id)

    def as_json(self) -> dict:
        return {
            "kind": self.kind,
            "source": self.source,
            "group_external_id": self.external_id,
            "template_id": self.template_id,
            "priority": self.priority,
            "include_sub_ous": self.include_sub_ous,
            "enabled": self.enabled,
            "rule_id": self.rule_id,
            "label": self.label,
            "email": self.email,
        }

    @classmethod
    def from_json(cls, d: dict) -> RuleSpec:
        return cls(
            kind=d["kind"],
            source=d["source"],
            external_id=d["group_external_id"],
            template_id=d["template_id"],
            priority=d.get("priority"),
            include_sub_ous=bool(d.get("include_sub_ous", True)),
            enabled=bool(d.get("enabled", True)),
            rule_id=d.get("rule_id"),
            label=d.get("label", ""),
            email=d.get("email", ""),
        )


def rule_key(kind: str, source: str, external_id: str) -> str:
    return f"{kind}:{source}:{external_id}"


@dataclass(frozen=True)
class RuleSet:
    rules: tuple[RuleSpec, ...]
    default_template_id: int | None

    def as_json(self) -> dict:
        return {
            "rules": [r.as_json() for r in self.rules],
            "default_template_id": self.default_template_id,
        }

    @classmethod
    def from_json(cls, d: dict) -> RuleSet:
        return cls(tuple(RuleSpec.from_json(r) for r in d["rules"]), d.get("default_template_id"))

    def canonical(self) -> list:
        return sorted(
            [r.kind, r.source, r.external_id, r.template_id, r.priority, r.include_sub_ous, r.enabled]
            for r in self.rules
        ) + [["default", self.default_template_id]]


@dataclass
class Emp:
    id: int
    email: str
    name: str
    source: str
    active: bool
    external_id: str
    template_id: int | None
    template_source: str
    template_rule_id: int | None
    assigned_at: object = None


@dataclass
class Group:
    id: int
    source: str
    kind: str
    external_id: str
    name: str
    email: str
    members: set[int] = field(default_factory=set)


@dataclass
class World:
    org_id: int
    employees: dict[int, Emp]
    groups: dict[tuple[str, str, str], Group]  # (kind, source, external_id)
    ou_ext_by_path: dict[str, str]  # Google OU path -> external_id (exact, case-sensitive)
    emp_ou_paths: dict[int, list[str]]
    templates: dict[int, str]  # same-org templates: id -> name
    rule_key_by_id: dict[int, str]
    rule_label_by_id: dict[int, str]

    def group_for(self, r: RuleSpec) -> Group | None:
        return self.groups.get((r.kind, r.source, r.external_id))


@dataclass
class Resolution:
    template_id: int | None
    source: str  # override | legacy | rule | default
    rule_key: str = ""
    reason: str = ""
    flags: tuple[str, ...] = ()
    matched_group_keys: tuple[str, ...] = ()
    ou_rule_key: str = ""
    ou_path: str = ""


def load_world(db: Session, org_id: int) -> World:
    emps = {}
    for e in db.query(models.Employee).filter(models.Employee.organization_id == org_id):
        name = " ".join(p for p in (e.first_name, e.last_name) if p) or (e.display_name or "")
        emps[e.id] = Emp(
            id=e.id,
            email=e.email,
            name=name,
            source=e.source or "csv",
            active=bool(e.active),
            external_id=e.external_id or "",
            template_id=e.template_id,
            template_source=e.template_source or "default",
            template_rule_id=e.template_rule_id,
            assigned_at=e.template_assigned_at,
        )
    groups: dict[tuple[str, str, str], Group] = {}
    by_id: dict[int, Group] = {}
    for g in db.query(models.DirectoryGroup).filter(models.DirectoryGroup.organization_id == org_id):
        grp = Group(g.id, g.source, g.kind, g.external_id, g.name or "", g.email or "")
        groups[(g.kind, g.source, g.external_id)] = grp
        by_id[g.id] = grp
    if by_id:
        for m in db.query(models.DirectoryGroupMember).filter(
            models.DirectoryGroupMember.group_id.in_(list(by_id))
        ):
            by_id[m.group_id].members.add(m.employee_id)
    ou_ext_by_path: dict[str, str] = {}
    emp_ou_paths: dict[int, list[str]] = {}
    for grp in groups.values():
        if grp.kind == "orgunit" and grp.source == "google":
            ou_ext_by_path[grp.name] = grp.external_id
            for emp_id in grp.members:
                emp_ou_paths.setdefault(emp_id, []).append(grp.name)
    templates = {
        t.id: t.name
        for t in db.query(models.SignatureTemplate).filter(models.SignatureTemplate.organization_id == org_id)
    }
    key_by_id, label_by_id = {}, {}
    for r in db.query(models.TemplateRule).filter(models.TemplateRule.organization_id == org_id):
        key_by_id[r.id] = rule_key(r.kind, r.source, r.group_external_id)
        label_by_id[r.id] = r.group_label
    return World(org_id, emps, groups, ou_ext_by_path, emp_ou_paths, templates, key_by_id, label_by_id)


def current_ruleset(db: Session, org_id: int) -> RuleSet:
    rows = (
        db.query(models.TemplateRule)
        .filter(models.TemplateRule.organization_id == org_id)
        .order_by(models.TemplateRule.kind, models.TemplateRule.priority, models.TemplateRule.id)
        .all()
    )
    specs = tuple(
        RuleSpec(
            kind=r.kind,
            source=r.source,
            external_id=r.group_external_id,
            template_id=r.template_id,
            priority=r.priority,
            include_sub_ous=bool(r.include_sub_ous),
            enabled=bool(r.enabled),
            rule_id=r.id,
            label=r.group_label,
            email=r.group_email,
        )
        for r in rows
    )
    return RuleSet(specs, default_template_id(db, org_id))


def default_template_id(db: Session, org_id: int) -> int | None:
    t = (
        db.query(models.SignatureTemplate)
        .filter(
            models.SignatureTemplate.organization_id == org_id,
            models.SignatureTemplate.is_default.is_(True),
        )
        .order_by(models.SignatureTemplate.id)
        .first()
    )
    return t.id if t else None


# ---- resolver (pure) ------------------------------------------------------------------


def ou_ancestors(path: str) -> list[str]:
    """'/Sales/EMEA' -> ['/Sales/EMEA', '/Sales', '/']. Segment by segment, exact strings:
    '/SalesOps' is never under '/Sales'."""
    if path == "/" or not path.startswith("/"):
        return ["/"] if path == "/" else []
    segs = [s for s in path.split("/")[1:]]
    out = ["/" + "/".join(segs[:i]) for i in range(len(segs), 0, -1)]
    return out + ["/"]


def resolve(
    emp: Emp,
    ruleset: RuleSet,
    world: World,
    *,
    override: int | None | bool = False,
    release_legacy: bool = False,
) -> Resolution:
    """Resolve one active employee. ``override``: False = keep the stored override state,
    None = clear it, int = proposed override template."""
    flags: list[str] = []
    valid = world.templates
    if override is False:
        if emp.template_source == "override" and emp.template_id in valid:
            return Resolution(emp.template_id, "override", reason="override")
    elif override is not None:
        return Resolution(int(override), "override", reason="override")
    if emp.template_source == "legacy" and not release_legacy and emp.template_id in valid:
        return Resolution(emp.template_id, "legacy", reason="legacy pin (before 2c)")

    group_rules = sorted(
        (r for r in ruleset.rules if r.kind == "group" and r.enabled and r.source == emp.source),
        key=lambda r: (r.priority if r.priority is not None else 10**9, r.rule_id or 10**9, r.key),
    )
    matched = []
    for r in group_rules:
        grp = world.group_for(r)
        if grp is not None and emp.id in grp.members and r.template_id in valid:
            matched.append(r)
    if len(matched) > 1:
        flags.append("multi_group")
    if matched:
        win = matched[0]
        return Resolution(
            win.template_id,
            "rule",
            rule_key=win.key,
            reason=f"group rule #{win.priority}: {win.label or win.external_id}",
            flags=tuple(flags),
            matched_group_keys=tuple(r.key for r in matched),
        )

    if emp.source == "google":
        paths = world.emp_ou_paths.get(emp.id, [])
        if len(paths) == 1:
            ou_rules = {
                r.external_id: r
                for r in ruleset.rules
                if r.kind == "orgunit" and r.source == "google"
            }
            for depth, p in enumerate(ou_ancestors(paths[0])):
                ext = world.ou_ext_by_path.get(p)
                if ext is None:
                    continue  # ancestor not in the mirror: keep walking
                r = ou_rules.get(ext)
                if r is None or not r.enabled or r.template_id not in valid:
                    continue
                if depth > 0 and not r.include_sub_ous:
                    continue
                how = "OU rule" if depth == 0 else "OU rule (inherited)"
                return Resolution(
                    r.template_id, "rule", rule_key=r.key, reason=f"{how}: {p}",
                    flags=tuple(flags), ou_rule_key=r.key, ou_path=p,
                )
        elif not paths:
            flags.append("no_ou")
        else:
            flags.append("multi_ou")

    default = ruleset.default_template_id if ruleset.default_template_id in valid else None
    return Resolution(default, "default", reason="org default", flags=tuple(flags))


# ---- fingerprint ----------------------------------------------------------------------


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def rules_version(ruleset: RuleSet) -> str:
    return _digest(ruleset.canonical())[:16]


def fingerprint(world: World, ruleset: RuleSet) -> str:
    """Hash of every resolver input. Any change (rules, default, memberships, OU paths,
    active flags, stored assignments, templates) makes an open plan stale."""
    return _digest(
        {
            "rules": [r.as_json() for r in sorted(ruleset.rules, key=lambda r: r.key)],
            "default": ruleset.default_template_id,
            "memberships": sorted(
                [g.source, g.kind, g.external_id, m] for g in world.groups.values() for m in g.members
            ),
            "groups": sorted([g.source, g.kind, g.external_id] for g in world.groups.values()),
            "ous": sorted([ext, path] for path, ext in world.ou_ext_by_path.items()),
            "employees": sorted(
                [e.id, e.active, e.source, e.template_id, e.template_source, e.template_rule_id]
                for e in world.employees.values()
            ),
            "templates": sorted(world.templates),
        }
    )


# ---- validation -----------------------------------------------------------------------


def parse_proposal(body: dict, world: World, current: RuleSet) -> RuleSet:
    """Validate the console's full proposed rule set (S4). Array order = group priority."""
    existing = {r.key: r for r in current.rules}
    specs: list[RuleSpec] = []
    seen: set[str] = set()

    def template_ok(tid) -> int:
        if not isinstance(tid, int) or isinstance(tid, bool) or tid not in world.templates:
            raise RuleError("Rule references an unknown template", 400, "unknown_template")
        return tid

    def ext_ok(v) -> str:
        if not isinstance(v, str) or not v.strip() or len(v) > 256:
            raise RuleError("group_external_id must be a non-empty string", 400, "invalid_group")
        return v

    def strict_bool(obj: dict, key: str, default: bool) -> bool:
        v = obj.get(key, default)
        if not isinstance(v, bool):  # "false", 0 or null must not silently mean enabled
            raise RuleError(f"{key} must be true or false", 400, "invalid")
        return v

    # S-c: the console always sends the full rule set. A missing key is an error, never
    # "no rules", so {} cannot stage "delete every rule". Two empty lists still can.
    if not isinstance(body, dict) or "group_rules" not in body or "ou_rules" not in body:
        raise RuleError("Send the full rule set: both group_rules and ou_rules (use [] for none)",
                        400, "invalid")
    groups = body["group_rules"]
    ous = body["ou_rules"]
    if not isinstance(groups, list) or not isinstance(ous, list):
        raise RuleError("group_rules and ou_rules must be lists", 400, "invalid")
    for i, g in enumerate(groups):
        if not isinstance(g, dict):
            raise RuleError("Each group rule must be an object", 400, "invalid")
        source = g.get("source")
        if source not in SOURCES:
            raise RuleError("Unknown source; use google or m365", 400, "unknown_source")
        ext = ext_ok(g.get("group_external_id"))
        spec = RuleSpec("group", source, ext, template_ok(g.get("template_id")), i + 1,
                        True, strict_bool(g, "enabled", True))
        specs.append(spec)
    for o in ous:
        if not isinstance(o, dict):
            raise RuleError("Each OU rule must be an object", 400, "invalid")
        if o.get("source", "google") != "google":
            raise RuleError("OU rules are Google Workspace only", 400, "unknown_source")
        ext = ext_ok(o.get("group_external_id"))
        specs.append(RuleSpec("orgunit", "google", ext, template_ok(o.get("template_id")), None,
                              strict_bool(o, "include_sub_ous", True), strict_bool(o, "enabled", True)))
    out = []
    for s in specs:
        if s.key in seen:
            raise RuleError("Two rules point at the same group or OU", 400, "duplicate_rule")
        seen.add(s.key)
        old = existing.get(s.key)
        grp = world.group_for(s)
        label = grp.name if grp else (old.label if old else s.external_id)
        email = grp.email if grp else (old.email if old else "")
        out.append(RuleSpec(s.kind, s.source, s.external_id, s.template_id, s.priority,
                            s.include_sub_ous, s.enabled, old.rule_id if old else None, label, email))
    default = body.get("default_template_id", current.default_template_id)
    if default is not None:
        default = template_ok(default)
    elif world.templates:
        # S-b: a plan with no default would leave every default user rendering nothing, and the
        # next default flip would then move them with no plan. Only an org with no templates
        # at all may have no default.
        raise RuleError("Choose a default template; the org default cannot be empty", 400,
                        "default_required")
    return RuleSet(tuple(out), default)


# ---- planning -------------------------------------------------------------------------


@dataclass
class PlanRow:
    emp: Emp
    res: Resolution
    kind: str  # change | reassign
    drift: bool


def _stored_key(emp: Emp, world: World) -> str:
    return world.rule_key_by_id.get(emp.template_rule_id, "") if emp.template_rule_id else ""


def _differs(emp: Emp, res: Resolution, world: World) -> str | None:
    if emp.template_id != res.template_id:
        return "change"
    if emp.template_source != res.source or _stored_key(emp, world) != res.rule_key:
        return "reassign"
    return None


def compute_rows(
    world: World,
    current: RuleSet,
    proposed: RuleSet,
    *,
    scope_employee_id: int | None = None,
    override: int | None | bool = False,
    release_legacy: bool = False,
) -> tuple[list[PlanRow], dict]:
    rows: list[PlanRow] = []
    stats = Counter()
    for emp in sorted(world.employees.values(), key=lambda e: (e.email, e.id)):
        if not emp.active:
            continue
        if scope_employee_id is not None and emp.id != scope_employee_id:
            continue
        if release_legacy and emp.template_source != "legacy":
            continue
        stats["evaluated"] += 1
        ov = override if scope_employee_id is not None else False
        res = resolve(emp, proposed, world, override=ov, release_legacy=release_legacy)
        if "multi_group" in res.flags:
            stats["conflicts"] += 1
        if res.source == "legacy":
            stats["legacy_pinned"] += 1
        kind = _differs(emp, res, world)
        if kind is None:
            continue
        cur = resolve(emp, current, world)
        drift = _differs(emp, cur, world) is not None
        rows.append(PlanRow(emp, res, kind, drift))
        stats["changes" if kind == "change" else "reassignments"] += 1
    return rows, stats


def warnings_for(world: World, ruleset: RuleSet) -> tuple[list[dict], int]:
    warnings: list[dict] = []
    orphaned = 0
    synced_sources = {e.source for e in world.employees.values() if e.active}
    for r in ruleset.rules:
        grp = world.group_for(r)
        label = r.label or r.external_id
        if grp is None:
            orphaned += 1
            warnings.append({"code": "missing_group", "rule_key": r.key, "label": label})
            continue
        if r.source not in synced_sources:
            warnings.append({"code": "source_not_synced", "rule_key": r.key, "label": label})
        active_members = [m for m in grp.members if m in world.employees and world.employees[m].active]
        if not active_members and r.kind == "group":
            warnings.append({"code": "zero_members", "rule_key": r.key, "label": label})
    if ruleset.default_template_id is None:
        warnings.append({"code": "no_default_template", "label": ""})
    return warnings, orphaned


def _flags(row: PlanRow) -> str:
    f = list(row.res.flags)
    if row.drift:
        f.append("drift")
    return ",".join(f)


def create_plan(
    db: Session,
    org: models.Organization,
    *,
    kind: str,
    proposed: RuleSet,
    world: World,
    current: RuleSet,
    scope_employee_id: int | None = None,
    override: int | None | bool = False,
) -> models.RulePlan:
    release = kind == "release_legacy"
    rows, stats = compute_rows(
        world, current, proposed, scope_employee_id=scope_employee_id, override=override,
        release_legacy=release,
    )
    warnings, orphaned = warnings_for(world, proposed)
    active = sum(1 for e in world.employees.values() if e.active)
    changes = stats["changes"]
    if changes and (changes > LARGE_CHANGE_USERS or changes * 100 > active * LARGE_CHANGE_PCT):
        warnings.append({"code": "large_change", "label": f"{changes} of {active}"})
    if stats["legacy_pinned"] and not release:
        warnings.append({"code": "legacy_pins", "label": str(stats["legacy_pinned"])})
    rules_changed = proposed.canonical() != current.canonical()
    now = utcnow()
    proposed_json = proposed.as_json()
    proposed_json["override"] = None if override is False else {"employee_id": scope_employee_id, "template_id": override}
    plan = models.RulePlan(
        organization_id=org.id,
        kind=kind,
        scope_employee_id=scope_employee_id,
        status="previewed",
        proposed_json=json.dumps(proposed_json),
        base_fingerprint=fingerprint(world, current),
        rules_changed=rules_changed,
        evaluated=stats["evaluated"],
        changes=changes,
        reassignments=stats["reassignments"],
        conflicts=stats["conflicts"],
        orphaned_rules=orphaned,
        legacy_pinned=stats["legacy_pinned"],
        warnings_json=json.dumps(warnings),
        created_at=now,
        expires_at=now + PLAN_TTL,
    )
    db.add(plan)
    db.flush()
    for row in rows:
        e, res = row.emp, row.res
        reason = res.reason
        db.add(
            models.RulePlanItem(
                plan_id=plan.id,
                employee_id=e.id,
                email=e.email,
                name=e.name,
                source=e.source,
                item_kind=row.kind,
                from_template_id=e.template_id,
                to_template_id=res.template_id,
                from_source=e.template_source,
                to_source=res.source,
                from_rule_id=e.template_rule_id,
                to_rule_key=res.rule_key,
                reason=reason[:600],
                flags=_flags(row),
                gmail_eligible=e.source == "google" and e.active and bool(e.external_id),
            )
        )
    audit(
        db, org.id, "rules_previewed",
        f"plan={plan.id} kind={kind} evaluated={plan.evaluated} changes={changes} "
        f"reassignments={plan.reassignments} conflicts={plan.conflicts} orphaned={orphaned}",
        plan_id=plan.id,
    )
    db.commit()
    db.refresh(plan)
    return plan


def preview_rules(db: Session, org: models.Organization, body: dict | None) -> models.RulePlan:
    world = load_world(db, org.id)
    current = current_ruleset(db, org.id)
    if body is None:
        return create_plan(db, org, kind="drift", proposed=current, world=world, current=current)
    proposed = parse_proposal(body, world, current)
    return create_plan(db, org, kind="rules", proposed=proposed, world=world, current=current)


def preview_override(db: Session, org: models.Organization, employee_id: int, template_id: int | None) -> models.RulePlan:
    world = load_world(db, org.id)
    emp = world.employees.get(employee_id)
    if emp is None:
        raise RuleError("Employee not found", 404, "not_found")
    if not emp.active:
        raise RuleError("Inactive users are not evaluated; their stored template is kept", 400, "inactive")
    if template_id is not None and template_id not in world.templates:
        raise RuleError("Rule references an unknown template", 400, "unknown_template")
    if template_id is None and emp.template_source != "override":
        raise RuleError("This person has no override to clear", 400, "no_override")
    current = current_ruleset(db, org.id)
    return create_plan(db, org, kind="override", proposed=current, world=world, current=current,
                       scope_employee_id=employee_id, override=template_id)


def preview_release_legacy(db: Session, org: models.Organization) -> models.RulePlan:
    world = load_world(db, org.id)
    current = current_ruleset(db, org.id)
    return create_plan(db, org, kind="release_legacy", proposed=current, world=world, current=current)


# ---- apply ----------------------------------------------------------------------------


def _refuse(db: Session, org_id: int, plan_id: int, reason: str, status: str | None = None) -> None:
    if status is not None:
        db.execute(
            update(models.RulePlan).where(models.RulePlan.id == plan_id).values(status=status)
            .execution_options(synchronize_session=False)
        )
    audit(db, org_id, "rules_apply_refused", f"plan={plan_id} reason={reason}", plan_id=plan_id)
    db.commit()


_REFUSAL_TEXT = {
    "stale": "The directory or rules changed since this preview (a sync ran, another plan was "
    "applied, or an override was edited). Nothing was applied; preview again.",
    "expired": "This preview expired after 15 minutes. Nothing was applied; preview again.",
    "already_used": "This preview was already applied or claimed. Nothing more was written.",
}


def apply_plan(org: models.Organization, plan_id: int, confirm: int, session_factory) -> int:
    """Apply a previewed plan; returns its id. Raises RuleError on every refusal."""
    from app import directory_sync

    # 1. Confirmation first (changes never moves after the preview).
    db = session_factory()
    try:
        plan = db.get(models.RulePlan, plan_id)
        if not plan or plan.organization_id != org.id:
            raise RuleError("Plan not found", 404, "not_found")
        if not isinstance(confirm, int) or isinstance(confirm, bool) or confirm != plan.changes:
            _refuse(db, org.id, plan_id, "confirm_mismatch")
            raise RuleError(
                f"Confirmation mismatch: confirm must equal the {plan.changes} licensed users that change",
                400, "confirm_mismatch",
            )
        if plan.changes == 0 and plan.reassignments == 0 and not plan.rules_changed:
            raise RuleError("Nothing to apply", 400, "nothing_to_apply")
    finally:
        db.close()

    # 2. A directory sync rewrites the inputs: never interleave with one.
    #    The directory lock is cross-process (a lease), so this holds across workers too.
    probe = session_factory()
    try:
        engine = probe.get_bind()
    finally:
        probe.close()
    try:
        with directory_sync.directory_lock(engine, busy_timeout_ms=int(APPLY_BUSY_TIMEOUT_MS)):
            return _apply_locked(org, plan_id, session_factory)
    except directory_sync.DatabaseBusy:
        raise RuleError("The database is busy; try again in a moment", 409, "db_locked") from None
    except directory_sync.SyncInProgress as exc:  # raised only on entry: the lock was busy
        raise RuleError("A directory sync is running; preview again when it finishes", 409, "sync_running") from exc


def _is_locked(exc: OperationalError) -> bool:
    return "database is locked" in str(exc).lower() or "database is busy" in str(exc).lower()


def _apply_locked(org, plan_id: int, session_factory) -> int:
    db: Session = session_factory()
    try:
        try:
            conn = db.connection()
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql(f"PRAGMA busy_timeout = {int(APPLY_BUSY_TIMEOUT_MS)}")
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            # 3. Claim inside the write transaction (not committed until the end).
            now = utcnow()
            claimed = db.execute(
                update(models.RulePlan)
                .where(
                    models.RulePlan.id == plan_id,
                    models.RulePlan.status == "previewed",
                    models.RulePlan.expires_at > now,
                )
                .values(status="applying")
                .execution_options(synchronize_session=False)
            ).rowcount
            if claimed != 1:
                db.rollback()
                plan = db.get(models.RulePlan, plan_id)
                if plan.status == "previewed":
                    _refuse(db, org.id, plan_id, "expired", "expired")
                    raise RuleError(_REFUSAL_TEXT["expired"], 409, "expired")
                _refuse(db, org.id, plan_id, "already_used")
                raise RuleError(_REFUSAL_TEXT["already_used"], 409, "already_used")
            if _after_claim is not None:
                _after_claim(db)
            plan = db.get(models.RulePlan, plan_id)
            proposed_json = json.loads(plan.proposed_json)
            proposed = RuleSet.from_json(proposed_json)
            ov = proposed_json.get("override")

            # 4. Recompute from the live inputs and require an exact match.
            world = load_world(db, org.id)
            current = current_ruleset(db, org.id)
            fp = fingerprint(world, current)
            if _after_fingerprint is not None:
                _after_fingerprint(db)
            stored = [
                (i.employee_id, i.item_kind, i.to_template_id, i.to_source, i.to_rule_key)
                for i in db.query(models.RulePlanItem).filter(models.RulePlanItem.plan_id == plan_id)
            ]
            rows, _ = compute_rows(
                world, current, proposed,
                scope_employee_id=plan.scope_employee_id,
                override=(ov["template_id"] if ov else False),
                release_legacy=plan.kind == "release_legacy",
            )
            fresh = [(r.emp.id, r.kind, r.res.template_id, r.res.source, r.res.rule_key) for r in rows]
            if fp != plan.base_fingerprint or sorted(fresh) != sorted(stored):
                db.rollback()
                _refuse(db, org.id, plan_id, "stale", "stale")
                raise RuleError(_REFUSAL_TEXT["stale"], 409, "stale")

            # 5. Write rules, assignments and audit, then commit once.
            previous = current.as_json()
            key_to_id = _write_rules(db, org.id, current, proposed) if plan.kind == "rules" else {
                k: i for i, k in world.rule_key_by_id.items()
            }
            if plan.kind == "rules" and proposed.default_template_id != current.default_template_id:
                # S-a: pin NULL rows (only inactive users can be outside the plan) to the
                # default they render now, so the flip moves nobody who was not reviewed.
                fill_null_templates(db, org.id)
                db.flush()
                _set_default(db, org.id, proposed.default_template_id)
            _write_assignments(db, org.id, plan, rows, key_to_id, world, now)
            plan.status = "applied"
            plan.applied_at = now
            plan.previous_rules_json = json.dumps(previous)
            audit(
                db, org.id, "rules_applied",
                f"plan={plan.id} kind={plan.kind} changes={plan.changes} "
                f"reassignments={plan.reassignments} rules_before={rules_version(current)} "
                f"rules_after={rules_version(proposed)} diff={rule_diff(current, proposed)}",
                plan_id=plan.id,
            )
            db.commit()
            return plan_id
        except OperationalError as exc:
            db.rollback()
            if _is_locked(exc):
                raise RuleError("The database is busy; try again in a moment", 409, "db_locked") from None
            raise
    finally:
        try:
            if db.get_bind().dialect.name == "sqlite":
                db.connection().exec_driver_sql("PRAGMA busy_timeout = 5000")  # pysqlite's default
                db.rollback()
        except Exception:
            pass
        db.close()


def rule_diff(before: RuleSet, after: RuleSet) -> str:
    b = {r.key: r for r in before.rules}
    a = {r.key: r for r in after.rules}
    parts = []
    for k in sorted(a.keys() - b.keys()):
        parts.append(f"+{k}")
    for k in sorted(b.keys() - a.keys()):
        parts.append(f"-{k}")
    for k in sorted(a.keys() & b.keys()):
        x, y = b[k], a[k]
        if (x.template_id, x.priority, x.include_sub_ous, x.enabled) != (y.template_id, y.priority, y.include_sub_ous, y.enabled):
            parts.append(f"~{k}")
    if before.default_template_id != after.default_template_id:
        parts.append(f"default:{before.default_template_id}->{after.default_template_id}")
    return ";".join(parts)[:1500] or "none"


def _write_rules(db: Session, org_id: int, current: RuleSet, proposed: RuleSet) -> dict[str, int]:
    """Upsert on (source, kind, group_external_id). Group priorities move in two phases via
    temporary negative values so a swap never trips the unique (org, kind, priority) key."""
    rows = {
        rule_key(r.kind, r.source, r.group_external_id): r
        for r in db.query(models.TemplateRule).filter(models.TemplateRule.organization_id == org_id)
    }
    for r in rows.values():
        if r.kind == "group":
            r.priority = -r.id
    db.flush()
    wanted = {s.key: s for s in proposed.rules}
    for k, r in list(rows.items()):
        if k not in wanted:
            db.delete(r)
            del rows[k]
    db.flush()
    now = utcnow()
    for s in proposed.rules:
        r = rows.get(s.key)
        if r is None:
            r = models.TemplateRule(
                organization_id=org_id, kind=s.kind, source=s.source, group_external_id=s.external_id,
                created_at=now,
            )
            db.add(r)
            rows[s.key] = r
        r.template_id = s.template_id
        r.priority = s.priority if s.kind == "group" else None
        r.include_sub_ous = s.include_sub_ous
        r.enabled = s.enabled
        r.group_label = s.label[:500]
        r.group_email = (s.email or "")[:320]
        r.updated_at = now
        r.updated_by = ACTOR
    db.flush()
    return {k: r.id for k, r in rows.items()}


def _set_default(db: Session, org_id: int, template_id: int | None) -> None:
    for t in db.query(models.SignatureTemplate).filter(models.SignatureTemplate.organization_id == org_id):
        t.is_default = t.id == template_id


def _write_assignments(db, org_id, plan, rows: list[PlanRow], key_to_id, world: World, now) -> None:
    for row in rows:
        emp = db.get(models.Employee, row.emp.id)
        old_tpl, old_src = emp.template_id, emp.template_source or "default"
        emp.template_id = row.res.template_id
        emp.template_source = row.res.source
        emp.template_rule_id = key_to_id.get(row.res.rule_key) if row.res.rule_key else None
        emp.template_assigned_at = now
        detail = (
            f"plan={plan.id} email={emp.email} from={old_tpl}({old_src}) "
            f"to={emp.template_id}({emp.template_source}) reason={row.res.reason[:200]}"
        )
        if plan.kind == "override":
            action = "template_override_set" if row.res.source == "override" else "template_override_cleared"
        elif row.kind == "change":
            action = "template_assignment_changed"
        else:
            action = "template_assignment_reason_changed"
        audit(db, org_id, action, detail, plan_id=plan.id)


# ---- read models ----------------------------------------------------------------------


def audit(db: Session, org_id: int, action: str, detail: str, *, plan_id: int | None = None) -> None:
    db.add(models.AuditEvent(organization_id=org_id, actor=ACTOR, action=action, detail=detail, plan_id=plan_id))


def drift_summary(db: Session, org_id: int) -> dict:
    world = load_world(db, org_id)
    current = current_ruleset(db, org_id)
    rows, _ = compute_rows(world, current, current)
    _, orphaned = warnings_for(world, current)
    return {
        "changes": sum(1 for r in rows if r.kind == "change"),
        "reassignments": sum(1 for r in rows if r.kind == "reassign"),
        "orphaned": orphaned,
    }


def record_drift_after_sync(db: Session, org_id: int, run_id: int) -> None:
    """After a sync: count users whose stored template no longer matches the rules. A failure
    here must never fail the sync (S7); it is logged and audited instead."""
    try:
        d = drift_summary(db, org_id)
        audit(db, org_id, "rule_drift_detected",
              f"sync_run={run_id} changes={d['changes']} reassignments={d['reassignments']} orphaned={d['orphaned']}")
        db.commit()
    except Exception as exc:  # pragma: no branch
        db.rollback()
        log.exception("rule drift computation failed after sync run %s", run_id)
        try:
            audit(db, org_id, "rule_drift_failed", f"sync_run={run_id} error={type(exc).__name__}")
            db.commit()
        except Exception:
            db.rollback()


def assign_joiners(db: Session, org_id: int, employees: list[models.Employee]) -> int:
    """S1: new directory joiners get their rule-resolved template in the sync transaction.
    They have no SignOps-managed signature yet, and their mailbox only changes on a push."""
    if not employees:
        return 0
    world = load_world(db, org_id)
    current = current_ruleset(db, org_id)
    key_to_id = {k: i for i, k in world.rule_key_by_id.items()}
    now = utcnow()
    for emp in employees:
        state = world.employees.get(emp.id)
        if state is None:
            continue
        res = resolve(state, current, world)
        emp.template_id = res.template_id
        emp.template_source = res.source
        emp.template_rule_id = key_to_id.get(res.rule_key) if res.rule_key else None
        emp.template_assigned_at = now
        audit(db, org_id, "rule_assignment_on_join",
              f"email={emp.email} to={res.template_id}({res.source}) reason={res.reason[:200]}")
    return len(employees)


def explain(db: Session, org_id: int, employee_id: int) -> dict:
    world = load_world(db, org_id)
    emp = world.employees.get(employee_id)
    if emp is None:
        raise RuleError("Employee not found", 404, "not_found")
    current = current_ruleset(db, org_id)
    tname = world.templates.get
    groups = []
    for r in sorted((r for r in current.rules if r.kind == "group"),
                    key=lambda r: (r.priority or 10**9, r.rule_id or 10**9)):
        grp = world.group_for(r)
        if r.source == emp.source and grp is not None and emp.id in grp.members:
            groups.append({"rule_id": r.rule_id, "priority": r.priority, "label": r.label,
                           "template_id": r.template_id, "template_name": tname(r.template_id),
                           "enabled": r.enabled})
    ou = None
    paths = world.emp_ou_paths.get(emp.id, []) if emp.source == "google" else []
    if emp.source == "google":
        ou = {"paths": paths, "match": None}
        if len(paths) == 1:
            probe = resolve(Emp(**{**emp.__dict__, "template_source": "default"}),
                            RuleSet(tuple(r for r in current.rules if r.kind == "orgunit"), None), world)
            if probe.ou_rule_key:
                rid = next((r.rule_id for r in current.rules if r.key == probe.ou_rule_key), None)
                rt = next(r.template_id for r in current.rules if r.key == probe.ou_rule_key)
                ou["match"] = {"rule_id": rid, "path": probe.ou_path, "inherited": probe.ou_path != paths[0],
                               "template_id": rt, "template_name": tname(rt)}
    res = resolve(emp, current, world) if emp.active else None
    fallback = resolve(emp, current, world, override=None) if emp.active else None
    stored_label = world.rule_label_by_id.get(emp.template_rule_id) if emp.template_rule_id else None

    def res_json(r: Resolution | None):
        if r is None:
            return None
        rid = next((x.rule_id for x in current.rules if x.key == r.rule_key), None) if r.rule_key else None
        return {"template_id": r.template_id, "template_name": tname(r.template_id), "source": r.source,
                "rule_id": rid, "reason": r.reason, "flags": list(r.flags)}

    return {
        "employee_id": emp.id,
        "email": emp.email,
        "name": emp.name,
        "source": emp.source,
        "active": emp.active,
        "ou_paths": paths,
        "stored": {
            "template_id": emp.template_id, "template_name": tname(emp.template_id),
            "source": emp.template_source, "rule_id": emp.template_rule_id, "rule_label": stored_label,
            "assigned_at": emp.assigned_at.isoformat() if emp.assigned_at else None,
        },
        "levels": {
            "override": {"template_id": emp.template_id, "template_name": tname(emp.template_id)}
            if emp.template_source == "override" else None,
            "legacy": {"template_id": emp.template_id, "template_name": tname(emp.template_id)}
            if emp.template_source == "legacy" else None,
            "group_rules": groups,
            "ou_rule": ou,
            "default": {"template_id": current.default_template_id, "template_name": tname(current.default_template_id)},
        },
        "resolved": res_json(res),
        "drift": bool(res and _differs(emp, res, world)),
        "fallback_if_override_cleared": res_json(fallback),
    }


def rules_overview(db: Session, org_id: int) -> dict:
    world = load_world(db, org_id)
    current = current_ruleset(db, org_id)
    governs = Counter(e.template_rule_id for e in world.employees.values() if e.active and e.template_rule_id)
    out_groups, out_ous = [], []
    for r in current.rules:
        grp = world.group_for(r)
        active_members = [m for m in grp.members if world.employees.get(m) and world.employees[m].active] if grp else []
        item = {
            "id": r.rule_id, "kind": r.kind, "source": r.source, "group_external_id": r.external_id,
            "label": grp.name if grp else r.label, "group_email": grp.email if grp else r.email,
            "template_id": r.template_id, "priority": r.priority, "include_sub_ous": r.include_sub_ous,
            "enabled": r.enabled, "missing": grp is None, "member_count": len(active_members),
            "governs": governs.get(r.rule_id, 0),
        }
        (out_groups if r.kind == "group" else out_ous).append(item)
    out_groups.sort(key=lambda x: (x["priority"] or 0, x["id"] or 0))
    d = drift_summary(db, org_id)
    last = (
        db.query(models.AuditEvent)
        .filter(models.AuditEvent.organization_id == org_id, models.AuditEvent.action == "rule_drift_detected")
        .order_by(models.AuditEvent.id.desc())
        .first()
    )
    drift = None
    if d["changes"] or d["reassignments"] or d["orphaned"]:
        drift = {**d, "detected_at": last.created_at.isoformat() if last and last.created_at else None}
    return {
        "rules_version": rules_version(current),
        "default_template_id": current.default_template_id,
        "group_rules": out_groups,
        "ou_rules": out_ous,
        "drift": drift,
        "legacy_pinned": sum(1 for e in world.employees.values() if e.active and e.template_source == "legacy"),
        "governs_default": sum(1 for e in world.employees.values() if e.active and e.template_source == "default"),
    }


def plan_items_query(db: Session, plan_id: int, *, q: str = "", from_template_id=None, to_template_id=None,
                     source: str = "", flag: str = ""):
    query = db.query(models.RulePlanItem).filter(models.RulePlanItem.plan_id == plan_id)
    if q:
        like = f"%{q.lower()}%"
        from sqlalchemy import func, or_
        query = query.filter(or_(func.lower(models.RulePlanItem.email).like(like),
                                 func.lower(models.RulePlanItem.name).like(like)))
    if from_template_id is not None:
        query = query.filter(models.RulePlanItem.from_template_id == from_template_id)
    if to_template_id is not None:
        query = query.filter(models.RulePlanItem.to_template_id == to_template_id)
    if source:
        query = query.filter(models.RulePlanItem.source == source)
    if flag:
        query = query.filter((models.RulePlanItem.flags == flag)
                             | models.RulePlanItem.flags.like(f"{flag},%")
                             | models.RulePlanItem.flags.like(f"%,{flag}")
                             | models.RulePlanItem.flags.like(f"%,{flag},%"))
    return query.order_by(models.RulePlanItem.email, models.RulePlanItem.id)


def breakdowns(db: Session, plan_id: int, templates: dict[int, str]) -> tuple[list[dict], list[dict]]:
    items = db.query(models.RulePlanItem).filter(models.RulePlanItem.plan_id == plan_id,
                                                 models.RulePlanItem.item_kind == "change").all()
    pairs = Counter((i.from_template_id, i.to_template_id) for i in items)
    sources = Counter(i.source for i in items)
    by_pair = [{"from_template_id": f, "from_template_name": templates.get(f), "to_template_id": t,
                "to_template_name": templates.get(t), "count": n}
               for (f, t), n in sorted(pairs.items(), key=lambda kv: (-kv[1], str(kv[0])))]
    by_source = [{"source": s, "count": n} for s, n in sorted(sources.items(), key=lambda kv: (-kv[1], kv[0]))]
    return by_pair, by_source


def safe_csv_cell(v) -> str:
    """Neutralise spreadsheet formulas in exported text (names and details come from outside)."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def plan_items_csv(db: Session, plan_id: int, templates: dict[int, str]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["name", "email", "source", "kind", "from_template", "from_source", "to_template",
                "to_source", "reason", "flags", "gmail_eligible"])
    for i in plan_items_query(db, plan_id):
        w.writerow([safe_csv_cell(x) for x in (
            i.name, i.email, i.source, i.item_kind, templates.get(i.from_template_id, ""), i.from_source,
            templates.get(i.to_template_id, ""), i.to_source, i.reason, i.flags, "yes" if i.gmail_eligible else "no",
        )])
    return buf.getvalue()


def fill_null_templates(db: Session, org_id: int) -> int:
    """B3: while a default template exists, no employee's template_id is NULL.

    A NULL row renders the CURRENT default, so filling it with that id changes nobody's
    signature. S-a: callers that change which template is the default must call this BEFORE
    the flip (pinning NULL rows to the old default they render today) and may call it again
    after it (an org that had no default: those rows rendered nothing, so the new default
    is their first template). It also runs once at startup, after migrating, for rows left
    NULL by pre-2c code after a downgrade."""
    tid = default_template_id(db, org_id)
    if tid is None:
        return 0
    n = 0
    for emp in db.query(models.Employee).filter(models.Employee.organization_id == org_id,
                                                 models.Employee.template_id.is_(None)):
        emp.template_id = tid
        emp.template_source = "default"
        emp.template_rule_id = None
        emp.template_assigned_at = utcnow()
        n += 1
        audit(db, org_id, "template_default_filled", f"email={emp.email} to={tid}(default)")
    return n

