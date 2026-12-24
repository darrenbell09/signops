"""Logo rendering tests: preview vs delivery paths.

Bug observed 2026-10-24: an uploaded local logo didn't appear in signature preview.
Root cause investigation (2026-10-28): when PUBLIC_BASE_URL doesn't match the actual server
host (e.g. tests set PUBLIC_BASE_URL="http://testserver" but server runs on 127.0.0.1), the
CSP img-src 'self' policy in sandboxed preview iframes blocks cross-host image loads.

Fix: signature API (/api/employees/{id}/signature) returns both html (absolute URLs for
Copy HTML) and preview_html (rewritten, scoped to PUBLIC_BASE_URL). Template preview
(/api/templates/{id}/preview) matches that contract. Gmail push, Outlook render,
and export keep absolute https:// URLs.
"""

import json

import httpx
import pytest

from tests.directory_fixtures import key_pem, make_key
from tests.image_fixtures import png
from tests.rules_fixtures import AUTH, seed_world, session


@pytest.fixture()
def world_with_logo(env, monkeypatch):
    """Org with one employee and an https local logo."""
    # Set https PUBLIC_BASE_URL first so the asset gets an https URL
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://testserver")
    from app.config import get_settings
    get_settings.cache_clear()

    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)

    # Upload a local asset and set it as the org logo
    r = env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("company-logo.png", png(b"LOGO"), "image/png")},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    asset_id = r.json()["id"]
    provider_ref = r.json()["provider_ref"]
    public_url = r.json()["public_url"]

    org = env.get("/api/org", headers=AUTH).json()
    assert org["logo_asset_id"] == asset_id

    # Verify the logo is accessible
    assert env.get(f"/assets/{provider_ref}").status_code == 200

    return {
        "employee_id": w["ids"]["g0@acme.example"],
        "provider_ref": provider_ref,
        "public_url": public_url,  # absolute URL from PUBLIC_BASE_URL
        "asset_id": asset_id,
    }


def test_gmail_push_works_with_https_local_logo(env, world_with_logo, monkeypatch, tmp_path):
    """Gmail push must succeed with https local logos (not get image_not_https)."""
    from app.config import get_settings
    from app.providers.deploy_gmail import GmailDeployProvider
    from tests.test_gmail_push import FakeGmail

    # Set up Gmail push with a fake client
    key_file = tmp_path / "gmail-sa.json"
    key_file.write_text(json.dumps({
        "type": "service_account",
        "client_email": "signops-push@customer.iam.gserviceaccount.com",
        "private_key_id": "kid-push",
        "private_key": key_pem(make_key()).decode(),
    }))
    key_file.chmod(0o600)
    monkeypatch.setenv("GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE", str(key_file))
    get_settings.cache_clear()

    # Use the proper FakeGmail mock that handles both token and API requests
    fake = FakeGmail(["g0@acme.example"])
    monkeypatch.setattr(
        "app.gmail_push.get_gmail_provider",
        lambda: GmailDeployProvider(client=httpx.Client(transport=httpx.MockTransport(fake)), sleep=lambda s: None),
    )

    # Preview and push
    res = env.post("/api/gmail/preview", json={"target": "user", "employee_id": world_with_logo["employee_id"]}, headers=AUTH)
    assert res.status_code == 200, res.text
    run = res.json()["run"]

    # The preview should not have image_not_https errors
    items = res.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert "image_not_https" not in item.get("errors", []), f"Got errors: {item.get('errors')}"
    assert "image_not_https" not in item.get("warnings", []), f"Got warnings: {item.get('warnings')}"

    # Should have at least 1 planned update
    assert run["planned_updates"] > 0, f"Expected updates but got {run}"

    # Push should succeed
    out = env.post(f"/api/gmail/runs/{run['id']}/push", json={"confirm": run["planned_updates"]}, headers=AUTH)
    assert out.status_code == 200, out.text

    # Verify the pushed signature contains the exact absolute https logo URL
    assert len(fake.patches) == 1
    pushed_html = fake.patches[0][1]["signature"]
    # Must contain the exact absolute https URL from public_url
    assert world_with_logo["public_url"] in pushed_html, f"Gmail push must have absolute URL: {world_with_logo['public_url']}"
    # Must have the img tag (not blocked)
    assert "<img" in pushed_html


