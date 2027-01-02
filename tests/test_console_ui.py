"""Slice 2c console (PR B): static asset checks and the API contract the console relies on.

The console is plain ES modules in static/. These tests pin (1) that the assets are served and
wired, (2) that directory data never goes through innerHTML, and (3) every response field the
console reads, so a backend change that would break the UI fails here first.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.rules_fixtures import AUTH, add_group, apply, audit, preview, seed_world

STATIC = Path(__file__).resolve().parent.parent / "static"
# Every console module, so a new one is covered by the id, sink and sandbox checks automatically.
# directory.js, setup.js and login.js belong to their own pages.
STANDALONE = ("directory.js", "setup.js", "login.js", "setup-wizard.js")
MODULES = tuple(sorted(p.name for p in STATIC.glob("*.js") if p.name not in STANDALONE))


# ---- static assets ---------------------------------------------------------------------


@pytest.mark.parametrize("name", MODULES + ("styles.css", "index.html", "logo.svg"))
def test_console_assets_are_served(client, name):
    r = client.get(f"/static/{name}")
    assert r.status_code == 200
    assert r.text


def test_index_has_rules_and_audit_tabs_dialogs_and_a_live_region():
    html = (STATIC / "index.html").read_text()
    for tab in ("rules", "audit"):
        assert f'data-tab="{tab}"' in html
        assert f'id="panel-{tab}"' in html
    for dialog in ("ruleDialog", "explainDialog"):
        assert re.search(rf'<dialog[^>]*id="{dialog}"[^>]*aria-labelledby=', html)
    assert 'aria-live="polite"' in html
    assert 'name="is_default"' in html  # the org default is an explicit choice
    assert '<script src="/static/app.js" type="module">' in html


def test_every_id_the_console_looks_up_exists_in_index_html():
    html = (STATIC / "index.html").read_text()
    ids = set(re.findall(r'id="([^"]+)"', html))
    # ids created at runtime by the modules themselves
    created = set()
    for name in MODULES:
        created |= set(re.findall(r'id: "([A-Za-z][\w-]*)"', (STATIC / name).read_text()))
    for name in MODULES:
        for ref in re.findall(r'\$\("#([A-Za-z][\w-]*)', (STATIC / name).read_text()):
            assert ref in ids or ref in created, f"{name} looks up #{ref}, which index.html lacks"


# Every console script. HTML sinks are banned outright: no allowlist (every former use now
# renders text with el()/textContent or stored HTML in a sandbox="" srcdoc iframe).
SCRIPTS = MODULES + ("directory.js",)
HTML_SINKS = re.compile(
    r"\.innerHTML\s*\+?=|\.outerHTML\s*\+?=|insertAdjacentHTML\s*\(|document\.write(?:ln)?\s*\("
    r"|\[\s*[\"']innerHTML[\"']\s*\]|createContextualFragment|DOMParser"
    r"|setHTMLUnsafe\s*\(|parseHTMLUnsafe\s*\("  # Element/ShadowRoot.setHTMLUnsafe, Document.parseHTMLUnsafe
    # Property bags: Object.assign(node, {innerHTML: x}), {"outerHTML": x}, shorthand {innerHTML}
    r"|[\"']?\b(?:inner|outer)HTML[\"']?\s*:|Object\.assign\s*\([^;]*\b(?:inner|outer)HTML\b"
)


def _code(name):
    """Source without // line comments (comments may mention innerHTML)."""
    return "\n".join(l for l in (STATIC / name).read_text().splitlines() if not l.strip().startswith("//"))


@pytest.mark.parametrize("name", SCRIPTS)
def test_console_scripts_have_no_html_sinks(name):
    found = HTML_SINKS.findall(_code(name))
    assert not found, f"{name} uses {found}"


