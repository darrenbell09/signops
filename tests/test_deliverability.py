"""Phase 5 advisory deliverability checks (local/deterministic; never block save)."""

from __future__ import annotations

from app.deliverability import (
    GMAIL_SIGNATURE_WARN_BYTES,
    MAX_HTTPS_LINKS_WARN,
    check_deliverability,
)
from tests.rules_fixtures import AUTH, seed_world


def _codes(warnings: list[dict]) -> set[str]:
    return {w["code"] for w in warnings}


def test_html_too_large_warns_over_10kb():
    big = "<p>" + ("x" * (GMAIL_SIGNATURE_WARN_BYTES + 50)) + "</p>"
    w = check_deliverability(big)
    assert "html_too_large" in _codes(w)
    assert all(x["severity"] == "warn" for x in w)


def test_html_under_10kb_no_size_warning():
    w = check_deliverability("<p>Hello</p>")
    assert "html_too_large" not in _codes(w)


def test_too_many_https_links():
    links = "".join(
        f'<a href="https://example.com/p{i}">L{i}</a> ' for i in range(MAX_HTTPS_LINKS_WARN + 1)
    )
    w = check_deliverability(f"<p>{links}</p>")
    assert "too_many_links" in _codes(w)


def test_mailto_and_tel_excluded_from_link_count():
    bits = [
        '<a href="mailto:a@example.com">a</a>',
        '<a href="tel:+15550100">t</a>',
        '<a href="https://example.com/1">1</a>',
        '<a href="https://example.com/2">2</a>',
        '<a href="https://example.com/3">3</a>',
        '<a href="https://example.com/4">4</a>',
        '<a href="https://example.com/5">5</a>',
    ]
    w = check_deliverability("".join(bits))
    assert "too_many_links" not in _codes(w)


def test_url_shortener_warns():
    w = check_deliverability('<a href="https://bit.ly/abc123">Go</a>')
    assert "url_shortener" in _codes(w)
    w2 = check_deliverability('<a href="https://tinyurl.com/xyz">Go</a>')
    assert "url_shortener" in _codes(w2)


def test_visible_url_mismatch():
    html = '<a href="https://evil.example/phish">https://paypal.com</a>'
    w = check_deliverability(html)
    assert "visible_url_mismatch" in _codes(w)


def test_visible_url_match_ok():
    html = '<a href="https://www.example.com/path">www.example.com</a>'
    w = check_deliverability(html, website_url="https://www.example.com")
    assert "visible_url_mismatch" not in _codes(w)


def test_off_domain_image_host():
    html = '<img src="https://cdn.unrelated.example/logo.png" alt=""/>'
    w = check_deliverability(
        html,
        website_url="https://www.acme.example",
        internal_domains=["acme.example"],
        compact_reply_enabled=True,  # isolate image-host warning
    )
    assert "off_domain_image" in _codes(w)


def test_same_base_domain_image_ok():
    html = '<img src="https://sig.acme.example/logo.png" alt=""/>'
    w = check_deliverability(
        html,
        website_url="https://www.acme.example",
        internal_domains=["acme.example"],
        compact_reply_enabled=True,
    )
    assert "off_domain_image" not in _codes(w)


def test_images_without_compact_warns():
    html = '<img src="https://sig.acme.example/logo.png" alt=""/>'
    w = check_deliverability(
        html,
        website_url="https://www.acme.example",
        compact_reply_enabled=False,
    )
    assert "images_without_compact" in _codes(w)


def test_images_with_compact_no_image_reply_warning():
    html = '<img src="https://sig.acme.example/logo.png" alt=""/>'
    w = check_deliverability(
        html,
        website_url="https://www.acme.example",
        compact_reply_enabled=True,
    )
    assert "images_without_compact" not in _codes(w)


def test_preview_api_includes_deliverability_warnings(client, monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "admin-token-for-tests-0123456789abcdef")
    from app.config import get_settings
    get_settings.cache_clear()
    seed_world()
    # Craft a raw_html template that trips the shortener rule.
    r = client.post("/api/templates", headers=AUTH, json={
        "name": "Deliverability Preview",
        "editor_mode": "raw_html",
        "html_body": '<p><a href="https://bit.ly/demo">Click</a></p>',
        "compact_reply_enabled": True,
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    prev = client.get(f"/api/templates/{tid}/preview", headers=AUTH)
    assert prev.status_code == 200, prev.text
    data = prev.json()
    assert "deliverability_warnings" in data
    assert "url_shortener" in {w["code"] for w in data["deliverability_warnings"]}


def test_check_never_raises_on_garbage():
    assert isinstance(check_deliverability(""), list)
    assert isinstance(check_deliverability("<<<<>>>"), list)
    assert isinstance(check_deliverability(None), list)  # type: ignore[arg-type]
