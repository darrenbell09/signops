"""Empty photo/logo columns must disappear so text is not indented in sent HTML."""

from __future__ import annotations

import re

import pytest

from app.signature_html import sanitize_signature
from app.visual import compile_visual_html, merge_tokens, parse_visual_json, starter_layout
from app.visual_v2_compile import TABLE_WIDTH

BASE = "https://sig.example.com"
VALUES = {
    "primary_color": "#112233",
    "accent_color": "#445566",
    "font_stack": "Arial",
    "brand_name": "Acme",
    "display_name": "Ada L",
    "email": "ada@example.com",
    "job_title": "Engineer",
    "department": "Ops",
    "phone": "555-0100",
    "mobile": "555-0101",
    "office": "HQ",
    "company": "Acme",
    "linkedin_url": "https://www.linkedin.com/in/ada",
    "website_url": "https://acme.example",
}
PHOTO = "https://cdn.example/photo.png"
LOGO = "https://cdn.example/logo.png"


def _stored(doc: dict) -> str:
    html = compile_visual_html(parse_visual_json(doc), public_base_url=BASE)
    clean = sanitize_signature(html, allow_merge_tokens=True)
    assert clean.ok, clean.errors
    return clean.html


def _merge(stored: str, **extra: str) -> str:
    merged = merge_tokens(stored, {**VALUES, **extra})[0]
    # Sent HTML drops merge-only attrs (data-collapse / data-sep).
    return sanitize_signature(merged).html


def _photo_logo_split(left_type: str) -> dict:
    left = {"type": "photo", "source": "person"} if left_type == "photo" else {"type": "logo", "source": "brand"}
    return {
        "schemaVersion": 2,
        "reply": [],
        "newMessage": [{
            "gap": 12,
            "columns": [
                {"width": 22, "blocks": [left]},
                {"width": 78, "blocks": [{"type": "text", "content": "{{display_name}}"}]},
            ],
        }],
    }


@pytest.mark.parametrize("kind,token,url", [
    ("photo", "photo_url", PHOTO),
    ("logo", "logo_url", LOGO),
])
def test_split_image_column_present_vs_absent(kind, token, url):
    stored = _stored(_photo_logo_split(kind))
    present = _merge(stored, **{token: url})
    absent = _merge(stored)

    assert "<img" in present and url in present
    assert 'width="12"' in present
    assert "<img" not in absent
    assert 'width="12"' not in absent
    assert "Ada L" in absent
    assert f'width="{TABLE_WIDTH}"' in absent
    # No leftover empty image-column pixel width from the split.
    assert not re.search(r'width="9\d"', absent)


@pytest.mark.parametrize("name", [
    "classic_logo_details",
    "headshot_brand_rail",
    "executive_multi_office",
    "social_cta",
])
def test_starter_layouts_photo_present_vs_absent(name):
    doc = starter_layout(name)
    stored = _stored(doc)
    present = _merge(stored, photo_url=PHOTO, logo_url=LOGO)
    absent = _merge(stored)

    assert "Ada L" in present and "Ada L" in absent
    assert 'src=""' not in absent
    assert "data-sep" not in absent

    pure_photo_col = bool(re.search(r'<td[^>]*data-collapse="photo_url"[^>]*>', stored))
    if pure_photo_col:
        # Photo-only column + gap must vanish; text must not keep the indented width.
        assert 'data-collapse="photo_url"' not in absent or "<img" not in absent
        assert not re.search(r'<td[^>]*data-collapse="photo_url"', absent)
        assert 'width="12"' not in absent or present.count('width="12"') == absent.count('width="12"')

    if pure_photo_col and "<img" in present:
        assert PHOTO in present
        assert PHOTO not in absent
