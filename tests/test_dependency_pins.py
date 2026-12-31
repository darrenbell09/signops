"""Patched dependency pins for the Dependabot advisories fixed on this branch."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _req_pins(path: Path) -> dict[str, str]:
    pins = {}
    for line in path.read_text().splitlines():
        if "==" in line and not line.startswith("#"):
            name, version = line.split("==", 1)
            pins[name.strip()] = version.split(";", 1)[0].strip()
    return pins


def test_python_security_pins_match_lockfiles():
    req = _req_pins(ROOT / "requirements.txt")
    assert req["pyasn1"] == "0.6.5"
    assert req["dnspython"] == "2.9.2"
    assert req["opentelemetry-api"] == "1.45.2"
    for lock_name in ("requirements.lock", "requirements-dev.lock"):
        text = (ROOT / lock_name).read_text()
        assert "pyasn1==0.6.5" in text
        assert "dnspython==2.9.2" in text
        assert "opentelemetry-api==1.45.2" in text
        assert "pyasn1==0.6.4" not in text
        assert "dnspython==2.9.0" not in text
        assert "opentelemetry-api==1.45.1" not in text


def _designer_pin_sha() -> str:
    """Full SHA from the first line of PIN.txt (`signops-designer <sha>`)."""
    line = (ROOT / "static" / "designer" / "PIN.txt").read_text().splitlines()[0]
    name, _, sha = line.partition(" ")
    assert name == "signops-designer" and len(sha) == 40 and set(sha) <= set("0123456789abcdef")
    return sha


def test_designer_bundle_drops_usewaypoint_and_insane():
    """R11: vendored signops-designer replaces static/builder (and transitive insane)."""
    assert not (ROOT / "static" / "builder").exists()
    assert not (ROOT / ".github" / "workflows" / "builder-bundle.yml").exists()
    pin = (ROOT / "static" / "designer" / "PIN.txt").read_text()
    sha = _designer_pin_sha()
    assert f"signops-designer {sha}" in pin
    js = (ROOT / "static" / "designer" / "designer.js").read_text()
    css = (ROOT / "static" / "designer" / "designer.css").read_text()
    assert "SignOpsDesigner" in js
    assert "insane" not in js
    assert "@usewaypoint" not in js
    assert "email-builder" not in js.lower()
    assert "/static/designer/social/" in js
    assert "./assets/social/" not in js
    assert css.strip()
    for net in ("linkedin", "x", "website", "github"):
        assert (ROOT / "static" / "designer" / "social" / "brand" / f"{net}.png").is_file()
