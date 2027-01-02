"""Schema-2 validation, compiler output and the send path."""

import json
import re

import pytest

from app import models, services
from app.signature_html import sanitize_signature
from app.visual import VisualValidationError, compile_visual_html, merge_tokens, parse_visual_json
from app.visual_assets import local_asset_ref
from app.visual_v2_parse import SOCIAL_NETWORKS
from tests.rules_fixtures import AUTH, seed_world, session

BASE = "https://sig.example.com"
VALUES = {"primary_color": "#112233", "accent_color": "#445566", "font_stack": "Arial", "brand_name": "Acme",
          "display_name": "Ada L", "email": "ada@example.com"}


def doc(*blocks, reply=(), row=None, col=None):
    def rows(items):
        return [{"columns": [{"blocks": list(items), **(col or {})}], **(row or {})}]
    return {"schemaVersion": 2, "newMessage": rows(blocks), "reply": rows(reply)}


def build(*blocks, base=BASE, **kw):
    opts = {k: kw.pop(k) for k in ("reply", "row", "col") if k in kw}
    return compile_visual_html(parse_visual_json(doc(*blocks, **opts)), public_base_url=base, **kw)


def sent(*blocks, **values):
    stored = sanitize_signature(build(*blocks), allow_merge_tokens=True)
    assert stored.ok, stored.errors
    return sanitize_signature(merge_tokens(stored.html, {**VALUES, **values})[0]).html


NAME = {"type": "text", "content": "{{display_name}}"}


@pytest.mark.parametrize("href", [
    "http://example.com", "javascript:alert(1)", "data:text/html,x", "mailto:a@example.com", "tel:+1555",
    "//example.com", "/assets/1/a.png", "https://user@example.com", "https://{{first_name}}.example.com",
    "{{first_name}}", "{{nope}}", "https:example.com",
])
def test_links_must_be_https_or_a_link_field(href):
    for block in ({"type": "banner", "href": href}, {**NAME, "style": {"link": href}}, {"type": "logo", "href": href}):
        with pytest.raises(VisualValidationError):
            parse_visual_json(doc(block))


@pytest.mark.parametrize("src", ["/assets/1/../2/a.png", "/assets/1/a/b.png", "/assets//2/a.png", "/assets/%32/a.png",
                                 "/static/x.png", "mailto:a@b.c", "{{website_url}}", "/assets/1/a.png?x=1",
                                 "https://e.com/{{first_name}}/a.png", "https://%65.com/a.png"])
def test_image_sources_are_strict(src):
    with pytest.raises(VisualValidationError):
        parse_visual_json(doc({"type": "banner", "mode": "image", "imageUrl": src}))


@pytest.mark.parametrize("bad", [
    {"type": ["text"]}, {"type": "contact", "fields": [["email"]]}, {**NAME, "external_only": 1},
    {"type": "social", "networks": [{"network": "github", "link": {"kind": "token", "token": "github_url"}}]},
    {"type": "social", "networks": [{"network": "x", "link": {"kind": "token", "token": "email"}}]},
    {"type": "logo", "logo_asset_id": 10**30}, {"type": "logo", "logo_asset_id": [1]},
])
def test_malformed_blocks_are_refused(bad):
    with pytest.raises(VisualValidationError):
        parse_visual_json(doc(bad))


@pytest.mark.parametrize("raw", ["[" * 50000, '{"version":1,"root":[],"blocks":{"a":{"type":[]}}}',
                                 '{"version":1,"root":[],"blocks":{"a":{"type":"columns","props":{"columns":[{"children":["b"]}]}},"b":{"type":[]}}}',
                                 '{"version":1,"root":[],"blocks":{"a":{"type":"columns","props":{"columns":[{"children":["b"]}]}},"b":5}}',
                                 '{"version":1,"root":[],"blocks":{"a":{"type":"columns","props":{"columns":[{"children":["b"]}]}},"b":{"type":"cta","props":[1]}}}',
                                 '{"schemaVersion":2,"name":"\\ud800","newMessage":[],"reply":[]}'])
def test_malformed_json_is_refused(raw):
    with pytest.raises(VisualValidationError):
        parse_visual_json(raw)


def test_normalized_size_is_capped():
    with pytest.raises(VisualValidationError):
        parse_visual_json({"schemaVersion": 2, "newMessage": [{}] * 320, "reply": [{}] * 320})


def test_odd_style_values_fall_back_to_defaults():
    raw = json.dumps(doc({**NAME, "style": {"color": [], "fontSize": float("inf"), "lineHeight": float("nan")}}))
    style = parse_visual_json(raw)["newMessage"][0]["columns"][0]["blocks"][0]["style"]
    assert (style["color"], style["fontSize"], style["lineHeight"]) == ("ink", 13, 1.4)


