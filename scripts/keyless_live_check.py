"""Live keyless Google Workspace directory-sync check, run from GitHub Actions.

Read-only and counts only. It runs SignOps' real directory sync (the same ``run_sync`` code the
admin console uses) against a throwaway SQLite database, keyless:

1. GitHub issues a short-lived OIDC token for this workflow run (``--github-oidc``).
2. SignOps' own keyless code (app/providers/google_keyless.py) exchanges it at Google STS
   through the Workload Identity Federation provider, then calls IAM Credentials
   ``generateAccessToken`` for GOOGLE_SERVICE_ACCOUNT_EMAIL with the four
   admin.directory.*.readonly scopes. No service account key, no domain-wide delegation, no
   ``signJwt``.
3. Then the 2c group/OU rules are checked against the synced data, all inside the runner DB:
   if it has no rules, a throwaway rule set is seeded (one rule per synced group and OU, three
   placeholder templates), previewed, applied locally, and the directory is synced again
   (read-only) so the drift check runs against real data. No Gmail call, no signJwt, no new scope.
4. The results are printed as counts and PASS/FAIL. Names, addresses, IDs and tokens are
   never printed, and app logging is switched off so nothing else can print them.

The GitHub OIDC token is written to a 0600 file in a 0700 directory under RUNNER_TEMP, which
is the only place GOOGLE_WIF_TOKEN_DIRS allows; the whole directory is deleted at the end.
The WIF credential configuration uses ``credential_source.file`` because SignOps refuses
URL-sourced subject tokens other than cloud metadata endpoints (the configuration
google-github-actions/auth writes would be refused, by design).

Environment: WIF_AUDIENCE (//iam.googleapis.com/projects/NUMBER/locations/global/
workloadIdentityPools/POOL/providers/PROVIDER), GOOGLE_SERVICE_ACCOUNT_EMAIL,
GOOGLE_CUSTOMER_ID (from a repository secret, never committed).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STS_TOKEN_URL = "https://sts.googleapis.com/v1/token"
JWT_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:jwt"
MAX_RESPONSE_BYTES = 64 * 1024
COUNT_FIELDS = ("created", "updated", "unchanged", "deactivated", "skipped", "conflicts", "groups")
CUSTOMER_SECRET = "SIGNOPS_TEST_GOOGLE_CUSTOMER_ID"

_EMAIL_RE = re.compile(r"[^\s@<>()\"',;:]+@[^\s@<>()\"',;:]+")
_TOKENISH_RE = re.compile(r"(ya29\.[\w.-]+|eyJ[\w-]+\.[\w-]+\.[\w-]*|\b[\w-]{40,}\b)")


# The app's generic keyless help names roles/iam.serviceAccountTokenCreator and Cloud runtimes.
# For this test the runtime identity is the GitHub principalSet and the role is
# roles/iam.workloadIdentityUser (docs/keyless-github-actions.md), so say that instead.
_AUDIENCE_PARTS_RE = re.compile(
    r"//iam\.googleapis\.com/(?P<pool>projects/\d+/locations/global/workloadIdentityPools/[a-z0-9-]+)/providers/"
)


def repo_principal_set(wif_audience: str, repository_id: str) -> str:
    match = _AUDIENCE_PARTS_RE.match(wif_audience or "")
    pool = match.group("pool") if match else "projects/NUMBER/locations/global/workloadIdentityPools/POOL"
    return f"principalSet://iam.googleapis.com/{pool}/attribute.repository_id/{repository_id or 'REPOSITORY_ID'}"


def role_hint(sa_email: str, wif_audience: str, repository_id: str) -> str:
    return (
        f"grant roles/iam.workloadIdentityUser on {sa_email or 'GOOGLE_SERVICE_ACCOUNT_EMAIL'} to "
        f"{repo_principal_set(wif_audience, repository_id)} and enable iamcredentials.googleapis.com "
        "(docs/keyless-github-actions.md, step 3)"
    )


STS_HINT = (
    "the GitHub OIDC -> Google STS exchange failed: check that the provider is enabled (it stays "
    "disabled between test batches; update-oidc --no-disabled), that sts.googleapis.com is enabled, that the "
    "pool and provider in WIF_AUDIENCE exist, and that the provider's attribute condition matches this "
    "repository, branch, workflow file and workflow_dispatch (docs/keyless-github-actions.md, steps 1-2)"
)


def explain(error: str, sa_email: str, wif_audience: str, repository_id: str) -> tuple[str, str]:
    """Split an app error into (message without the generic help, WIF-specific hint or "")."""
    from app.providers.google_keyless import RUNTIME_HELP, TOKEN_CREATOR_HELP

    message, hint = error, ""
    # run.error is cut at 500 characters, so match on the first words of each help text only.
    for help_text, wif_hint in (
        (TOKEN_CREATOR_HELP, role_hint(sa_email, wif_audience, repository_id)),
        (RUNTIME_HELP, STS_HINT),
    ):
        at = message.find(help_text[:30])
        if at >= 0:
            message, hint = message[:at].rstrip(), wif_hint
    if not hint and "refused generateAccessToken" in message:
        hint = role_hint(sa_email, wif_audience, repository_id)
    elif not hint and "could not get a token for the SignOps runtime identity" in message:
        hint = STS_HINT
    return message, hint


class CheckFailed(Exception):
    """A safe, human-readable reason the check could not run."""


def redact(text: str, *secrets: str) -> str:
    """Remove anything that could be user data or a credential from an error line."""
    out = text
    for value in secrets:
        if value:
            out = out.replace(value, "<redacted>")
    out = _EMAIL_RE.sub("<email>", out)
    return _TOKENISH_RE.sub("<redacted>", out)


def oidc_audience(wif_audience: str) -> str:
    """The audience a WIF OIDC provider accepts by default: https: + its resource name."""
    return "https:" + wif_audience


def fetch_github_oidc_token(
    audience: str,
    env: Mapping[str, str] = os.environ,
    opener: Callable = urllib.request.urlopen,
) -> str:
    """This workflow run's GitHub OIDC token for ``audience`` (never printed)."""
    url = env.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
    bearer = env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "")
    if not url or not bearer:
        raise CheckFailed("GitHub OIDC is not available: run in GitHub Actions with 'permissions: id-token: write'")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        raise CheckFailed("ACTIONS_ID_TOKEN_REQUEST_URL is not https")
    sep = "&" if parts.query else "?"
    request = urllib.request.Request(
        url + sep + urllib.parse.urlencode({"audience": audience}),
        headers={"Authorization": f"bearer {bearer}", "Accept": "application/json"},
    )
    try:
        with opener(request, timeout=30) as res:
            body = res.read(MAX_RESPONSE_BYTES + 1)
    except Exception as exc:  # the error text could quote the request: report the type only
        raise CheckFailed(f"could not get a GitHub OIDC token ({type(exc).__name__})") from None
    token = None
    if len(body) <= MAX_RESPONSE_BYTES:
        try:
            token = json.loads(body).get("value")
        except (ValueError, AttributeError):
            token = None
    if not isinstance(token, str) or token.count(".") != 2:
        raise CheckFailed("GitHub returned no OIDC token")
    return token


