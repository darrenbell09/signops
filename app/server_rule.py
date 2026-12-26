"""Slice 3a: the Microsoft 365 legal notice rule, as PowerShell scripts IT runs by hand.

SignOps never connects to Exchange here. It only writes text: a set of scripts that create,
enforce, update, disable, enable and remove one mail flow (transport) rule, plus a backup script.
See docs/phase3-server-side.md (sections 4 to 6) for the design and docs/self-hosted-setup.md for
the runbook.

Safety rules, all enforced in this module and covered by tests/test_server_rule.py:

- **No org text is ever written raw into a script.** PowerShell treats U+2018, U+2019, U+201A and
  U+201B as single quotes too, so doubling ``'`` is not enough (see
  ``tests/test_server_rule.py::test_doubling_quotes_alone_is_unsafe``). Every value that comes from
  the org (notice HTML, marker, group, comment, notice version, rule tag) is UTF-8 encoded, then
  base64 encoded, checked with ``re.fullmatch`` against the base64 alphabet, and decoded inside the
  script into a variable. Everything else in a script is a constant from this module.
- **Allowlisted parameters only.** Every cmdlet call goes through :func:`_command`, which refuses
  any cmdlet or parameter not on :data:`ALLOWED`.
- **One rule, found the same way every time.** A fixed rule name plus a fixed tag in Comments.
  Every script looks the rule up with both, refuses to run if more than one rule matches, and acts
  on it by its Guid. The create script refuses if the rule already exists, so a second SignOps rule
  can't be created.
- **Dates never pass through the regional format.** The expiry is a digits-only ``yyyyMMddHHmm``
  value, checked here, and built in the script with ``[datetime]::ParseExact`` and
  ``InvariantCulture``.
"""

from __future__ import annotations

import base64
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape

from app.render import hidden_dedup_marker_html
from app.signature_html import sanitize_signature

# ---- constants ---------------------------------------------------------------------------------

RULE_NAME = "SignOps legal notice"  # fixed across notice versions; Exchange allows 64 characters
MARKER_PREFIX = "SIGNOPSLEGAL"
MARKER_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ23456789"
MARKER_RANDOM_LEN = 16
MARKER_RE = re.compile(r"SIGNOPSLEGAL[A-Z2-9]{16}")
LEGACY_MARKER = "SIGNOPS-LEGAL"
B64_RE = re.compile(r"[A-Za-z0-9+/]*={0,2}")
# ASCII digits only: \d also matches fullwidth, Arabic-Indic and other Unicode digits, which
# int() and strptime() accept.
EXPIRY_RE = re.compile(r"[0-9]{12}")  # yyyyMMddHHmm, UTC
PRIORITY_RE = re.compile(r"[0-9]{1,3}")
VARNAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")
# A rule's Guid as Exchange returns it. Checked in the script before any Set, Enable, Disable or
# Remove: an empty or $null -Identity must never reach a cmdlet. \z, not $, so a trailing
# newline can't pass; -cnotmatch so the classes are exactly as written.
GUID_PS_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\z"
# Font stacks the console accepts (schemas.py) and the notice wrapper requires: comma-separated
# family names, each bare or in matching single or double quotes, made of letters, digits,
# spaces and hyphens, with optional spaces around each name. Nothing that can end the CSS
# declaration or start another one: no url(, parentheses, semicolons, colons, braces,
# backslashes, slashes or line breaks.
# Checked without a whole-stack regex (one had exponential backtracking: a name could end in
# spaces and the separator also matched spaces). The length is checked first, the stack is split
# on commas, each name is stripped of spaces and must fullmatch FONT_FAMILY_RE. A bare name
# starts with a letter or digit and ends with a letter, digit or hyphen (never a space), and
# there is a single repeated group, so a failed match backtracks at most once per character.
FONT_FAMILY_RE = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9 \-]*[A-Za-z0-9\-])?"  # bare: Arial, sans-serif, Segoe UI
    r"|'[A-Za-z0-9 \-]+'"  # 'Segoe UI'
    r'|"[A-Za-z0-9 \-]+"'  # "Segoe UI"
)
FONT_STACK_MAX = 200
DEFAULT_FONT_STACK = "Arial, Helvetica, sans-serif"  # models.Organization.font_stack default
EXCEPT_WORDS_MAX_CHARS = 128  # ExceptIfSubjectOrBodyContainsWords limit (New-TransportRule)

