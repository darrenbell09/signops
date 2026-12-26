"""Slice 3b: Google Workspace server-side legal notice (Append footer + Content compliance).

SignOps never connects to the Google Admin console and needs **no new Google Workspace
permission**. It only generates the sanitized footer HTML / plain-text fallback and a Markdown
runbook IT pastes by hand under Apps → Google Workspace → Gmail → Compliance.

Dedup uses the same per-org marker as Microsoft 365 slice 3a (``org.legal_marker`` /
``hidden_dedup_marker_html``), so a Gmail signature that already carries the notice (or a quoted
thread that does) is skipped when Content compliance is configured with Body → Not contains text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html import unescape

from app.render import hidden_dedup_marker_html
from app.server_rule import (
    LEGACY_MARKER,
    NoticeInput,
    RuleError,
    disclaimer_html,
    safe_font_stack,
    valid_marker,
)

# Google Append footer: "You can enter up to 10,000 characters."
GOOGLE_FOOTER_MAX_CHARS = 10_000
# Soft warning so IT can shorten before hitting the hard refusal.
GOOGLE_FOOTER_WARN_CHARS = 9_000
RULE_DESCRIPTION = "SignOps legal notice"
BUNDLE_FILENAME = "signops-google-legal-notice.md"


@dataclass(frozen=True)
class GoogleFooterRequest:
    org_id: int
    marker: str
    notice: NoticeInput
    font_stack: str
    pilot_ou: str = ""  # empty = org root; otherwise the OU path IT will select
    legacy_exception: bool = True


@dataclass(frozen=True)
class GoogleScope:
    """Maps LegalNotice apply_* flags to Google Admin console checkboxes."""

    outbound: bool
    internal_outbound: bool
    append_footer_internal: bool
    label: str  # short human summary


@dataclass(frozen=True)
class DedupExpression:
    """One Advanced content match line for the Admin console."""

    location: str
    match_type: str
    content: str
    label: str


@dataclass(frozen=True)
class GoogleFooterResult:
    footer_html: str
    footer_plain: str
    marker: str
    rule_description: str
    scope: GoogleScope
    dedup_expressions: list[DedupExpression]
    pilot_ou: str
    notice_id: int
    notice_version: int
    warnings: list[str] = field(default_factory=list)
    checklist: list[str] = field(default_factory=list)
    rollback: list[str] = field(default_factory=list)


def google_scope(notice: NoticeInput) -> GoogleScope:
    """Outbound / Internal outbound from the notice flags (same meaning as 3a SentToScope)."""
    if not notice.apply_external and not notice.apply_internal:
        raise RuleError("no_scope", "The legal notice applies to neither external nor internal mail.")
    outbound = bool(notice.apply_external)
    internal = bool(notice.apply_internal)
    if outbound and internal:
        label = "Outbound messages and Internal — sending"
    elif outbound:
        label = "Outbound messages only"
    else:
        label = "Internal — sending only"
    return GoogleScope(
        outbound=outbound,
        internal_outbound=internal,
        append_footer_internal=internal,
        label=label,
    )


def clean_pilot_ou(value: object) -> str:
    """Optional OU path for the Admin console left-nav selection. Empty means the top-level org."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise RuleError("bad_pilot_ou", "Pilot OU must be text.")
    ou = value.strip()
    if not ou:
        return ""
    if len(ou) > 256:
        raise RuleError("bad_pilot_ou", "Pilot OU must be at most 256 characters.")
    if any(ord(c) < 32 or ord(c) == 127 for c in ou):
        raise RuleError("bad_pilot_ou", "Pilot OU can't contain control characters or line breaks.")
    return ou


def footer_html(body_html: str, marker: str, font_stack: str) -> str:
    """Sanitized Append Footer / Content compliance HTML with the shared hidden dedup marker."""
    return disclaimer_html(
        body_html,
        marker,
        safe_font_stack(font_stack),
        max_chars=GOOGLE_FOOTER_MAX_CHARS,
        forbid_exchange_tokens=False,
    )


def footer_plain(body_html: str, marker: str) -> str:
    """Plain-text fallback for the Append footer editor and plain-text messages.

    The Admin console Append footer editor does not accept HTML source; IT pastes this text (or
    re-types it with the formatting tools). The marker stays as extractable text so a Content
    compliance "Not contains text" condition can skip messages that already carry it.
    """
    if not valid_marker(marker):
        raise RuleError("bad_marker", "The organization's legal marker isn't set. Generate it first.")
    # Sanitize first so rejected tags never leak into the plain form; reuse the HTML path's limit.
    html = footer_html(body_html, marker, "Arial, Helvetica, sans-serif")
    # Drop the hidden marker table before stripping so we control where the marker appears.
    html = re.sub(
        r'<table role="presentation"[^>]*>.*?</table>\s*\Z',
        "",
        html,
        count=1,
        flags=re.I | re.S,
    )
    text = re.sub(r"<[^<>]+>", " ", html)
    text = unescape(re.sub(r"\s+", " ", text).strip())
    if not text:
        raise RuleError("empty_notice", "The active legal notice is empty.")
    plain = f"{text}\n{marker}"
    if len(plain) > GOOGLE_FOOTER_MAX_CHARS:
        raise RuleError(
            "notice_too_large",
            f"The legal notice is longer than {GOOGLE_FOOTER_MAX_CHARS} characters "
            "once the marker is added as plain text.",
        )
    return plain


