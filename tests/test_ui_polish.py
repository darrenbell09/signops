"""Console UI polish: contrast tokens, sentence-case actions, directory shell."""

import json

from tests.ui_helpers import code, css_rule, needs_node, read, run_js


def test_muted_is_remapped_to_faint_text_after_basecoat():
    html = read("index.html")
    assert html.index("basecoat.css") < html.index("console.css")
    assert "--muted: var(--so-faint)" in read("console.css")
    assert "color: var(--so-faint)" in css_rule(".brand-tag")
    assert "opacity: 1" in css_rule(".brand-tag")


def test_active_nav_icon_uses_brand_accent_not_basecoat_surface():
    assert "var(--so-accent)" in css_rule(".tab.active .nav-icon")
    assert "Basecoat remaps --accent" in read("styles.css")


def test_overview_dark_preview_reuses_designer_remap():
    panels = code("dashboard-panels.js")
    assert "darkPreviewHtml" in panels
    assert "#1C2426" in panels and "#E8EEF2" in panels and "#7DD3C7" in panels
    css = read("dashboard.css")
    assert "scrolling" in panels
    assert "overflow: hidden" in css


def test_employees_empty_title_and_department_use_em_dash():
    app = code("app.js")
    assert 'emp.job_title || "—"' in app
    assert 'emp.department || "—"' in app


def test_directory_redirect_script_maps_legacy_hashes():
    js = read("directory-redirect.js")
    assert 'location.replace("/#sync")' in js
    assert "#gmailPush" in js and "#serverRuleGoogle" in js


def test_google_notice_hash_selects_the_google_tab():
    shell = read("shell.js")
    assert 'serverRuleGoogle: "serverRule"' in shell
    assert "hashForRoute" in shell
    directory = code("directory.js")
    start = directory.index("async function refreshServerRule()")
    body = directory[start:directory.index("async function rotateOrGenerateMarker", start)]
    assert "setServerRuleAvailable(false)" in body
    assert body.index('api("/api/server-rule/status")') < body.index('location.hash === "#serverRuleGoogle"')
    assert 'showServerRulePlatform(google ? "google" : "m365")' in body
    assert "!b.hidden" in read("shell.js")


def test_confirm_modals_share_centered_520_layout():
    css = read("styles.css")
    block = css[css.index("dialog.modal") : css.index(".modal h2")]
    assert "width: min(520px" in block
    assert "margin: auto" in block
    assert "inset: 0" in block
    assert "dialog.modal > *" in css


def test_checkboxes_draw_a_visible_box():
    css = read("styles.css")
    assert "Basecoat zeroes borders" in css
    assert "input[type=\"checkbox\"]:checked" in css
    assert "var(--so-accent)" in css[css.index("input[type=\"checkbox\"]:checked") :][:280]


def test_directory_provider_card_is_compact_and_single_tenant():
    js = code("directory.js")
    css = read("console.css")
    html = read("index.html")
    assert "chosenDirectoryProvider" in js
    assert "chosenDirectoryProvider" in code("overview.js")
    assert "provider-card" in js and "provider-card" in css
    assert "Technical details" in js
    assert "connect-advanced-chevron" in js
    assert ".provider-tech[open] .connect-advanced-chevron" in css
    assert "Safety limits" in js
    assert "provider-limits-row" in css
    assert "provider-sync-reason" in js
    assert "fmtAudit" in js
    assert 'statusPill(p.configured ? "Configured"' in js
    assert "Previous run while credentials were present" in js
    assert "Change directory on Connect" in html
    assert "Connect Microsoft 365 or Google Workspace" not in html.split('id="panel-sync"', 1)[1].split("</section>", 1)[0]
    assert "priorProviderNote" in js
    assert "factsCard" in js
    assert "factsCard(`Rule:" in js
    assert "provider-facts" in js
    assert 'el("dl", "", "provider-facts")' in js
    form = html.split('<form id="serverRuleForm"', 1)[1].split("</form>", 1)[0]
    assert 'class="check"' in form
    assert 'name="legacy_marker_exception"' in form
    assert 'class="form-actions"' in form


def test_signatures_preview_fades_the_cropped_bottom_edge():
    css = read("console.css")
    block = css[css.index(".sig-preview") : css.index(".sig-preview-empty")]
    assert "overflow: hidden" in block
    assert ".sig-preview::after" in css
    assert "linear-gradient(to top" in css


def test_bootstrap_activity_is_humanized():
    assert 'bootstrap: "Workspace created"' in code("audit.js")


@needs_node
def test_chosen_directory_provider_prefers_configured_then_latest_run():
    status = {
        "providers": [
            {
                "provider": "m365",
                "label": "Microsoft 365 (Entra ID)",
                "configured": False,
                "last_run": {"status": "success", "finished_at": "2027-01-01T15:42:01Z"},
            },
            {
                "provider": "google",
                "label": "Google Workspace",
                "configured": True,
                "last_run": {"status": "failed", "finished_at": "2027-01-01T16:00:00Z"},
            },
        ]
    }
    chosen = run_js("overview.js", f"m.chosenDirectoryProvider({json.dumps(status)})")
    assert chosen["provider"] == "google"
    status["providers"][1]["configured"] = False
    chosen = run_js("overview.js", f"m.chosenDirectoryProvider({json.dumps(status)})")
    assert chosen["provider"] == "google"


@needs_node
def test_prior_provider_note_labels_other_idp_runs():
    assert run_js("overview.js", 'm.priorProviderNote("google", "m365")') == " · previous provider"
    assert run_js("overview.js", 'm.priorProviderNote("m365", "m365")') == ""
    assert run_js("overview.js", 'm.priorProviderNote("google", "")') == ""
    assert run_js("audit.js", 'm.auditLabel("bootstrap")') == "Workspace created"
