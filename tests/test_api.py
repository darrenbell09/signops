from pathlib import Path

from tests.rules_fixtures import AUTH


def test_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["admin_required"] is True


def test_bootstrap_org_and_providers(env):
    org = env.get("/api/org", headers=AUTH).json()
    assert org["name"]
    providers = env.get("/api/providers", headers=AUTH).json()
    assert providers["directory"] == "csv"
    assert providers["assets"] == "local"
    assert "sharepoint-assets" in providers["planned_adapters"]


def test_csv_import_render_and_legal(env):
    csv_path = Path(__file__).resolve().parent.parent / "static" / "sample-employees.csv"
    with csv_path.open("rb") as fh:
        res = env.post(
            "/api/employees/import",
            files={"file": ("employees.csv", fh, "text/csv")},
            headers=AUTH,
        )
    assert res.status_code == 200
    body = res.json()
    assert body["created"] == 3

    employees = env.get("/api/employees", headers=AUTH).json()
    assert len(employees) == 3
    emp_id = employees[0]["id"]

    legal = env.post(
        "/api/legal",
        json={
            "title": "Disclosure",
            "body_html": "Company confidential notice for external recipients.",
            "dedup_marker": "SIGNOPS-LEGAL",
            "apply_external": True,
            "apply_internal": False,
        },
        headers=AUTH,
    )
    assert legal.status_code == 200
    assert legal.json()["version"] >= 1

    sig = env.get(f"/api/employees/{emp_id}/signature", headers=AUTH).json()
    assert employees[0]["email"] in sig["html"] or employees[0]["first_name"] in sig["html"]
    assert "Company confidential notice" in sig["html"]
    assert "SIGNOPS-LEGAL" in sig["html"]
    assert sig["deploy"]["provider"] == "export"

    exported = env.get("/api/export/all", headers=AUTH).json()
    assert exported["count"] == 3


def _png_ihdr(width: int, height: int) -> bytes:
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


def test_asset_upload_and_logo(env):
    png = _png_ihdr(1, 1)
    res = env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("logo.png", png, "image/png")},
        headers=AUTH,
    )
    assert res.status_code == 200
    asset = res.json()
    assert asset["provider"] == "local"
    assert asset["public_url"].startswith(("http://testserver/assets/", "https://testserver/assets/"))

    org = env.get("/api/org", headers=AUTH).json()
    assert org["logo_asset_id"] == asset["id"]


def _classic_default(env):
    tpl = env.get("/api/templates", headers=AUTH).json()[0]
    assert env.patch(f"/api/templates/{tpl['id']}", headers=AUTH, json={"editor_mode": "classic"}).status_code == 200


def test_uploaded_square_logo_signature_caps_at_60px(env):
    """Local upload headers drive classic Outlook width/height (256×256 → 60×60)."""
    _classic_default(env)
    png = _png_ihdr(256, 256)
    assert env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("brand.png", png, "image/png")},
        headers=AUTH,
    ).status_code == 200
    assert env.post(
        "/api/employees/import",
        files={"file": ("e.csv", b"email,first_name,last_name\na@x.com,A,One\n", "text/csv")},
        headers=AUTH,
    ).status_code == 200
    emp_id = env.get("/api/employees", headers=AUTH).json()[0]["id"]
    html = env.get(f"/api/employees/{emp_id}/signature", headers=AUTH).json()["html"]
    assert 'width="60"' in html and 'height="60"' in html
    assert "max-height:60px" in html and "max-width:180px" in html
    assert 'width="180"' not in html


def test_uploaded_wide_logo_signature_fits_180x30(env):
    _classic_default(env)
    png = _png_ihdr(360, 60)
    assert env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("wide.png", png, "image/png")},
        headers=AUTH,
    ).status_code == 200
    assert env.post(
        "/api/employees/import",
        files={"file": ("e.csv", b"email,first_name,last_name\nb@x.com,B,Two\n", "text/csv")},
        headers=AUTH,
    ).status_code == 200
    emp_id = env.get("/api/employees", headers=AUTH).json()[0]["id"]
    html = env.get(f"/api/employees/{emp_id}/signature", headers=AUTH).json()["html"]
    assert 'width="180"' in html and 'height="30"' in html
    assert "max-height:60px" in html