def dedup_expressions(marker: str, legacy: bool) -> list[DedupExpression]:
    if not valid_marker(marker):
        raise RuleError("bad_marker", "The organization's legal marker isn't set. Generate it first.")
    exprs = [
        DedupExpression(
            location="Body",
            match_type="Not contains text",
            content=marker,
            label="Per-org SignOps marker",
        )
    ]
    if legacy:
        exprs.append(
            DedupExpression(
                location="Body",
                match_type="Not contains text",
                content=LEGACY_MARKER,
                label="Legacy SIGNOPS-LEGAL marker (turn off after every signature is redeployed)",
            )
        )
    return exprs


def _checklist(req: GoogleFooterRequest, scope: GoogleScope) -> list[str]:
    ou = req.pilot_ou or "the top-level organization (or a pilot OU of licensed users)"
    steps = [
        "Confirm an active legal notice is published in SignOps and the per-org marker is set.",
        "Push Gmail signatures again (Directory → Gmail push) so licensed users' signatures carry "
        "the current marker before you enforce the footer.",
        f"In Google Admin console → Apps → Google Workspace → Gmail → Compliance, select {ou}.",
        "Prefer Content compliance (dedup) over Append footer alone when both are available.",
        f"Email messages to affect: {scope.label}.",
        'Expressions: If ALL of the following match the message → Advanced content match → '
        'Body → Not contains text → paste each marker from this runbook.',
        "If the expression match: Deliver the message with modifications, and append the footer "
        "text from this runbook (HTML when the control accepts it; otherwise the plain-text form).",
        "Start on a pilot OU of 10–20 licensed users. Send external and reply-chain tests before "
        "moving to the full org.",
        "Allow up to 24 hours for Gmail Compliance changes (often faster).",
        "Client-side encrypted (CSE) mail is not covered by Append footer.",
    ]
    if scope.append_footer_internal:
        steps.append(
            "Append footer path: tick “Append the footer to internal messages being sent within "
            "your organization.”"
        )
    else:
        steps.append(
            "Append footer path: leave the internal-messages checkbox off (external only)."
        )
    return steps


def _rollback() -> list[str]:
    return [
        "Google Admin console → Apps → Google Workspace → Gmail → Compliance.",
        "Select the same OU you configured.",
        "Under Content compliance, edit or delete the “SignOps legal notice” rule "
        "(or disable it in a child OU that should not inherit it).",
        "Under Append footer, edit or delete the SignOps footer setting on that OU.",
        "Save. Changes can take up to 24 hours.",
        "Optional: rotate the SignOps marker only if it leaked, then re-push signatures and "
        "update the Content compliance Not contains expressions.",
    ]


def build(req: GoogleFooterRequest) -> GoogleFooterResult:
    """Build the Google Workspace footer payload and runbook inputs. Deterministic."""
    if not isinstance(req.org_id, int) or isinstance(req.org_id, bool) or req.org_id < 1:
        raise RuleError("bad_org", "Unknown organization.")
    pilot = clean_pilot_ou(req.pilot_ou)
    scope = google_scope(req.notice)
    html = footer_html(req.notice.body_html, req.marker, req.font_stack)
    plain = footer_plain(req.notice.body_html, req.marker)
    exprs = dedup_expressions(req.marker, req.legacy_exception)
    warnings: list[str] = []
    if len(html) >= GOOGLE_FOOTER_WARN_CHARS:
        warnings.append(
            f"Footer HTML is {len(html)} characters (soft limit warning at "
            f"{GOOGLE_FOOTER_WARN_CHARS}; hard limit {GOOGLE_FOOTER_MAX_CHARS})."
        )
    if req.legacy_exception:
        warnings.append(
            "Legacy SIGNOPS-LEGAL is included in the Not contains list. Turn it off after every "
            "signature has been redeployed with the per-org marker."
        )
    if not pilot:
        warnings.append(
            "No pilot OU set. Start on a child OU of licensed users before the org root."
        )
    return GoogleFooterResult(
        footer_html=html,
        footer_plain=plain,
        marker=req.marker,
        rule_description=RULE_DESCRIPTION,
        scope=scope,
        dedup_expressions=exprs,
        pilot_ou=pilot,
        notice_id=req.notice.notice_id,
        notice_version=req.notice.version,
        warnings=warnings,
        checklist=_checklist(req, scope),
        rollback=_rollback(),
    )


def _legacy_marker_section(result: GoogleFooterResult) -> str:
    if not any(e.content == LEGACY_MARKER for e in result.dedup_expressions):
        return ""
    return (
        "\nAlso skip the legacy marker until every signature is redeployed:\n\n"
        f"```\n{LEGACY_MARKER}\n```\n"
    )


