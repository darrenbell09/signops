"""Slice 3a: the Microsoft 365 legal notice rule scripts (app/server_rule.py) and their endpoints.

The pwsh tests parse every generated script with the real PowerShell parser and run the scripts
against mock Exchange cmdlets. No test talks to Exchange. They skip when pwsh isn't installed.
"""

from __future__ import annotations

import base64
import json
import re
import time
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from app import server_rule as sr
from tests.test_it_signin import idp  # noqa: F401  (fixture)

PWSH = shutil.which("pwsh")
# Loud skip: pytest.ini runs with -rs, so every skipped PowerShell test is listed with this reason
# in the summary. CI (tests.yml) uses the runner's pwsh and sets SIGNOPS_REQUIRE_PWSH=1, and so does
# the local merge gate; tests/conftest.py then fails the whole run if pwsh is missing (it reads the
# variable before test isolation deletes it).
PWSH_SKIP_REASON = ("pwsh (PowerShell 7) is not installed: the PowerShell parser and mock-cmdlet "
                    "tests did NOT run. Install pwsh or see .github/workflows/tests.yml.")
needs_pwsh = pytest.mark.skipif(PWSH is None, reason=PWSH_SKIP_REASON)

MARKER = "SIGNOPSLEGALABCDEFGH23456789"
BODY = "<p>This email is confidential.</p>"
FONT = "Arial, Helvetica, sans-serif"
GROUP = "signops-pilot@example.org"

# Values that break out of a PowerShell string if they were written raw: smart single quotes
# (all four count as ' in PowerShell), plain quotes, subexpressions, backticks, line breaks.
PAYLOADS = [
    "\u2019; Write-Output INJECTED; \u2019",
    "\u2018) ; Write-Output INJECTED #",
    "\u201a$(Write-Output INJECTED)\u201b",
    "'; Write-Output INJECTED; '",
    '"$(Write-Output INJECTED)"',
    "`$env:PATH` ; Write-Output INJECTED",
    "@'\nWrite-Output INJECTED\n'@",
    "x\r\nWrite-Output INJECTED",
    "caf\u00e9 \u00fcber \u4f60\u597d \U0001f600",
]


def notice(**kw):
    base = dict(notice_id=7, version=3, body_html=BODY, apply_external=True, apply_internal=False)
    base.update(kw)
    return sr.NoticeInput(**base)


def req(**kw):
    base = dict(org_id=1, marker=MARKER, notice=notice(), font_stack=FONT, group=GROUP)
    base.update(kw)
    return sr.RuleRequest(**base)


def b64_literals(script: str) -> list[str]:
    return re.findall(r"FromBase64String\('([^']*)'\)", script)


def decoded_vars(script: str) -> dict[str, str]:
    out = {}
    for var, lit in re.findall(r"^\s*\$(\w+) = \[System\.Text\.Encoding\]::UTF8\.GetString\("
                               r"\[System\.Convert\]::FromBase64String\('([^']*)'\)\)$", script, re.M):
        out[var] = base64.b64decode(lit, validate=True).decode("utf-8")
    return out


def _pwsh(code: str, tmp_path: Path, name: str = "run.ps1") -> subprocess.CompletedProcess:
    path = tmp_path / name
    path.write_text(code, encoding="utf-8")
    return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(path)],
                          capture_output=True, text=True, timeout=120)


# ---- input checks ------------------------------------------------------------------------------


def test_marker_generation_and_regex():
    for _ in range(200):
        m = sr.new_marker()
        assert re.fullmatch(r"SIGNOPSLEGAL[A-Z2-9]{16}", m) and sr.valid_marker(m)
    assert len({sr.new_marker() for _ in range(50)}) == 50
    for bad in [None, "", "SIGNOPS-LEGAL", sr.LEGACY_MARKER, "SIGNOPSLEGAL" + "A" * 15,
                "SIGNOPSLEGAL" + "A" * 17, "SIGNOPSLEGAL" + "a" * 16, "SIGNOPSLEGAL" + "0" * 16,
                "SIGNOPSLEGAL" + "1" * 16, MARKER + "\n", " " + MARKER, "XSIGNOPSLEGAL" + "A" * 16,
                "SIGNOPS-LEGAL" + "A" * 16, "SIGNOPSLEGAL-" + "A" * 16, "SIGNOPSLEGAL" + "A" * 15 + "_"]:
        assert not sr.valid_marker(bad), bad


@pytest.mark.parametrize("bad", [None, "", "SIGNOPS-LEGAL", MARKER.lower(), MARKER + "\n", MARKER + "'"])
def test_bad_or_legacy_marker_refused(bad):
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(marker=bad))
    assert e.value.code == "bad_marker"


def test_b64_refuses_an_encoder_result_outside_the_alphabet(monkeypatch):
    monkeypatch.setattr(sr.base64, "b64encode", lambda raw: b"QUJD'; Write-Output X; '\n")
    with pytest.raises(sr.RuleError):
        sr.b64("ABC")
    monkeypatch.setattr(sr.base64, "b64encode", lambda raw: b"QUJD\n")
    with pytest.raises(sr.RuleError):
        sr.b64("ABC")


def test_b64_is_checked_with_fullmatch():
    assert sr.B64_RE.fullmatch(sr.b64("a\u2019b"))
    assert sr.B64_RE.fullmatch("abc=\n") is None  # re.match/$ would accept the trailing newline
    assert sr.B64_RE.fullmatch("ab'c") is None


@pytest.mark.parametrize("value,code", [
    ("2026-11-01", "bad_expiry"), ("2026/11/01 10:00", "bad_expiry"), ("20261301T000", "bad_expiry"),
    ("202602301200", "bad_expiry"), ("200001010000", "bad_expiry"), ("2099010100001", "bad_expiry"),
    ("１２３４５６７８９０１２", "bad_expiry"),  # fullwidth digits match \d but are not ASCII
    ("20991119123\uff10", "bad_expiry"),  # one fullwidth 0: strptime would accept it
    ("2099111912\u0663\u0660", "bad_expiry"),  # Arabic-Indic 3 and 0
    ("\u0662\u0660\u0669\u0669\u0661\u0661\u0661\u0669\u0661\u0662\u0663\u0660", "bad_expiry"),
    ("2099111930", "bad_expiry"),  # 10 digits: strptime alone reads it as 2099-11-19 03:00
    ("20991119 930", "bad_expiry"),
])
def test_expiry_digits_only(value, code):
    with pytest.raises(sr.RuleError) as e:
        sr.parse_expiry(value)
    assert e.value.code == code


def test_expiry_regex_is_ascii_and_12_digits():
    assert sr.EXPIRY_RE.fullmatch("209911191230")
    for bad in ["2099111930", "20991119123\uff10", "2099111912\u0663\u0660", "\uff12" * 12,
                "\u0662" * 12, "2099111912301", "20991119123"]:
        assert sr.EXPIRY_RE.fullmatch(bad) is None, bad
    # strptime alone would let these through; the round-trip check stops them even when the
    # regex is bypassed.
    assert datetime.strptime("2099111930", "%Y%m%d%H%M") == datetime(2099, 11, 19, 3, 0)
    assert datetime.strptime("20991119123\uff10", "%Y%m%d%H%M") == datetime(2099, 11, 19, 12, 30)