def _write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_wif_config(workdir: Path, wif_audience: str, token: str) -> tuple[Path, Path]:
    """Write the subject token and an external_account config. Returns (config, token dir)."""
    from app.providers.google_keyless import AUDIENCE_RE

    if not AUDIENCE_RE.fullmatch(wif_audience or ""):
        raise CheckFailed(
            "WIF_AUDIENCE must be //iam.googleapis.com/projects/NUMBER/locations/global/"
            "workloadIdentityPools/POOL/providers/PROVIDER"
        )
    token_dir = workdir / "wif-token"
    config_dir = workdir / "wif-config"
    for d in (token_dir, config_dir):
        d.mkdir(mode=0o700)
    token_path = token_dir / "github-oidc.jwt"
    _write_private(token_path, token)
    config = {
        "type": "external_account",
        "audience": wif_audience,
        "subject_token_type": JWT_TOKEN_TYPE,
        "token_url": STS_TOKEN_URL,
        "credential_source": {"file": str(token_path), "format": {"type": "text"}},
    }
    config_path = config_dir / "wif-credential-config.json"
    _write_private(config_path, json.dumps(config))
    return config_path, token_dir


def preflight(settings) -> None:
    """Refuse anything but keyless, read-only, no-DWD directory reads."""
    from app.providers.directory_google import SCOPES
    from app.providers.google_keyless import validate_external_account

    if (settings.google_auth_mode or "").strip().lower() != "keyless":
        raise CheckFailed("GOOGLE_AUTH_MODE must be keyless")
    if settings.google_service_account_key_file or settings.gmail_push_service_account_key_file:
        raise CheckFailed("a service account key file is configured; this check is keyless only")
    if (settings.google_admin_subject or "").strip():
        raise CheckFailed("GOOGLE_ADMIN_SUBJECT is set; this check uses no domain-wide delegation")
    if not all(scope.endswith(".readonly") for scope in SCOPES):
        raise CheckFailed("directory scopes are not all read-only")
    path = (settings.google_application_credentials or "").strip()
    if not path:
        raise CheckFailed("GOOGLE_APPLICATION_CREDENTIALS is not set (run with --github-oidc)")
    info = validate_external_account(path, False, settings=settings)
    if "service_account_impersonation_url" in info:
        raise CheckFailed("the WIF configuration must not impersonate; SignOps calls generateAccessToken itself")