def test_text_and_box_styles_reach_the_output():
    style = {"align": "center", "lineHeight": 2, "letterSpacing": 1, "font": "georgia", "fontSize": 14, "fontWeight": 600}
    html = build({**NAME, "style": style, "spacing": {"padding": 6}}, row={"background": "#EEEEEE"},
                 col={"borderWidth": 2, "borderColor": "#123456"})
    for part in ('align="center"', "line-height:28px", "letter-spacing:1px", "Georgia", "font-weight:600",
                 "padding:6px 6px", 'bgcolor="#EEEEEE"', "border:2px solid #123456"):
        assert part in html


def test_images_and_buttons_follow_their_settings():
    html = build({"type": "logo", "width": 90, "radius": 4, "href": ""},
                 {"type": "banner", "label": "Go", "background": "primary", "href": "https://e.com"})
    assert 'width="90"' in html and "border-radius:4px" in html and "{{website_url}}" not in html
    assert 'bgcolor="{{primary_color}}"' in html
    assert build({"type": "photo", "source": "custom", "src": ""}).count("<img") == 0


def test_widths_fit_inside_a_column():
    raw = {"schemaVersion": 2, "reply": [], "newMessage": [{"columns": [
        {"width": 25, "blocks": [{"type": "divider"}, {"type": "banner", "mode": "image", "imageUrl": "https://e.com/b.png"}]},
        {"width": 75, "blocks": [NAME]}]}]}
    html = compile_visual_html(parse_visual_json(raw), public_base_url=BASE)
    assert html.count('width="117"') == 3


@pytest.mark.parametrize("kind,folder", [("brand", "brand"), ("mono", "mono/accent"), ("badge-circle", "white"), ("badge-square", "white")])
def test_every_network_and_icon_style_uses_a_served_png(client, kind, folder):
    items = [{"network": n, "link": {"kind": "url", "url": f"https://e.com/{n}"}} for n in SOCIAL_NETWORKS]
    html = build({"type": "social", "networks": items, "iconStyle": kind, "color": "accent"})
    for n in SOCIAL_NETWORKS:
        path = f"/static/designer/social/{folder}/{n}.png"
        assert BASE + path in html
        assert client.get(path).status_code == 200
    assert sanitize_signature(html, allow_merge_tokens=True).ok


def test_social_badges_stay_square_after_merge():
    html = sent({
        "type": "social",
        "iconStyle": "badge-circle",
        "size": 26,
        "networks": ["linkedin", "x", "website"],
    }, linkedin_url="https://www.linkedin.com/in/ada", website_url="https://acme.example", x_url="https://x.com/ada")
    badges = re.findall(r'<td class="so-badge"[^>]*>', html)
    assert badges
    for badge in badges:
        width = re.search(r'width="(\d+)"', badge)
        height = re.search(r'height="(\d+)"', badge)
        assert width and height and width.group(1) == height.group(1)
        assert f"width:{width.group(1)}px" in badge and f"height:{height.group(1)}px" in badge


def test_social_falls_back_to_text_without_an_https_base():
    html = build({"type": "social", "networks": ["linkedin"]}, base="http://intranet.example")
    assert ">LinkedIn</a>" in html and "<img" not in html


def test_output_is_table_based():
    html = build(NAME, {"type": "spacer"}, {"type": "legal"}, {"type": "divider"}, include_legal_html="N")
    assert "a<br>b" in sent({"type": "text", "content": "a\nb"})
    # Dark-mode meta/style prefix, then a root table (no free-floating <div>).
    assert "<div" not in html and "<table" in html
    assert html.lstrip().startswith("<meta") or html.startswith("<table")


def test_empty_fields_collapse_with_their_separators():
    contact = {"type": "contact", "fields": ["email", "phone", "mobile"], "separator": " · ", "labelStyle": "full"}
    html = sent(contact, mobile="555")
    assert html.count("·") == 1 and "Phone" not in html
    # Collapse markers are gone after merge; dark-mode CSS may still mention data-ogsc.
    assert "data-collapse" not in html and "data-sep" not in html
    stacked = sent({**contact, "layout": "stack"}, mobile="555")
    assert stacked.count("<br>") == 1
    joined = sent({"type": "text", "content": "{{job_title}} · {{department}}"}, department="Ops")
    assert "Ops" in joined and "·" not in joined
    assert "<tr" not in sent({"type": "text", "content": "{{job_title}}"})
    assert "<td" not in sent({"type": "social", "networks": ["linkedin"]})


