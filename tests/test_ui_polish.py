"""Console UI polish: contrast tokens, sentence-case actions, directory shell."""

from tests.ui_helpers import code, css_rule, read


def test_muted_is_remapped_to_faint_text_after_basecoat():
    html = read("index.html")
    assert html.index("basecoat.css") < html.index("console.css")
    assert "--muted: var(--so-faint)" in read("console.css")
    assert "color: var(--so-faint)" in css_rule(".brand-tag")
    assert "opacity: 1" in css_rule(".brand-tag")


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