def test_expiry_round_trip_check_without_regex(monkeypatch):
    monkeypatch.setattr(sr, "EXPIRY_RE", re.compile(r".{10,12}"))
    for bad in ["2099111930", "209911193"]:
        with pytest.raises(sr.RuleError) as e:
            sr.parse_expiry(bad)
        assert e.value.code == "bad_expiry", bad


def test_expiry_regex_must_match_the_whole_value():
    # With match() instead of fullmatch() these still fail later (strptime), but with the
    # wrong message; the regex is what must refuse them, as "12 digits".
    for bad in ["2099111912300", "209911191230x", "209911191230\n", "2099111912301234"]:
        with pytest.raises(sr.RuleError) as e:
            sr.parse_expiry(bad)
        assert e.value.code == "bad_expiry" and "12 digits" in e.value.message, bad


def test_expiry_is_utc():
    now = datetime(2099, 1, 1, 12, 0)
    assert sr.parse_expiry("209901011201", now=now) == "209901011201"
    with pytest.raises(sr.RuleError):
        sr.parse_expiry("209901011200", now=now)
    # The default clock is UTC (naive), not the server's local time.
    from datetime import timezone
    utc = datetime.now(timezone.utc).replace(tzinfo=None)
    assert abs((sr.utc_now() - utc).total_seconds()) < 5


def test_priority_checks():
    assert sr.parse_priority(0) == 0 and sr.parse_priority("12") == 12
    assert sr.PRIORITY_RE.fullmatch("\uff11") is None and sr.PRIORITY_RE.fullmatch("\u0661") is None
    for bad in [-1, 1000, "1e2", " 1", True, None, 1.5, "\uff11", "\u0661\u0662", "1\uff10", "\u0967"]:
        with pytest.raises(sr.RuleError):
            sr.parse_priority(bad)


@pytest.mark.parametrize("group", ["", "  ", "a\nb", "a\x00b", "a\x1fb", "a\x7fb", "x" * 257, None])
def test_group_checks(group):
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(group=group))
    assert e.value.code == "bad_group"


def test_oversize_notice_refused_without_echo():
    secret = "UNIQUE-NOTICE-TEXT-91c2"
    big = f"<p>{secret}" + "x" * 5000 + "</p>"
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(notice=notice(body_html=big)))
    assert e.value.code == "notice_too_large"
    assert secret not in str(e.value) and secret not in e.value.message
    # Fits alone but not once the wrapper and marker are added: still refused.
    near = "<p>" + "y" * 4990 + "</p>"
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(notice=notice(body_html=near)))
    assert e.value.code == "notice_too_large"


def test_exchange_tokens_and_empty_notice_refused():
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(notice=notice(body_html="<p>Hi %%DisplayName%%</p>")))
    assert e.value.code == "notice_tokens"
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(notice=notice(body_html="   ")))
    assert e.value.code == "empty_notice"


def test_no_scope_refused():
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(notice=notice(apply_external=False, apply_internal=False)))
    assert e.value.code == "no_scope"


def test_expiry_and_clear_together_refused():
    with pytest.raises(sr.RuleError):
        sr.generate(req(expiry="209901010000", clear_expiry=True))


# ---- what the scripts contain ------------------------------------------------------------------


def test_seven_scripts_in_order_and_deterministic():
    a, b = sr.generate(req()), sr.generate(req())
    assert list(a) == list(sr.SCRIPT_ORDER) and a == b


def test_marker_in_notice_and_exception():
    s = sr.generate(req())
    v = decoded_vars(s["10-create-rule-audit.ps1"])
    assert v["Marker"] == MARKER
    from app.render import hidden_dedup_marker_html

    assert v["Notice"].endswith(hidden_dedup_marker_html(MARKER))
    assert f"</div>{hidden_dedup_marker_html(MARKER)}" in v["Notice"]
    assert "font-size:0" in v["Notice"] and "mso-hide:all" in v["Notice"]
    assert f">{MARKER}</span>" not in v["Notice"]  # old inline display:none span is gone
    create = s["10-create-rule-audit.ps1"]
    assert "-ExceptIfSubjectOrBodyContainsWords $ExceptWords" in create
    assert "$ExceptWords = [string[]]@($Marker, $LegacyMarker)" in create
    assert v["LegacyMarker"] == sr.LEGACY_MARKER
    assert "-ApplyHtmlDisclaimerText $Notice" in create
    assert MARKER not in "".join(s.values())  # only ever base64


def test_comments_tag_and_fixed_name():
    s = sr.generate(req(org_id=42))
    v = decoded_vars(s["30-update-rule.ps1"])
    assert v["RuleTag"] == "[signops-rule:org-42]" and v["RuleTag"] in v["Comments"]
    assert "notice=7 version=3" in v["Comments"] and len(v["Comments"]) <= 1024
    assert f"$RuleName = '{sr.RULE_NAME}'" in s["30-update-rule.ps1"]  # a module constant
    assert re.fullmatch(r"[A-Za-z ]{1,64}", sr.RULE_NAME)  # Exchange: Name is at most 64 characters


@pytest.mark.parametrize("field", ["group", "body"])
@pytest.mark.parametrize("payload", PAYLOADS)
def test_injection_payload_round_trips_and_never_appears_raw(field, payload):
    if field == "group":
        if any(ord(c) < 32 for c in payload):
            with pytest.raises(sr.RuleError):
                sr.generate(req(group=payload))
            return
        r = req(group=payload)
    else:
        r = req(notice=notice(body_html=f"<p>{payload}</p>"))
    scripts = sr.generate(r)
    benign = sr.generate(req(group="benign-group") if field == "group"
                         else req(notice=notice(body_html="<p>benign</p>")))
    for name, text in scripts.items():
        # The only difference from a benign run is inside base64 literals.
        norm = re.sub(r"FromBase64String\('[^']*'\)", "B64", text)
        assert norm == re.sub(r"FromBase64String\('[^']*'\)", "B64", benign[name]), name
        for lit in b64_literals(text):
            assert sr.B64_RE.fullmatch(lit)
        for ch in "\u2018\u2019\u201a\u201b\u201c\u201d`":
            assert ch not in text
        assert "INJECTED" not in text
    v = decoded_vars(scripts["30-update-rule.ps1"])
    if field == "group":
        assert v["Group"] == payload.strip()
    else:
        assert v["Notice"] == sr.disclaimer_html(f"<p>{payload}</p>", MARKER, FONT)
        if "INJECTED" in payload:
            assert "INJECTED" in v["Notice"]  # the text survived, as data


def _params_by_cmd(script: str) -> dict[str, list[list[str]]]:
    out: dict[str, list[list[str]]] = {}
    for line in script.splitlines():
        for cmd in sr.ALLOWED:
            for m in re.finditer(re.escape(cmd) + r"((?:\s+-\w+(?:\s+(?:\$\w+|'[^']*'|\$false|\$null|\d+))?)*)", line):
                out.setdefault(cmd, []).append(re.findall(r"\s-(\w+)", m.group(1)))
    return out


SCOPES = {
    "external": dict(apply_external=True, apply_internal=False),
    "internal": dict(apply_external=False, apply_internal=True),
    "both": dict(apply_external=True, apply_internal=True),
}