DISCLAIMER_MAX_CHARS = 5000  # ApplyHtmlDisclaimerText limit (New-TransportRule)
COMMENTS_MAX_CHARS = 1024  # Comments limit (New-TransportRule)
GROUP_MAX_CHARS = 256
RULE_BUDGET_BYTES = 7 * 1024  # "well under" the 8 KB per-rule limit (Exchange Online limits)

# Cmdlet -> parameters it may be called with. The transport rule cmdlets use only the design's
# allowlist (docs/phase3-server-side.md section 6). Anything else is refused at generation time.
RULE_PARAMS = frozenset({
    "Name", "Comments", "FromMemberOf", "SentToScope", "ApplyHtmlDisclaimerLocation",
    "ApplyHtmlDisclaimerText", "ApplyHtmlDisclaimerFallbackAction",
    "ExceptIfSubjectOrBodyContainsWords", "SetAuditSeverity", "Priority", "StopRuleProcessing",
    "Mode", "ExpiryDate", "Identity",
})
FORBIDDEN_PARAMS = frozenset({
    "BlindCopyTo", "RedirectMessageTo", "RouteMessageOutboundConnector", "AddToRecipients",
    "DeleteMessage", "CopyTo", "ModerateMessageByUser", "RejectMessageReasonText", "Quarantine",
})
ALLOWED: dict[str, frozenset[str]] = {
    "New-TransportRule": RULE_PARAMS - {"Identity"},
    "Set-TransportRule": RULE_PARAMS - {"Priority", "StopRuleProcessing"},
    "Enable-TransportRule": frozenset({"Identity"}),
    "Disable-TransportRule": frozenset({"Identity"}),
    "Remove-TransportRule": frozenset({"Identity"}),
    "Get-TransportRule": frozenset({"Identity", "ResultSize"}),
    "Export-TransportRuleCollection": frozenset(),
    "Set-StrictMode": frozenset({"Version"}),
    "Where-Object": frozenset(),
    "Format-Table": frozenset({"Property"}),
    "Format-List": frozenset({"Property"}),
    "Write-Host": frozenset(),
    "Join-Path": frozenset({"Path", "ChildPath"}),
    "Get-Location": frozenset(),
    "Get-Date": frozenset({"Format"}),
}
assert not (RULE_PARAMS & FORBIDDEN_PARAMS)

SCRIPT_ORDER = (
    "00-backup-rules.ps1",
    "10-create-rule-audit.ps1",
    "20-enforce-rule.ps1",
    "30-update-rule.ps1",
    "40-disable-rule.ps1",
    "41-enable-rule.ps1",
    "50-remove-rule.ps1",
)


