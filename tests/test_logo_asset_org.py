"""An org's logo may only be one of its own assets: PATCH /api/org refuses another org's asset or a
missing one (400 unknown_asset), rendering never uses one, and /assets/* serves only files that
are stored local assets of the org named in the path."""

import json

import httpx
import pytest

from tests.directory_fixtures import key_pem, make_key
from tests.image_fixtures import png
from tests.rules_fixtures import AUTH, seed_world, session
from tests.test_gmail_push import FakeGmail

THEIR_LOGO = "https://cdn.theirs.example/THEIR-LOGO-91c2.png"
OUR_LOGO = "https://cdn.ours.example/our-logo-55aa.png"


@pytest.fixture()
def world(env):
    """Our org with one Google user and an https logo asset; a second org with its own asset."""
    from app import models

    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    r = env.post("/api/assets/url", json={"public_url": OUR_LOGO, "filename": "ours.png"}, headers=AUTH)
    assert r.status_code == 200, r.text
    db = session()
    other = models.Organization(name="Other Co")
    db.add(other)
    db.flush()
    theirs = models.Asset(organization_id=other.id, provider="url", provider_ref=THEIR_LOGO,
                          filename="theirs.png", content_type="image/png", public_url=THEIR_LOGO)
    db.add(theirs)
    db.commit()
    out = {"org": w["org_id"], "other": other.id, "ours": r.json()["id"], "theirs": theirs.id,
           "missing": theirs.id + 1000, "g0": w["ids"]["g0@acme.example"], "default": w["tpl"]["default"]}
    db.close()
    return out


def _logo(env):
    return env.get("/api/org", headers=AUTH).json()["logo_asset_id"]


@pytest.mark.parametrize("which", ["theirs", "missing"])
def test_patch_org_rejects_cross_org_and_missing_asset(env, world, which):
    assert env.patch("/api/org", json={"logo_asset_id": world["ours"]}, headers=AUTH).status_code == 200
    r = env.patch("/api/org", json={"logo_asset_id": world[which]}, headers=AUTH)
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["code"] == "unknown_asset"
    assert _logo(env) == world["ours"]


@pytest.mark.parametrize("kind", ["string", "bool", "float"])
def test_logo_asset_id_must_be_a_real_integer(env, world, kind):
    bad = {"string": str(world["ours"]), "bool": True, "float": float(world["ours"])}[kind]
    r = env.patch("/api/org", json={"logo_asset_id": bad}, headers=AUTH)
    assert r.status_code == 422, r.text


def test_same_org_asset_sets_and_null_clears(env, world):
    r = env.patch("/api/org", json={"logo_asset_id": world["ours"]}, headers=AUTH)
    assert r.status_code == 200 and r.json()["logo_asset_id"] == world["ours"]
    r = env.patch("/api/org", json={"logo_asset_id": None}, headers=AUTH)
    assert r.status_code == 200 and r.json()["logo_asset_id"] is None


def _gmail_push_body(env, world, monkeypatch, tmp_path):
    from app.config import get_settings
    from app.providers.deploy_gmail import GmailDeployProvider

    key_file = tmp_path / "gmail-sa.json"  # a throwaway key generated for this test
    key_file.write_text(json.dumps({
        "type": "service_account", "client_email": "signops-push@customer.iam.gserviceaccount.com",
        "private_key_id": "kid-push", "private_key": key_pem(make_key()).decode(),
    }))
    key_file.chmod(0o600)
    monkeypatch.setenv("GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE", str(key_file))
    get_settings.cache_clear()
    fake = FakeGmail(["g0@acme.example"])
    monkeypatch.setattr(
        "app.gmail_push.get_gmail_provider",
        lambda: GmailDeployProvider(client=httpx.Client(transport=httpx.MockTransport(fake)), sleep=lambda s: None),
    )
    res = env.post("/api/gmail/preview", json={"target": "user", "employee_id": world["g0"]}, headers=AUTH)
    assert res.status_code == 200, res.text
    run = res.json()["run"]
    out = env.post(f"/api/gmail/runs/{run['id']}/push", json={"confirm": 1}, headers=AUTH)
    assert out.status_code == 200, out.text
    assert [u for u, _ in fake.patches] == ["g0@acme.example"]
    return res.text, fake.patches[0][1]["signature"]


def _store_logo_directly(asset_id):
    from app import models

    db = session()
    db.query(models.Organization).order_by(models.Organization.id).first().logo_asset_id = asset_id
    db.commit()
    db.close()


@pytest.mark.parametrize("which", ["ours", "theirs"])
def test_stored_logo_renders_only_when_it_is_our_own_asset(env, world, monkeypatch, tmp_path, which):
    """The org row is written directly (bypassing the API). Our own asset renders everywhere
    (control); another org's asset is never rendered by the signature API, the template preview,
    the Gmail preview or the body pushed to Gmail."""
    _store_logo_directly(world[which])
    expect_ours = which == "ours"
    sig = env.get(f"/api/employees/{world['g0']}/signature", headers=AUTH)
    pv = env.get(f"/api/templates/{world['default']}/preview", headers=AUTH)
    assert sig.status_code == 200 and pv.status_code == 200
    gmail_preview, pushed = _gmail_push_body(env, world, monkeypatch, tmp_path)
    for name, text in [("signature", sig.text), ("preview", pv.text), ("gmail preview", gmail_preview),
                       ("gmail push", pushed)]:
        assert "THEIR-LOGO" not in text, name
        assert (OUR_LOGO in text) == expect_ours, name


