"""Security follow-ups: CSP + nosniff on every response, https-only person/template links,
and stored legal HTML never executes in the console (rendered only in sandbox="" iframes)."""

import pytest

from app.render import RenderContext, render_signature
from app.security_headers import ADDIN_HTML_CSP, ADDIN_HTML_PATH, CSP


@pytest.mark.parametrize("path", ["/", "/directory", "/static/app.js", "/api/health", "/nope-404"])
def test_every_response_carries_csp_and_nosniff(client, path):
    r = client.get(path)
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"


def test_host_refusals_carry_the_headers_too(client):
    r = client.get("/api/health", headers={"host": "evil.example"})
    assert r.status_code == 400
    assert r.headers["content-security-policy"] == CSP


def test_csp_directives():
    d = dict((part.split(" ", 1) + [""])[:2] for part in CSP.split("; "))
    assert d["default-src"] == "'self'"
    assert d["script-src"] == "'self'"  # no 'unsafe-inline' / 'unsafe-eval' for scripts
    assert d["object-src"] == "'none'"
    assert d["base-uri"] == "'none'"
    assert d["frame-ancestors"] == "'none'"
    assert d["style-src"] == "'self' 'unsafe-inline'"
    assert d["font-src"] == "'self'"
    assert d["img-src"] == "'self' https: data:"
    assert d["form-action"] == "'self'"
    assert "googleapis" not in CSP and "gstatic" not in CSP
    assert "frame-src" not in d  # srcdoc previews inherit the policy; default-src covers the rest
    # Console must stay locked down even though commands.html allows Office CDNs.
    assert "appsforoffice.microsoft.com" not in CSP
    assert "ajax.aspnetcdn.com" not in CSP
    assert "res.cdn.office.net" not in CSP


def test_commands_html_csp_allows_office_cdns_without_framing_deny(client):
    """Outlook Android WebView needs Office CDN script/connect hosts and must not get XFO DENY."""
    from app.security_headers import header_pairs

    d = dict((part.split(" ", 1) + [""])[:2] for part in ADDIN_HTML_CSP.split("; "))
    assert "appsforoffice.microsoft.com" in d["script-src"]
    assert "ajax.aspnetcdn.com" in d["script-src"]
    assert "res.cdn.office.net" in d["script-src"]
    assert "'unsafe-inline'" in d["script-src"]
    assert "appsforoffice.microsoft.com" in d["connect-src"]
    assert "ajax.aspnetcdn.com" in d["connect-src"]
    assert "res.cdn.office.net" in d["connect-src"]
    assert "login.microsoftonline.com" in d["connect-src"]
    pairs = dict(header_pairs(ADDIN_HTML_PATH))
    assert pairs["Content-Security-Policy"] == ADDIN_HTML_CSP
    assert "X-Frame-Options" not in pairs
    # Live middleware: console routes still DENY + strict CSP.
    for path in ("/", "/directory"):
        r = client.get(path)
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["content-security-policy"] == CSP
        assert "'unsafe-inline'" not in dict(
            (p.split(" ", 1) + [""])[:2] for p in r.headers["content-security-policy"].split("; ")
        ).get("script-src", "")


def test_console_pages_load_nothing_third_party():
    from pathlib import Path
    import re

    static = Path(__file__).resolve().parent.parent / "static"
    for page in ("index.html", "directory.html"):
        html = (static / page).read_text()
        assert not re.search(r'(?:href|src)="(?:https?:)?//', html), page
    css = (static / "styles.css").read_text()
    assert "@import" not in css and not re.search(r"url\(\s*['\"]?(?:https?:)?//", css)


def _ctx(**kw):
    base = dict(
        org_name="Acme", primary_color="#0B3D2E", accent_color="#C45C26", font_stack="Arial",
        website_url="https://acme.example", logo_url="", show_logo=False, show_photo=False,
        cta_label="Book a demo", cta_url="https://acme.example/demo", social_linkedin=True, social_x=True,
        social_website=True, first_name="Ada", last_name="L", job_title="", department="",
        email="ada@acme.example", phone="", mobile="", linkedin_url="https://linkedin.com/in/ada",
        x_url="https://x.com/ada", photo_url="", legal_html="", legal_marker="",
    )
    base.update(kw)
    return RenderContext(**base)


def test_https_links_render():
    html = render_signature(_ctx())
    for href in ("https://linkedin.com/in/ada", "https://x.com/ada", "https://acme.example/demo",
                 "https://acme.example"):
        assert f'href="{href}"' in html


@pytest.mark.parametrize("bad", [
    "javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,<script>alert(1)</script>",
    "http://linkedin.com/in/ada", "//evil.example/x", "/relative", "vbscript:x", "https:///nohost", "ftp://x",
])
@pytest.mark.parametrize("field", ["linkedin_url", "x_url", "cta_url", "website_url"])
def test_non_https_links_are_dropped(field, bad):
    html = render_signature(_ctx(**{field: bad}))
    assert bad.strip() not in html and "javascript:" not in html.lower()
    label = {"linkedin_url": ">LinkedIn<", "x_url": ">X<", "cta_url": ">Book a demo<",
             "website_url": ">Website<"}[field]
    assert label not in html  # the link is not rendered at all


def test_https_check_is_case_insensitive_on_the_scheme():
    assert 'href="HTTPS://x.com/ada"' in render_signature(_ctx(x_url="HTTPS://x.com/ada"))


def test_plain_text_fallback_drops_non_https_website():
    from app.render import plain_text_fallback

    assert "Web: https://acme.example" in plain_text_fallback(_ctx())
    assert "Web:" not in plain_text_fallback(_ctx(website_url="javascript:alert(1)"))


def test_unhandled_exception_500_is_generic_and_carries_the_headers(client, monkeypatch):
    """ServerErrorMiddleware sits outside SecurityHeadersMiddleware; the Exception handler must
    add CSP and nosniff itself and must not leak the exception."""
    from fastapi.testclient import TestClient

    from app import main
    from tests.rules_fixtures import ADMIN, AUTH

    def boom(*_a, **_k):
        raise RuntimeError("SECRET-DETAIL /home/box/secret.json")

    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN)
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr(main.services, "get_or_bootstrap_org", boom)
    # Not used as a context manager: the app is already started by the client fixture.
    r = TestClient(main.app, raise_server_exceptions=False).get("/api/org", headers=AUTH)
    assert r.status_code == 500
    assert r.text == "Internal Server Error"
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "SECRET" not in r.text and "RuntimeError" not in r.text and "Traceback" not in r.text
