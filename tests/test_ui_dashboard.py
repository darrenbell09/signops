"""Overview dashboard summaries and the API fields they read."""

import json

from tests.rules_fixtures import AUTH, seed_world
from tests.ui_helpers import code, needs_node, read, run_js

EMPTY = {"state": {"org": {"logo_asset_id": None}, "employees": [], "templates": [], "legal": [], "sso": False},
         "dirStatus": None, "channels": [{"kind": ""}]}
FULL = {"state": {"org": {"logo_asset_id": 1}, "employees": [{"template_id": 1}],
                  "templates": [{"id": 1, "is_default": True}], "legal": [{"is_active": True}], "sso": True},
        "dirStatus": {"providers": [{"configured": True, "provider": "m365", "label": "Microsoft 365"}]},
        "channels": [{"kind": "ok", "delivers": True}]}


def test_dashboard_is_the_landing_screen():
    assert 'class="panel active" id="panel-dashboard"' in read("index.html")
    assert "clearDashboard();" in code("app.js")
    assert "if (mine !== generation) return;" in code("dashboard.js")
    assert ">Overview</button>" in read("index.html")
    assert 'href="/static/dashboard.css"' in read("index.html")
    assert "aria-expanded" in code("dashboard.js")
    assert "coverageGaps" in code("overview.js")
    assert "Connect a directory to see coverage" in code("dashboard.js")
    assert "Connect directory" in code("dashboard.js")
    assert "formatCoveragePct" in code("dashboard.js")
    assert 'replace(/\\.0$/, "")' in code("dashboard.js")
    assert "ov-sample-pill" in code("dashboard.js")
    assert "ov-col-right" in code("dashboard.js")
    assert "Enable a delivery channel before reviewing rollout." in code("dashboard.js")
    assert "Alex Sample" in code("dashboard.js")
    assert "/api/templates/" in code("dashboard-panels.js")
    panels = code("dashboard-panels.js")
    assert "fmtAudit" in panels and "parseTs" in panels
    assert 'el("time", fmtAudit' in panels
    assert "datetime: d.toISOString()" in panels
    assert 'timeZoneName: "short"' in code("common.js")
    css = read("dashboard.css")
    assert "gap: 16px" in css
    assert ".ov-cov-empty-row" in css
    assert ".ov-block .checks" in css and "flex-direction: column" in css
    assert "align-items: stretch" in css
    assert ".ov-block .check" in css and "width: 100%" in css
    assert "margin-left: auto" in css


@needs_node
def test_coverage_counts_active_users_with_a_signature():
    emps = '[{template_id: 1}, {template_id: null}, {template_id: 9}, {template_id: 1, active: false}]'
    assert run_js("overview.js", f"m.coverage({emps}, [{{id: 1, is_default: true}}])") == {"active": 3, "covered": 2}
    assert run_js("overview.js", f"m.coverage({emps}, [{{id: 1}}])") == {"active": 3, "covered": 1}


@needs_node
def test_coverage_gaps_group_uncovered_users():
    emps = (
        '[{template_id: null, first_name: "A", email: "a@x.example", external_id: ""},'
        ' {template_id: null, first_name: "B", email: "b@x.example", external_id: "ext-1"},'
        ' {template_id: 1, first_name: "", last_name: "", email: "c@x.example", external_id: "ext-2"}]'
    )
    # No org default: null template_id counts as uncovered.
    gaps = run_js("overview.js", f"m.coverageGaps({emps}, [{{id: 1}}])")
    assert gaps["total"] == 3
    by_id = {g["id"]: g["people"] for g in gaps["groups"]}
    assert len(by_id["fields"]) == 2
    assert len(by_id["sync"]) == 1
    assert by_id["rule"] == []


@needs_node
def test_provider_label_is_single_tenant():
    assert run_js("overview.js", "m.providerLabel(null)") == "No directory"
    assert run_js(
        "overview.js",
        'm.providerLabel({providers: [{configured: true, provider: "m365", label: "Microsoft 365"}]})',
    ) == "Microsoft 365"


@needs_node
def test_checklist_follows_live_data():
    assert not any(run_js("overview.js", f"m.checklist({json.dumps(EMPTY)}).map((i) => i.done)"))
    assert all(run_js("overview.js", f"m.checklist({json.dumps(FULL)}).map((i) => i.done)"))
    html = read("index.html")
    for route in run_js("overview.js", f"m.checklist({json.dumps(EMPTY)}).map((i) => i.route || '')"):
        assert not route or f'id="panel-{route}"' in html


@needs_node
def test_recent_events_skip_per_user_rows():
    rows = '[{action: "template_assignment_changed"}, {action: "csv_import"}, {action: "x"}, {action: "y"}]'
    assert run_js("audit.js", f"m.recentEvents({rows}, 2).map((e) => m.auditLabel(e.action))") == ["CSV imported", "x"]
    assert run_js("audit.js", 'm.auditLabel("constructor")') == "constructor"


@needs_node
def test_delivery_channels_follow_the_tenant_provider():
    assert run_js("overview.js", 'm.channelForProvider("rolloutGmail", "m365")') is False
    assert run_js("overview.js", 'm.channelForProvider("rolloutOutlook", "m365")') is True
    assert run_js("overview.js", 'm.channelForProvider("rolloutServerRule", "google")') is False
    assert run_js("overview.js", 'm.channelForProvider("rolloutGmail", "google")') is True
    assert run_js("overview.js", 'm.tenantProvider({providers: [{configured: true, provider: "m365"}]})') == "m365"


def test_faint_text_uses_the_aa_token():
    css = read("styles.css")
    assert "--so-faint: #777B86" in css
    assert "color: var(--so-faint)" in css
    assert ".btn.primary:disabled" in css
    disabled = css.split(".btn.primary:disabled", 1)[1][:280]
    assert "opacity: 0.5" in disabled
    assert "var(--so-primary-btn)" in disabled
    console = read("console.css")
    assert ".btn.primary:disabled" in console
    assert "palette-launch kbd" in console
    assert ".is-done .tick" in console
    assert "var(--so-ok)" in console.split(".is-done .tick", 1)[1][:160]


def test_dashboard_api_contract(env):
    seed_world()
    assert "logo_asset_id" in env.get("/api/org", headers=AUTH).json()
    assert {"active", "template_id"} <= set(env.get("/api/employees", headers=AUTH).json()[0])
    assert "is_active" in env.get("/api/legal", headers=AUTH).json()[0]
    assert env.get("/api/audit?limit=60", headers=AUTH).status_code == 200