SEED_TEMPLATES = ("live-check default", "live-check group rules", "live-check OU rules")


def _rule_error(exc: Exception) -> str:
    """``RuleError: <code>`` for the app's rule errors (fixed codes); the type only otherwise.

    Other exceptions can carry a ``code`` attribute with arbitrary text, so it is never printed."""
    from app.rules import RuleError

    if isinstance(exc, RuleError) and isinstance(exc.code, str) and re.fullmatch(r"[a-z_]{1,40}", exc.code):
        return f"RuleError: {exc.code}"
    return type(exc).__name__


def seed_rule_proposal(session, org) -> dict:
    """A throwaway rule set: one group rule per synced group and one OU rule per synced OU.

    Only for an empty runner DB. Rule order is by external ID (never printed)."""
    from app import models

    templates = []
    for name in SEED_TEMPLATES:
        tpl = models.SignatureTemplate(organization_id=org.id, name=name)
        session.add(tpl)
        templates.append(tpl)
    session.commit()
    default, group_tpl, ou_tpl = (t.id for t in templates)
    groups = (
        session.query(models.DirectoryGroup)
        .filter_by(organization_id=org.id)
        .order_by(models.DirectoryGroup.kind, models.DirectoryGroup.external_id)
        .all()
    )
    return {
        "group_rules": [
            {"source": g.source, "group_external_id": g.external_id, "template_id": group_tpl}
            for g in groups if g.kind == "group"
        ],
        "ou_rules": [
            {"source": "google", "group_external_id": g.external_id, "template_id": ou_tpl}
            for g in groups if g.kind == "orgunit" and g.source == "google"
        ],
        "default_template_id": default,
    }