@pytest.mark.parametrize("scope", list(SCOPES))
@pytest.mark.parametrize("expiry,clear", [(None, False), ("209901010930", False), (None, True)])
def test_allowlist_across_combinations(scope, expiry, clear):
    s = sr.generate(req(notice=notice(**SCOPES[scope]), expiry=expiry, clear_expiry=clear, priority=2))
    text = "".join(s.values())
    for bad in sr.FORBIDDEN_PARAMS:
        assert f"-{bad}" not in text
    create, enforce, update = (s["10-create-rule-audit.ps1"], s["20-enforce-rule.ps1"], s["30-update-rule.ps1"])
    new = _params_by_cmd(create)["New-TransportRule"]
    assert len(new) == 1
    assert set(new[0]) <= sr.ALLOWED["New-TransportRule"]
    assert "-Priority $Priority -StopRuleProcessing $false -Mode 'Audit'" in create
    assert "$Priority = 2" in create
    for script in (enforce, update):
        for params in _params_by_cmd(script).get("Set-TransportRule", []):
            assert set(params) <= sr.ALLOWED["Set-TransportRule"]
            assert "Priority" not in params and "StopRuleProcessing" not in params
    assert "-Mode 'Enforce'" in enforce and "-Mode" not in update
    for script in (create, update):
        assert "-SetAuditSeverity 'Low'" in script
    assert ("-SentToScope 'NotInOrganization'" in create) == (scope == "external")
    assert ("-SentToScope 'InOrganization'" in create) == (scope == "internal")
    if scope == "both":
        assert "-SentToScope" not in text
    if expiry:
        line = ("$ExpiryDate = [datetime]::ParseExact('209901010930', 'yyyyMMddHHmm', "
                "[System.Globalization.CultureInfo]::InvariantCulture, "
                "[System.Globalization.DateTimeStyles]'AssumeUniversal, AdjustToUniversal')")
        for script in (create, enforce, update):
            assert line in script and "-ExpiryDate $ExpiryDate" in script
    if clear:
        assert "-ExpiryDate $null" in enforce and "-ExpiryDate $null" in update
        assert "-ExpiryDate" not in create
    if not expiry and not clear:
        assert "-ExpiryDate" not in text and "$ExpiryDate" not in text
    assert not re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}", text)  # no bare dates


def test_forbidden_param_and_cmdlet_refused_by_command_builder():
    with pytest.raises(sr.RuleError):
        sr._command("New-TransportRule", [("BlindCopyTo", "$Group")])
    with pytest.raises(sr.RuleError):
        sr._command("Set-TransportRule", [("Priority", "$Priority")])
    with pytest.raises(sr.RuleError):
        sr._command("Invoke-Expression", [])
    with pytest.raises(sr.RuleError):
        sr._command("New-TransportRule", [("Name", "'raw text'")])  # values are constants only


def test_switch_scripts_only_take_identity():
    s = sr.generate(req())
    for name, cmd in [("40-disable-rule.ps1", "Disable-TransportRule"), ("41-enable-rule.ps1", "Enable-TransportRule"),
                      ("50-remove-rule.ps1", "Remove-TransportRule")]:
        assert _params_by_cmd(s[name])[cmd] == [["Identity"]]
        assert "-Confirm" not in s[name]  # Remove keeps Exchange's confirmation prompt
        assert "-Mode" not in s[name]  # Enable keeps the mode the rule had


def test_rule_fits_budget():
    # Marker markup is larger than the old display:none span; stay under the 5,000-char disclaimer.
    s = sr.generate(req(notice=notice(body_html="<p>" + "z" * 4200 + "</p>")))
    assert s


# ---- PowerShell: the real parser and mock runs -------------------------------------------------

AST_DUMP = r"""
$ErrorActionPreference = 'Stop'
$result = @()
foreach ($p in (Get-Content -LiteralPath $args[0])) {
  $tokens = $null; $errors = $null
  $ast = [System.Management.Automation.Language.Parser]::ParseInput([System.IO.File]::ReadAllText($p), [ref]$tokens, [ref]$errors)
  $cmds = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true) | ForEach-Object {
    @{ name = $_.GetCommandName(); params = @($_.CommandElements | Where-Object { $_ -is [System.Management.Automation.Language.CommandParameterAst] } | ForEach-Object { $_.ParameterName }) }
  })
  $pipes = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.PipelineAst] }, $true) | ForEach-Object {
    ,@($_.PipelineElements | ForEach-Object { if ($_ -is [System.Management.Automation.Language.CommandAst]) { $_.GetCommandName() } else { '' } })
  })
  $result += @{ path = $p; errors = @($errors | ForEach-Object { $_.Message }); commands = $cmds; pipelines = $pipes }
}
$result | ConvertTo-Json -Depth 8 -Compress
"""


def _ast(tmp_path, scripts: dict[str, str]):
    paths = []
    for name, text in scripts.items():
        p = tmp_path / name
        p.write_text(text, encoding="utf-8")
        paths.append(str(p))
    (tmp_path / "list.txt").write_text("\n".join(paths), encoding="utf-8")
    (tmp_path / "ast.ps1").write_text(AST_DUMP, encoding="utf-8")
    out = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(tmp_path / "ast.ps1"),
                          str(tmp_path / "list.txt")], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout)
    return data if isinstance(data, list) else [data]


@needs_pwsh
@pytest.mark.parametrize("scope", list(SCOPES))
def test_pwsh_parses_and_uses_only_allowed_commands(tmp_path, scope):
    scripts = sr.generate(req(notice=notice(body_html=f"<p>{PAYLOADS[0]}</p>", **SCOPES[scope]),
                              group=PAYLOADS[1], expiry="209901010930"))
    scripts.update({f"clear-{k}": v for k, v in sr.generate(req(clear_expiry=True)).items()})
    for entry in _ast(tmp_path, scripts):
        assert entry["errors"] == [], entry["path"]
        for c in entry["commands"]:
            assert c["name"] in sr.ALLOWED, (entry["path"], c["name"])
            assert set(c["params"]) <= sr.ALLOWED[c["name"]], (entry["path"], c)
            assert c["name"] not in {"Import-TransportRuleCollection", "Invoke-Expression", "iex"}
        for pipe in entry["pipelines"]:
            pipe = [x for x in (pipe if isinstance(pipe, list) else [pipe])]
            if "Get-TransportRule" in pipe:
                assert not ({"Set-TransportRule", "Remove-TransportRule", "Disable-TransportRule",
                             "Enable-TransportRule"} & set(pipe)), (entry["path"], pipe)


@needs_pwsh
def test_doubling_quotes_alone_is_unsafe(tmp_path):
    """Regression: the naive escape (double every ASCII ') still lets U+2019 end the string."""
    payload = "\u2019; Write-Output INJECTED; \u2019"
    naive = "'" + payload.replace("'", "''") + "'"
    out = _pwsh(f"$v = {naive}\n", tmp_path, "naive.ps1")
    assert "INJECTED" in out.stdout
    safe = sr.decode_line("V", payload) + "\nWrite-Output ([System.Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($V)))\n"
    out = _pwsh(safe, tmp_path, "safe.ps1")
    assert out.returncode == 0, out.stderr
    assert "INJECTED" not in out.stdout.replace(base64.b64encode(payload.encode()).decode(), "")
    assert base64.b64decode(out.stdout.strip()).decode() == payload