def test_outlook_render_works_with_local_logo(env, world_with_logo, monkeypatch):
    """Outlook add-in render_for must return a signature with local logos."""
    from app import outlook_addin

    # Enable Outlook add-in
    monkeypatch.setenv("OUTLOOK_ADDIN_ENABLED", "true")
    monkeypatch.setenv("OUTLOOK_ADDIN_CLIENT_ID", "12345678-1234-1234-1234-123456789012")
    monkeypatch.setenv("OUTLOOK_ADDIN_TENANT_ID", "87654321-4321-4321-4321-210987654321")
    from app.config import get_settings
    get_settings.cache_clear()

    db = session()
    org = db.query(outlook_addin.models.Organization).first()
    emp = db.get(outlook_addin.models.Employee, world_with_logo["employee_id"])

    # render_for should return a signature (not None)
    sig = outlook_addin.render_for(db, org, emp)
    assert sig is not None, "Outlook render_for should not return None"
    assert "<img" in sig
    # Must contain the exact absolute https URL from public_url
    assert world_with_logo["public_url"] in sig, f"Outlook must have absolute URL: {world_with_logo['public_url']}"

    db.close()


def test_export_contains_absolute_https_urls(env, world_with_logo):
    """Export must contain absolute https:// asset URLs, not relative paths."""
    r = env.get("/api/export/all", headers=AUTH)
    assert r.status_code == 200, r.text
    export_data = r.json()

    # Find the exported signature for our employee
    sigs = [s for s in export_data["signatures"] if s["employee_id"] == world_with_logo["employee_id"]]
    assert len(sigs) == 1, f"Expected 1 signature, got {len(sigs)}"
    sig_html = sigs[0]["html"]

    # Must contain exact absolute https URL for local assets
    assert world_with_logo["public_url"] in sig_html, f"Export must have absolute URL: {world_with_logo['public_url']}"
    # Must not contain relative-only paths like src="/assets/..." without protocol
    assert f'src="/assets/{world_with_logo["provider_ref"]}"' not in sig_html, "Export should not have protocol-relative asset URLs"


def test_signature_api_returns_absolute_urls_for_copy_html(env, world_with_logo):
    """Signature API must return absolute https URLs for Copy HTML button (IT pastes into Gmail/Outlook)."""
    sig = env.get(f"/api/employees/{world_with_logo['employee_id']}/signature", headers=AUTH)
    assert sig.status_code == 200, sig.text
    sig_data = sig.json()
    sig_html = sig_data["html"]

    # Must contain exact absolute https URL (for Copy HTML button)
    assert world_with_logo["public_url"] in sig_html, f"Signature API must have absolute URL: {world_with_logo['public_url']}"
    # Must NOT use relative path (would break when pasted into external clients)
    assert f'src="/assets/{world_with_logo["provider_ref"]}"' not in sig_html, "Signature API should not have relative URLs"

    # preview_html must use relative URLs (for preview iframe)
    preview_html = sig_data["preview_html"]
    assert preview_html is not None, "preview_html should be present"
    assert f'/assets/{world_with_logo["provider_ref"]}' in preview_html
    # Must not contain the full absolute URL in preview_html
    assert world_with_logo["public_url"] not in preview_html


def test_template_preview_rewrites_to_relative_urls(env, world_with_logo):
    """Template preview returns absolute html for copy and relative preview_html for iframes."""
    templates = env.get("/api/templates", headers=AUTH).json()
    default_template = next(t for t in templates if t["is_default"])

    pv = env.get(f"/api/templates/{default_template['id']}/preview", headers=AUTH)
    assert pv.status_code == 200, pv.text
    data = pv.json()
    # Absolute URLs for Copy HTML (same contract as employee signature)
    assert world_with_logo["public_url"] in data["html"]
    # Relative URLs in preview_html for sandboxed iframes
    assert f'/assets/{world_with_logo["provider_ref"]}' in data["preview_html"]
    assert world_with_logo["public_url"] not in data["preview_html"]