class RuleError(ValueError):
    """A generation input was refused. ``code`` is stable; ``message`` never echoes org text."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---- marker ------------------------------------------------------------------------------------


def new_marker() -> str:
    """A fresh per-org marker: SIGNOPSLEGAL + 16 random characters from A-Z and 2-9."""
    return MARKER_PREFIX + "".join(secrets.choice(MARKER_ALPHABET) for _ in range(MARKER_RANDOM_LEN))


def valid_marker(marker: str | None) -> bool:
    return isinstance(marker, str) and MARKER_RE.fullmatch(marker) is not None


def rule_tag(org_id: int) -> str:
    """The fixed tag SignOps writes into the rule's Comments, so the rule can be found even if
    someone renames it. It never changes for an org (not with the notice version or the marker)."""
    if not isinstance(org_id, int) or isinstance(org_id, bool) or org_id < 1:
        raise RuleError("bad_org", "Unknown organization.")
    return f"[signops-rule:org-{org_id}]"


# ---- encoding ----------------------------------------------------------------------------------


def b64(value: str) -> str:
    """UTF-8 then base64, checked against the base64 alphabet before it goes into a script."""
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    if B64_RE.fullmatch(encoded) is None:  # can't happen with the stdlib encoder; checked anyway
        raise RuleError("encoding", "Internal encoding check failed.")
    return encoded


def decode_line(var: str, value: str) -> str:
    if VARNAME_RE.fullmatch(var) is None:
        raise RuleError("encoding", "Internal variable name check failed.")
    return (
        f"${var} = [System.Text.Encoding]::UTF8.GetString("
        f"[System.Convert]::FromBase64String('{b64(value)}'))"
    )


# Values a script may pass to a parameter. Org text only ever appears as one of the decoded
# variables; everything else is a fixed literal.
_CONST_VALUES = frozenset({
    "$RuleName", "$Comments", "$Group", "$Notice", "$ExceptWords", "$RuleId", "$Priority",
    "$ExpiryDate", "$null", "$false", "'Append'", "'Ignore'", "'Low'", "'Audit'", "'Enforce'",
    "'NotInOrganization'", "'InOrganization'", "'Unlimited'", "'3.0'",
})


def _command(cmdlet: str, params: list[tuple[str, str | None]]) -> str:
    """One cmdlet call. Refuses any cmdlet or parameter outside :data:`ALLOWED` and any value
    that isn't one of the fixed values."""
    allowed = ALLOWED.get(cmdlet)
    if allowed is None:
        raise RuleError("not_allowed", f"Cmdlet {cmdlet} is not allowed.")
    parts = [cmdlet]
    for name, value in params:
        if name not in allowed or name in FORBIDDEN_PARAMS:
            raise RuleError("not_allowed", f"Parameter {name} is not allowed on {cmdlet}.")
        if value is None:
            parts.append(f"-{name}")
        else:
            if value not in _CONST_VALUES:
                raise RuleError("not_allowed", f"Value for {name} is not a fixed value.")
            parts.append(f"-{name} {value}")
    return " ".join(parts)


# ---- inputs ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NoticeInput:
    notice_id: int
    version: int
    body_html: str
    apply_external: bool
    apply_internal: bool


@dataclass(frozen=True)
class RuleRequest:
    org_id: int
    marker: str
    notice: NoticeInput
    font_stack: str
    group: str
    priority: int = 0
    expiry: str | None = None  # digits only, yyyyMMddHHmm
    clear_expiry: bool = False
    # During migration from the legacy SIGNOPS-LEGAL marker: signatures rendered before the
    # per-org marker existed still carry it, so the rule skips those messages too.
    legacy_exception: bool = True


def parse_priority(value: object) -> int:
    text = str(value) if isinstance(value, int) and not isinstance(value, bool) else value
    if not isinstance(text, str) or PRIORITY_RE.fullmatch(text) is None:
        raise RuleError("bad_priority", "Priority must be a whole number from 0 to 999.")
    return int(text)


def utc_now() -> datetime:
    """Now in UTC, naive (the expiry digits are UTC and carry no zone)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_expiry(value: str | None, *, now: datetime | None = None) -> str | None:
    """ASCII digits only (yyyyMMddHHmm, UTC), a real date, and in the future. Returns the same
    digits. The script reads them as UTC too (ParseExact with AssumeUniversal)."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or EXPIRY_RE.fullmatch(value) is None:
        raise RuleError("bad_expiry", "Expiry must be 12 digits: yyyyMMddHHmm.")
    try:
        when = datetime.strptime(value, "%Y%m%d%H%M")
    except ValueError:
        raise RuleError("bad_expiry", "Expiry is not a real date and time.") from None
    # strptime alone accepts short fields ("2099111930" parses as 2099-11-19 03:00), so the
    # value must also be exactly what the date prints back as.
    if when.strftime("%Y%m%d%H%M") != value:
        raise RuleError("bad_expiry", "Expiry must be 12 digits: yyyyMMddHHmm.")
    if when <= (now or utc_now()):
        raise RuleError("bad_expiry", "Expiry must be in the future.")
    return value


