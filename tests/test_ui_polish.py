"""Console UI polish: contrast tokens, sentence-case actions, directory shell."""

import json

from tests.ui_helpers import code, css_rule, needs_node, read, run_js


def test_muted_is_remapped_to_faint_text_after_basecoat():
    html = read("index.html")
    assert html.index("basecoat.css") < html.index("console.css")
    assert html.index("designer/designer.css") < html.index("console.css")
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
    assert "statusPill(attention.pillLabel, attention.pillKind)" in js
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


def test_signatures_preview_scales_the_whole_signature():
    css = read("console.css")
    block = css[css.index(".sig-preview") : css.index(".sig-preview-empty")]
    assert "overflow: hidden" in block
    assert "scale(var(--sig-scale" in block
    assert ".sig-preview::after" not in css
    assert "fitSignatureThumb" in code("rules.js")
    assert "margin:0" in code("common.js")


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


@needs_node
def test_provider_attention_warns_when_certificate_unreadable():
    bad = {
        "configured": True,
        "warnings": ["M365_CLIENT_CERT_PATH does not point to a readable file."],
    }
    assert run_js("overview.js", f"m.providerAttention({json.dumps(bad)})") == {
        "pillLabel": "Needs attention",
        "pillKind": "warn",
        "certUnreadable": True,
    }
    ok = {"configured": True, "warnings": []}
    assert run_js("overview.js", f"m.providerAttention({json.dumps(ok)})") == {
        "pillLabel": "Configured",
        "pillKind": "ok",
        "certUnreadable": False,
    }
    missing = {"configured": False, "warnings": []}
    assert run_js("overview.js", f"m.providerAttention({json.dumps(missing)})") == {
        "pillLabel": "Not configured",
        "pillKind": "",
        "certUnreadable": False,
    }


def test_directory_sync_cert_callout_and_safety_limits_layout():
    js = code("directory.js")
    css = read("console.css")
    assert "providerAttention" in js
    assert "The Microsoft certificate file can't be read, so the next sync will fail." in js
    assert "Replace the Microsoft certificate" in js
    assert 'href: "/#connect"' in js
    assert "Allow delegate removals above the limit" in js
    assert "Allow Exchange delegate removals above the limit" not in js
    assert "align-items: end" in css[css.index(".provider-limits-row") :][:220]
    assert ".provider-warn" in css


def test_dark_mode_button_tokens_and_signature_actions_row():
    css = read("styles.css")
    assert "--so-primary-btn-text: #FFFFFF" in css
    assert "--so-primary-btn: #F2F4F3" in css
    assert "--so-primary-btn-text: #121715" in css
    assert "--so-btn-secondary-bg: var(--so-surface-2)" in css
    assert "var(--so-primary-btn-text)" in css_rule(".btn.primary")
    assert "--color-primary: var(--so-primary-btn)" in css[css.index("html.dark") :]
    console = read("console.css")
    assert ".btn:not([data-variant])" in console
    assert "appearance: none" in console[console.index(".btn,\n.btn:not([data-variant])") :][:280]
    assert "var(--so-btn-secondary-bg) !important" in console
    assert "var(--so-primary-btn) !important" in console
    assert "var(--so-primary-btn-text) !important" in console
    assert "--so-primary-btn: #F2F4F3" in console
    assert "flex-wrap: nowrap" in console[console.index(".sig-top") :][:280]
    assert ".sig-top > .head-actions" in console


def _contrast_ratio(fg: str, bg: str) -> float:
    def lum(hex_color: str) -> float:
        h = hex_color.lstrip("#")
        channels = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]

        def channel(c: float) -> float:
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        r, g, b = (channel(c) for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    lighter, darker = sorted((lum(fg), lum(bg)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_dark_mode_accent_text_and_muted_pill_contrast():
    css = read("styles.css")
    console = read("console.css")
    dashboard = read("dashboard.css")
    assert "--so-accent-text: #F2F4F3" in css
    assert "--so-accent-text-hover: #FFFFFF" in css
    assert "--so-badge-muted-text: var(--so-ink-2)" in css
    assert "--so-accent-text: #F2F4F3" in console
    assert "#7CC3A2" not in console
    assert "#9FD4BC" not in console
    assert "var(--so-accent-text)" in dashboard[dashboard.index(".link-btn") :][:220]
    assert "color: var(--so-accent-text)" in css_rule("a") or "color: var(--so-accent-text)" in css
    assert "var(--so-badge-muted-text)" in css_rule(".badge")
    # Light ink on dark surface #1C2426 must meet WCAG AA for normal text.
    assert _contrast_ratio("#F2F4F3", "#1C2426") >= 4.5
    assert _contrast_ratio("#C5D0D2", "#2E393C") >= 4.5  # muted pill ink-2 on surface-3
    title_block = console[console.index(".sig-title") : console.index(".sig-top > .head-actions")]
    assert "flex-wrap: wrap" in title_block
    assert "max-width: 28ch" in title_block
    assert "text-overflow: ellipsis" in title_block
    # Title group may shrink; do not force nowrap (that ellipsized "Company standard").
    assert "flex-wrap: nowrap" not in title_block.split("{", 1)[1].split("}", 1)[0]