def test_logo_image_is_accessible(env, world_with_logo):
    """The relative logo URL actually serves the image."""
    path = f'/assets/{world_with_logo["provider_ref"]}'
    r = env.get(path)
    assert r.status_code == 200, f"Logo image should be accessible at {path}"
    assert r.content == png(b"LOGO")
    assert r.headers["content-type"] == "image/png"


def test_registered_url_logos_stay_absolute(env):
    """Registered https:// URL logos keep their absolute URLs everywhere."""
    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    cdn_url = "https://cdn.example.com/logos/acme-logo.png"

    r = env.post(
        "/api/assets/url",
        json={"public_url": cdn_url, "filename": "acme-logo.png", "content_type": "image/png"},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    asset_id = r.json()["id"]

    # Set as org logo
    patch_res = env.patch("/api/org", json={"logo_asset_id": asset_id}, headers=AUTH)
    assert patch_res.status_code == 200, patch_res.text

    # Check all paths keep the absolute URL
    sig = env.get(f"/api/employees/{w['ids']['g0@acme.example']}/signature", headers=AUTH)
    assert cdn_url in sig.json()["html"]
    assert cdn_url in sig.json()["preview_html"]

    templates = env.get("/api/templates", headers=AUTH).json()
    default_template = next(t for t in templates if t["is_default"])
    pv = env.get(f"/api/templates/{default_template['id']}/preview", headers=AUTH)
    assert cdn_url in pv.json()["html"]

    export = env.get("/api/export/all", headers=AUTH)
    export_data = export.json()
    sig_html = next(s["html"] for s in export_data["signatures"] if s["employee_id"] == w["ids"]["g0@acme.example"])
    assert cdn_url in sig_html


def test_cdn_url_with_assets_path_not_rewritten(env):
    """CDN URLs with /assets/<n>/ path shape must not be rewritten to relative paths.

    Regression test: unscoped client regex would rewrite https://cdn.example.com/assets/42/logo.png
    to /assets/42/logo.png, breaking the CDN link.
    """
    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    # CDN URL with /assets/<digits>/ path shape (mimics local asset pattern)
    cdn_url = "https://cdn.example.com/assets/42/company-logo.png"

    r = env.post(
        "/api/assets/url",
        json={"public_url": cdn_url, "filename": "company-logo.png", "content_type": "image/png"},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    asset_id = r.json()["id"]

    # Set as org logo
    patch_res = env.patch("/api/org", json={"logo_asset_id": asset_id}, headers=AUTH)
    assert patch_res.status_code == 200, patch_res.text

    # Signature API: html and preview_html must both keep the absolute CDN URL
    sig = env.get(f"/api/employees/{w['ids']['g0@acme.example']}/signature", headers=AUTH)
    sig_data = sig.json()
    assert cdn_url in sig_data["html"], f"CDN URL must stay absolute in html: {cdn_url}"
    assert cdn_url in sig_data["preview_html"], f"CDN URL must stay absolute in preview_html: {cdn_url}"
    # Must NOT be rewritten to relative path
    assert 'src="/assets/42/company-logo.png"' not in sig_data["preview_html"], "CDN URL should not be rewritten to relative"

    # Template preview must also keep the CDN URL
    templates = env.get("/api/templates", headers=AUTH).json()
    default_template = next(t for t in templates if t["is_default"])
    pv = env.get(f"/api/templates/{default_template['id']}/preview", headers=AUTH)
    assert cdn_url in pv.json()["html"]

    # Export must keep the CDN URL
    export = env.get("/api/export/all", headers=AUTH)
    export_data = export.json()
    sig_html = next(s["html"] for s in export_data["signatures"] if s["employee_id"] == w["ids"]["g0@acme.example"])
    assert cdn_url in sig_html
