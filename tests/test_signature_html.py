"""Signature HTML sanitizer/validator used before any mailbox push."""

from app.render import RenderContext, render_signature
from app.signature_html import (
    content_hash,
    normalize_for_compare,
    sanitize_signature,
    signature_diff,
)


def test_scripts_styles_and_embeds_are_dropped_with_content():
    r = sanitize_signature(
        "<div>ok<script>alert(1)</script><style>p{}</style><iframe src='https://x'>f</iframe>"
        "<svg><a href='https://x'>s</a></svg><noscript>n</noscript></div>"
    )
    assert r.html == "<div>ok</div>"
    assert {"removed_script", "removed_style", "removed_iframe", "removed_svg"} <= set(r.warnings)


def test_void_drop_tags_and_self_closing_script_do_not_swallow_trailing_html():
    """embed/frame must not open drop_depth; <script/> must not leave drop_depth stuck."""
    r = sanitize_signature('<div>a<embed src="x">b<frame src="y">c</div>')
    assert r.html == "<div>abc</div>"
    assert {"removed_embed", "removed_frame"} <= set(r.warnings)
    r = sanitize_signature("<div>before<script/>after</div>")
    assert r.html == "<div>beforeafter</div>"
    assert "removed_script" in r.warnings


def test_event_handlers_and_unknown_attributes_removed():
    r = sanitize_signature('<td onclick="x()" data-x="1" class="c" style="color:red">t</td>')
    assert r.html == '<td style="color:red">t</td>'
    assert "removed_event_handler" in r.warnings


def test_data_collapse_and_sep_survive_for_merge():
    html = (
        '<span data-collapse="linkedin_url" style="color:red">'
        '<a data-collapse="x_url" href="https://x.example">x</a></span>'
        '<span data-sep="1">|</span>'
    )
    r = sanitize_signature(html, allow_merge_tokens=True)
    assert r.ok
    assert 'data-collapse="linkedin_url"' in r.html
    assert 'data-collapse="x_url"' in r.html
    assert 'data-sep="1"' in r.html
    bad = sanitize_signature('<span data-collapse="linkedin_url onerror=x">x</span>')
    assert "data-collapse" not in bad.html


def test_unsafe_links_removed_obfuscated_schemes_included():
    for href in ["javascript:alert(1)", " java\tscript:alert(1)", "data:text/html,x", "vbscript:x"]:
        r = sanitize_signature(f'<a href="{href}">x</a>')
        assert r.html == "<a>x</a>", href
        assert "removed_unsafe_link" in r.warnings


def test_allowed_links_kept_and_http_blocked_by_default():
    links = (
        '<a href="https://a.example">a</a><a href="mailto:x@a.example">m</a>'
        '<a href="tel:+15550100">t</a>'
    )
    assert sanitize_signature(links).ok
    r = sanitize_signature(links + '<a href="http://a.example">h</a>')
    assert "http_link_not_allowed" in r.errors


def test_http_links_can_be_allowed_and_flagged():
    r = sanitize_signature('<a href="http://a.example">h</a>', block_http_links=False)
    assert r.ok and 'href="http://a.example"' in r.html and "http_link" in r.warnings


def test_images_must_be_https():
    for src in ["http://cdn.example/l.png", "data:image/png;base64,AAAA", "cid:logo", "//cdn.example/l.png", "https:///x"]:
        r = sanitize_signature(f'<img src="{src}" alt="x">')
        assert "image_not_https" in r.errors, src
    assert sanitize_signature('<img src="https://cdn.example/l.png" alt="x">').ok


def test_unsafe_css_removed():
    r = sanitize_signature('<div style="background:url(https://t.example/p.gif)">x</div>')
    assert r.html == "<div>x</div>" and "removed_unsafe_style" in r.warnings
    r = sanitize_signature('<div style="width:expression(alert(1))">x</div>')
    assert r.html == "<div>x</div>"


def test_text_and_attributes_are_escaped_and_tags_balanced():
    r = sanitize_signature('<div title="a&quot;b">1 &lt; 2 <b>bold</div><i>open')
    assert r.html == '<div title="a&quot;b">1 &lt; 2 <b>bold</b></div><i>open</i>'


def test_unknown_tags_unwrapped_and_comments_dropped():
    r = sanitize_signature("<custom>keep</custom><!--[if mso]><b>x</b><![endif]-->")
    assert r.html == "keep"


def test_size_and_empty_validation():
    assert "signature_too_large" in sanitize_signature("<div>" + "x" * 10001 + "</div>").errors
    assert "signature_too_large" in sanitize_signature("<div>" + "x" * 200 + "</div>", max_chars=100).errors
    # The configured limit can only tighten Gmail's own 10,000 characters.
    assert "signature_too_large" in sanitize_signature("<div>" + "x" * 10001 + "</div>", max_chars=50000).errors
    assert "empty_signature" in sanitize_signature("<script>x</script>").errors


