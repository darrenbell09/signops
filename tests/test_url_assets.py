from app.providers.assets_url import UrlAssetProvider
from tests.rules_fixtures import AUTH


def test_url_provider_registers_https():
    stored = UrlAssetProvider().register(
        organization_id=1,
        public_url="https://cdn.example.com/brand/logo.png",
        filename="logo.png",
    )
    assert stored.provider == "url"
    assert stored.public_url.startswith("https://")
    assert stored.filename == "logo.png"


def test_url_provider_rejects_relative():
    import pytest

    with pytest.raises(ValueError, match="absolute"):
        UrlAssetProvider().register(organization_id=1, public_url="/logo.png")


def test_register_url_and_assign_department(env):
    csv = b"email,first_name,last_name,department\na@x.com,A,One,Sales\nb@x.com,B,Two,Sales\nc@x.com,C,Three,Legal\n"
    assert env.post(
        "/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}, headers=AUTH
    ).status_code == 200

    asset = env.post(
        "/api/assets/url",
        json={
            "public_url": "https://images.example.com/logo.png",
            "filename": "logo.png",
            "set_as_logo": True,
        },
        headers=AUTH,
    )
    assert asset.status_code == 200
    assert asset.json()["provider"] == "url"
    assert env.get("/api/org", headers=AUTH).json()["logo_asset_id"] == asset.json()["id"]

    templates = env.get("/api/templates", headers=AUTH).json()
    tpl_id = templates[0]["id"]
    assigned = env.post(
        "/api/employees/assign-department",
        json={"department": "Sales", "template_id": tpl_id},
        headers=AUTH,
    )
    assert assigned.status_code == 200
    assert assigned.json()["updated"] == 2
