# Open Core Boundary — SignOps Commercial Architecture

**Version:** 1.1  
**Date:** 2026-12-28  
**Status:** Design specification (aligned with last public tag **v0.6.0**; image tag **0.6.0**)  

## Purpose

This document defines the boundary between SignOps' **open core** (Apache 2.0, public repository) and **commercial features** (private package, paid). It establishes extension points for commercial features without embedding paid-only code in the open core.

## Guiding Principles

1. **Open core = complete self-hosting:** Everything one organization needs to self-host SignOps for their own users
2. **No feature stubs:** The open core never contains disabled commercial features or "upgrade to Pro" stubs
3. **Clean extension points:** Commercial features plug in via well-defined interfaces
4. **No artificial limits:** Open core features are not artificially crippled to encourage upgrades

## Open Core (Public Repository)

### Included Features

Everything currently in the repository stays in the open core:

#### Core Control Plane
- **Signature templates:** Locked templates with IT control — Classic toggles, **Visual Signature Designer** (`signops-designer`, self-hosted), and Raw HTML; advisory **Deliverability Check** on preview (never blocks save)
- **Multi-brand kits:** Optional brand kits per subsidiary or email domain inside one tenant (employee → exact sender domain → template → organization fallback)
- **Legal notices:** Versioned legal text with dedup markers
- **Rendering engine:** HTML and plain-text signature generation (full and optional compact reply/forward)
- **Employee roster:** Import and management
- **Asset management:** Logo and image handling with email-safe URLs (local upload + registered https URLs)
- **Assignment rules:** Group/OU-based template assignment (Phase 2c)

#### Directory Integration (Phase 2a)
- **Microsoft 365 sync:** Read-only directory sync via Microsoft Graph
- **Google Workspace sync:** Read-only directory sync via service account (keyless recommended)
- **CSV import:** Manual employee import
- Provider architecture for additional directory sources

#### Deployment (Phase 2b, 2d)
- **Gmail signature push:** Preview, confirm, and push signatures to Gmail
- **Outlook add-in:** Event-based add-in for signature insertion (shared/delegated mailboxes; optional internal vs. external rules)
- **Export:** Bulk HTML export for manual deployment
- **Docker / GHCR:** Published image `ghcr.io/darrenbell09/signops` (`:latest` and version tags); Compose defaults to the image
- Provider architecture for additional deployment targets

#### Authentication & Access Control (Phase 2e / Phase 6)
- **Admin SSO:** OIDC sign-in with Entra ID and Google Workspace (required for console and management APIs)
- **Setup / recovery:** One-time setup code in server logs; `python -m app.recover_signin` CLI (no shared bearer token)
- **Basic roles:** Admin and viewer roles
- **Session management:** Server-side sessions with CSRF protection

#### Server-Side Enforcement (Phase 3a / 3b)
- **Microsoft 365 transport rules:** Generated PowerShell scripts for legal notice enforcement
- **Google Workspace Content compliance / Append footer:** Generated HTML/plain text + Markdown runbook (IT pastes in Admin; zero extra Google permissions on SignOps)
- **Per-org markers:** Deduplication in email threads
- **Audit/Enforce modes:** Pilot group testing before full rollout (Exchange)

#### Operations
- **Basic audit log:** Who did what, when (stored in SQLite / optional PostgreSQL)
- **Directory sync scheduling:** Automated sync with cron or in-app scheduler
- **Multi-worker locking:** Lease-based coordination for concurrent workers
- **Health checks:** Basic monitoring endpoints

#### Developer Tools
- **Full test suite:** pytest (Python 3.11–3.13) plus Node tests for the Outlook add-in and designer bundle integrity checks
- **Documentation:** Setup guides, architecture, troubleshooting, runbooks
- **Development environment:** Local SQLite, no external dependencies required

### Architecture Highlights

The open core already has a **provider architecture** that makes it naturally extensible:

```python
# app/providers/base.py
class DirectoryProvider:
    """Read user/group data from an identity source."""
    
class AssetProvider:
    """Store and serve signature images."""
    
class DeployProvider:
    """Deliver signatures to mailboxes."""
```

Current implementations:
- **Directory:** CSV, Microsoft 365, Google Workspace, HTTP (test adapter)
- **Assets:** Local filesystem, URL registry
- **Deploy:** Export (HTML), Gmail push

## Commercial Features (Private Package)

Per the 2026-10-24, 2026-12-25, and 2026-12-26 open-core decisions, commercial features (available as **paid self-hosted Pro/MSP Docker licenses** and/or **hosted service**) are: **hosted service, MSP multi-tenant, advanced governance/roles/audit (domain allowlists, two-person template approval, real-time change alerts, SAML SSO), scheduled campaign banners & click analytics, and commercial support tooling** (see `docs/PROJECT_PLAN.md` Open decisions).

### 1. Multi-Tenant Hosted Service

**What it is:**
- SignOps-as-a-Service: customers sign up, connect their tenant, no self-hosting required
- Dedicated infrastructure, SOC 2 compliance, SLA guarantees

**Why commercial:**
- Requires dedicated hosting infrastructure, monitoring, and operations team
- Multi-tenant data isolation and security boundaries
- Compliance certifications (SOC 2, GDPR, HIPAA)
- Customer onboarding and support overhead

**Extension point:**
```python
# Commercial package only
class TenantIsolationProvider:
    """Enforce multi-tenant data boundaries and quotas."""
    def get_tenant_context(self, request) -> TenantContext: ...
    def enforce_quotas(self, tenant_id, operation) -> None: ...
```

### 2. MSP Multi-Tenant Management

**What it is:**
- Managed Service Provider dashboard: one MSP manages signatures for multiple client organizations
- Cross-tenant reporting, bulk operations, white-label branding
- Separate billing and support per client

**Why commercial:**
- Requires cross-tenant orchestration and hierarchy
- Different security model than single-org self-hosting
- White-label branding and client isolation

**Extension point:**
```python
# Commercial package only
class MSPProvider:
    """Manage multiple client organizations under one MSP account."""
    def list_client_orgs(self, msp_id) -> list[Organization]: ...
    def bulk_operation(self, msp_id, operation, client_filter) -> BulkResult: ...
```

### 3. Advanced Governance, Roles, and Audit Log

**What it is:**
- **Link & image domain allowlists (`ALLOWED_LINK_DOMAINS`):** server-enforced allowlist blocking unauthorized CTA, logo, or image domains even if an admin session is compromised
- **Two-person ("four-eyes") approval:** require a second admin to approve live template, CTA, or legal-notice changes before publishing
- **Real-time change alerts:** instant Slack, Microsoft Teams, email, or SIEM webhooks with URL diffs whenever a template or CTA changes
- **SAML 2.0 SSO & granular RBAC:** enterprise identity providers and scoped roles beyond admin/viewer (e.g. marketing-only banner editors)
- Enhanced audit trail with long-term retention, tamper-evidence, and SIEM export (Splunk, Datadog, etc.)
- **Scheduled campaign banners & click analytics:** time-boxed promotional banners, A/B rotations, and engagement tracking

**Why commercial:**
- Requires specialized analytics infrastructure
- Long-term audit storage and retention management
- Integration with enterprise SIEM/logging platforms

**Extension point:**
```python
# Commercial package only
class AuditAnalyticsProvider:
    """Enhanced audit trail with analytics and long-term retention."""
    def store_event(self, event, retention_policy) -> None: ...
    def query_events(self, filters, aggregations) -> AnalyticsResult: ...
    def export_to_siem(self, siem_config, time_range) -> None: ...
```

**Open core equivalent:**
- Basic audit log in SQLite (who, what, when)
- Admin and viewer roles (sufficient for most organizations)
- Simple audit page with filters and CSV export

### 4. Support Tooling & SLA