def test_html_sink_check_catches_every_form():
    for bad in ['x.innerHTML = a', 'x.innerHTML += a', 'x.outerHTML = a', "x.insertAdjacentHTML('beforeend', a)",
                'document.write(a)', 'document.writeln(a)', 'x["innerHTML"] = a',
                'x.setHTMLUnsafe(a)', 'shadow.setHTMLUnsafe (a)', 'Document.parseHTMLUnsafe(a)',
                'Object.assign(x, {innerHTML: a})', "Object.assign(x, { 'innerHTML': a })",
                'Object.assign(x, {"outerHTML": a})', 'Object.assign(x, { innerHTML })',
                'Object.assign(x, {\n  className: "c",\n  innerHTML: a,\n})']:
        assert HTML_SINKS.search(bad), bad
    for ok in ["x.textContent = a", "Object.assign(x, {textContent: a})", "x.setHTML(a)", "el('p', text)"]:
        assert not HTML_SINKS.search(ok), ok


def test_template_form_no_longer_always_sends_is_default():
    code = (STATIC / "app.js").read_text()
    assert "is_default: true" not in code.replace("body.is_default = true", "")


def test_stored_html_previews_use_sandbox_exactly_empty():
    """sandbox="" exactly (no allow-scripts / allow-same-origin / any token) via one helper."""
    common = _code("common.js")
    helper = common[common.index("export function sandboxFrame"):]
    helper = (helper + "\n")[: (helper + "\n").index("\n}\n")]
    assert re.search(r'sandbox:\s*""', helper) and "srcdoc" in helper
    for name in SCRIPTS:
        code = _code(name)
        assert "allow-scripts" not in code and "allow-same-origin" not in code, name
        for m in re.finditer(r"sandbox\s*[:=]\s*([\"'][^\"']*[\"'])", code):
            assert m.group(1) in ('""', "''"), f"{name}: sandbox={m.group(1)}"
        assert "srcdoc" not in code or name == "common.js", f"{name} builds its own srcdoc frame"
    app = _code("app.js")
    assert "sandboxFrame(n.body_html" in app  # legal history
    assert "sandboxFrame(data.preview_html" in app  # signature preview (server-provided)
    assert "sandboxFrame(html" in _code("rules.js")  # template preview (preview_html || html)


def test_signature_preview_keeps_absolute_urls_for_copy_and_source():
    """state.lastHtml and #htmlSource must use data.html (absolute), not preview_html (rewritten)."""
    app = _code("app.js")
    # Copy HTML button must use state.lastHtml, which is set to data.html (absolute URLs)
    assert "state.lastHtml = data.html" in app, "Copy HTML source must be data.html (absolute)"
    # HTML source view must show data.html (absolute URLs)
    assert '#htmlSource").textContent = data.html' in app, "Source view must show data.html (absolute)"
    # Preview iframe uses data.preview_html (rewritten for CSP)
    assert "sandboxFrame(data.preview_html" in app, "Preview iframe must use data.preview_html"


# ---- API contract the console reads ---------------------------------------------------


@pytest.fixture()
def world(env):
    w = seed_world()
    add_group("sales", ["g0@acme.example", "g1@acme.example"], email="sales@acme.example", name="Sales team")
    add_group("ou-root", ["g3@acme.example"], kind="orgunit", name="/")
    add_group("ou-sales", ["g0@acme.example", "g1@acme.example", "g2@acme.example"], kind="orgunit", name="/Sales")
    return w


RULE_KEYS = {"id", "kind", "source", "group_external_id", "label", "group_email", "template_id", "priority",
             "include_sub_ous", "enabled", "missing", "member_count", "governs"}
PLAN_KEYS = {"id", "kind", "status", "evaluated", "changes", "reassignments", "conflicts", "orphaned_rules",
             "legacy_pinned", "rules_changed", "warnings", "created_at", "expires_at", "applied_at", "applicable"}
ITEM_KEYS = {"employee_id", "name", "email", "source", "kind", "from_template_id", "from_template_name",
             "to_template_id", "to_template_name", "from_source", "to_source", "reason", "flags", "gmail_eligible"}


