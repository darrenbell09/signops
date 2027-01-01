"""Studio design invariants for the Phase 6 login / setup shells."""

from app.login_page import LOGIN_CSS, render_login


def test_programmatic_heading_focus_has_no_outline():
    assert 'h1[tabindex="-1"]:focus { outline: none; }' in LOGIN_CSS


def test_provider_error_keeps_exact_brand_labels():
    html = render_login(
        state="provider_error_entra",
        providers=["entra", "google"],
    ).body.decode()
    assert "Sign in with Microsoft" in html
    assert "Sign in with Google" in html
    assert ">Try again<" not in html
    assert 'tabindex="-1" id="loginHeading"' in html


def test_setup_code_error_uses_primary_continue_and_muted_label():
    html = render_login(state="setup", setup_code_error=True).body.decode()
    assert 'class="login-primary-btn"' in html
    assert "Continue" in html
    assert "Setup code" in html
    assert "--login-muted" in LOGIN_CSS
    assert ".login-field" in LOGIN_CSS and "opacity: 1" in LOGIN_CSS


def test_not_configured_open_setup_is_secondary_button():
    html = render_login(state="not_configured", open_setup=True).body.decode()
    assert 'class="login-secondary-btn"' in html
    assert "Open setup" in html
    assert 'login-links"><a href="/setup">Open setup' not in html


def test_not_authorized_account_uses_medium_weight_span():
    html = render_login(
        state="not_authorized_entra",
        account="admin@example.org",
        providers=["entra"],
    ).body.decode()
    assert '<span class="login-account">admin@example.org</span>' in html
    assert ".login-account { font-weight: 500;" in LOGIN_CSS


def test_redirecting_css_keeps_single_row_spinner_and_dim_others_only():
    assert "max-height: 44px" in LOGIN_CSS
    assert "right: 16px" in LOGIN_CSS
    assert '.idp-btn[aria-busy="true"]' in LOGIN_CSS
    assert "opacity: 1" in LOGIN_CSS
    assert '.idp-btn[aria-disabled="true"]:not([aria-busy="true"])' in LOGIN_CSS
    assert "min-height: 100dvh" in LOGIN_CSS
    assert "align-content: safe center" in LOGIN_CSS
    assert "padding: 24px 16px 16vh" in LOGIN_CSS
    assert "label.login-field" in LOGIN_CSS