@needs_pwsh
def test_decode_lines_round_trip_in_pwsh(tmp_path):
    lines = [sr.decode_line(f"V{i}", p) for i, p in enumerate(PAYLOADS)]
    lines += [f"Write-Output ([System.Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($V{i})))"
              for i in range(len(PAYLOADS))]
    out = _pwsh("\n".join(lines) + "\n", tmp_path)
    assert out.returncode == 0, out.stderr
    got = [base64.b64decode(x).decode() for x in out.stdout.split()]
    assert got == PAYLOADS


def _mock(rules: list[dict]) -> str:
    """Mock Exchange cmdlets that accept only the allowlisted parameters and record each call."""
    parts = ["$global:Calls = [System.Collections.ArrayList]::new()",
             "$global:Rules = [System.Collections.ArrayList]::new()"]
    for r in rules:
        props = "; ".join(f"{k} = {_ps_const(v)}" for k, v in r.items())
        parts.append(f"[void]$global:Rules.Add([pscustomobject]@{{ {props} }})")
    for cmd, params in sr.ALLOWED.items():
        if "TransportRule" not in cmd:
            continue
        plist = ", ".join(f"${p}" for p in sorted(params))
        body = [f"param({plist})", f"$rec = @{{ cmd = '{cmd}' }}",
                "foreach ($k in $PSBoundParameters.Keys) { $v = $PSBoundParameters[$k];"
                " if ($v -is [datetime]) { $v = 'DT:' + $v.ToString('yyyy-MM-dd HH:mm', [System.Globalization.CultureInfo]::InvariantCulture) + ' ' + $v.Kind }"
                " elseif ($v -is [string]) { $v = 'B64:' + [System.Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($v)) }"
                " $rec[$k] = $v }",
                "[void]$global:Calls.Add($rec)"]
        if cmd == "Get-TransportRule":
            body.append("if ($PSBoundParameters.ContainsKey('Identity')) { $global:Rules | Where-Object { [string]$_.Guid -eq $Identity } } else { $global:Rules }")
        elif cmd == "New-TransportRule":
            body.append("[pscustomobject]@{ Name = $Name; Guid = '11111111-2222-3333-4444-555555555555'; Comments = $Comments; SentToScope = $SentToScope }")
        elif cmd == "Export-TransportRuleCollection":
            body.append("[pscustomobject]@{ FileData = [byte[]](60, 120, 47, 62) }")
        parts.append(f"function global:{cmd} {{ {'; '.join(body)} }}")
    return "\n".join(parts)


def _ps_const(v) -> str:
    if v is None:
        return "$null"
    return "[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('" + base64.b64encode(str(v).encode()).decode() + "'))"


RUNNER = r"""
{mock}
$err = $null
try {{ & '{script}' {args} | Out-Null }} catch {{ $err = $_.Exception.Message }}
@{{ error = $err; calls = @($global:Calls) }} | ConvertTo-Json -Depth 6 -Compress
"""


def _run(tmp_path, script_text: str, rules: list[dict], args: str = "") -> dict:
    script = tmp_path / "s.ps1"
    script.write_text(script_text, encoding="utf-8")
    runner = RUNNER.format(mock=_mock(rules), script=str(script), args=args)
    out = _pwsh(runner, tmp_path, "runner.ps1")
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    data["changes"] = [c for c in data["calls"] if c["cmd"] not in {"Get-TransportRule", "Export-TransportRuleCollection"}]
    return data


def _s(v):
    return base64.b64decode(v[4:]).decode() if isinstance(v, str) and v.startswith("B64:") else v


GUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
TAG = "[signops-rule:org-1]"
OTHER = {"Name": "Other disclaimer", "Guid": "99999999-8888-7777-6666-555555555555", "Comments": "", "SentToScope": None}
OURS = {"Name": sr.RULE_NAME, "Guid": GUID, "Comments": f"Managed by SignOps {TAG}", "SentToScope": "NotInOrganization"}
RENAMED = dict(OURS, Name="Legal footer (renamed by IT)")


@needs_pwsh
def test_mock_create_review_gate_then_creates_once(tmp_path):
    s = sr.generate(req(group=PAYLOADS[0], expiry="209901010930"))["10-create-rule-audit.ps1"]
    first = _run(tmp_path, s, [OTHER])
    assert first["error"] is None and first["changes"] == []  # lists rules, changes nothing
    second = _run(tmp_path, s, [OTHER], "-IReviewedExistingRules")
    assert second["error"] is None
    (new,) = second["changes"]
    assert new["cmd"] == "New-TransportRule"
    assert _s(new["Name"]) == sr.RULE_NAME and _s(new["FromMemberOf"]) == PAYLOADS[0].strip()
    assert _s(new["ApplyHtmlDisclaimerText"]) == sr.disclaimer_html(BODY, MARKER, FONT)
    assert new["ExceptIfSubjectOrBodyContainsWords"] == [MARKER, sr.LEGACY_MARKER]
    assert _s(new["Mode"]) == "Audit" and _s(new["SetAuditSeverity"]) == "Low"
    assert new["Priority"] == 0 and new["StopRuleProcessing"] is False
    assert new["ExpiryDate"] == "DT:2099-01-01 09:30 Utc"  # UTC, whatever the machine's zone
    assert TAG in _s(new["Comments"])


@needs_pwsh
@pytest.mark.parametrize("existing", [OURS, RENAMED, dict(OURS, Comments="")])
def test_mock_create_refuses_when_rule_exists(tmp_path, existing):
    s = sr.generate(req())["10-create-rule-audit.ps1"]
    out = _run(tmp_path, s, [OTHER, existing], "-IReviewedExistingRules")
    assert out["error"] and "already exists" in out["error"] and out["changes"] == []


@needs_pwsh
def test_mock_create_refuses_priority_past_rule_count(tmp_path):
    s = sr.generate(req(priority=5))["10-create-rule-audit.ps1"]
    out = _run(tmp_path, s, [OTHER], "-IReviewedExistingRules")
    assert out["error"] and "Priority" in out["error"] and out["changes"] == []


@needs_pwsh
@pytest.mark.parametrize("name,cmd", [("20-enforce-rule.ps1", "Set-TransportRule"), ("30-update-rule.ps1", "Set-TransportRule"),
                                      ("40-disable-rule.ps1", "Disable-TransportRule"), ("41-enable-rule.ps1", "Enable-TransportRule"),
                                      ("50-remove-rule.ps1", "Remove-TransportRule")])
def test_mock_change_scripts_find_the_rule_by_tag_and_act_by_guid(tmp_path, name, cmd):
    s = sr.generate(req())[name]
    out = _run(tmp_path, s, [OTHER, RENAMED])
    assert out["error"] is None, out["error"]
    (call,) = out["changes"]
    assert call["cmd"] == cmd and _s(call["Identity"]) == GUID
    if name == "30-update-rule.ps1":
        assert _s(call["Name"]) == sr.RULE_NAME  # renaming by hand is undone
        assert "Mode" not in call and "Priority" not in call
    if name == "20-enforce-rule.ps1":
        assert _s(call["Mode"]) == "Enforce"
    # no rule: refuse; two matches: refuse; never touch the other rule
    none = _run(tmp_path, s, [OTHER])
    assert "does not exist" in (none["error"] or "") and none["changes"] == []
    two = _run(tmp_path, s, [OURS | {"Guid": "12121212-1212-1212-1212-121212121212"}, RENAMED])
    assert "More than one" in (two["error"] or "") and two["changes"] == []