def _ou_body(world):
    return {"group_rules": [],
            "ou_rules": [{"group_external_id": "ou-sales", "template_id": world["tpl"]["support"],
                          "include_sub_ous": True, "enabled": True}]}


def test_overview_preview_apply_audit_contract(env, world):
    over = env.get("/api/rules", headers=AUTH).json()
    assert {"rules_version", "default_template_id", "legacy_pinned", "governs_default", "group_rules",
            "ou_rules", "drift"} <= set(over)

    p = preview(env, _ou_body(world))
    assert p.status_code == 200, p.text
    out = p.json()
    assert {"plan", "confirm_required", "page", "page_size", "total", "items", "breakdown_by_pair",
            "breakdown_by_source"} <= set(out)
    assert PLAN_KEYS <= set(out["plan"])
    assert out["plan"]["changes"] == 3 == out["confirm_required"]
    assert ITEM_KEYS <= set(out["items"][0])
    assert {"from_template_id", "from_template_name", "to_template_id", "to_template_name", "count"} <= set(
        out["breakdown_by_pair"][0])
    assert {"source", "count"} <= set(out["breakdown_by_source"][0])
    for w in out["plan"]["warnings"]:
        assert {"code", "label"} <= set(w)

    pid = out["plan"]["id"]
    page = env.get(f"/api/rules/plans/{pid}", params={"page": 1, "page_size": 100, "q": "g0",
                                                       "source": "google"}, headers=AUTH)
    assert page.status_code == 200 and page.json()["total"] == 1
    csv = env.get(f"/api/rules/plans/{pid}/items.csv", headers=AUTH)
    assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"]

    # The typed-count confirm: a wrong count is refused with a machine code the UI branches on.
    bad = apply(env, pid, 2)
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "confirm_mismatch"
    ok = apply(env, pid, 3)
    assert ok.status_code == 200, ok.text
    again = apply(env, pid, 3)
    assert again.status_code == 409 and again.json()["detail"]["code"] in {"already_used", "expired", "stale"}

    after = env.get("/api/rules", headers=AUTH).json()
    rule = after["ou_rules"][0]
    assert RULE_KEYS <= set(rule)
    assert rule["governs"] == 3

    # "View in audit log": rules category, filterable by plan; the fields the table renders.
    rows = audit(env, category="rules", plan_id=pid)
    assert {"id", "actor", "action", "detail", "plan_id", "created_at"} <= set(rows[0])
    actions = {r["action"] for r in rows}
    assert "rules_applied" in actions and "template_assignment_changed" in actions
    applied = next(r for r in rows if r["action"] == "rules_applied")
    # audit.js appliedChangeCount folds per-user rows by these two counts (either order)
    assert re.search(r"\bchanges=\d+", applied["detail"]) and re.search(r"\breassignments=\d+", applied["detail"])
    older = audit(env, category="rules", before_id=rows[0]["id"], limit=1)
    assert len(older) <= 1 and all(r["id"] < rows[0]["id"] for r in older)
    exported = env.get("/api/audit.csv", params={"category": "rules"}, headers=AUTH)
    assert exported.status_code == 200 and exported.text.splitlines()[0].startswith("time,actor,action,plan_id")


def test_reassignments_are_reported_when_there_are_no_changes(env, world):
    """Devin: the confirm line shows reassignments even when confirm_required is 0 (release-legacy)."""
    from tests.rules_fixtures import session
    from app import models

    db = session()
    e = db.query(models.Employee).filter_by(email="g0@acme.example").one()
    e.template_source = "legacy"
    db.commit()
    db.close()
    out = env.post("/api/rules/release-legacy/preview", headers=AUTH).json()
    assert out["confirm_required"] == 0
    assert out["plan"]["reassignments"] == 1
    assert out["items"][0]["kind"] == "reassign"