**What it is:**
- Priority support channels (email, chat, phone)
- Customer success team for onboarding and best practices
- SLA guarantees with incident response times
- Dedicated account management for enterprise customers

**Why commercial:**
- Requires staffed support team
- 24/7 on-call for SLA compliance
- Customer-specific customization and consulting

**Extension point:**
No code required. Commercial offering includes:
- Support ticketing system
- Monitoring and alerting infrastructure
- Runbooks and escalation procedures

---

### Speculative Future Extensions (Not Decided)

These are possible future commercial or community-contributed integrations but are not part of the current commercial roadmap:

- Additional directory providers: Okta, LDAP, Azure AD B2C
- Additional asset backends: SharePoint with auth, S3/R2 with CDN
- Additional deploy targets: Exchange Online (relay/journaling), other mail systems

**Decided commercial (not speculative):** scheduled campaign banners/CTAs and click analytics stay on the paid commercial side (2026-12-25). See Commercial Features above.

These speculative items could be implemented as commercial features, community plugins, or added to the open core depending on demand and maintainability.

## What Stays Open

These features might seem "premium" but are essential for self-hosting and remain in the open core:

- ✅ **Admin SSO (OIDC):** Required for secure IT access in self-hosted deployments
- ✅ **Directory sync (M365/Google):** Core requirement for any organization using SignOps
- ✅ **Gmail signature push:** Automates the primary use case
- ✅ **Outlook add-in + compact / internal-external rules:** Client-side delivery for Microsoft 365
- ✅ **Visual Signature Designer + Deliverability Check:** IT-only visual editing; employees never design
- ✅ **Multi-brand kits (single tenant):** Subsidiaries/domains inside one organization
- ✅ **Server-side enforcement:** Phase 3 features for legal compliance (Exchange scripts + Google runbook)
- ✅ **Basic roles (admin/viewer):** Access control is a security requirement, not a premium feature
- ✅ **Scheduled sync:** Automation is essential for production use
- ✅ **Basic audit log:** Compliance and security best practice

## Implementation Strategy

### Phase 1: Publish Open Core (Current)
- Clean up repository for public release
- Add LICENSE (Apache 2.0), CONTRIBUTING.md, SECURITY.md
- Publish to GitHub as public repository
- No code changes required

### Phase 2: Define Extension Interfaces (Future)
When commercial features are developed:

1. **Identify stable boundaries:** Which provider interfaces are used by commercial code?
2. **Version the interfaces:** SemVer for provider base classes
3. **Document extension protocol:** How to register a commercial provider at runtime

### Phase 3: Commercial Package (Future)
Structure for commercial offering:

```
signops-commercial/          # Private repository
├── setup.py                 # pip installable package
├── signops_commercial/
│   ├── tenant/             # Multi-tenant isolation
│   ├── msp/                # MSP management
│   ├── analytics/          # Advanced reporting
│   ├── integrations/       # Premium providers
│   └── __init__.py         # Register commercial providers
└── tests/
```

Installation for commercial customers:
```bash
pip install signops                    # Open core (public)
pip install signops-commercial         # Commercial features (private)
```

At runtime, commercial features register their providers:
```python
# Commercial package's __init__.py
from signops.providers import register_provider

register_provider("directory", "okta", OktaDirectoryProvider)
register_provider("asset", "sharepoint_auth", SharePointAssetProvider)
register_provider("audit", "analytics", AuditAnalyticsProvider)
```

## Current State Assessment

**Inventory of current modules vs. this split:**