# ---- /assets/{org_id}/{filename}: public, but only stored local assets of that org ------------


def test_uploaded_asset_is_served(env, world):
    r = env.post("/api/assets", files={"file": ("logo.png", png(b"-ours"), "image/png")}, headers=AUTH)
    assert r.status_code == 200, r.text
    path = httpx.URL(r.json()["public_url"]).path
    got = env.get(path)
    assert got.status_code == 200 and got.content == png(b"-ours")


def test_files_that_are_not_an_asset_of_that_org_are_not_served(env, world):
    from app import main, models

    ours, other = world["org"], world["other"]
    (main.ASSETS_DIR / str(ours)).mkdir(parents=True, exist_ok=True)
    (main.ASSETS_DIR / str(other)).mkdir(parents=True, exist_ok=True)
    # 1) a stray file with no asset row
    (main.ASSETS_DIR / str(ours) / "stray.png").write_bytes(png(b"stray"))
    # 2) a file under our path whose row belongs to the other org
    (main.ASSETS_DIR / str(ours) / "mislabelled.png").write_bytes(png(b"mislabelled"))
    # 3) the other org's own local asset: served under its own path only
    (main.ASSETS_DIR / str(other) / "theirs.png").write_bytes(png(b"theirs"))
    db = session()
    db.add(models.Asset(organization_id=other, provider="local", provider_ref=f"{ours}/mislabelled.png",
                        filename="mislabelled.png", content_type="image/png", public_url=f"http://testserver/assets/{ours}/mislabelled.png"))
    db.add(models.Asset(organization_id=other, provider="local", provider_ref=f"{other}/theirs.png",
                        filename="theirs.png", content_type="image/png", public_url=f"http://testserver/assets/{other}/theirs.png"))
    db.commit()
    db.close()
    assert env.get(f"/assets/{ours}/stray.png").status_code == 404
    assert env.get(f"/assets/{ours}/mislabelled.png").status_code == 404
    assert env.get(f"/assets/{ours}/theirs.png").status_code == 404
    got = env.get(f"/assets/{other}/theirs.png")
    assert got.status_code == 200 and got.content == png(b"theirs")


# ---- registered-URL logos stored before the URL checks ----------------------------------------


@pytest.mark.parametrize("url,content_type", [
    ("javascript:alert(document.cookie)//x.png", "image/png"),
    ("http://track.example/p.png", "image/png"),
    ("https://SECRET@evil.example/l.png", "image/png"),
    ("https://cdn.ours.example/vector-logo.svg", "image/svg+xml"),  # https, but not a raster type
    (OUR_LOGO, "image/png"),  # control: a valid https PNG renders everywhere
])
def test_stored_url_logo_renders_only_when_https_and_an_image_type(env, world, monkeypatch, tmp_path,
                                                                    url, content_type):
    """URL-logo rows written directly (bypassing POST /api/assets/url): only an https link of an
    allowed type reaches the signature API, the template preview, the export, the Gmail preview
    or the body pushed to Gmail. Local assets are not affected by this rule."""
    from app import models

    db = session()
    org = db.query(models.Organization).order_by(models.Organization.id).first()
    row = models.Asset(organization_id=org.id, provider="url", provider_ref=url, filename="l.png",
                       content_type=content_type, public_url=url)
    db.add(row)
    db.commit()
    asset_id = row.id
    db.close()
    _store_logo_directly(asset_id)
    expect = url == OUR_LOGO
    sig = env.get(f"/api/employees/{world['g0']}/signature", headers=AUTH)
    pv = env.get(f"/api/templates/{world['default']}/preview", headers=AUTH)
    ex = env.get("/api/export/all", headers=AUTH)
    assert sig.status_code == 200 and pv.status_code == 200 and ex.status_code == 200
    gmail_preview, pushed = _gmail_push_body(env, world, monkeypatch, tmp_path)
    for name, text in [("signature", sig.text), ("preview", pv.text), ("export", ex.text),
                       ("gmail preview", gmail_preview), ("gmail push", pushed)]:
        for marker in ("javascript:", "track.example", "SECRET", "evil.example", "vector-logo"):
            assert marker not in text, (name, marker)
        assert (OUR_LOGO in text) == expect, name
    items = json.loads(gmail_preview)["items"]
    assert all(("logo_left_out" in i["warnings"]) == (not expect) for i in items), items


def test_url_logo_renders_the_trimmed_value_it_checked(env, world):
    from app import models

    db = session()
    org = db.query(models.Organization).order_by(models.Organization.id).first()
    row = models.Asset(organization_id=org.id, provider="url", provider_ref=OUR_LOGO, filename="l.png",
                       content_type="image/png", public_url=f" \t{OUR_LOGO}\r\n ")
    db.add(row)
    db.commit()
    asset_id = row.id
    db.close()
    _store_logo_directly(asset_id)
    html = env.get(f"/api/employees/{world['g0']}/signature", headers=AUTH).json()["html"]
    assert f'src="{OUR_LOGO}"' in html