def test_explain_and_override_contract(env, world):
    gid = world["ids"]["g0@acme.example"]
    ex = env.get(f"/api/employees/{gid}/template-explain", headers=AUTH)
    assert ex.status_code == 200
    d = ex.json()
    assert {"employee_id", "email", "name", "source", "active", "ou_paths", "stored", "levels", "resolved",
            "drift"} <= set(d)
    assert {"template_id", "template_name", "source", "rule_id", "rule_label", "assigned_at"} <= set(d["stored"])
    assert {"override", "legacy", "group_rules", "ou_rule", "default"} <= set(d["levels"])
    assert {"template_id", "template_name", "source", "rule_id", "reason", "flags"} <= set(d["resolved"])

    p = env.post(f"/api/employees/{gid}/template-override/preview", json={"template_id": world["tpl"]["legal"]},
                 headers=AUTH).json()
    assert p["plan"]["changes"] == 1 and p["items"][0]["to_template_name"] == "Legal"
    assert apply(env, p["plan"]["id"], 1).status_code == 200
    d = env.get(f"/api/employees/{gid}/template-explain", headers=AUTH).json()
    assert d["stored"]["source"] == "override" and d["levels"]["override"]["template_name"] == "Legal"
    emp = next(e for e in env.get("/api/employees", headers=AUTH).json() if e["id"] == gid)
    assert {"template_source", "template_rule_id", "template_assigned_at"} <= set(emp)
    assert emp["template_source"] == "override"

    left = world["ids"]["left0@acme.example"]
    d = env.get(f"/api/employees/{left}/template-explain", headers=AUTH).json()
    assert d["active"] is False and d["resolved"] is None


def test_directory_contract_for_the_rule_picker(env, world):
    groups = env.get("/api/directory/groups", headers=AUTH).json()
    ou = next(g for g in groups if g["external_id"] == "ou-sales")
    assert {"id", "external_id", "source", "kind", "name", "email", "member_count"} <= set(ou)
    assert ou["kind"] == "orgunit" and ou["name"] == "/Sales"
    status = env.get("/api/directory/status", headers=AUTH).json()
    assert {"provider", "configured"} <= set(status["providers"][0])


def test_template_save_without_is_default_keeps_the_default(env, world):
    created = env.post("/api/templates", json={"name": "Events"}, headers=AUTH)
    assert created.status_code in (200, 201), created.text
    assert created.json()["is_default"] is False
    tid = created.json()["id"]
    patched = env.patch(f"/api/templates/{tid}", json={"cta_label": "Join us"}, headers=AUTH).json()
    assert patched["is_default"] is False
    defaults = [t for t in env.get("/api/templates", headers=AUTH).json() if t["is_default"]]
    assert [t["id"] for t in defaults] == [world["tpl"]["default"]]
    prev = env.get(f"/api/templates/{tid}/preview", headers=AUTH)
    assert prev.status_code == 200 and "html" in prev.json()


def test_rules_body_and_default_required_handling():
    """PR #15: both rule lists are always sent with real booleans; default_required prompts for a default."""
    code = (STATIC / "rules.js").read_text()
    body = code[code.index("function draftBody"):code.index("// ---- loading")]
    assert "group_rules:" in body and "ou_rules:" in body and "default_template_id:" in body
    assert "enabled: r.enabled === true" in body and "include_sub_ous: r.include_sub_ous === true" in body
    assert '"default_required"' in code and "Choose org default" in code


def test_default_required_refusal_and_retry_contract(env, world):
    """#15: with no org default a rule preview is refused (default_required, which the console
    turns into "Choose org default"); the same body with a default is accepted."""
    from app import models
    from tests.rules_fixtures import session

    db = session()
    db.query(models.SignatureTemplate).update({"is_default": False})
    db.commit()
    db.close()
    body = _ou_body(world)
    body["default_template_id"] = None
    refused = preview(env, body)
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "default_required"
    body["default_template_id"] = world["tpl"]["default"]
    ok = preview(env, body)
    assert ok.status_code == 200, ok.text
    assert apply(env, ok.json()["plan"]["id"], ok.json()["confirm_required"]).status_code == 200
    assert env.get("/api/rules", headers=AUTH).json()["default_template_id"] == world["tpl"]["default"]