def rules_check(session, org, provider, out: Callable[[str], None]) -> bool:
    """2c rule preview + local apply + resync + drift check, printing counts only."""
    from app import db as dbmod
    from app import models, rules
    from app.directory_sync import run_sync

    current = rules.current_ruleset(session, org.id)
    if current.rules:
        out("rules: FAIL (the runner DB already has rules; this check expects a fresh DB)")
        return False
    proposal = seed_rule_proposal(session, org)
    n_group, n_ou = len(proposal["group_rules"]), len(proposal["ou_rules"])
    out(f"rules: seeded throwaway set (group_rules={n_group} ou_rules={n_ou}, runner DB only)")

    plan = rules.preview_rules(session, org, proposal)
    warnings = json.loads(plan.warnings_json or "[]")
    codes = sorted({w.get("code", "") for w in warnings if isinstance(w, dict)})
    out(
        f"preview: evaluated={plan.evaluated} changes={plan.changes} reassignments={plan.reassignments} "
        f"conflicts={plan.conflicts} orphaned={plan.orphaned_rules} warnings={len(warnings)}"
        + (f" ({','.join(codes)})" if codes else "")
    )
    active = session.query(models.Employee).filter_by(organization_id=org.id, active=True).count()
    ok = plan.evaluated == active and plan.orphaned_rules == 0

    rules.apply_plan(org, plan.id, plan.changes, dbmod.SessionLocal)
    session.expire_all()
    stored = rules.current_ruleset(session, org.id)
    by_rule = {r.rule_id: 0 for r in stored.rules}
    by_source = {"rule": 0, "default": 0, "other": 0}
    for emp in session.query(models.Employee).filter_by(organization_id=org.id, active=True):
        if emp.template_source == "rule" and emp.template_rule_id in by_rule:
            by_rule[emp.template_rule_id] += 1
            by_source["rule"] += 1
        elif emp.template_source == "default":
            by_source["default"] += 1
        else:
            by_source["other"] += 1
    group_counts = [by_rule[r.rule_id] for r in stored.rules if r.kind == "group"]
    ou_counts = [by_rule[r.rule_id] for r in stored.rules if r.kind == "orgunit"]
    out(f"applied: rules={len(stored.rules)} (runner DB only) assigned_by_rule={by_source['rule']} "
        f"default={by_source['default']} other={by_source['other']}")
    # Per rule, in seeded order, as counts only (no group or OU names, emails or IDs).
    out("matched per group rule: " + (" ".join(str(c) for c in group_counts) or "none"))
    out("matched per OU rule: " + (" ".join(str(c) for c in ou_counts) or "none"))
    ok = ok and len(stored.rules) == n_group + n_ou and by_source["other"] == 0
    ok = ok and by_source["rule"] + by_source["default"] == active
    # A check that evaluated nobody, seeded no rule or matched nobody by a rule proves nothing.
    if active == 0 or n_group + n_ou == 0 or by_source["rule"] == 0:
        out(f"rules: FAIL (vacuous: active={active} seeded_rules={n_group + n_ou} "
            f"assigned_by_rule={by_source['rule']}; need all three > 0)")
        return False
    if not ok:
        out("rules: FAIL (preview/apply counts disagree: evaluated, orphaned, stored rules or assignments)")
        return False

    resync = run_sync(session, org, provider)
    session.expire_all()
    out(f"resync: {resync.status} " + " ".join(f"{name}={int(getattr(resync, name) or 0)}" for name in COUNT_FIELDS))
    if resync.status != "success":
        return False
    drift = rules.drift_summary(session, org.id)

    # The sync's own post-sync hook (record_drift_after_sync) must have run for THIS resync and
    # recorded the same counts. It uses the same computation as drift_summary, so this shows the
    # hook ran and agrees for this run; it is not an independent recount.
    def run_events(action: str):
        rows = (
            session.query(models.AuditEvent)
            .filter_by(organization_id=org.id, action=action)
            .order_by(models.AuditEvent.id)
            .all()
        )
        parsed = [dict(p.split("=", 1) for p in (e.detail or "").split() if "=" in p) for e in rows]
        return [d for d in parsed if d.get("sync_run") == str(resync.id)]

    detected = run_events("rule_drift_detected")
    failed = run_events("rule_drift_failed")
    if failed:
        audit_state = "failed"
    elif len(detected) != 1:
        audit_state = "missing" if not detected else "duplicate"
    elif all(detected[0].get(k) == str(drift[k]) for k in ("changes", "reassignments", "orphaned")):
        audit_state = "match"
    else:
        audit_state = "mismatch"
    out(
        f"drift: changes={drift['changes']} reassignments={drift['reassignments']} orphaned={drift['orphaned']} "
        f"sync_drift_audit={audit_state}"
    )
    # Rules were applied seconds ago against the same directory: any drift means a bug (or a
    # directory edit during the run, which the operator can rule out by re-running).
    return ok and audit_state == "match" and drift["changes"] == 0 and drift["reassignments"] == 0 \
        and drift["orphaned"] == 0


