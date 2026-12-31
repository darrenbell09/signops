"""Paste-safe typography: text styles on inline wrappers, not only on <td>.

Outlook on the web drops td-level font rules when a signature is copied from a
browser and pasted into compose. Spans / anchors must carry the same styles.
"""

from __future__ import annotations

import re

from app.signature_html import sanitize_signature
from app.visual import compile_visual_html, merge_tokens, parse_visual_json
from tests.test_visual_v2_render import BASE, NAME, VALUES, build, doc, sent

GMAIL_BUDGET = 10000


def _strip_td_styles(html: str) -> str:
    """Simulate OWA paste dropping cell-level text styles."""
    return re.sub(r"(<td\b[^>]*?)\sstyle=\"[^\"]*\"", r"\1", html, flags=re.I)


def test_text_block_wraps_content_in_styled_span():
    style = {"fontSize": 20, "fontWeight": 700, "color": "primary", "font": "arial", "lineHeight": 1.4}
    html = build({**NAME, "style": style})
    assert 'font-size:20px' in html and "font-weight:700" in html
    assert re.search(r"<span style=\"[^\"]*font-size:20px[^\"]*\">\{\{display_name\}\}</span>", html)
    # td still carries styles for clients that honour them
    assert re.search(r"<td[^>]*style=\"[^\"]*font-size:20px", html)


def test_linked_text_puts_styles_on_anchor():
    style = {"fontSize": 18, "fontWeight": 700, "color": "primary", "link": "https://example.com/about"}
    html = build({**NAME, "style": style})
    assert re.search(
        r'<a href="https://example\.com/about"[^>]*style="[^"]*font-size:18px[^"]*font-weight:700',
        html,
    )


def test_contact_and_legal_wrap_inline():
    contact = {"type": "contact", "fields": ["email", "phone"], "style": {"fontSize": 12, "color": "ink"}}
    html = build(contact, {"type": "legal", "style": {"fontSize": 10, "color": "muted"}}, include_legal_html="Confidential notice.")
    assert re.search(r"<span style=\"[^\"]*font-size:12px[^\"]*\">[^<]*\{\{email\}\}", html)
    assert re.search(r"<span style=\"[^\"]*font-size:10px[^\"]*\">Confidential notice\.</span>", html)


def test_paste_simulation_keeps_name_typography_without_td_styles():
    style = {"fontSize": 20, "fontWeight": 700, "color": "primary", "font": "arial", "lineHeight": 1.4}
    html = sent({**NAME, "style": style}, display_name="Alex Sample")
    stripped = _strip_td_styles(html)
    assert "font-size:20px" in stripped
    assert "font-weight:700" in stripped
    assert "Alex Sample" in stripped
    # After stripping td styles, the span must still carry the type rules.
    assert re.search(r"<span style=\"[^\"]*font-size:20px[^\"]*\">Alex Sample</span>", stripped)


def test_custom_hex_color_is_accepted_and_emitted():
    raw = parse_visual_json(doc({**NAME, "style": {"color": "#1A6B4F", "fontSize": 16}}))
    style = raw["newMessage"][0]["columns"][0]["blocks"][0]["style"]
    assert style["color"] == "#1A6B4F"
    html = compile_visual_html(raw, public_base_url=BASE)
    assert "color:#1A6B4F" in html


def test_full_and_compact_variants_stay_under_gmail_budget():
    blocks = [
        {**NAME, "style": {"fontSize": 20, "fontWeight": 700, "color": "primary"}},
        {"type": "text", "content": "{{job_title}} · {{department}}", "style": {"fontSize": 13, "color": "muted"}},
        {"type": "contact", "fields": ["email", "phone", "mobile", "website_url"], "layout": "stack"},
        {"type": "social", "networks": ["linkedin", "x", "website"]},
        {"type": "banner", "label": "Book a demo", "href": "https://example.com/demo"},
        {"type": "legal", "style": {"fontSize": 10, "color": "muted"}},
        {"type": "divider"},
    ]
    legal = "Confidential. For licensed users of Example Co only. Do not forward outside the organization."
    full = build(*blocks, include_legal_html=legal)
    compact = build(
        {**NAME, "style": {"fontSize": 14, "fontWeight": 700}},
        {"type": "text", "content": "{{job_title}}", "style": {"fontSize": 12}},
        {"type": "contact", "fields": ["email", "phone"]},
        {"type": "legal", "style": {"fontSize": 10}, "visibility": {"hideOnReply": False}},
        include_legal_html=legal,
        compact=True,
    )
    for label, html in (("full", full), ("compact", compact)):
        stored = sanitize_signature(html, allow_merge_tokens=True)
        assert stored.ok, (label, stored.errors)
        merged = merge_tokens(stored.html, {
            **VALUES,
            "job_title": "Product Lead",
            "department": "Product",
            "phone": "+1 555 0100",
            "mobile": "+1 555 0101",
            "website_url": "https://example.com",
            "linkedin_url": "https://www.linkedin.com/in/example",
            "x_url": "https://x.com/example",
            "logo_url": "https://cdn.example.com/logo.png",
        })[0]
        assert len(merged) <= GMAIL_BUDGET, f"{label} signature is {len(merged)} chars (budget {GMAIL_BUDGET})"