def runbook_markdown(result: GoogleFooterResult) -> str:
    """Complete Markdown runbook for download. Marker and footer text are included for IT paste."""
    scope = result.scope
    ou_line = result.pilot_ou or "(top-level organization — prefer a pilot OU first)"
    affected = []
    if scope.outbound:
        affected.append("- [x] Outbound messages")
    else:
        affected.append("- [ ] Outbound messages")
    if scope.internal_outbound:
        affected.append("- [x] Internal — sending")
    else:
        affected.append("- [ ] Internal — sending")
    affected.append("- [ ] Inbound messages (leave off)")
    affected.append("- [ ] Internal — receiving (leave off)")

    expr_lines = []
    for i, expr in enumerate(result.dedup_expressions, 1):
        expr_lines += [
            f"### Expression {i}: {expr.label}",
            "",
            "- Type: **Advanced content match**",
            f"- Location: **{expr.location}**",
            f"- Match type: **{expr.match_type}**",
            f"- Content (paste exactly):",
            "",
            "```",
            expr.content,
            "```",
            "",
        ]

    warn_block = ""
    if result.warnings:
        warn_block = "## Warnings\n\n" + "\n".join(f"- {w}" for w in result.warnings) + "\n\n"

    checklist = "\n".join(f"{i}. {s}" for i, s in enumerate(result.checklist, 1))
    rollback = "\n".join(f"{i}. {s}" for i, s in enumerate(result.rollback, 1))

    return f"""# SignOps Google Workspace server-side legal notice (Phase 3b)

Generated by SignOps. SignOps never connects to Google Admin and needs **no new Google Workspace
permission** on the SignOps server. IT pastes the values below by hand.

- Rule description: `{result.rule_description}`
- Legal notice id: `{result.notice_id}` version `{result.notice_version}`
- Pilot / target OU: `{ou_line}`
- Scope: {scope.label}
- Footer HTML length: {len(result.footer_html)} / {GOOGLE_FOOTER_MAX_CHARS}
- Footer plain length: {len(result.footer_plain)} / {GOOGLE_FOOTER_MAX_CHARS}

{warn_block}## Path in Google Admin console

Apps → Google Workspace → Gmail → Compliance

Requires the **Gmail Settings** admin privilege (human IT admin — not SignOps).

## A. Content compliance (preferred — supports dedup)

Use this when you want messages that already carry the SignOps Gmail signature (or an earlier
thread footer) to be skipped.

1. Select the OU on the left ({ou_line}).
2. Content compliance → Configure / Add another.
3. Description: `{result.rule_description}`
4. Email messages to affect:

{chr(10).join(affected)}

5. Expressions: choose **If ALL of the following match the message**, then Add each expression
   below (save each one separately; up to 10 expressions).

{"".join(expr_lines)}6. If the above expressions match: **Modify message** and append the footer.
   - Prefer the HTML block in section C when the control accepts HTML.
   - Otherwise paste the plain-text block in section D.
   - Do **not** reject or quarantine mail for this rule.
7. Show options → Account types to affect: **Users**.
8. Save. Changes can take up to 24 hours.

## B. Append footer (OU-scoped alternative)

The Append footer editor does **not** support HTML source and has **no** “skip if marker
present” condition. Use it for a simple OU-wide footer, or as a fallback when Content compliance
cannot append body text in your Admin console. Test stacking with the SignOps Gmail signature
before full-org rollout.

1. Select the same OU.
2. Append footer → Configure / Add another.
3. Paste the **plain-text** footer from section D (use formatting tools if needed).
4. Internal messages checkbox: {"ON" if scope.append_footer_internal else "OFF"} (matches the
   active legal notice's apply_internal flag).
5. Save. Changes can take up to 24 hours.

## C. Footer HTML (email-safe, includes hidden dedup marker)

```html
{result.footer_html}
```

## D. Footer plain text (Append footer editor / plain-text messages)

```
{result.footer_plain}
```

## E. Dedup marker (copy for “Not contains text”)

```
{result.marker}
```
{_legacy_marker_section(result)}
## F. Pilot / audit checklist

{checklist}

## G. Rollback

{rollback}

## Notes

- The hidden marker table matches signatures and Microsoft 365 slice 3a (`SIGNOPSLEGAL` + 16
  characters). Do not edit the marker by hand.
- Plain-text Append footer includes the marker as visible text so Content compliance can still
  match it; HTML uses the zero-size / `mso-hide:all` table outside the legal font.
- CSE (client-side encrypted) mail is not covered by Append footer.
- SignOps permissions stay unchanged: directory read + `gmail.settings.basic` for signature push
  only. No Admin SDK write, no Policy API mutate, no extra scopes.
"""


def generate_bundle(req: GoogleFooterRequest) -> dict[str, str | GoogleFooterResult]:
    """Return the result object plus the Markdown filename/content for download."""
    result = build(req)
    return {
        "result": result,
        "filename": BUNDLE_FILENAME,
        "markdown": runbook_markdown(result),
    }