def run_check(out: Callable[[str], None] = print, provider=None) -> int:
    """Run one read-only directory sync into the configured (throwaway) database."""
    from app import models
    from app.config import get_settings
    from app.directory_sync import run_sync
    from app.providers.directory_google import SCOPES, GoogleWorkspaceDirectoryProvider

    get_settings.cache_clear()
    settings = get_settings()
    customer = (settings.google_customer_id or "").strip()
    try:
        preflight(settings)
    except CheckFailed as exc:
        out(f"preflight: FAIL ({redact(str(exc), customer)})")
        out("result: FAIL")
        return 1
    except Exception as exc:  # DirectoryConfigError messages are admin-safe; redact anyway
        out(f"preflight: FAIL ({redact(str(exc), customer)})")
        out("result: FAIL")
        return 1
    out(f"preflight: ok (keyless, WIF credential file, {len(SCOPES)} read-only directory scopes, no DWD)")

    provider = provider or GoogleWorkspaceDirectoryProvider()
    missing = provider.status().get("missing") or []
    if missing:
        hint = f" (set the {CUSTOMER_SECRET} repository secret)" if "GOOGLE_CUSTOMER_ID" in missing else ""
        out(f"configuration: FAIL (missing {', '.join(missing)}){hint}")
        out("result: FAIL")
        return 1

    from app import db as dbmod

    dbmod.init_db()
    session = dbmod.SessionLocal()
    try:
        org = models.Organization(name="SignOps keyless live check")
        session.add(org)
        session.commit()
        started = time.monotonic()
        run = run_sync(session, org, provider)
        elapsed = time.monotonic() - started
        out(f"sync: {run.status} in {elapsed:.1f}s")
        out("counts: " + " ".join(f"{name}={int(getattr(run, name) or 0)}" for name in COUNT_FIELDS))
        employees = session.query(models.Employee).filter_by(organization_id=org.id).count()
        groups = session.query(models.DirectoryGroup).filter_by(organization_id=org.id, kind="group").count()
        orgunits = session.query(models.DirectoryGroup).filter_by(organization_id=org.id, kind="orgunit").count()
        out(f"stored: people={employees} groups={groups} orgunits={orgunits}")
        if run.status != "success":
            message, hint = explain(
                run.error or "unknown",
                settings.google_service_account_email,
                os.environ.get("WIF_AUDIENCE", ""),
                os.environ.get("GITHUB_REPOSITORY_ID", ""),
            )
            out(f"error: {redact(message, customer)}")
            if hint:
                out(f"hint: {hint}")  # fixed text built from settings, not from Google's response
            out("result: FAIL")
            return 1
        try:
            rules_ok = rules_check(session, org, provider, out)
        except Exception as exc:  # RuleError text is generic, but print the type/code only
            session.rollback()
            out(f"rules: FAIL ({_rule_error(exc)})")
            rules_ok = False
        if not rules_ok:
            out("result: FAIL")
            return 1
        out("result: PASS")
        return 0
    finally:
        session.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--github-oidc",
        action="store_true",
        help="get this run's GitHub OIDC token and write the WIF credential configuration",
    )
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)  # app logs could name users or groups: counts only here

    base = os.environ.get("RUNNER_TEMP") or None
    workdir = Path(tempfile.mkdtemp(prefix="signops-live-", dir=base))
    try:
        return _main(args, workdir)
    except Exception as exc:  # a traceback or message could quote user data or a token
        print(f"error: unexpected {type(exc).__name__}")
        print("result: FAIL")
        return 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _main(args: argparse.Namespace, workdir: Path) -> int:
    os.chmod(workdir, 0o700)
    os.environ["DATABASE_URL"] = f"sqlite:///{workdir / 'signops.db'}"
    os.environ["GOOGLE_AUTH_MODE"] = "keyless"
    os.environ.pop("GOOGLE_ADMIN_SUBJECT", None)
    if args.github_oidc:
        wif_audience = os.environ.get("WIF_AUDIENCE", "")
        try:
            token = fetch_github_oidc_token(oidc_audience(wif_audience))
            config_path, token_dir = write_wif_config(workdir, wif_audience, token)
        except CheckFailed as exc:
            print(f"oidc: FAIL ({exc})")
            print("result: FAIL")
            return 1
        del token
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(config_path)
        os.environ["GOOGLE_WIF_TOKEN_DIRS"] = str(token_dir)
        print("oidc: ok (GitHub OIDC token written to a private temp file, not printed)")
    return run_check()


if __name__ == "__main__":
    sys.exit(main())