def test_output_is_deterministic_and_idempotent():
    html = '<table><tr><td style="color:red">A &amp; B</td></tr></table>'
    once = sanitize_signature(html).html
    assert sanitize_signature(once).html == once
    assert content_hash(once) == content_hash(sanitize_signature(html).html)
    assert normalize_for_compare("<div>\n  <b>x</b>\n</div>") == normalize_for_compare("<div><b>x</b></div>")


def test_rendered_signature_passes_unchanged():
    ctx = RenderContext(
        org_name="Acme", primary_color="#0B3D2E", accent_color="#C45C26",
        font_stack="'Segoe UI', Arial, sans-serif", website_url="https://acme.example",
        logo_url="https://cdn.acme.example/logo.png", show_logo=True, show_photo=False,
        cta_label="Visit", cta_url="https://acme.example", social_linkedin=True, social_x=False,
        social_website=True, first_name="Alex", last_name="Rivera", job_title="Engineer",
        department="IT", email="alex@acme.example", phone="+1 555 0100", mobile="",
        linkedin_url="https://www.linkedin.com/in/alex", x_url="", photo_url="",
        legal_html="Confidential.", legal_marker="SIGNOPS-LEGAL",
    )
    rendered = render_signature(ctx)
    r = sanitize_signature(rendered)
    assert r.ok and r.warnings == []
    assert normalize_for_compare(r.html) == normalize_for_compare(rendered)
    assert "SIGNOPS-LEGAL" in r.html and 'src="https://cdn.acme.example/logo.png"' in r.html
    assert 'href="https://acme.example"' in r.html
    assert 'target="_blank"' in r.html and "noopener" in r.html and "noreferrer" in r.html
    assert "font-size:0" in r.html and "mso-hide:all" in r.html
    assert "Confidential.</span></div>" in r.html and "Confidential.SIGNOPS-LEGAL" not in r.html


def test_sanitizer_keeps_safe_anchor_target_rel_and_hidden():
    html = (
        '<a href="https://acme.example" target="_blank" rel="noopener noreferrer" '
        'style="border:0;"><img src="https://cdn.acme.example/l.png" alt="x"></a>'
        '<td hidden style="font-size:0;">SIGNOPS-LEGAL</td>'
    )
    r = sanitize_signature(html)
    assert r.ok
    assert 'target="_blank"' in r.html
    assert 'rel="noopener noreferrer"' in r.html
    assert 'hidden="hidden"' in r.html or " hidden=" in r.html or "<td hidden" in r.html
    assert "SIGNOPS-LEGAL" in r.html


def test_diff_is_tag_per_line_and_capped():
    diff = signature_diff("<div><b>a</b></div>", "<div><b>b</b></div>")
    assert "-a</b>" in diff and "+b</b>" in diff
    big = signature_diff("", "".join(f"<p>{i}</p>" for i in range(500)), max_lines=50)
    assert len(big) == 51 and big[-1].startswith("...")


def test_css_escapes_and_overlay_tricks_are_rejected():
    for style in [
        r"background:\75rl(https://t.example/p.gif)",  # CSS escape for 'url'
        r"width:e\xpression(alert(1))",
        "background:u/**/rl(https://t.example/p.gif)",
        "exp/**/ression(1)",
        'background-image:image-set("https://t.example/p.gif" 1x)',
        "background-image:-webkit-image-set(url(x) 1x)",
        "content:image(https://t.example/p.gif)",
        "background:cross-fade(url(a), url(b), 50%)",
        "position:fixed;top:0;left:0",
        "position: absolute",
        "POSITION:STICKY",
        "behavior:url(x.htc)",
        "-moz-binding:url(x.xml)",
    ]:
        r = sanitize_signature(f"<div style='{style}'>x</div>")
        assert r.html == "<div>x</div>", style
        assert "removed_unsafe_style" in r.warnings
    assert sanitize_signature('<div style="position:relative;color:#333">x</div>').html == (
        '<div style="position:relative;color:#333">x</div>'
    )


def test_duplicate_attributes_keep_only_the_first():
    a = sanitize_signature('<td style="color:red" style="color:blue" width="1" WIDTH="2">x</td>')
    assert a.html == '<td style="color:red" width="1">x</td>'
    # The first value wins even if it is the unsafe one (it is dropped, not replaced).
    b = sanitize_signature('<a href="javascript:x()" href="https://ok.example">x</a>')
    assert b.html == "<a>x</a>"
    c = sanitize_signature('<img src="https://ok.example/a.png" src="http://bad.example/b.png">')
    assert c.ok and c.html == '<img src="https://ok.example/a.png">'
    assert content_hash(a.html) == content_hash(sanitize_signature(a.html).html)
