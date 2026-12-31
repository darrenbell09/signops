"""Table-based email HTML renderer. Conditional fields; locked brand + legal footer."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from app.dark_mode import LIGHT_INK, LIGHT_MUTED, LIGHT_ON_BRAND
from app.links import https_link_or_empty

# Company logo box in signatures. Modern clients use max-* CSS; classic Outlook (Word) uses the
# explicit width/height attributes computed from the asset's pixel size when known.
LOGO_MAX_WIDTH = 180
LOGO_MAX_HEIGHT = 60


@dataclass
class RenderContext:
    org_name: str
    primary_color: str
    accent_color: str
    font_stack: str
    website_url: str
    logo_url: str
    show_logo: bool
    show_photo: bool
    cta_label: str
    cta_url: str
    social_linkedin: bool
    social_x: bool
    social_website: bool
    first_name: str
    last_name: str
    job_title: str
    department: str
    email: str
    phone: str
    mobile: str
    linkedin_url: str
    x_url: str
    photo_url: str
    legal_html: str
    legal_marker: str
    include_legal: bool = True
    # When variant=compact: show the visible legal block (marker is kept whenever legal is active).
    compact_include_legal: bool = False
    # Intrinsic pixel size of the logo asset when known (local upload header); used for classic Outlook.
    logo_src_width: int | None = None
    logo_src_height: int | None = None
    # Phase 5 merge tokens (classic render ignores these; visual merge uses them).
    office: str = ""
    company: str = ""
    display_name: str = ""


def _e(value: str) -> str:
    return escape(value or "", quote=True)


def fit_logo_display(
    src_w: int | None,
    src_h: int | None,
    *,
    max_w: int = LOGO_MAX_WIDTH,
    max_h: int = LOGO_MAX_HEIGHT,
) -> tuple[int | None, int | None]:
    """Fit ``(src_w, src_h)`` inside ``max_w``×``max_h`` without stretching or upscaling.

    Returns ``(display_w, display_h)``, or ``(None, None)`` when intrinsic size is unknown.
    """
    if not src_w or not src_h or src_w <= 0 or src_h <= 0 or max_w <= 0 or max_h <= 0:
        return None, None
    scale = min(max_w / src_w, max_h / src_h, 1.0)
    return max(1, round(src_w * scale)), max(1, round(src_h * scale))


def _logo_img_tag(ctx: RenderContext) -> str:
    """Logo ``<img>`` with CSS caps for modern clients and HTML attrs for classic Outlook."""
    css = (
        f'style="display:block;border:0;max-width:{LOGO_MAX_WIDTH}px;'
        f'max-height:{LOGO_MAX_HEIGHT}px;width:auto;height:auto;"'
    )
    dw, dh = fit_logo_display(ctx.logo_src_width, ctx.logo_src_height)
    if dw is not None and dh is not None:
        size_attrs = f'width="{dw}" height="{dh}"'
    else:
        # Dimensions unknown (URL logo, unreadable file): cap height for Word; do not force
        # width=180 (that would stretch a square logo to 180×60).
        size_attrs = f'height="{LOGO_MAX_HEIGHT}"'
    return (
        f'<img src="{_e(ctx.logo_url)}" alt="{_e(ctx.org_name)}" {size_attrs} {css}/>'
    )


def _https(url: str) -> str:
    """Person, template and org website links: the same rule as on save (app.links). A stored value
    that fails it (javascript:, http:, userinfo, control or invisible characters, saved before the
    rule) is dropped, so the link is not rendered at all."""
    try:
        return https_link_or_empty(url)
    except ValueError:
        return ""


def hidden_dedup_marker_html(marker: str) -> str:
    """Hidden HTML that still carries ``marker`` as extractable body text for transport rules.

    Outlook's Word engine ignores ``display:none``, and OWA ``setSignatureAsync`` / RoosterJS
    often strips it while leaving the text node — which used to inherit the legal block's 10px
    font and show as ``...prohibited.SIGNOPS-LEGAL``. Keep the literal marker as body text
    (Exchange ``ExceptIfSubjectOrBodyContainsWords`` matches extracted text, not HTML comments
    or attributes) in a zero-size table with ``font-size:0`` / ``mso-hide:all``, never nested
    inside a visible-font parent.
    """
    text = (marker or "").strip() or "SIGNOPS-LEGAL"
    m = escape(text, quote=True)
    # Compact on purpose: the transport-rule disclaimer budget is 5,000 characters.
    hide = "display:none;font-size:0;line-height:0;max-height:0;overflow:hidden;mso-hide:all"
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="0" '
        f'height="0" style="border-collapse:collapse;{hide};">'
        f'<tr style="mso-hide:all;">'
        f'<td hidden style="{hide};color:transparent;">{m}</td></tr></table>'
    )


def _line(label: str, value: str, color: str, font: str) -> str:
    if not value:
        return ""
    # Inline span keeps type styles when OWA paste drops td-level font rules.
    text = (
        f"font-family:{_e(font)};font-size:12px;line-height:18px;color:{_e(color)};"
    )
    return (
        f'<tr><td style="{text}padding:0 0 2px 0;">'
        f'<span style="{text}">'
        f'<span style="color:{LIGHT_MUTED};">{_e(label)}:</span> {_e(value)}'
        f"</span></td></tr>"
    )


def _link_row(items: list[tuple[str, str]], accent: str, font: str) -> str:
    parts = []
    for label, href in items:
        if not href:
            continue
        parts.append(
            f'<a href="{_e(href)}" style="color:{_e(accent)};text-decoration:none;'
            f'font-family:{_e(font)};font-size:12px;">{_e(label)}</a>'
        )
    if not parts:
        return ""
    joined = (
        f'<span style="color:#D0D5DD;padding:0 6px;">|</span>'.join(parts)
    )
    return (
        f'<tr><td style="padding:8px 0 0 0;">{joined}</td></tr>'
    )


def _display_name(ctx: RenderContext) -> str:
    return " ".join(p for p in [ctx.first_name, ctx.last_name] if p).strip() or ctx.email


def _legal_plain_text(legal_html: str) -> str:
    # Strip tags lightly for plain text. [^<>], not [^>]: with a run of "<" and no ">", each
    # start then fails at the next "<" instead of scanning to the end (linear, not quadratic).
    import re

    text = re.sub(r"<[^<>]+>", " ", legal_html)
    return re.sub(r"\s+", " ", text).strip()


def _full_legal_row(ctx: RenderContext) -> str:
    if not (ctx.include_legal and ctx.legal_html):
        return ""
    # Marker is a sibling of the legal div (not inside it) so stripping display:none cannot
    # leave the marker inheriting the visible 10px legal font.
    return (
        f'<tr><td style="padding:14px 0 0 0;border-top:1px solid #EAECF0;">'
        f'<div style="font-family:{_e(ctx.font_stack)};font-size:10px;'
        f'line-height:14px;color:{LIGHT_MUTED};">'
        f'<span style="font-family:{_e(ctx.font_stack)};font-size:10px;'
        f'line-height:14px;color:{LIGHT_MUTED};">{ctx.legal_html}</span></div>'
        f"{hidden_dedup_marker_html(ctx.legal_marker)}"
        f"</td></tr>"
    )


def _compact_legal_block(ctx: RenderContext) -> str:
    """Visible legal only when compact_include_legal; always keep the hidden marker if legal is active."""
    if not ctx.include_legal or not ctx.legal_html:
        return ""
    marker = hidden_dedup_marker_html(ctx.legal_marker)
    if ctx.compact_include_legal:
        return (
            f'<div style="padding:8px 0 0 0;border-top:1px solid #EAECF0;">'
            f'<div style="font-family:{_e(ctx.font_stack)};font-size:10px;'
            f'line-height:14px;color:{LIGHT_MUTED};">'
            f'<span style="font-family:{_e(ctx.font_stack)};font-size:10px;'
            f'line-height:14px;color:{LIGHT_MUTED};">{ctx.legal_html}</span></div>'
            f"{marker}</div>"
        )
    # Marker only: keeps transport-rule dedup without the wall-of-text on replies.
    return marker


def render_compact_signature(ctx: RenderContext) -> str:
    """Compact reply/forward signature: name, title/dept, email/phone — no logo/photo/CTA banner."""
    name = _display_name(ctx)
    role_bits = [p for p in [ctx.job_title, ctx.department] if p]
    role = " · ".join(role_bits)
    contact_bits: list[str] = []
    if ctx.email:
        contact_bits.append(
            f'<a href="mailto:{_e(ctx.email)}" style="color:{LIGHT_INK};text-decoration:none;">'
            f"{_e(ctx.email)}</a>"
        )
    phone = ctx.phone or ctx.mobile
    if phone:
        contact_bits.append(_e(phone))
    contact = (
        f'<span style="color:#D0D5DD;padding:0 6px;">·</span>'.join(contact_bits)
        if contact_bits
        else ""
    )
    role_row = (
        f'<div style="font-family:{_e(ctx.font_stack)};font-size:12px;line-height:18px;'
        f'color:#344054;padding:0 0 2px 0;">'
        f'<span style="font-family:{_e(ctx.font_stack)};font-size:12px;line-height:18px;'
        f'color:#344054;">{_e(role)}</span></div>'
        if role
        else ""
    )
    contact_row = (
        f'<div style="font-family:{_e(ctx.font_stack)};font-size:12px;line-height:18px;'
        f'color:{LIGHT_INK};padding:0;">'
        f'<span style="font-family:{_e(ctx.font_stack)};font-size:12px;line-height:18px;'
        f'color:{LIGHT_INK};">{contact}</span></div>'
        if contact
        else ""
    )
    legal = _compact_legal_block(ctx)
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;max-width:560px;">'
        f'<tr><td style="padding:8px 0 0 0;border-top:1px solid #EAECF0;">'
        f'<div style="font-family:{_e(ctx.font_stack)};font-size:14px;font-weight:bold;'
        f'line-height:20px;color:{_e(ctx.primary_color)};padding:0 0 2px 0;">'
        f'<span style="font-family:{_e(ctx.font_stack)};font-size:14px;font-weight:bold;'
        f'line-height:20px;color:{_e(ctx.primary_color)};">{_e(name)}</span></div>'
        f"{role_row}{contact_row}{legal}"
        f"</td></tr></table>"
    )


def render_signature(ctx: RenderContext, *, variant: str = "full") -> str:
    if variant == "compact":
        return render_compact_signature(ctx)

    name = _display_name(ctx)
    photo_cell = ""
    photo = _https(ctx.photo_url)
    if ctx.show_photo and photo:
        photo_cell = (
            f'<td style="vertical-align:top;padding:0 14px 0 0;">'
            f'<img src="{_e(photo)}" width="72" height="72" alt="" '
            f'style="display:block;border-radius:8px;border:0;"/></td>'
        )

    logo_row = ""
    if ctx.show_logo and ctx.logo_url:
        logo_img = _logo_img_tag(ctx)
        site = _https(ctx.website_url)
        if site:
            # border:0 / text-decoration:none keep Outlook from drawing a blue link box on the logo.
            logo_img = (
                f'<a href="{_e(site)}" target="_blank" rel="noopener noreferrer" '
                f'style="border:0;text-decoration:none;">{logo_img}</a>'
            )
        logo_row = f'<tr><td style="padding:0 0 10px 0;">{logo_img}</td></tr>'

    details = "".join(
        [
            _line("Title", ctx.job_title, LIGHT_INK, ctx.font_stack),
            _line("Dept", ctx.department, LIGHT_INK, ctx.font_stack),
            _line("Email", ctx.email, LIGHT_INK, ctx.font_stack),
            _line("Phone", ctx.phone, LIGHT_INK, ctx.font_stack),
            _line("Mobile", ctx.mobile, LIGHT_INK, ctx.font_stack),
        ]
    )

    social_items: list[tuple[str, str]] = []
    if ctx.social_website and _https(ctx.website_url):
        social_items.append(("Website", _https(ctx.website_url)))
    if ctx.social_linkedin and _https(ctx.linkedin_url):
        social_items.append(("LinkedIn", _https(ctx.linkedin_url)))
    if ctx.social_x and _https(ctx.x_url):
        social_items.append(("X", _https(ctx.x_url)))
    if ctx.email:
        social_items.insert(0, ("Email", f"mailto:{ctx.email}"))

    cta = ""
    if ctx.cta_label and _https(ctx.cta_url):
        cta = (
            f'<tr><td style="padding:12px 0 0 0;">'
            f'<a href="{_e(_https(ctx.cta_url))}" style="background:{_e(ctx.accent_color)};'
            f'color:{LIGHT_ON_BRAND};font-family:{_e(ctx.font_stack)};font-size:12px;'
            f'font-weight:bold;text-decoration:none;padding:8px 14px;'
            f'border-radius:4px;display:inline-block;">{_e(ctx.cta_label)}</a>'
            f"</td></tr>"
        )

    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;max-width:560px;">'
        f"{logo_row}"
        f"<tr>{photo_cell}"
        f'<td style="vertical-align:top;">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;">'
        f'<tr><td style="font-family:{_e(ctx.font_stack)};font-size:16px;'
        f'font-weight:bold;color:{_e(ctx.primary_color)};padding:0 0 2px 0;">'
        f'<span style="font-family:{_e(ctx.font_stack)};font-size:16px;'
        f'font-weight:bold;line-height:20px;color:{_e(ctx.primary_color)};">'
        f"{_e(name)}</span></td></tr>"
        f"{details}"
        f"{_link_row(social_items, ctx.accent_color, ctx.font_stack)}"
        f"{cta}"
        f"{_full_legal_row(ctx)}"
        f"</table></td></tr></table>"
    )


def plain_text_fallback(ctx: RenderContext, *, variant: str = "full") -> str:
    name = _display_name(ctx)
    if variant == "compact":
        lines = [name]
        role_bits = [p for p in [ctx.job_title, ctx.department] if p]
        if role_bits:
            lines.append(" · ".join(role_bits))
        contact_bits = [p for p in [ctx.email, ctx.phone or ctx.mobile] if p]
        if contact_bits:
            lines.append(" · ".join(contact_bits))
        if ctx.include_legal and ctx.compact_include_legal and ctx.legal_html:
            text = _legal_plain_text(ctx.legal_html)
            if text:
                lines.append("---")
                lines.append(text)
        return "\n".join(lines)

    lines = [name]
    for label, value in [
        ("Title", ctx.job_title),
        ("Dept", ctx.department),
        ("Email", ctx.email),
        ("Phone", ctx.phone),
        ("Mobile", ctx.mobile),
        ("Web", _https(ctx.website_url)),
    ]:
        if value:
            lines.append(f"{label}: {value}")
    if ctx.include_legal and ctx.legal_html:
        text = _legal_plain_text(ctx.legal_html)
        if text:
            lines.append("---")
            lines.append(text)
    return "\n".join(lines)