def test_console_refreshes_templates_when_an_applied_plan_moves_the_default():
    code = (STATIC / "app.js").read_text()
    assert "server.default_template_id !== current" in code
    assert "ctx.onRulesChanged?.(S.server)" in (STATIC / "rules.js").read_text()


def test_post_plan_refresh_keeps_unsaved_template_edits_and_always_renders_people():
    """Devin's #16 nits: the refresh after a plan moves the default redraws only the picker and
    the default checkbox (never the whole form), and a failed /api/templates fetch is reported
    while People still renders."""
    code = (STATIC / "app.js").read_text()
    handler = code[code.index("onRulesChanged: async"):]
    handler = handler[: handler.index("\n  },\n")]
    assert "fillTemplateForm(" not in handler
    assert "setDefaultControls(" in handler and "renderTemplatePicker(" in handler
    assert "try {" in handler and "catch (err)" in handler and "setStatus(" in handler
    assert handler.index("finally") < handler.index("renderEmployees()")


def test_register_url_form_sends_a_picked_image_type():
    """The picker offers exactly the server's image types; the form sends the picked one (the
    server still validates it); the URL's extension only sets the default until the admin picks."""
    from app.images import ALLOWED

    html = (STATIC / "index.html").read_text()
    form = html[html.index('id="assetUrlForm"'):]
    form = form[:form.index("</form>")]
    assert re.findall(r'<option value="([^"]+)"', form) == list(ALLOWED)
    assert 'name="content_type"' in form
    assert "Set registered URL as company logo" in form
    app_js = (STATIC / "app.js").read_text()
    submit = app_js[app_js.index('$("#assetUrlForm").addEventListener("submit"'):]
    assert "content_type: form.content_type.value" in submit[:submit.index("});")]
    assert "dataset.chosen" in app_js


