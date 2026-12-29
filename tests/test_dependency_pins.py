"""Patched dependency pins for the Dependabot advisories fixed on this branch."""

from __future__ import annotations

import json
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


def test_builder_zod_is_patched_and_overridden():
    pkg = json.loads((ROOT / "static/builder/package.json").read_text())
    lock = json.loads((ROOT / "static/builder/package-lock.json").read_text())
    assert pkg["dependencies"]["zod"] == "4.6.6"
    assert pkg["overrides"]["zod"] == "4.6.6"
    assert lock["packages"][""]["dependencies"]["zod"] == "4.6.6"
    assert lock["packages"]["node_modules/zod"]["version"] == "4.6.6"
    notices = (ROOT / "static/builder/THIRD_PARTY_NOTICES.md").read_text()
    assert "`zod` | 4.6.6" in notices
    bundle = (ROOT / "static/builder/dist/builder.js").read_text()
    assert "insane" not in bundle
    assert "@usewaypoint" not in bundle
