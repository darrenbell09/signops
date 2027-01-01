"""Server-rendered /login and /setup pages (Phase 6).

Copy and states come from a fixed server-side list. Never display IdP or query text.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi.responses import HTMLResponse

from app.config import get_settings

# Studio-locked shared provider button shell (light / dark via prefers-color-scheme).
LOGIN_CSS = """
:root {
  color-scheme: light dark;
  --login-bg: #F5F6F5;
  --login-ink: #121715;
  --login-muted: #5C6662;
  --login-faint: #8A938F;
  --login-btn-bg: #FFFFFF;
  --login-btn-border: #747775;
  --login-btn-text: #1F1F1F;
  --login-focus: #0B6E4F;
  --login-logo-ring: transparent;
  --login-font: "Inter", system-ui, sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --login-bg: #111513;
    --login-ink: #F2F4F3;
    --login-muted: #A8B1AD;
    --login-faint: #7A8580;
    --login-btn-bg: #131314;
    --login-btn-border: #8E918F;
    --login-btn-text: #E3E3E3;
    --login-logo-ring: #3A443F;
  }
}
* { box-sizing: border-box; }
html, body { margin: 0; min-height: 100%; background: var(--login-bg); color: var(--login-ink);
  font-family: var(--login-font); }
body { display: flex; justify-content: center; padding: 0 16px; }
.login-main {
  width: 100%; max-width: 360px; margin: 0 auto;
  padding-top: min(18vh, 140px); padding-bottom: 48px;
}
.login-logo {
  width: 40px; height: 40px; display: block;
  border: 1px solid var(--login-logo-ring); border-radius: 8px;
}
.login-gap-24 { height: 24px; }
.login-gap-8 { height: 8px; }
h1 {
  margin: 0; font-size: 24px; font-weight: 600; letter-spacing: -0.02em; line-height: 1.25;
}
.login-help, .login-footer, .login-secondary, .login-host {
  margin: 0; font-size: 14px; line-height: 1.45; color: var(--login-muted); font-weight: 400;
}
.login-secondary { margin-top: 8px; font-size: 13px; }
.login-host { margin-top: 16px; color: var(--login-faint); font-size: 12px; }
.login-notice { margin: 16px 0 0; }
.login-notice h2 {
  margin: 0 0 6px; font-size: 16px; font-weight: 600; letter-spacing: -0.01em;
}
.login-actions { display: grid; gap: 12px; margin: 0; }
.idp-btn {
  display: grid; grid-template-columns: 18px 1fr; align-items: center; gap: 12px;
  min-height: 44px; width: 100%; padding: 0 16px; border-radius: 8px;
  border: 1px solid var(--login-btn-border); background: var(--login-btn-bg);
  color: var(--login-btn-text); font: 500 14px/20px var(--login-font);
  text-decoration: none; cursor: pointer; transition: border-color 140ms ease, transform 140ms ease;
}
.idp-btn span.label { text-align: center; justify-self: center; margin-left: -18px; }
.idp-btn img { width: 18px; height: 18px; display: block; }
.idp-btn:hover { border-color: var(--login-ink); }
.idp-btn:focus-visible {
  outline: 2px solid var(--login-focus); outline-offset: 2px;
}
.idp-btn:active { transform: scale(0.99); }
.idp-btn[aria-disabled="true"], .idp-btn:disabled {
  opacity: 0.55; cursor: not-allowed; pointer-events: none;
}
.idp-btn .spin {
  width: 14px; height: 14px; border: 2px solid var(--login-btn-border);
  border-top-color: var(--login-btn-text); border-radius: 50%;
  animation: login-spin 0.7s linear infinite; justify-self: end;
}
@media (prefers-reduced-motion: reduce) {
  .idp-btn, .idp-btn:active { transition: none; transform: none; }
  .idp-btn .spin { animation: none; border-top-color: var(--login-btn-border);
    background: var(--login-btn-text); width: 8px; height: 8px; border-radius: 50%; border-width: 0; }
}
@keyframes login-spin { to { transform: rotate(360deg); } }
.sr-only {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0;
}
.login-field { display: grid; gap: 8px; margin: 0; }
.login-field input {
  min-height: 44px; width: 100%; padding: 0 12px; border-radius: 8px;
  border: 1px solid var(--login-btn-border); background: var(--login-btn-bg);
  color: var(--login-ink); font: 400 14px/20px var(--login-font);
}
.login-field input:focus-visible {
  outline: 2px solid var(--login-focus); outline-offset: 2px;
}
.login-field[aria-invalid="true"] input { border-color: #B42318; }
.login-links { display: grid; gap: 10px; }
.login-links a {
  color: var(--login-ink); font-size: 14px; font-weight: 500; text-decoration: underline;
  text-underline-offset: 3px;
}
@media (forced-colors: active) {
  .idp-btn, .login-field input { border: 1px solid CanvasText; }
  .idp-btn:focus-visible, .login-field input:focus-visible { outline: 2px solid Highlight; }
}
"""

MS_LOGO = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 21 21" aria-hidden="true">'
    '<rect x="1" y="1" width="9" height="9" fill="#f25022"/>'
    '<rect x="11" y="1" width="9" height="9" fill="#7fba00"/>'
    '<rect x="1" y="11" width="9" height="9" fill="#00a4ef"/>'
    '<rect x="11" y="11" width="9" height="9" fill="#ffb900"/>'
    "</svg>"
)

# Official multicolor G paths (simplified official mark, unaltered colours).
GOOGLE_LOGO = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">'
    '<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 '
    '14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>'
    '<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 '
    '5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>'
    '<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 '
    '16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>'
    '<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 '
    '2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>'
    "</svg>"
)


@dataclass(frozen=True)
class LoginView:
    state: str
    title: str
    heading: str
    body: str
    providers: tuple[str, ...] = ()
    account: str = ""
    secondary: str = ""
    notice_heading: str = ""
    setup_code: bool = False
    setup_code_error: bool = False
    open_setup: bool = False
    retry_provider: str = ""
    use_another: str = ""
    wait_seconds: int | None = None
    autofocus_heading: bool = False


COPY: dict[str, LoginView] = {
    "default": LoginView(
        "default", "Sign in to SignOps — SignOps", "Sign in to SignOps", "",
    ),
    "signed_out": LoginView(
        "signed_out", "Sign in to SignOps — SignOps", "Sign in to SignOps",
        "", notice_heading="", 
    ),
    "session_expired": LoginView(
        "session_expired", "Your session has ended — SignOps", "Your session has ended",
        "Sign in again to continue.", autofocus_heading=True,
    ),
    "access_removed": LoginView(
        "access_removed", "Your access to SignOps was removed — SignOps",
        "Your access to SignOps was removed",
        "Ask your IT team if you still need access. If you use Microsoft, ask them to assign you the SignOps.Admin or SignOps.Viewer role.",
        autofocus_heading=True,
    ),
    "not_authorized_entra": LoginView(
        "not_authorized_entra", "You don't have access to SignOps — SignOps",
        "You don't have access to SignOps",
        "", autofocus_heading=True,
    ),
    "not_authorized_google": LoginView(
        "not_authorized_google", "You don't have access to SignOps — SignOps",
        "You don't have access to SignOps",
        "", autofocus_heading=True,
    ),
    "wrong_org": LoginView(
        "wrong_org", "You don't have access to SignOps — SignOps",
        "You don't have access to SignOps",
        "This account isn't part of the organization that uses this SignOps install. Try another account or contact your IT team.",
        autofocus_heading=True,
    ),
    "provider_error_entra": LoginView(
        "provider_error_entra", "Couldn't sign in with Microsoft — SignOps",
        "Couldn't sign in with Microsoft",
        "The sign-in didn't finish. Try again. If it keeps happening, contact your IT team.",
        retry_provider="entra", autofocus_heading=True,
    ),
    "provider_error_google": LoginView(
        "provider_error_google", "Couldn't sign in with Google — SignOps",
        "Couldn't sign in with Google",
        "The sign-in didn't finish. Try again. If it keeps happening, contact your IT team.",
        retry_provider="google", autofocus_heading=True,
    ),
    "signin_expired": LoginView(
        "signin_expired", "This sign-in attempt has expired — SignOps",
        "This sign-in attempt has expired",
        "Start again to sign in.", autofocus_heading=True,
    ),
    "rate_limited": LoginView(
        "rate_limited", "Too many sign-in attempts — SignOps",
        "Too many sign-in attempts",
        "Wait a few minutes and try again.", autofocus_heading=True,
    ),
    "identity_changed": LoginView(
        "identity_changed", "This account doesn't match — SignOps",
        "This account doesn't match",
        "This account's email matches an existing SignOps user, but it's a different Microsoft or Google identity. Ask your IT team to check it.",
        autofocus_heading=True,
    ),
    "not_configured": LoginView(
        "not_configured", "SignOps isn't set up yet — SignOps",
        "SignOps isn't set up yet",
        "Sign-in hasn't been set up for this install yet. Contact your IT team.",
        secondary="If you manage the server, open the setup page on the server itself, or open setup here and enter the one-time code from the server logs.",
        open_setup=True, autofocus_heading=True,
    ),
    "misconfigured": LoginView(
        "misconfigured", "Sign-in is unavailable — SignOps",
        "Sign-in is unavailable",
        "SignOps can't sign anyone in right now. Contact your IT team.",
        secondary="If you manage the server, check the server logs or run the SignOps recovery command on the server.",
        autofocus_heading=True,
    ),
    "recovery": LoginView(
        "recovery", "Sign-in is being updated — SignOps",
        "Sign-in is being updated",
        "An administrator is updating sign-in for this install. If you manage the server, open setup with the code from the recovery command.",
        open_setup=True, autofocus_heading=True,
    ),
    "setup": LoginView(
        "setup", "Set up SignOps — SignOps", "Set up SignOps",
        "Enter the one-time setup code from the server logs.",
        setup_code=True,
    ),
    "setup_localhost": LoginView(
        "setup_localhost", "Set up SignOps — SignOps", "Set up SignOps",
        "Continue setup for this SignOps install.",
    ),
}


REASON_TO_STATE = {
    "signed_out": "signed_out",
    "session_expired": "session_expired",
    "access_removed": "access_removed",
    "not_authorized": "not_authorized_entra",
    "not_authorized_entra": "not_authorized_entra",
    "not_authorized_google": "not_authorized_google",
    "wrong_org": "wrong_org",
    "provider_error": "provider_error_entra",
    "provider_error_entra": "provider_error_entra",
    "provider_error_google": "provider_error_google",
    "signin_expired": "signin_expired",
    "state_expired": "signin_expired",
    "rate_limited": "rate_limited",
    "identity_changed": "identity_changed",
    "not_configured": "not_configured",
    "misconfigured": "misconfigured",
    "recovery": "recovery",
}


def install_host() -> str:
    try:
        return urlsplit(get_settings().public_base_url.strip()).hostname or ""
    except Exception:
        return ""


def helper_for_providers(providers: list[str]) -> str:
    names = [p.lower() for p in providers]
    if names == ["entra"]:
        return "Use your work or school account."
    if names == ["google"]:
        return "Use your Google Workspace account."
    if set(names) == {"entra", "google"}:
        return "Use your Microsoft work or school account or your Google Workspace account."
    return "Use your work account."


def _escape(value: str) -> str:
    return html.escape(value or "", quote=True)


def _provider_button(provider: str, *, retry: bool = False, select_account: bool = False) -> str:
    if provider == "entra":
        label = "Try again" if retry else "Sign in with Microsoft"
        href = "/auth/login/entra"
        if select_account:
            href += "?prompt=select_account"
        logo = MS_LOGO
    else:
        label = "Try again" if retry else "Sign in with Google"
        href = "/auth/login/google"
        logo = GOOGLE_LOGO
    return (
        f'<a class="idp-btn" href="{_escape(href)}" data-provider="{_escape(provider)}">'
        f"{logo}<span class=\"label\">{_escape(label)}</span></a>"
    )


def render_login(
    *,
    state: str = "default",
    providers: list[str] | None = None,
    account: str = "",
    admin_role: str = "SignOps.Admin",
    viewer_role: str = "SignOps.Viewer",
    setup_code_error: bool = False,
    wait_seconds: int | None = None,
    open_setup: bool | None = None,
    loopback_setup: bool = False,
) -> HTMLResponse:
    providers = [p for p in (providers or []) if p in {"entra", "google"}]
    key = state if state in COPY else "default"
    if key == "setup" and loopback_setup:
        key = "setup_localhost"
    view = COPY[key]

    heading = view.heading
    body = view.body
    title = view.title
    notice_heading = view.notice_heading
    secondary = view.secondary
    show_providers = list(providers)
    actions: list[str] = []

    if key == "default" or key == "signed_out":
        body = helper_for_providers(providers) if providers else "Sign-in hasn't been set up for this install yet. Contact your IT team."
        if not providers:
            key = "not_configured"
            view = COPY[key]
            heading, body, title = view.heading, view.body, view.title
            secondary = view.secondary
        else:
            for p in providers:
                actions.append(_provider_button(p))
        if key == "signed_out":
            notice_heading = "You've signed out."
            body = helper_for_providers(providers)
    elif key == "session_expired":
        for p in providers:
            actions.append(_provider_button(p))
    elif key.startswith("not_authorized"):
        acct = account.strip() or "this account"
        if "google" in key:
            body = (
                f"Google confirmed who you are, but {_escape(acct)} doesn't have access. "
                "Ask your IT team to add you as a SignOps admin or viewer."
            )
            actions.append(_provider_button("google", select_account=True))
        else:
            body = (
                f"Microsoft confirmed who you are, but {_escape(acct)} doesn't have access. "
                f"Ask your IT team to assign you the {_escape(admin_role)} or {_escape(viewer_role)} role, then try again."
            )
            actions.append(_provider_button("entra", select_account=True))
        actions.append('<div class="login-links"><a href="/login">Back to sign in</a></div>')
        show_providers = []
    elif key == "wrong_org" or key == "access_removed" or key == "identity_changed":
        actions.append('<div class="login-links"><a href="/login">Back to sign in</a></div>')
        show_providers = []
    elif key.startswith("provider_error"):
        retry = view.retry_provider
        if retry:
            actions.append(_provider_button(retry, retry=True))
        for p in providers:
            if p != retry:
                actions.append(_provider_button(p))
    elif key == "signin_expired":
        for p in providers:
            actions.append(_provider_button(p))
    elif key == "rate_limited":
        if wait_seconds and wait_seconds > 0:
            body = f"Wait about {int(wait_seconds)} seconds and try again."
        actions.append('<div class="login-links"><a href="/login">Back to sign in</a></div>')
        show_providers = []
    elif key in {"not_configured", "misconfigured", "recovery"}:
        show_setup = view.open_setup if open_setup is None else open_setup
        if show_setup:
            actions.append('<div class="login-links"><a href="/setup">Open setup</a></div>')
        show_providers = []
    elif key in {"setup", "setup_localhost"}:
        if key == "setup_localhost":
            actions.append(
                '<form method="post" action="/api/setup/unlock" class="login-actions">'
                '<button class="idp-btn" type="submit"><span class="label" style="margin-left:0">Continue</span></button>'
                "</form>"
            )
        else:
            err = "That setup code isn't valid or has expired. If you manage the server, run the SignOps recovery command to get a new code." if setup_code_error else ""
            described = ' aria-describedby="setupCodeError" aria-invalid="true"' if setup_code_error else ""
            err_html = (
                f'<p id="setupCodeError" class="login-secondary">{_escape(err)}</p>' if setup_code_error else ""
            )
            actions.append(
                f'<form method="post" action="/api/setup/unlock" class="login-actions">'
                f'<label class="login-field"{described}>Setup code'
                f'<input name="token" type="password" autocomplete="one-time-code" required maxlength="200" />'
                f"</label>{err_html}"
                f'<button class="idp-btn" type="submit"><span class="label" style="margin-left:0">Continue</span></button>'
                f"</form>"
            )
        show_providers = []

    if key not in {"default", "signed_out"} and show_providers and not actions:
        for p in show_providers:
            actions.append(_provider_button(p))

    notice_html = ""
    if notice_heading or (body and key in {"session_expired", "signed_out"} and notice_heading == ""):
        if key == "signed_out":
            notice_html = f'<div class="login-notice" role="status"><p class="login-help">{_escape(notice_heading)}</p></div>'
        elif key == "session_expired":
            notice_html = (
                f'<div class="login-notice" tabindex="-1" id="loginNotice">'
                f"<h2>{_escape(heading)}</h2><p class=\"login-help\">{_escape(body)}</p></div>"
            )
            heading = "Sign in to SignOps"
            body = helper_for_providers(providers)

    if key not in {"session_expired", "signed_out"} and key.startswith("not_authorized") is False:
        pass

    # Denial / error states replace the default heading.
    show_main_heading = key not in {"session_expired"} or True
    if key == "session_expired":
        # Heading already moved into notice; keep Sign in heading above buttons.
        h1 = heading
        help_text = helper_for_providers(providers) if providers else body
        notice_html = (
            f'<div class="login-notice" tabindex="-1" id="loginNotice">'
            f"<h2>Your session has ended</h2>"
            f'<p class="login-help">Sign in again to continue.</p></div>'
        )
    elif key in {
        "not_authorized_entra", "not_authorized_google", "wrong_org", "access_removed",
        "provider_error_entra", "provider_error_google", "signin_expired", "rate_limited",
        "identity_changed", "not_configured", "misconfigured", "recovery",
    }:
        h1 = heading
        help_text = body
        notice_html = ""
    else:
        h1 = heading
        help_text = body

    autofocus = ' tabindex="-1" id="loginHeading"' if view.autofocus_heading or key == "session_expired" else ""
    secondary_html = f'<p class="login-secondary">{_escape(secondary)}</p>' if secondary else ""
    host = install_host()
    host_html = f'<p class="login-host">{_escape(host)}</p>' if host else ""
    footer = '<p class="login-footer">Need access? Contact your IT team.</p>'
    if key in {"setup", "setup_localhost"}:
        footer = ""

    status_line = '<p class="sr-only" role="status" id="loginStatus"></p>'

    body_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{_escape(title)}</title>
<link rel="icon" type="image/svg+xml" href="/static/logo.svg"/>
<link rel="stylesheet" href="/static/styles.css"/>
<style>{LOGIN_CSS}</style>
</head>
<body>
<main class="login-main">
  <img class="login-logo" src="/static/logo.svg" width="40" height="40" alt=""/>
  <div class="login-gap-24"></div>
  <h1{autofocus}>{_escape(h1)}</h1>
  <div class="login-gap-8"></div>
  <p class="login-help">{help_text if key.startswith("not_authorized") else _escape(help_text)}</p>
  {secondary_html}
  {notice_html}
  <div class="login-gap-24"></div>
  <div class="login-actions">{''.join(actions)}</div>
  {status_line}
  <div class="login-gap-24"></div>
  {footer}
  {host_html}
</main>
<script src="/static/login.js" defer></script>
</body>
</html>"""
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    return HTMLResponse(body_html, headers=headers)


def login_redirect(reason: str = "") -> HTMLResponse | str:
    """Path for RedirectResponse; reason must be an allowlisted code."""
    if reason and reason in REASON_TO_STATE:
        return f"/login?reason={reason}"
    return "/login"


SETUP_WIZARD_JS = """
(function () {
  function csrfHeaders() {
    return { "Content-Type": "application/json", "Accept": "application/json" };
  }
  function showError(el, message) {
    if (!el) return;
    el.textContent = message || "";
    el.hidden = !message;
  }
  var urlForm = document.getElementById("setupUrlForm");
  if (urlForm) {
    urlForm.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var err = document.getElementById("setupUrlError");
      var url = (document.getElementById("publicBaseUrl") || {}).value || "";
      fetch("/api/setup/url", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
        body: JSON.stringify({ public_base_url: url, allowed_hosts: "" })
      }).then(function (res) {
        return res.json().then(function (body) {
          if (!res.ok) {
            showError(err, (body && body.detail && body.detail.message) || "Could not save the address.");
            return;
          }
          window.location.reload();
        });
      }).catch(function () { showError(err, "Could not save the address."); });
    });
  }
  var providerSelect = document.getElementById("idpProvider");
  function syncProviderFields() {
    var p = providerSelect ? providerSelect.value : "entra";
    document.querySelectorAll("[data-provider-fields]").forEach(function (node) {
      node.hidden = node.getAttribute("data-provider-fields") !== p;
    });
  }
  if (providerSelect) {
    providerSelect.addEventListener("change", syncProviderFields);
    syncProviderFields();
  }
  var signinForm = document.getElementById("setupSigninForm");
  if (signinForm) {
    signinForm.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var err = document.getElementById("setupSigninError");
      var provider = (document.getElementById("idpProvider") || {}).value || "entra";
      var payload = {
        provider: provider,
        entra_tenant_id: (document.getElementById("entraTenantId") || {}).value || "",
        entra_client_id: (document.getElementById("entraClientId") || {}).value || "",
        entra_client_secret: (document.getElementById("entraClientSecret") || {}).value || "",
        google_client_id: (document.getElementById("googleClientId") || {}).value || "",
        google_client_secret: (document.getElementById("googleClientSecret") || {}).value || "",
        google_hosted_domains: (document.getElementById("googleHostedDomains") || {}).value || "",
        admin_emails: (document.getElementById("adminEmails") || {}).value || ""
      };
      fetch("/api/setup/signin", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
        body: JSON.stringify(payload)
      }).then(function (res) {
        return res.json().then(function (body) {
          if (!res.ok) {
            showError(err, (body && body.detail && body.detail.message) || "Could not save sign-in settings.");
            return;
          }
          window.location.reload();
        });
      }).catch(function () { showError(err, "Could not save sign-in settings."); });
    });
  }
  var finishBtn = document.getElementById("setupFinish");
  if (finishBtn) {
    finishBtn.addEventListener("click", function () {
      var err = document.getElementById("setupFinishError");
      fetch("/api/setup/finish", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
        body: "{}"
      }).then(function (res) {
        return res.json().then(function (body) {
          if (!res.ok) {
            showError(err, (body && body.detail && body.detail.message) || "Could not finish setup.");
            return;
          }
          window.location.href = "/login";
        });
      }).catch(function () { showError(err, "Could not finish setup."); });
    });
  }
})();
"""


def render_setup_wizard(
    *,
    step: str,
    public_base_url: str = "",
    provider: str = "",
    signin_verified: bool = False,
    env_overrides: list[str] | None = None,
    recovery: bool = False,
) -> HTMLResponse:
    """Server-rendered single-IdP setup after unlock. No password or admin-token screens."""
    env_overrides = env_overrides or []
    title = "Set up SignOps — SignOps"
    heading = "Set up SignOps"
    body = "Confirm the SignOps address, connect Microsoft or Google, then test sign-in as an administrator."
    if recovery:
        body = "Recovery is open. Update sign-in, test with an administrator account, then finish."

    sections: list[str] = []
    if env_overrides:
        sections.append(
            '<p class="login-secondary" role="status">Server environment overrides wizard settings: '
            + _escape(", ".join(env_overrides))
            + ". Change those on the server before continuing.</p>"
        )

    if step in {"unlocked", "pending"}:
        sections.append(
            '<form id="setupUrlForm" class="login-actions">'
            '<label class="login-field">SignOps address'
            f'<input id="publicBaseUrl" name="public_base_url" type="url" required maxlength="300" '
            f'value="{_escape(public_base_url)}" placeholder="https://signops.example.org"/>'
            "</label>"
            '<p id="setupUrlError" class="login-secondary" hidden></p>'
            '<button class="idp-btn" type="submit"><span class="label" style="margin-left:0">Continue</span></button>'
            "</form>"
        )
    elif step in {"url_confirmed", "signin_configured", "signin_verified"}:
        if step == "url_confirmed":
            sections.append(
                '<form id="setupSigninForm" class="login-actions">'
                '<label class="login-field">Identity provider'
                '<select id="idpProvider" name="provider">'
                '<option value="entra">Microsoft (Entra ID)</option>'
                '<option value="google">Google Workspace</option>'
                "</select></label>"
                '<div data-provider-fields="entra">'
                '<label class="login-field">Tenant ID<input id="entraTenantId" type="text" maxlength="64" autocomplete="off"/></label>'
                '<label class="login-field">Client ID<input id="entraClientId" type="text" maxlength="64" autocomplete="off"/></label>'
                '<label class="login-field">Client secret<input id="entraClientSecret" type="password" maxlength="500" autocomplete="new-password"/></label>'
                "</div>"
                '<div data-provider-fields="google" hidden>'
                '<label class="login-field">Client ID<input id="googleClientId" type="text" maxlength="200" autocomplete="off"/></label>'
                '<label class="login-field">Client secret<input id="googleClientSecret" type="password" maxlength="500" autocomplete="new-password"/></label>'
                '<label class="login-field">Workspace domain<input id="googleHostedDomains" type="text" maxlength="500" placeholder="example.org" autocomplete="off"/></label>'
                "</div>"
                '<label class="login-field">Admin emails (optional, comma-separated)'
                '<input id="adminEmails" type="text" maxlength="2000" placeholder="admin@example.org" autocomplete="off"/>'
                "</label>"
                '<p class="login-secondary">After saving, SignOps shows the redirect URI you must register for the provider you chose.</p>'
                '<p id="setupSigninError" class="login-secondary" hidden></p>'
                '<button class="idp-btn" type="submit"><span class="label" style="margin-left:0">Save sign-in</span></button>'
                "</form>"
            )
        else:
            test_provider = provider if provider in {"entra", "google"} else "entra"
            label = "Sign in with Microsoft" if test_provider == "entra" else "Sign in with Google"
            redirect_uri = f"{public_base_url.rstrip('/')}/auth/callback/{test_provider}"
            sections.append(
                f'<p class="login-help">Register this redirect URI: <code>{_escape(redirect_uri)}</code></p>'
                f'<div class="login-actions"><a class="idp-btn" href="/auth/login/{_escape(test_provider)}">'
                f'{"MS_LOGO" if test_provider == "entra" else "GOOGLE_LOGO"}'
                f'<span class="label">{_escape(label)}</span></a></div>'.replace(
                    "MS_LOGO", MS_LOGO
                ).replace("GOOGLE_LOGO", GOOGLE_LOGO)
            )
            if signin_verified or step == "signin_verified":
                sections.append(
                    '<p class="login-help" role="status">Administrator sign-in verified.</p>'
                    '<div class="login-actions">'
                    '<button class="idp-btn" type="button" id="setupFinish">'
                    '<span class="label" style="margin-left:0">Finish setup</span></button></div>'
                    '<p id="setupFinishError" class="login-secondary" hidden></p>'
                )
            else:
                sections.append(
                    '<p class="login-secondary">Test sign-in with an administrator account, then finish.</p>'
                )
    else:
        sections.append(
            '<p class="login-help">Continue setup from the current step.</p>'
            '<div class="login-links"><a href="/setup">Refresh</a></div>'
        )

    host = install_host()
    host_html = f'<p class="login-host">{_escape(host)}</p>' if host else ""
    body_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{_escape(title)}</title>
<link rel="icon" type="image/svg+xml" href="/static/logo.svg"/>
<link rel="stylesheet" href="/static/styles.css"/>
<style>{LOGIN_CSS}
select {{ min-height: 44px; width: 100%; padding: 0 12px; border-radius: 8px;
  border: 1px solid var(--login-btn-border); background: var(--login-btn-bg);
  color: var(--login-ink); font: 400 14px/20px var(--login-font); }}
code {{ font-size: 12px; word-break: break-all; }}
</style>
</head>
<body>
<main class="login-main">
  <img class="login-logo" src="/static/logo.svg" width="40" height="40" alt=""/>
  <div class="login-gap-24"></div>
  <h1 tabindex="-1" id="loginHeading">{_escape(heading)}</h1>
  <div class="login-gap-8"></div>
  <p class="login-help">{_escape(body)}</p>
  <div class="login-gap-24"></div>
  {''.join(sections)}
  <div class="login-gap-24"></div>
  {host_html}
</main>
<script>{SETUP_WIZARD_JS}</script>
</body>
</html>"""
    return HTMLResponse(body_html, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