| Module/Feature | Current Location | Open Core? | Commercial? | Notes |
|----------------|------------------|------------|-------------|-------|
| Signature rendering | `app/render.py` | ✅ Yes | ❌ No | Core functionality |
| Template management | `app/main.py`, `app/services.py` | ✅ Yes | ❌ No | Core functionality |
| Legal notices | `app/models.py`, `app/services.py` | ✅ Yes | ❌ No | Core functionality |
| CSV directory provider | `app/providers/directory_csv.py` | ✅ Yes | ❌ No | Self-hosting baseline |
| M365 directory provider | `app/providers/directory_m365.py` | ✅ Yes | ❌ No | Essential integration |
| Google directory provider | `app/providers/directory_google.py` | ✅ Yes | ❌ No | Essential integration |
| Local asset provider | `app/providers/assets_local.py` | ✅ Yes | ❌ No | Self-hosting baseline |
| URL asset provider | `app/providers/assets_url.py` | ✅ Yes | ❌ No | SharePoint workaround |
| Gmail deploy provider | `app/providers/deploy_gmail.py` | ✅ Yes | ❌ No | Primary use case |
| Outlook add-in | `app/outlook_addin.py` | ✅ Yes | ❌ No | Primary use case |
| Export provider | `app/providers/deploy_export.py` | ✅ Yes | ❌ No | Manual deployment |
| Admin SSO (OIDC) | `app/sso.py` | ✅ Yes | ❌ No | Security requirement |
| Basic audit log | `app/models.py` (AuditEvent) | ✅ Yes | ❌ No | Compliance baseline |
| Assignment rules | `app/rules.py` | ✅ Yes | ❌ No | Core functionality |
| Server rule generator | `app/server_rule.py`, `app/google_server_rule.py` | ✅ Yes | ❌ No | Phase 3a/3b compliance (M365 scripts + Google runbook; zero extra Google permissions) |
| Scheduled sync | `app/scheduler.py` | ✅ Yes | ❌ No | Production requirement |
| Multi-worker locking | `app/leases.py` | ✅ Yes | ❌ No | Production requirement |
| Tests (1,370+) | `tests/` | ✅ Yes | ❌ No | Open source quality |

**Verdict:** ✅ **No commercial-only code exists in the current repository.** Everything is appropriate for the open core.

## Extension Points (Minimal Code Additions)

To support future commercial features, these minimal changes could be made to the open core:

### 1. Provider Registry (Optional Enhancement)

**Current state:** Providers are hardcoded in `app/providers/__init__.py`:
```python
def get_directory_provider() -> DirectoryProvider:
    settings = get_settings()
    if settings.directory_provider == "csv":
        return CsvDirectoryProvider()
    raise ValueError(f"Unknown directory provider: {settings.directory_provider}")
```

**Future enhancement:** Plugin registry for external providers:
```python
# app/providers/__init__.py
_DIRECTORY_PROVIDERS: dict[str, type[DirectoryProvider]] = {
    "csv": CsvDirectoryProvider,
    "m365": M365DirectoryProvider,
    "google": GoogleDirectoryProvider,
}

def register_directory_provider(name: str, provider_class: type[DirectoryProvider]) -> None:
    """Register a custom directory provider (e.g., from a commercial package)."""
    _DIRECTORY_PROVIDERS[name] = provider_class

def get_directory_provider() -> DirectoryProvider:
    settings = get_settings()
    provider_class = _DIRECTORY_PROVIDERS.get(settings.directory_provider)
    if provider_class is None:
        raise ValueError(f"Unknown directory provider: {settings.directory_provider}")
    return provider_class()
```

**Benefits:**
- Commercial package can register `OktaDirectoryProvider` without modifying open core
- Third-party developers can add custom providers
- Open core remains complete and functional

**Risk:** Low. This is a straightforward refactor with no behavior change.

### 2. Audit Hook (Optional Enhancement)

**Current state:** Audit events are written directly to SQLite:
```python
# app/services.py
def audit_event(db: Session, org_id: int, action: str, details: dict) -> models.AuditEvent:
    event = models.AuditEvent(org_id=org_id, action=action, details=json.dumps(details))
    db.add(event)
    db.flush()
    return event
```