def test_console_ux_critique_structure():
    """Pins the critique UX: session pill, grouped nav, sample preview, color hex, assets sections."""
    html = (STATIC / "index.html").read_text()
    css = (STATIC / "styles.css").read_text()
    app = (STATIC / "app.js").read_text()
    assert "dialog.drawer {" in css and "display: none" in css
    assert "dialog.drawer[open] { display: flex; opacity: 1; }" in css
    assert 'id="signOutBtn"' in html and 'id="whoami"' in html
    assert 'id="sessionToggle"' in html  # legacy node stays hidden once a server session is active
    assert 'id="sessionPill"' not in html and 'id="lockBtn"' not in html
    assert 'id="providerBadges"' not in html
    assert "providerBadges" not in app and "renderProviders" not in app
    assert "signOutBtn" in app and "endServerSession" in app
    assert "Server sessions use Sign out only" in app
    assert "toggle.hidden = true" in app
    assert "session-toggle" in css and "session-toggle-thumb" in css
    assert "background: transparent" in css and "box-shadow: none" in css  # no outer toggle frame/halo
    assert "--so-radius-pill: 999px" in css  # v6 allows pills
    assert "Design &amp; Target" in html and "Signatures" in html and "Deliver &amp; Govern" in html
    assert 'id="primaryColorHex"' in html and 'id="accentColorHex"' in html
    assert "font-weight: 400" in css and "accent-color: var(--accent)" in css
    assert "min-height: 100vh" in css
    assert "animation: fade" not in css  # tab switches must not wash out mid-fade
    assert "@font-face" in css and "Inter" in css and "JetBrains Mono" in css
    assert "font-display: swap" in css
    assert "Source Serif 4" in css and "var(--so-font-heading)" in css
    assert "--so-accent: #17191C" in css and "--so-bg: #FFFFFF" in css
    assert "--so-bg-tint: #FAFAFB" in css
    assert "background: var(--bg-tint)" in css
    assert "--accent: var(--so-accent)" in css and "--bg: var(--so-bg)" in css
    assert "--label: var(--so-ink-2)" in css  # form labels stay neutral; green is for interactive only
    assert "color: var(--label)" in css
    assert "background: var(--badge-neutral)" in css  # neutral disabled buttons
    assert "#f3f0e8" not in css.lower() and "#f6e7dc" not in css.lower() and "#efebe1" not in css.lower()
    assert 'id="assignPinBtn"' in html and "assignPinBtn" in app
    assert "#assignPinBtn" in css  # content-width pin button, not stretched grid cell
    assert 'id="deptMatchCount"' in html
    assert "Pinning sets an override for each matched licensed user in that department." in html
    assert html.count("Pinning sets an override") == 1  # one caption under Department, not two helpers
    preview_bar = html[html.index('class="preview-bar"'):html.index("preview-frame")]
    assert preview_bar.index('id="refreshPreview"') < preview_bar.index('id="bulkExport"') < preview_bar.index('id="copyHtml"')
    assert 'id="templatePreviewCard"' in html and "/api/templates/preview" in app
    assert 'SAMPLE_VALUE' in app and "Copy sample HTML" in app
    assert 'id="peopleEmptyPanel"' in html and "<h1>Employees</h1>" in html
    assert "Set uploaded image as company logo" in html
    assert "Set registered URL as company logo" in html
    # Upload path defaults unchecked so IT does not overwrite the logo by accident.
    upload_form = html[html.index('id="assetForm"'):html.index("</form>", html.index('id="assetForm"'))]
    assert 'name="set_as_logo"' in upload_form and "checked" not in upload_form
    assert 'id="uploadedAssetsTitle"' in html
    assert 'placeholder="Book a demo"' in html
    assert "Copy instructions" in html
    assert 'id="assignDepartment"' in html
    assert "Centralized rollout (no end-user action)" in html
    assert "Manual fallback (export-only / no connector)" in html
    assert 'id="downloadManifest"' in html and "renderRolloutConnectors" in app
    assert "licensed users" in html.lower() or "licensed user" in html.lower()
    assert "seats" not in html.lower()
    assert "setup" in html.lower() or "sign in" in html.lower()
    connect = (STATIC / "directory-connect.js").read_text()
    assert "Entra" in connect or "Microsoft" in connect
    assert 'rel="icon" type="image/svg+xml" href="/static/logo.svg"' in html
    assert 'src="/static/logo.svg"' in html
    assert (STATIC / "logo.svg").is_file()
    assert "#0B3D2E" in (STATIC / "logo.svg").read_text()  # Logo A unchanged (not recolored for Option B)
    fonts_dir = STATIC / "fonts"
    for name in (
        "inter-latin-opsz-normal.woff2",
        "jetbrains-mono-latin-wght-normal.woff2",
        "source-serif-4-latin-wght-normal.woff2",
        "LICENSE.txt",
    ):
        assert (fonts_dir / name).is_file(), name
    license_text = (fonts_dir / "LICENSE.txt").read_text()
    assert "Open Font License" in license_text
    assert "Inter" in license_text and "JetBrains Mono" in license_text and "Source Serif 4" in license_text
    # Do not assert README.md: CI removes docs/README before pytest so docs-only PRs can skip.


