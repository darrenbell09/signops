import re

from app.render import (
    LOGO_MAX_HEIGHT,
    LOGO_MAX_WIDTH,
    RenderContext,
    fit_logo_display,
    hidden_dedup_marker_html,
    plain_text_fallback,
    render_signature,
)


def _ctx(**overrides) -> RenderContext:
    base = dict(
        org_name="Acme",
        primary_color="#0B3D2E",
        accent_color="#C45C26",
        font_stack="Arial, Helvetica, sans-serif",
        website_url="https://acme.example",
        logo_url="https://cdn.example/logo.png",
        show_logo=True,
        show_photo=False,
        cta_label="Learn more",
        cta_url="https://acme.example/campaign",
        social_linkedin=True,
        social_x=False,
        social_website=True,
        first_name="Alex",
        last_name="Rivera",
        job_title="Head of IT",
        department="IT",
        email="alex@acme.example",
        phone="+1-555-0100",
        mobile="",
        linkedin_url="https://www.linkedin.com/in/alex",
        x_url="",
        photo_url="",
        legal_html="Confidential. Do not forward.",
        legal_marker="SIGNOPS-LEGAL",
        include_legal=True,
    )
    base.update(overrides)
    return RenderContext(**base)


def test_shared_mailbox_empty_title_and_phone_still_renders():
    html = render_signature(_ctx(first_name="", last_name="", phone="", mobile="", job_title="Shared inbox"))
    assert "Alex Rivera" not in html
    assert "mailto:alex@acme.example" in html
    assert "Head of IT" not in html


def test_render_includes_name_links_cta_and_legal():
    html = render_signature(_ctx())
    assert "Alex Rivera" in html
    assert "mailto:alex@acme.example" in html
    assert "https://www.linkedin.com/in/alex" in html
    assert "Learn more" in html
    assert "Confidential. Do not forward." in html
    assert "SIGNOPS-LEGAL" in html
    assert 'role="presentation"' in html


def test_fit_logo_display_square_and_wide():
    assert fit_logo_display(256, 256) == (60, 60)
    assert fit_logo_display(360, 60) == (180, 30)
    assert fit_logo_display(90, 30) == (90, 30)  # no upscale
    assert fit_logo_display(None, None) == (None, None)
    assert fit_logo_display(0, 10) == (None, None)


def test_logo_square_256_emits_60x60_attrs_and_css_caps():
    html = render_signature(_ctx(logo_src_width=256, logo_src_height=256, website_url=""))
    img = re.search(r"<img [^>]+>", html).group(0)
    assert 'width="60"' in img and 'height="60"' in img
    assert f"max-width:{LOGO_MAX_WIDTH}px" in img
    assert f"max-height:{LOGO_MAX_HEIGHT}px" in img
    assert "width:auto;height:auto" in img
    assert 'width="180"' not in img  # must not stretch a square to full max width


def test_logo_wide_360x60_emits_180x30_attrs():
    html = render_signature(_ctx(logo_src_width=360, logo_src_height=60, website_url=""))
    img = re.search(r"<img [^>]+>", html).group(0)
    assert 'width="180"' in img and 'height="30"' in img
    assert f"max-height:{LOGO_MAX_HEIGHT}px" in img


def test_logo_unknown_size_uses_height_60_without_forced_width():
    html = render_signature(_ctx(website_url=""))  # no logo_src_* → URL-style unknown
    img = re.search(r"<img [^>]+>", html).group(0)
    assert 'height="60"' in img
    assert "width=" not in img.split("style=")[0]  # no HTML width attr before style
    assert f"max-width:{LOGO_MAX_WIDTH}px" in img and f"max-height:{LOGO_MAX_HEIGHT}px" in img


def test_logo_links_to_org_website_when_https():
    html = render_signature(_ctx(logo_src_width=256, logo_src_height=256))
    assert 'href="https://acme.example"' in html
    assert 'target="_blank"' in html
    assert 'rel="noopener noreferrer"' in html
    assert re.search(
        r'<a href="https://acme\.example" target="_blank" rel="noopener noreferrer" '
        r'style="border:0;text-decoration:none;">'
        r'<img src="https://cdn\.example/logo\.png"',
        html,
    )
    assert 'width="60"' in html and 'height="60"' in html


def test_logo_not_wrapped_without_website():
    html = render_signature(_ctx(website_url=""))
    assert "cdn.example/logo.png" in html
    assert "<a href=" not in html.split("cdn.example/logo.png")[0][-80:]
    # Logo img is present without a wrapping anchor immediately before it.
    assert re.search(r'<td style="padding:0 0 10px 0;"><img src="https://cdn\.example/logo\.png"', html)


def test_logo_not_wrapped_for_non_https_website():
    html = render_signature(_ctx(website_url="http://insecure.example"))
    assert re.search(r'<td style="padding:0 0 10px 0;"><img src="https://cdn\.example/logo\.png"', html)


def test_conditional_fields_omit_empty_mobile_and_x():
    html = render_signature(_ctx(mobile="", x_url="", social_x=True))
    assert "Mobile" not in html
    assert ">X<" not in html


def test_legal_can_be_excluded():
    html = render_signature(_ctx(include_legal=False))
    assert "Confidential" not in html
    assert "SIGNOPS-LEGAL" not in html


def test_dedup_marker_outside_visible_legal_font_and_layered_hide():
    """Outlook strips display:none; marker must not sit inside the 10px legal div."""
    html = render_signature(_ctx(legal_html="Unauthorized use is prohibited."))
    # Legal text sits in a paste-safe span inside the legal div; marker is a sibling.
    assert "Unauthorized use is prohibited.</span></div>" in html
    assert "prohibited.SIGNOPS-LEGAL" not in html
    assert "prohibited.</span></div>" in html
    marker_html = hidden_dedup_marker_html("SIGNOPS-LEGAL")
    assert marker_html in html
    assert "font-size:0" in marker_html and "mso-hide:all" in marker_html
    assert "hidden" in marker_html
    # Simulate OWA stripping only display:none from style attributes: remaining CSS still zeros font.
    stripped = re.sub(r"display:\s*none;?", "", marker_html)
    assert "SIGNOPS-LEGAL" in stripped
    assert "font-size:0" in stripped and "mso-hide:all" in stripped


def test_plain_text_fallback():
    text = plain_text_fallback(_ctx())
    assert "Alex Rivera" in text
    assert "Title: Head of IT" in text
    assert "Confidential" in text
    assert "SIGNOPS-LEGAL" not in text