**Future enhancement:** Pluggable audit sink:
```python
# app/services.py
_audit_sinks: list[Callable[[models.AuditEvent], None]] = []

def register_audit_sink(sink: Callable[[models.AuditEvent], None]) -> None:
    """Register an additional audit event handler (e.g., send to SIEM)."""
    _audit_sinks.append(sink)

def audit_event(db: Session, org_id: int, action: str, details: dict) -> models.AuditEvent:
    event = models.AuditEvent(org_id=org_id, action=action, details=json.dumps(details))
    db.add(event)
    db.flush()
    # Notify registered sinks (non-blocking, best-effort)
    for sink in _audit_sinks:
        try:
            sink(event)
        except Exception:
            log.exception("Audit sink failed")
    return event
```

**Benefits:**
- Commercial analytics can capture events in real-time
- Open core behavior unchanged (SQLite remains primary storage)
- Third-party integrations possible (Splunk, Datadog, etc.)

**Risk:** Low. Default behavior (SQLite) is unaffected.

### 3. Tenant Context Hook (Only If Hosted Service Planned)

**Current state:** Single-org assumption throughout:
```python
# app/services.py
def get_or_bootstrap_org(db: Session) -> models.Organization:
    org = db.query(models.Organization).first()
    if org is None:
        org = models.Organization(name="My Organization")
        db.add(org)
        db.commit()
    return org
```

**Future enhancement (only if multi-tenant hosting is built):**
```python
# app/multitenancy.py (new, optional module)
from contextvars import ContextVar

_tenant_context: ContextVar[int | None] = ContextVar("tenant_org_id", default=None)

def set_tenant_context(org_id: int) -> None:
    """Set the current tenant context (called by commercial multi-tenant middleware)."""
    _tenant_context.set(org_id)

def get_current_tenant() -> int | None:
    """Get the current tenant ID, or None for single-org deployments."""
    return _tenant_context.get()

# app/services.py
def get_or_bootstrap_org(db: Session) -> models.Organization:
    from app.multitenancy import get_current_tenant
    tenant_id = get_current_tenant()
    if tenant_id is not None:
        # Multi-tenant mode: return the specific org
        org = db.query(models.Organization).filter_by(id=tenant_id).first()
        if org is None:
            raise ValueError(f"Tenant {tenant_id} not found")
        return org
    # Single-org mode: bootstrap if needed
    org = db.query(models.Organization).first()
    if org is None:
        org = models.Organization(name="My Organization")
        db.add(org)
        db.commit()
    return org
```

**Benefits:**
- Enables future multi-tenant hosted service
- Single-org self-hosted installs unaffected (context remains None)

**Risk:** Medium. Requires careful review of all database queries to respect tenant context.

**Recommendation:** **Defer this until multi-tenant hosting is actually planned.** The current single-org code is clean and the refactor is substantial.

## Recommendation

### Immediate Actions (This PR)
1. ✅ Publish `docs/history-scan.md` (confirms clean history)
2. ✅ Publish this document (`docs/open-core-boundary.md`)
3. ❌ **Do NOT implement code changes** for extension points (defer until commercial package is developed)

### Rationale
- The current codebase is **already a clean open core** with no commercial code
- The provider architecture is **already extensible** without modification
- Adding extension hooks now would be **premature optimization** without a concrete commercial package design
- **Preference for docs + light scaffolding over huge refactor** (per user request)

### When Commercial Features Are Developed
1. Review this document and confirm the boundary still makes sense
2. Implement provider registry if needed (small, low-risk refactor)
3. Add audit hooks if analytics features require them
4. Consider tenant context only if building multi-tenant hosted service

## Conclusion

SignOps has a natural open-core architecture:
- **Open core:** Complete single-org self-hosting (current repository, 100% complete)
- **Commercial:** Hosted service, MSP multi-tenant, advanced roles and audit log, support tooling

The boundary is clean, logical, and requires **no code changes today**. Future commercial features will integrate via existing provider interfaces with minimal refactoring. Additional integrations (Okta, S3, Exchange relay, campaigns) remain speculative; see Speculative Future Extensions section.

---
*This document establishes the architectural boundary for SignOps open-source publication and commercial offerings.*