@needs_pwsh
def test_mock_update_refuses_to_leave_a_stale_scope(tmp_path):
    s = sr.generate(req(notice=notice(apply_internal=True)))["30-update-rule.ps1"]
    out = _run(tmp_path, s, [OURS])
    assert out["error"] and out["changes"] == []
    ok = _run(tmp_path, s, [dict(OURS, SentToScope=None)])
    assert ok["error"] is None and "SentToScope" not in ok["changes"][0]


@needs_pwsh
def test_mock_backup_exports(tmp_path, monkeypatch):
    s = sr.generate(req())["00-backup-rules.ps1"]
    script = tmp_path / "b.ps1"
    script.write_text(s, encoding="utf-8")
    runner = _mock([OTHER]) + f"\nSet-Location -LiteralPath '{tmp_path}'\n& '{script}' | Out-Null\n"
    out = _pwsh(runner, tmp_path, "brun.ps1")
    assert out.returncode == 0, out.stderr
    backups = list(tmp_path.glob("signops-rules-backup-*.xml"))
    assert len(backups) == 1 and backups[0].read_bytes() == b"<x/>"


# ---- endpoints ---------------------------------------------------------------------------------


@pytest.fixture()
def on(env, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("SERVER_RULE_ENABLED", "true")
    get_settings.cache_clear()
    yield env
    get_settings.cache_clear()


def _auth():
    from tests.rules_fixtures import AUTH

    return AUTH


def _audits(action):
    from tests.test_it_signin import audits

    return audits(action)


def test_flag_off_is_404(env):
    for method, path in [("get", "/api/server-rule/status"), ("post", "/api/server-rule/marker"),
                         ("post", "/api/server-rule/scripts"), ("get", "/api/server-rule/google"),
                         ("get", "/api/server-rule/google/bundle")]:
        r = getattr(env, method)(path, headers=_auth(), **({} if method == "get" else {"json": {}}))
        assert r.status_code == 404, path


def test_needs_admin(client, monkeypatch):
    from app.config import get_settings
    from tests.session_fixtures import configure_sso

    configure_sso(monkeypatch)
    monkeypatch.setenv("SERVER_RULE_ENABLED", "true")
    get_settings.cache_clear()
    assert client.get("/api/server-rule/status").status_code in (401, 403)
    assert client.post("/api/server-rule/marker", json={}).status_code in (401, 403)
    assert client.post("/api/server-rule/scripts", json={"group": GROUP}).status_code in (401, 403)
    assert client.get("/api/server-rule/google").status_code in (401, 403)
    assert client.get("/api/server-rule/google/bundle").status_code in (401, 403)


def test_marker_then_scripts_flow(on):
    st = on.get("/api/server-rule/status", headers=_auth()).json()
    assert st["marker"]["state"] == "missing" and st["preview_html"] is None
    assert st["scripts"] == list(sr.SCRIPT_ORDER) and st["notice"]
    r = on.post("/api/server-rule/scripts", json={"group": GROUP}, headers=_auth())
    assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_marker"
    r = on.post("/api/server-rule/marker", json={}, headers=_auth())
    assert r.status_code == 200 and r.json()["action"] == "generated"
    hint = r.json()["hint"]
    assert on.post("/api/server-rule/marker", json={}, headers=_auth()).status_code == 409
    from tests.rules_fixtures import session
    from app import models

    db = session()
    marker = db.query(models.Organization).first().legal_marker
    db.close()
    assert sr.valid_marker(marker) and hint.endswith(marker[-4:])
    st = on.get("/api/server-rule/status", headers=_auth()).json()
    assert marker not in json.dumps(st["marker"]) and st["preview_html"].count(marker) == 1
    r = on.post("/api/server-rule/scripts", json={"group": GROUP, "priority": 1, "expiry": "209901010930"}, headers=_auth())
    assert r.status_code == 200, r.text
    files = r.json()["files"]
    assert [f["name"] for f in files] == list(sr.SCRIPT_ORDER)
    assert decoded_vars(files[1]["content"])["Marker"] == marker
    r = on.post("/api/server-rule/marker", json={"rotate": True}, headers=_auth())
    assert r.status_code == 200 and r.json()["action"] == "rotated"
    for action in ("server_rule_marker", "server_rule_scripts"):
        rows = _audits(action)
        assert rows
        for _, _, detail in rows:
            assert marker not in detail and GROUP not in detail and "confidential" not in detail


@pytest.mark.parametrize("payload,code", [
    ({"group": ""}, "bad_group"), ({"group": "a\nb"}, "bad_group"), ({"group": GROUP, "expiry": "2026-11-01"}, "bad_expiry"),
])
def test_scripts_input_errors(on, payload, code):
    on.post("/api/server-rule/marker", json={}, headers=_auth())
    r = on.post("/api/server-rule/scripts", json=payload, headers=_auth())
    assert r.status_code == 400 and r.json()["detail"]["code"] == code


def test_scripts_schema_limits(on):
    for bad in [{"group": GROUP, "priority": -1}, {"group": GROUP, "priority": "1"}, {"group": "x" * 300},
                {"group": GROUP, "expiry": "2099010100001"}]:
        assert on.post("/api/server-rule/scripts", json=bad, headers=_auth()).status_code == 422


def test_viewer_is_refused_and_csrf_required(client, monkeypatch, idp):
    from tests import test_it_signin as t

    t.configure(monkeypatch, SERVER_RULE_ENABLED="true")
    client.base_url = "https://testserver"
    t.add_user("viewer@contoso.example", "viewer")
    assert t.sign_in(client, idp, preferred_username="viewer@contoso.example", oid="oid-v").status_code == 303
    assert t.me(client).json()["role"] == "viewer"
    assert client.get("/api/server-rule/status").status_code == 403
    client.cookies.clear()
    assert t.sign_in(client, idp).status_code == 303  # the IT admin
    assert client.get("/api/server-rule/status").status_code == 200
    r = client.post("/api/server-rule/marker", json={})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "csrf"
    assert client.post("/api/server-rule/marker", json={}, headers=t.csrf(client)).status_code == 200


# ---- render path and migration -----------------------------------------------------------------


def test_render_uses_org_marker_with_legacy_fallback(env):
    from app import models, services
    from tests.rules_fixtures import seed_world, session

    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    db = session()
    org = db.get(models.Organization, w["org_id"])
    emp = db.get(models.Employee, w["ids"]["g0@acme.example"])
    html = services.render_employee(db, org, emp, deploy=False)["html"]
    assert "SIGNOPS-LEGAL</td>" in html  # legacy marker until IT generates one
    org.legal_marker = MARKER
    db.commit()
    html = services.render_employee(db, org, emp, deploy=False)["html"]
    assert f">{MARKER}</td>" in html and "SIGNOPS-LEGAL<" not in html
    org.legal_marker = "SIGNOPS-LEGAL"  # an invalid stored value never wins
    db.commit()
    assert "SIGNOPS-LEGAL</td>" in services.render_employee(db, org, emp, deploy=False)["html"]
    db.close()


def test_migration_adds_legal_marker_column(tmp_path):
    import sqlite3

    from sqlalchemy import create_engine

    import app.db as dbmod
    from app import models  # noqa: F401  (registers the tables)

    path = tmp_path / "old.db"
    eng = create_engine(f"sqlite:///{path}")
    dbmod.Base.metadata.create_all(eng)
    with sqlite3.connect(path) as c:
        c.execute("ALTER TABLE organizations DROP COLUMN legal_marker")
    dbmod.migrate(eng)
    with sqlite3.connect(path) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(organizations)")}
    assert "legal_marker" in cols
    eng.dispose()


def test_no_new_scopes():
    from app import sso
    from app.providers import deploy_gmail, directory_google, directory_m365

    assert sso.SCOPES == {"entra": "openid profile", "google": "openid email profile"}
    assert deploy_gmail.SCOPES == ["https://www.googleapis.com/auth/gmail.settings.basic"]
    assert all(s.endswith(".readonly") for s in directory_google.SCOPES)
    assert directory_m365.GRAPH_SCOPE == "https://graph.microsoft.com/.default"
    src = Path(sr.__file__).read_text()
    assert "graph.microsoft.com" not in src and "googleapis" not in src and "import requests" not in src
    assert "httpx" not in src


# ---- follow-ups 9 (Devin's #44 review) ---------------------------------------------------------


@pytest.mark.parametrize("var", ["a b", "1a", "a-b", "$a", "a\n", "", "a_b", "\u00e9", "A\u0661"])
def test_decode_line_refuses_bad_variable_names(var):
    with pytest.raises(sr.RuleError):
        sr.decode_line(var, "x")
    assert sr.decode_line("Ab1", "x").startswith("$Ab1 = ")


@pytest.mark.parametrize("text", ["it's", 'say "x"', "$env:PATH", "a`b", "a;b", "a\nb", "a\u2019b",
                                  "a\u2018b", "a@b", "a{b}", "a|b", "a&b", "a#b"])
def test_say_refuses_unsafe_text(text):
    with pytest.raises(sr.RuleError):
        sr._say(text)
    assert sr._say("Done. Run 20-enforce-rule.ps1 (after review): 1/2 +ok").endswith("'Done. Run 20-enforce-rule.ps1 (after review): 1/2 +ok'")


@pytest.mark.parametrize("font", ["Arial, Helvetica, sans-serif", "'Segoe UI', Arial", '"Segoe UI", sans-serif',
                                  "Arial", "Noto Sans-Serif , Arial"])
def test_font_stack_allowed(font):
    assert sr.valid_font_stack(font)
    assert sr.generate(req(font_stack=font))


@pytest.mark.parametrize("font", ["", " ", "url(https://x.example/f.woff)", "Arial; color:red", "Arial}body{x",
                                  "Arial{", "Arial\\3b", "Arial/*x*/", "Arial\n", "a:b", "'Segoe UI", "Arial,",
                                  ", Arial", "expression(alert(1))", "Arial<b>", "A" * 201, None, 12,
                                  # Quoted names get the same character set as bare ones (Devin #45).
                                  '"Arial; x"', '"a<b>"', '"a>b"', "'Arial; x'", "'a<b>'", "'a>b'",
                                  '"a:b"', "'a:b'", '"a(b)"', "'a{b}'", '"a\\b"', "'a/b'"])
def test_font_stack_refused(font):
    assert not sr.valid_font_stack(font)
    with pytest.raises(sr.RuleError) as e:
        sr.generate(req(font_stack=font))
    assert e.value.code == "bad_font_stack"


def test_font_stack_length_limit_is_200_inclusive():
    assert sr.FONT_STACK_MAX == 200
    exactly = "A" * 200
    assert sr.valid_font_stack(exactly) and sr.generate(req(font_stack=exactly))
    stack = ", ".join(["Arial"] * 28) + ", Sans"  # 28*5 + 27*2 + 6 = 200
    assert len(stack) == 200 and sr.valid_font_stack(stack)
    for over in ["A" * 201, stack + "c", stack + " "]:
        assert len(over) == 201 and not sr.valid_font_stack(over)


# Worst cases for the old whole-stack regex (a name could end in spaces and " *" matched them
# too): "a ,"*24+"!" took about 2 s there, and 121 characters took over 30 s.
REDOS_FONTS = ["a ," * 24 + "!", "a ," * 66 + "!", ("a ," * 67)[:199] + "!", ("a " * 100)[:199] + "!",
               ("a," * 100)[:199] + "!", " ," * 99 + "!!", ("a-" * 100)[:199] + "!", "'" + ("a " * 100)[:198] + "!",
               ('"' + "a ," * 66)[:199] + "!", ("a , " * 50)[:199] + ";", ("a" + " " * 9 + ",") * 18 + "a!"]


# A per-test limit well under the 60 s default (pytest.ini): a backtracking pattern that hangs
# instead of merely being slow still fails in seconds (pytest-timeout interrupts the regex).
@pytest.mark.timeout(5)
@pytest.mark.parametrize("font", REDOS_FONTS)
def test_font_stack_check_is_fast_on_backtracking_worst_cases(font):
    assert len(font) <= 200
    best = float("inf")
    for _ in range(3):
        t = time.perf_counter()
        ok = sr.valid_font_stack(font)
        best = min(best, time.perf_counter() - t)
        assert not ok
    assert best < 0.05, best
    t = time.perf_counter()
    assert not sr.valid_font_stack(font * 1000)  # over the length limit: refused before any regex
    assert time.perf_counter() - t < 0.05


def test_font_family_pattern_has_no_trailing_space_or_overlap():
    pat = sr.FONT_FAMILY_RE
    for good in ["Arial", "Segoe UI", "sans-serif", "a", "a-", "'Segoe UI'", '"Noto Sans"']:
        assert pat.fullmatch(good), good
    for bad in ["Arial ", " Arial", "-a", "'a", "a'", "''", "a,b", "a;b", ""]:
        assert not pat.fullmatch(bad), bad
    assert sr.valid_font_stack("  Arial ,  'Segoe UI'  , sans-serif  ")


def test_stored_bad_font_stack_falls_back_to_the_default(on):
    from app import models
    from tests.rules_fixtures import session

    assert on.post("/api/server-rule/marker", json={}, headers=_auth()).status_code == 200
    db = session()
    org = db.query(models.Organization).first()
    org.font_stack = "Arial; background:url(https://x.example/a)"
    db.commit()
    org_id = org.id
    db.close()
    assert sr.safe_font_stack("Arial; x") == sr.DEFAULT_FONT_STACK == "Arial, Helvetica, sans-serif"
    assert sr.safe_font_stack(None) == sr.DEFAULT_FONT_STACK and sr.safe_font_stack("Arial") == "Arial"
    st = on.get("/api/server-rule/status", headers=_auth())
    assert st.status_code == 200 and st.json()["preview_error"] is None, st.text
    assert st.json()["font_stack_default_used"] is True
    assert "font-family:Arial, Helvetica, sans-serif;" in st.json()["preview_html"]
    assert "url(" not in st.json()["preview_html"]
    r = on.post("/api/server-rule/scripts", json={"group": GROUP}, headers=_auth())
    assert r.status_code == 200, r.text
    assert "url(" not in decoded_vars(r.json()["files"][1]["content"])["Notice"]
    db = session()
    org = db.get(models.Organization, org_id)
    org.font_stack = "Georgia, serif"
    db.commit()
    db.close()
    assert on.get("/api/server-rule/status", headers=_auth()).json()["font_stack_default_used"] is False


def test_font_stack_refused_by_the_org_api(env):
    for bad in ["url(x)", "Arial; color:red", "Arial}", "a{b"]:
        r = env.patch("/api/org", json={"font_stack": bad}, headers=_auth())
        assert r.status_code == 422, (bad, r.status_code)
    r = env.patch("/api/org", json={"font_stack": "'Segoe UI', Arial, sans-serif"}, headers=_auth())
    assert r.status_code == 200, r.text


def test_except_words_and_128_limit():
    assert sr.except_words(MARKER, True) == [MARKER, sr.LEGACY_MARKER]
    assert sr.except_words(MARKER, False) == [MARKER]
    assert len(",".join(sr.except_words(MARKER, True))) == 42 <= sr.EXCEPT_WORDS_MAX_CHARS == 128
    with pytest.raises(sr.RuleError) as e:
        sr.except_words("x" * 115, True)  # 115 + 1 + 13 = 129
    assert e.value.code == "except_too_large"
    assert sr.except_words("x" * 114, True)  # exactly 128


def test_legacy_exception_can_be_turned_off():
    create = sr.generate(req(legacy_exception=False))["10-create-rule-audit.ps1"]
    assert "$ExceptWords = [string[]]@($Marker)" in create and "LegacyMarker" not in create
    update = sr.generate(req())["30-update-rule.ps1"]
    assert "$ExceptWords = [string[]]@($Marker, $LegacyMarker)" in update
    assert "-ExceptIfSubjectOrBodyContainsWords $ExceptWords" in update


def test_every_rule_id_is_guarded_before_use():
    s = sr.generate(req())
    guard = sr._guid_guard()
    assert "-cnotmatch" in guard and sr.GUID_PS_PATTERN.endswith("\\z") and "throw" in guard
    for name, text in s.items():
        lines = text.splitlines()
        sets = [i for i, x in enumerate(lines) if x.strip().startswith("$RuleId = ")]
        uses = [i for i, x in enumerate(lines) if "-Identity $RuleId" in x]
        if name == "00-backup-rules.ps1":
            assert not sets and not uses
            continue
        assert sets, name
        for i in sets:
            assert lines[i + 1].strip() == guard, (name, lines[i + 1])
        for u in uses:
            assert any(i < u for i in sets), name


GUID_RE_PY = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
BAD_GUIDS = [None, "", " ", "*", GUID + "\n", GUID + " ", "{" + GUID + "}", GUID[:-1], GUID.replace("a", "g"),
             "Legal notice (SignOps)", GUID + "x", "x" + GUID, "\n" + GUID, "Rule " + GUID,
             "\uff41" * 8 + GUID[8:]]


def test_guid_pattern_is_anchored_at_both_ends():
    # .NET's \z (end of string, no trailing newline) is Python's \Z; the rest reads the same.
    assert sr.GUID_PS_PATTERN.count("\\z") == 1
    pat = re.compile(sr.GUID_PS_PATTERN.replace("\\z", "\\Z"))
    assert pat.search(GUID) and pat.search(GUID.upper())
    for bad in ["x" + GUID, "\n" + GUID, GUID + "\n", "Rule " + GUID, GUID + "x"]:
        assert not pat.search(bad), bad


@needs_pwsh
@pytest.mark.parametrize("name", ["20-enforce-rule.ps1", "30-update-rule.ps1", "40-disable-rule.ps1",
                                  "41-enable-rule.ps1", "50-remove-rule.ps1"])
def test_mock_change_scripts_refuse_a_bad_guid(tmp_path, name):
    s = sr.generate(req())[name]
    for bad in BAD_GUIDS:
        assert bad is None or not GUID_RE_PY.fullmatch(bad)
        out = _run(tmp_path, s, [OTHER, dict(RENAMED, Guid=bad)])
        assert out["error"] and "valid Guid" in out["error"], (name, bad, out["error"])
        assert out["changes"] == [], (name, bad)
        # Never a Get-TransportRule -Identity with the bad value either.
        assert all("Identity" not in c for c in out["calls"]), (name, bad)
    upper = _run(tmp_path, s, [OTHER, dict(RENAMED, Guid=GUID.upper())])
    assert upper["error"] is None and _s(upper["changes"][0]["Identity"]) == GUID.upper()


@needs_pwsh
@pytest.mark.parametrize("bad", [None, "", "*", GUID + "\n", "x" + GUID])
def test_mock_create_refuses_a_bad_guid_from_new_rule(tmp_path, bad):
    s = sr.generate(req())["10-create-rule-audit.ps1"]
    mock_guid = "11111111-2222-3333-4444-555555555555"
    s_bad = s  # the mock's New-TransportRule returns a fixed Guid; swap it for the bad value
    script = tmp_path / "s.ps1"
    script.write_text(s_bad, encoding="utf-8")
    mock = _mock([OTHER]).replace(f"Guid = '{mock_guid}'", f"Guid = {_ps_const(bad)}")
    assert mock != _mock([OTHER])
    runner = RUNNER.format(mock=mock, script=str(script), args="-IReviewedExistingRules")
    out = _pwsh(runner, tmp_path, "runner.ps1")
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["error"] and "valid Guid" in data["error"]
    after_new = [c["cmd"] for c in data["calls"]]
    assert after_new[-1] == "New-TransportRule"  # nothing after it: no Get -Identity with a bad id


ORG2 = {"Name": "Org 2 legal notice", "Guid": "34343434-3434-3434-3434-343434343434",
        "Comments": "Managed by SignOps [signops-rule:org-2]", "SentToScope": None}
ORG12 = dict(ORG2, Comments="Managed by SignOps [signops-rule:org-12]", Name="Org 12 legal notice")


@needs_pwsh
def test_mock_other_orgs_tag_is_not_ours(tmp_path):
    """Finding the rule must use this org's tag, not any '[signops-rule:' tag."""
    create = sr.generate(req())["10-create-rule-audit.ps1"]
    out = _run(tmp_path, create, [OTHER, ORG2, ORG12], "-IReviewedExistingRules")
    assert out["error"] is None, out["error"]
    assert [c["cmd"] for c in out["changes"]] == ["New-TransportRule"]
    remove = sr.generate(req())["50-remove-rule.ps1"]
    out = _run(tmp_path, remove, [OTHER, ORG2, ORG12])
    assert "does not exist" in (out["error"] or "") and out["changes"] == []
    out = _run(tmp_path, remove, [ORG2, RENAMED, ORG12])
    assert out["error"] is None and _s(out["changes"][0]["Identity"]) == GUID


@needs_pwsh
def test_mock_create_allows_priority_equal_to_rule_count(tmp_path):
    two = [OTHER, dict(OTHER, Name="Second", Guid="56565656-5656-5656-5656-565656565656")]
    s = sr.generate(req(priority=2))["10-create-rule-audit.ps1"]
    out = _run(tmp_path, s, two, "-IReviewedExistingRules")
    assert out["error"] is None, out["error"]
    (new,) = out["changes"]
    assert new["Priority"] == 2  # last place: allowed
    s = sr.generate(req(priority=3))["10-create-rule-audit.ps1"]
    out = _run(tmp_path, s, two, "-IReviewedExistingRules")
    assert out["error"] and "Priority" in out["error"] and out["changes"] == []


def test_flag_off_without_session_is_denied_and_signed_in_sees_404(client, env, monkeypatch):
    """With the flag off, unsigned callers are refused; signed-in admins see 404 (feature off)."""
    from tests.session_fixtures import configure_sso

    configure_sso(monkeypatch)
    for method, path in [("get", "/api/server-rule/status"), ("post", "/api/server-rule/marker"),
                         ("post", "/api/server-rule/scripts"), ("get", "/api/server-rule/google"),
                         ("get", "/api/server-rule/google/bundle")]:
        kw = {} if method == "get" else {"json": {}}
        # Unsigned: auth gate (401/403) or feature-off 404 — never 200.
        assert getattr(client, method)(path, **kw).status_code in (401, 403, 404), path
        assert getattr(env, method)(path, headers=_auth(), **kw).status_code == 404, path


@pytest.mark.parametrize("payload", [
    {"group": GROUP, "expiry": "20991119123\uff10"}, {"group": GROUP, "expiry": "2099111912\u0663\u0660"},
    {"group": GROUP, "expiry": "2099111930"},
])
def test_api_refuses_unicode_and_short_expiry(on, payload):
    on.post("/api/server-rule/marker", json={}, headers=_auth())
    r = on.post("/api/server-rule/scripts", json=payload, headers=_auth())
    assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_expiry", r.text


def test_api_strict_bools_and_legacy_flag(on):
    for bad in ["true", 1, "1", None]:
        assert on.post("/api/server-rule/marker", json={"rotate": bad}, headers=_auth()).status_code == 422, bad
        assert on.post("/api/server-rule/scripts", json={"group": GROUP, "clear_expiry": bad},
                       headers=_auth()).status_code == 422, bad
        assert on.post("/api/server-rule/scripts", json={"group": GROUP, "legacy_marker_exception": bad},
                       headers=_auth()).status_code == 422, bad
    for bad in ["\uff11", "\u0661"]:
        assert on.post("/api/server-rule/scripts", json={"group": GROUP, "priority": bad},
                       headers=_auth()).status_code == 422
    assert on.post("/api/server-rule/marker", json={}, headers=_auth()).status_code == 200
    on_files = on.post("/api/server-rule/scripts", json={"group": GROUP}, headers=_auth()).json()["files"]
    assert "$ExceptWords = [string[]]@($Marker, $LegacyMarker)" in on_files[1]["content"]
    off = on.post("/api/server-rule/scripts", json={"group": GROUP, "legacy_marker_exception": False}, headers=_auth())
    assert off.status_code == 200 and "LegacyMarker" not in off.json()["files"][1]["content"]
    details = [d for _, _, d in _audits("server_rule_scripts")]
    assert any("legacy_exception=on" in d for d in details) and any("legacy_exception=off" in d for d in details)


def test_render_falls_back_when_the_stored_marker_is_bad(env):
    from app import models, services
    from tests.rules_fixtures import seed_world, session

    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    db = session()
    org = db.get(models.Organization, w["org_id"])
    emp = db.get(models.Employee, w["ids"]["g0@acme.example"])
    for bad in ["SIGNOPSLEGALabcdefgh23456789", MARKER + "'", MARKER[:-1], "x", ""]:
        org.legal_marker = bad
        db.commit()
        html = services.render_employee(db, org, emp, deploy=False)["html"]
        assert "SIGNOPS-LEGAL</td>" in html, bad
        if bad:
            assert f">{bad}</td>" not in html, bad
    db.close()


def test_render_falls_back_when_the_stored_font_stack_is_bad(env):
    from app import models, services
    from tests.rules_fixtures import seed_world, session

    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    db = session()
    org = db.get(models.Organization, w["org_id"])
    emp = db.get(models.Employee, w["ids"]["g0@acme.example"])
    for bad in ["Arial; background:url(https://x.example/a)", "a ," * 66 + "!", "A" * 201, "", "Arial}"]:
        org.font_stack = bad
        db.commit()
        html = services.render_employee(db, org, emp, deploy=False)["html"]
        assert "font-family:Arial, Helvetica, sans-serif;" in html, bad
        assert "url(" not in html and "Arial}" not in html and "a ,a ," not in html, bad
    org.font_stack = "Georgia, serif"
    db.commit()
    assert "font-family:Georgia, serif;" in services.render_employee(db, org, emp, deploy=False)["html"]
    db.close()


def test_console_expiry_is_labelled_utc_and_download_url_revoked_later():
    root = Path(__file__).resolve().parent.parent / "static"
    js, html = (root / "directory.js").read_text(), (root / "index.html").read_text()
    assert "Expiry in UTC, not your local time" in html
    assert 'name="legacy_marker_exception" checked' in html
    assert "legacy_marker_exception: f.legacy_marker_exception.checked" in js
    body = js[js.index("function downloadText"):]
    body = body[:body.index("\n}\n")]
    assert "setTimeout(() => URL.revokeObjectURL(url)" in body
    assert not re.search(r"^\s*URL\.revokeObjectURL\(url\);", body, re.M)


def test_plain_text_tag_strip_is_linear_and_still_strips_tags():
    from tests.test_render import _ctx
    from app.render import plain_text_fallback

    assert "<" not in plain_text_fallback(_ctx(legal_html="<p>Confidential <b>notice</b></p>")).split("---")[-1]
    t = time.perf_counter()
    plain_text_fallback(_ctx(legal_html="<" * 50_000))
    assert time.perf_counter() - t < 0.5  # [^>]+ was quadratic here (about 1.2 s at 50,000)


def test_plain_text_tag_strip_output_for_odd_input():
    """Pins the output change since #45 for raw (unsanitized) legal text: a "<" inside a tag
    starts a new candidate, and an empty "<>" is not a tag (kills the `<[^<>]*>` mutant, which
    is not equivalent on raw input: it would replace "<>" with a space)."""
    from tests.test_render import _ctx
    from app.render import plain_text_fallback

    def legal(text):
        return plain_text_fallback(_ctx(legal_html=text)).split("---\n")[-1]

    assert legal("Terms <a<b> apply") == "Terms <a apply"
    assert legal("Ratio a <> b applies") == "Ratio a <> b applies"
    assert legal("x <b>y</b> z") == "x y z"


def test_audit_js_has_no_adjacent_overlapping_quantifiers():
    js = (Path(__file__).resolve().parent.parent / "static" / "audit.js").read_text()
    assert r"(\d+).*" not in js
    assert r"/\bchanges=(\d+)/.exec(" in js and r"/\breassignments=(\d+)/.exec(" in js