def test_columns_without_content_collapse():
    raw = {"schemaVersion": 2, "reply": [], "newMessage": [{"gap": 12, "columns": [
        {"width": 20, "blocks": [{"type": "photo", "source": "person"}]}, {"width": 80, "blocks": [NAME]}]}]}
    stored = sanitize_signature(compile_visual_html(parse_visual_json(raw), public_base_url=BASE), allow_merge_tokens=True).html
    with_photo = merge_tokens(stored, {**VALUES, "photo_url": "https://e.com/p.png"})[0]
    assert 'width="12"' in with_photo and "<img" in with_photo
    bare = merge_tokens(stored, VALUES)[0]
    assert 'width="12"' not in bare and bare.count("<table") == 3 and "Ada L" in bare
    # Surviving text column spans the full signature width (no reserved empty photo slot).
    assert 'width="480"' in bare and 'width="374"' not in bare


def test_invalid_image_values_are_dropped():
    html, missing = merge_tokens('<img src="{{cta_url}}">', {"cta_url": "http://x.com", "logo_url": "https://a.b", "photo_url": "https://a.b"})
    assert html == "" and missing == ["cta_url"]


def test_merged_values_cannot_inject_markup_or_tokens():
    html = sent({"type": "text", "content": "Hi {{job_title}}"}, {"type": "logo", "alt": "{{job_title}}"},
                job_title='"><b>{{email}}</b>', logo_url="https://e.com/l.png")
    assert "<b>" not in html and "ada@example.com" not in html


def test_empty_reply_falls_back_and_honours_hide_on_reply():
    hidden = {"type": "text", "content": "HIDDEN", "visibility": {"hideOnReply": True}}
    html = build(NAME, hidden, compact=True)
    assert "{{display_name}}" in html and "HIDDEN" not in html


def test_asset_refs_only_cover_this_install():
    assert local_asset_ref("/assets/2/a.png", BASE) == "2/a.png"
    assert local_asset_ref(BASE + "/x/../assets/2/a.png", BASE) == "2/a.png"
    assert local_asset_ref("https://SIG.example.com./%61ssets/2/a.png", BASE) == "2/a.png"
    assert local_asset_ref("https://ｓig.example.com/assets/2/a.png", BASE) == "2/a.png"
    assert local_asset_ref("https://cdn.example.org/assets/2/a.png", BASE) is None
    with pytest.raises(ValueError):
        local_asset_ref(BASE + "/assets/2/a/b.png", BASE)


def create(env, design, **extra):
    r = env.post("/api/templates", headers=AUTH, json={"name": "T", "editor_mode": "visual", "visual_json": json.dumps(design), **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_cross_org_images_are_refused_and_foreign_cdns_allowed(env):
    seed_world()
    for src, status in (("/assets/999/a.png", 422), ("https://testserver/assets/999/a.png", 422),
                        ("https://cdn.example.org/assets/999/a.png", 200)):
        design = doc({"type": "logo", "source": "custom", "src": src})
        r = env.post("/api/templates", headers=AUTH, json={"name": src, "editor_mode": "visual", "visual_json": json.dumps(design)})
        assert r.status_code == status, r.text


def test_client_html_is_ignored_and_legal_is_read_at_send_time(env):
    world = seed_world()
    legal = {"type": "legal", "content": "CLIENT LEGAL"}
    saved = create(env, doc(NAME, legal, reply=[NAME, legal]), html_body="<p>CLIENT</p>", compact_html="<p>CLIENT</p>",
                   compact_reply_enabled=True, compact_include_legal=True)
    assert "CLIENT" not in saved["html_body"] + saved["compact_html"] + saved["visual_json"]
    marker = "SIGNOPSLEGAL" + "A" * 16
    db = session()
    org = db.get(models.Organization, world["org_id"])
    org.legal_marker = marker
    db.get(models.LegalNotice, saved["legal_notice_id"]).body_html = "<p>FRESH NOTICE</p>"
    emp = db.get(models.Employee, world["ids"]["g0@acme.example"])
    tpl = db.get(models.SignatureTemplate, saved["id"])
    tpl.compact_html = "<p>CLIENT</p>"
    db.commit()
    for variant in ("full", "compact"):
        html = services.render_employee(db, org, emp, variant=variant, deploy=False, template_override=tpl)["html"]
        assert "FRESH NOTICE" in html and marker in html and "CLIENT" not in html
    db.close()
    detached = env.patch(f"/api/templates/{saved['id']}", headers=AUTH, json={"editor_mode": "raw_html", "confirm_detach": True}).json()
    assert marker in detached["html_body"] and marker in detached["compact_html"]


def test_preview_maps_icons_to_this_origin(env):
    seed_world()
    body = {"editor_mode": "visual", "visual_json": json.dumps(doc({"type": "social", "networks": ["linkedin"]}))}
    out = env.post("/api/templates/preview", headers=AUTH, json=body).json()
    assert 'src="https://testserver/static/designer/social/' in out["html"]
    assert 'src="/static/designer/social/' in out["preview_html"]