def test_template_draft_preview_uses_sample_person(env, world):
    r = env.post(
        "/api/templates/preview",
        json={
            "name": "Draft",
            "show_logo": True,
            "cta_label": "Book a demo",
            "cta_url": "https://example.com/demo",
            "include_legal": True,
        },
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert "Julia" in data["html"] and data["preview_html"]
    assert "Book a demo" in data["html"]
    assert data["employee_id"] == 0


def _server_rule_body_literal() -> str:
    js = (Path(__file__).resolve().parent.parent / "static" / "directory.js").read_text()
    handler = js.split('$("#serverRuleForm").addEventListener("submit"', 1)[1].split("\n});\n", 1)[0]
    m = re.search(r"body: JSON\.stringify\((\{\n.*?\n {6}\})\),\n", handler, re.S)
    assert m, "serverRuleForm body not found"
    return m.group(1)


def test_server_rule_form_sends_every_field_from_its_own_input():
    body = _server_rule_body_literal()
    pairs = dict(re.findall(r"^\s+(\w+): (.+),$", body, re.M))
    assert pairs == {
        "group": "f.group.value",
        "priority": "Number(f.priority.value)",
        "expiry": "expiryDigits(f.expiry.value)",
        "clear_expiry": "f.clear_expiry.checked",
        "legacy_marker_exception": "f.legacy_marker_exception.checked",
    }
    from app.schemas import ServerRuleScriptsIn

    assert set(pairs) == set(ServerRuleScriptsIn.model_fields)
    html = (Path(__file__).resolve().parent.parent / "static" / "index.html").read_text()
    form = html.split('<form id="serverRuleForm"', 1)[1].split("</form>", 1)[0]
    for name in ("clear_expiry", "legacy_marker_exception"):
        assert re.search(rf'<input type="checkbox" name="{name}"', form), name
    for name in ("group", "priority", "expiry"):
        assert f'name="{name}"' in form, name


def test_server_rule_google_panel_and_rollout_card_wired():
    """Phase 3b: Google Workspace tab beside M365, copy/download controls, rollout card."""
    directory = (STATIC / "index.html").read_text()
    assert 'id="serverRuleTabGoogle"' in directory
    assert 'id="serverRuleGoogle"' in directory
    assert 'id="serverRuleGoogleForm"' in directory
    form = directory.split('<form id="serverRuleGoogleForm"', 1)[1].split("</form>", 1)[0]
    assert 'name="pilot_ou"' in form
    assert re.search(r'<input type="checkbox" name="legacy_marker_exception"', form)
    for btn in ("serverRuleGoogleCopyHtml", "serverRuleGoogleCopyPlain",
                "serverRuleGoogleCopyMarker", "serverRuleGoogleBundle"):
        assert f'id="{btn}"' in directory
    assert "licensed users" in directory.lower() or "licensed user" in form.lower() or "Pilot" in form
    assert "seat" not in directory.lower()

    js = (STATIC / "directory.js").read_text()
    assert "/api/server-rule/google" in js
    assert "/api/server-rule/google/bundle" in js
    assert "googleQuery" in js
    assert "refreshServerRuleGoogle" in js
    assert "params.set(\"pilot_ou\"" in js or 'params.set("pilot_ou"' in js
    assert "params.set(\"legacy_marker_exception\"" in js or 'params.set("legacy_marker_exception"' in js

    index = (STATIC / "index.html").read_text()
    assert 'id="rolloutServerRuleGoogle"' in index
    assert 'id="rolloutServerRuleGoogleStatus"' in index
    assert 'href="/#serverRuleGoogle"' in index
    assert "seat" not in index.lower()

    app = (STATIC / "app.js").read_text()
    assert "/api/server-rule/google" in app
    assert "rolloutServerRuleGoogleStatus" in app


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("clear,legacy", [(True, False), (False, True)])
def test_server_rule_form_body_in_node(clear, legacy):
    from app.schemas import ServerRuleScriptsIn

    form = {"group": {"value": "Pilot"}, "priority": {"value": "4"}, "expiry": {"value": ""},
            "clear_expiry": {"checked": clear}, "legacy_marker_exception": {"checked": legacy}}
    script = (f"const f = {json.dumps(form)}; const expiryDigits = (v) => (v ? v : null);\n"
              f"console.log(JSON.stringify({_server_rule_body_literal()}));\n")
    out = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True,
                         timeout=30, check=True).stdout
    sent = json.loads(out)
    assert sent == {"group": "Pilot", "priority": 4, "expiry": None, "clear_expiry": clear,
                    "legacy_marker_exception": legacy}
    req = ServerRuleScriptsIn.model_validate(sent)
    assert (req.clear_expiry, req.legacy_marker_exception) == (clear, legacy)