def clean_group(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuleError("bad_group", "A pilot or all-staff group is required.")
    group = value.strip()
    if len(group) > GROUP_MAX_CHARS:
        raise RuleError("bad_group", f"Group must be at most {GROUP_MAX_CHARS} characters.")
    if any(ord(c) < 32 or ord(c) == 127 for c in group):
        raise RuleError("bad_group", "Group can't contain control characters or line breaks.")
    return group


def valid_font_stack(value: object) -> bool:
    if not isinstance(value, str) or len(value) > FONT_STACK_MAX:
        return False
    return all(FONT_FAMILY_RE.fullmatch(name.strip(" ")) is not None for name in value.split(","))


def safe_font_stack(value: object) -> str:
    """A stored font stack as it may be used: the value if it passes valid_font_stack, otherwise
    the default. Rows written before the check (or directly) can hold anything."""
    return value if valid_font_stack(value) else DEFAULT_FONT_STACK


def except_words(marker: str, legacy: bool) -> list[str]:
    """Words for ExceptIfSubjectOrBodyContainsWords: the per-org marker, plus the legacy marker
    while signatures that still carry it are around. Checked against Exchange's 128 limit."""
    words = [marker, LEGACY_MARKER] if legacy else [marker]
    if len(",".join(words)) > EXCEPT_WORDS_MAX_CHARS:
        raise RuleError("except_too_large", "The exception words are too long for Exchange.")
    return words


def disclaimer_html(
    body_html: str,
    marker: str,
    font_stack: str,
    *,
    max_chars: int = DISCLAIMER_MAX_CHARS,
    forbid_exchange_tokens: bool = True,
) -> str:
    """The notice exactly as a server rule appends it: the sanitized legal HTML in the same styled
    block the signature uses, with the shared hidden dedup-marker table. Refuses (without
    echoing the text) anything the sanitizer rejects and anything over ``max_chars``.

    Exchange Online caps ``ApplyHtmlDisclaimerText`` at 5,000 characters (the default). Google
    Workspace Append footer / Content compliance footers allow about 10,000. Set
    ``forbid_exchange_tokens=False`` for Google so a literal ``%%`` in legal copy is allowed.
    """
    if not valid_marker(marker):
        raise RuleError("bad_marker", "The organization's legal marker isn't set. Generate it first.")
    if not valid_font_stack(font_stack):
        raise RuleError("bad_font_stack", "The organization's font stack can only contain letters, "
                        "digits, spaces, hyphens, quotes around a name and commas (for example: Arial, Helvetica, "
                        "sans-serif). Fix it under Organization first.")
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars < 1:
        raise RuleError("encoding", "Internal size limit check failed.")
    result = sanitize_signature(body_html, max_chars, hard_limit=max_chars)
    if "empty_signature" in result.errors:
        raise RuleError("empty_notice", "The active legal notice is empty.")
    if "signature_too_large" in result.errors:
        raise RuleError("notice_too_large",
                        f"The legal notice is longer than {max_chars} characters.")
    if result.errors:
        raise RuleError("notice_rejected",
                        "The legal notice has content the sanitizer refuses: " + ", ".join(result.errors))
    if forbid_exchange_tokens and "%%" in result.html:
        # Exchange replaces %%Token%% with sender attributes; the notice must stay as written.
        raise RuleError("notice_tokens", "The legal notice can't contain %% (Exchange sender tokens).")
    # Same marker HTML as signatures: outside the visible legal font, layered hide for Outlook.
    html = (
        f'<div style="font-family:{escape(font_stack, quote=True)};font-size:10px;'
        f'line-height:14px;color:#667085;">{result.html}</div>'
        f"{hidden_dedup_marker_html(marker)}"
    )
    if len(html) > max_chars:
        raise RuleError("notice_too_large",
                        f"The legal notice is longer than {max_chars} characters "
                        "once the marker and styling are added.")
    return html


def comments_text(org_id: int, notice: NoticeInput) -> str:
    text = (
        f"Managed by SignOps {rule_tag(org_id)} notice={notice.notice_id} version={notice.version}. "
        "Change it with the SignOps scripts, not by hand."
    )
    if len(text) > COMMENTS_MAX_CHARS:
        raise RuleError("comments_too_large", "Rule comment is too long.")
    return text


def scope_value(notice: NoticeInput) -> str | None:
    """SentToScope from the notice flags. None means no scope condition (internal and external)."""
    if notice.apply_external and notice.apply_internal:
        return None
    if notice.apply_external:
        return "'NotInOrganization'"
    if notice.apply_internal:
        return "'InOrganization'"
    raise RuleError("no_scope", "The legal notice applies to neither external nor internal mail.")


# ---- script pieces -----------------------------------------------------------------------------

_SAFE_TEXT_RE = re.compile(r"[A-Za-z0-9 .,:()\-/+]*")


def _say(text: str) -> str:
    """Write-Host with a constant message. Only plain ASCII letters, digits and simple
    punctuation (no quotes, no $, no backtick) so a constant can't break out of its string."""
    if _SAFE_TEXT_RE.fullmatch(text) is None:
        raise RuleError("encoding", "Internal message check failed.")
    return f"{_command('Write-Host', [])} '{text}'"


def _header(title: str, purpose: list[str], *, params: str = "") -> list[str]:
    lines = [f"# SignOps: {title}", "# Generated by SignOps (slice 3a). Do not edit; generate it again instead."]
    lines += [f"# {p}" for p in purpose]
    lines += [
        "# Run in Exchange Online PowerShell after Connect-ExchangeOnline, as an admin with the",
        "# Transport Rules role. See docs/self-hosted-setup.md (Server-side legal notice).",
    ]
    if params:
        lines.append(params)
    lines += [
        _command("Set-StrictMode", [("Version", "'3.0'")]),
        "$ErrorActionPreference = 'Stop'",
        f"$RuleName = '{RULE_NAME}'",
    ]
    return lines


def _find_rule(org_id: int) -> list[str]:
    """Find the SignOps rule by its exact name or its Comments tag. Never more than one."""
    get_all = _command("Get-TransportRule", [("ResultSize", "'Unlimited'")])
    return [
        decode_line("RuleTag", rule_tag(org_id)),
        f"$matched = @({get_all} | {_command('Where-Object', [])} "
        "{ ($_.Name -eq $RuleName) -or ([string]$_.Comments).Contains($RuleTag) })",
        "if ($matched.Count -gt 1) { throw 'More than one rule matches the SignOps rule name or tag. "
        "Fix this by hand in the Exchange admin center before running a SignOps script.' }",
    ]


def _guid_guard() -> str:
    """Stop unless $RuleId is exactly one GUID. An empty or $null -Identity could reach every rule."""
    return (f"if ($RuleId -cnotmatch '{GUID_PS_PATTERN}') {{ throw 'The rule has no valid Guid. "
            "Nothing was changed.' }")


def _need_rule() -> list[str]:
    return [
        "if ($matched.Count -eq 0) { throw 'The SignOps rule does not exist yet. "
        "Run 10-create-rule-audit.ps1 first.' }",
        "$rule = $matched[0]",
        "$RuleId = [string]$rule.Guid",
        _guid_guard(),
    ]


def _expiry_lines(req: RuleRequest) -> tuple[list[str], list[tuple[str, str | None]]]:
    if req.expiry and req.clear_expiry:
        raise RuleError("bad_expiry", "Choose an expiry date or clear it, not both.")
    if req.expiry:
        digits = parse_expiry(req.expiry, now=datetime.min)  # format re-checked; future checked earlier
        return (
            [f"$ExpiryDate = [datetime]::ParseExact('{digits}', 'yyyyMMddHHmm', "
             "[System.Globalization.CultureInfo]::InvariantCulture, "
             "[System.Globalization.DateTimeStyles]'AssumeUniversal, AdjustToUniversal')"],
            [("ExpiryDate", "$ExpiryDate")],
        )
    if req.clear_expiry:
        return [], [("ExpiryDate", "$null")]
    return [], []


def _content(req: RuleRequest) -> tuple[list[str], list[tuple[str, str | None]], str]:
    """Decode lines and rule parameters shared by create and update."""
    if not valid_marker(req.marker):
        raise RuleError("bad_marker", "The organization's legal marker isn't set. Generate it first.")
    group = clean_group(req.group)
    notice_html = disclaimer_html(req.notice.body_html, req.marker, req.font_stack)
    comments = comments_text(req.org_id, req.notice)
    words = except_words(req.marker, req.legacy_exception)
    total = sum(len(v.encode("utf-8")) for v in (RULE_NAME, comments, group, notice_html, *words))
    if total > RULE_BUDGET_BYTES:
        raise RuleError("rule_too_large", "The rule would be too large for Exchange (8 KB per rule).")
    decodes = [
        decode_line("Notice", notice_html),
        decode_line("Marker", req.marker),
        *([decode_line("LegacyMarker", LEGACY_MARKER)] if req.legacy_exception else []),
        "$ExceptWords = [string[]]@(" + ("$Marker, $LegacyMarker" if req.legacy_exception else "$Marker") + ")",
        decode_line("Group", group),
        decode_line("Comments", comments),
        decode_line("NoticeVersion", str(req.notice.version)),
    ]
    params: list[tuple[str, str | None]] = [
        ("Comments", "$Comments"),
        ("FromMemberOf", "$Group"),
    ]
    scope = scope_value(req.notice)
    if scope is not None:
        params.append(("SentToScope", scope))
    params += [
        ("ApplyHtmlDisclaimerLocation", "'Append'"),
        ("ApplyHtmlDisclaimerText", "$Notice"),
        ("ApplyHtmlDisclaimerFallbackAction", "'Ignore'"),
        ("ExceptIfSubjectOrBodyContainsWords", "$ExceptWords"),
        ("SetAuditSeverity", "'Low'"),
    ]
    return decodes, params, notice_html


def _after_change() -> list[str]:
    return [
        _say("Done. Exchange can take 30 minutes or more to apply a rule change."),
        f"{_command('Get-TransportRule', [('Identity', '$RuleId')])} | "
        f"{_command('Format-List', [('Property', None)])} Name,State,Mode,Priority,ExpiryDate",
    ]


def _rule_list() -> str:
    return (
        _command("Get-TransportRule", [("ResultSize", "'Unlimited'")]) + " | "
        + _command("Format-Table", [("Property", None)]) + " Name,Priority,State,Mode,StopRuleProcessing"
    )


# ---- scripts -----------------------------------------------------------------------------------


def backup_script() -> str:
    lines = _header("back up all mail flow rules (for reference only)", [
        "Exports every mail flow rule in the org to an XML file in the current folder, and lists them.",
        "This is a reference copy to compare before and after. It is NOT a restore path: in Exchange",
        "Online an import replaces every rule in the org. No SignOps script imports rules.",
    ])
    lines += [
        f"$file = {_command('Export-TransportRuleCollection', [])}",
        "$stamp = " + _command("Get-Date", [("Format", None)]) + " 'yyyyMMdd-HHmmss'",
        "$path = " + _command("Join-Path", [("Path", None)]) + " (" + _command("Get-Location", []) + ").Path "
        "-ChildPath ('signops-rules-backup-' + $stamp + '.xml')",
        "[System.IO.File]::WriteAllBytes($path, $file.FileData)",
        _command("Write-Host", []) + " ('Saved all mail flow rules to ' + $path)",
        _rule_list(),
    ]
    return "\n".join(lines) + "\n"


def create_script(req: RuleRequest) -> str:
    priority = parse_priority(req.priority)
    decodes, params, _ = _content(req)
    exp_lines, exp_params = _expiry_lines(req)
    lines = _header("create the legal notice rule in Audit mode", [
        "Creates the SignOps rule in Audit mode: nothing changes on messages; the would-be action",
        "goes to the message tracking log. Refuses to run if the rule already exists.",
        "Before it runs, review your existing rules that change the message body (other disclaimers,",
        "rules that stop processing) and your Purview DLP policies: this rule is placed at the",
        f"priority below ({priority}; 0 is first) and does not stop later rules.",
        "First run: lists the current rules and stops. Run again with -IReviewedExistingRules.",
    ], params="param([switch]$IReviewedExistingRules)")
    lines += _find_rule(req.org_id)
    lines += [
        "if ($matched.Count -ne 0) { throw 'The SignOps rule already exists. "
        "Use 30-update-rule.ps1 to change it; a second rule is never created.' }",
        "if (-not $IReviewedExistingRules) {",
        "  " + _say("Current mail flow rules (review rules that change the body or stop processing):"),
        "  " + _rule_list(),
        "  " + _say("Also review Purview DLP policies. Then run this script again with -IReviewedExistingRules."),
        "  return",
        "}",
        f"$Priority = {priority}",
        "$ruleCount = @(" + _command("Get-TransportRule", [("ResultSize", "'Unlimited'")]) + ").Count",
        "if ($Priority -gt $ruleCount) { throw 'Priority is higher than the number of existing rules. "
        "Generate the scripts again with a lower priority.' }",
    ]
    lines += decodes + exp_lines
    new_params = [("Name", "$RuleName")] + params + [
        ("Priority", "$Priority"),
        ("StopRuleProcessing", "$false"),
        ("Mode", "'Audit'"),
    ] + [p for p in exp_params if p[1] != "$null"]  # a new rule has no expiry to clear
    lines.append("$rule = " + _command("New-TransportRule", new_params))
    lines += [
        "$RuleId = [string]$rule.Guid",
        _guid_guard(),
        _command("Write-Host", []) + " ('Notice version ' + $NoticeVersion)",
    ]
    lines += _after_change()
    return "\n".join(lines) + "\n"


def enforce_script(req: RuleRequest) -> str:
    exp_lines, exp_params = _expiry_lines(req)
    lines = _header("switch the legal notice rule to Enforce", [
        "Switches the SignOps rule from Audit to Enforce: the notice is added to matching messages.",
        "Changes nothing else on the rule (except the expiry, if one was chosen in SignOps).",
    ])
    lines += _find_rule(req.org_id) + _need_rule() + exp_lines
    lines.append(_command("Set-TransportRule", [("Identity", "$RuleId"), ("Mode", "'Enforce'")] + exp_params))
    lines += _after_change()
    return "\n".join(lines) + "\n"


def update_script(req: RuleRequest) -> str:
    decodes, params, _ = _content(req)
    exp_lines, exp_params = _expiry_lines(req)
    lines = _header("update the legal notice rule", [
        "Updates the SignOps rule to the current legal notice, marker, group and expiry.",
        "Keeps its mode and its priority (if IT moved the rule, the move sticks).",
    ])
    lines += _find_rule(req.org_id) + _need_rule()
    if scope_value(req.notice) is None:
        # Set-TransportRule can't be told to drop a scope in a documented way, so refuse rather
        # than leave a scope the notice no longer asks for.
        lines.append(
            "if (-not [string]::IsNullOrEmpty([string]$rule.SentToScope)) { throw 'The rule has a "
            "recipient scope but the notice now covers internal and external mail. Remove the rule "
            "with 50-remove-rule.ps1 and create it again.' }"
        )
    lines += decodes + exp_lines
    lines.append(_command("Set-TransportRule",
                          [("Identity", "$RuleId"), ("Name", "$RuleName")] + params + exp_params))
    lines.append(_command("Write-Host", []) + " ('Notice version ' + $NoticeVersion)")
    lines += _after_change()
    return "\n".join(lines) + "\n"


def _switch_script(cmdlet: str, title: str, purpose: list[str], org_id: int) -> str:
    lines = _header(title, purpose)
    lines += _find_rule(org_id) + _need_rule()
    lines.append(_command(cmdlet, [("Identity", "$RuleId")]))
    if cmdlet == "Remove-TransportRule":
        lines.append(_say("Done. Exchange can take 30 minutes or more to apply a rule change."))
    else:
        lines += _after_change()
    return "\n".join(lines) + "\n"


def disable_script(org_id: int) -> str:
    return _switch_script("Disable-TransportRule", "disable the legal notice rule (kill switch)", [
        "Disables the SignOps rule. It stays in place and can be turned on again with 41-enable-rule.ps1.",
    ], org_id)


def enable_script(org_id: int) -> str:
    return _switch_script("Enable-TransportRule", "enable the legal notice rule", [
        "Enables the SignOps rule again, in the mode it already had.",
    ], org_id)


def remove_script(org_id: int) -> str:
    return _switch_script("Remove-TransportRule", "remove the legal notice rule (full rollback)", [
        "Removes only the SignOps rule. Exchange asks you to confirm.",
    ], org_id)


def generate(req: RuleRequest) -> dict[str, str]:
    """All seven scripts for one request, in run order. Deterministic: the same input always
    gives the same text."""
    if req.expiry:
        parse_expiry(req.expiry)
    scripts = {
        "00-backup-rules.ps1": backup_script(),
        "10-create-rule-audit.ps1": create_script(req),
        "20-enforce-rule.ps1": enforce_script(req),
        "30-update-rule.ps1": update_script(req),
        "40-disable-rule.ps1": disable_script(req.org_id),
        "41-enable-rule.ps1": enable_script(req.org_id),
        "50-remove-rule.ps1": remove_script(req.org_id),
    }
    assert tuple(scripts) == SCRIPT_ORDER
    return scripts
