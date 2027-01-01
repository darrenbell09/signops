"""Slice 3b: Google Workspace Append footer / Content compliance (app/google_server_rule.py)."""

from __future__ import annotations

import json
import re

import pytest

from app import google_server_rule as gsr
from app import server_rule as sr
from app.render import hidden_dedup_marker_html
from tests.test_it_signin import idp  # noqa: F401  (fixture)

MARKER = "SIGNOPSLEGALABCDEFGH23456789"
BODY = "<p>This email is confidential.</p>"
FONT = "Arial, Helvetica, sans-serif"


def notice(**kw):
    base = dict(notice_id=7, version=3, body_html=BODY, apply_external=True, apply_internal=False)
    base.update(kw)
    return sr.NoticeInput(**base)


def req(**kw):
    base = dict(org_id=1, marker=MARKER, notice=notice(), font_stack=FONT, pilot_ou="/Pilot")
    base.update(kw)
    return gsr.GoogleFooterRequest(**base)


def _auth():
    from tests.rules_fixtures import AUTH

    return AUTH


@pytest.fixture()
def on(env, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("SERVER_RULE_ENABLED", "true")
    get_settings.cache_clear()
    yield env
    get_settings.cache_clear()


# ---- generator ---------------------------------------------------------------------------------


def test_footer_html_includes_sanitized_notice_and_hidden_marker():
    html = gsr.footer_html(BODY, MARKER, FONT)
    assert "confidential" in html
    assert hidden_dedup_marker_html(MARKER) in html
    assert html.count(MARKER) == 1
    assert "<script" not in html.lower()
    assert len(html) <= gsr.GOOGLE_FOOTER_MAX_CHARS


def test_footer_plain_strips_tags_and_appends_marker():
    plain = gsr.footer_plain(BODY, MARKER)
    assert "confidential" in plain
    assert "<p>" not in plain
    assert plain.endswith(MARKER)
    assert len(plain) <= gsr.GOOGLE_FOOTER_MAX_CHARS


def test_footer_rejects_bad_marker_and_empty_notice():
    with pytest.raises(sr.RuleError) as e:
        gsr.footer_html(BODY, "SIGNOPS-LEGAL", FONT)
    assert e.value.code == "bad_marker"
    with pytest.raises(sr.RuleError) as e:
        gsr.footer_html("   ", MARKER, FONT)
    assert e.value.code == "empty_notice"
    with pytest.raises(sr.RuleError) as e:
        gsr.footer_plain("<p></p>", MARKER)
    assert e.value.code == "empty_notice"


def test_footer_size_limit_refuses_without_echoing_notice():
    huge = "<p>" + ("x" * (gsr.GOOGLE_FOOTER_MAX_CHARS + 50)) + "</p>"
    with pytest.raises(sr.RuleError) as e:
        gsr.footer_html(huge, MARKER, FONT)
    assert e.value.code == "notice_too_large"
    assert "xxx" not in e.value.message


def test_google_allows_percent_percent_unlike_exchange():
    body = "<p>Score: 100%% complete</p>"
    with pytest.raises(sr.RuleError) as e:
        sr.disclaimer_html(body, MARKER, FONT)
    assert e.value.code == "notice_tokens"
    html = gsr.footer_html(body, MARKER, FONT)
    assert "100%%" in html or "100%" in html


@pytest.mark.parametrize("external,internal,outbound,internal_out,label_part", [
    (True, False, True, False, "Outbound"),
    (False, True, False, True, "Internal"),
    (True, True, True, True, "Outbound"),
])
def test_scope_mapping(external, internal, outbound, internal_out, label_part):
    scope = gsr.google_scope(notice(apply_external=external, apply_internal=internal))
    assert scope.outbound is outbound
    assert scope.internal_outbound is internal_out
    assert scope.append_footer_internal is internal
    assert label_part in scope.label


def test_scope_neither_refused():
    with pytest.raises(sr.RuleError) as e:
        gsr.google_scope(notice(apply_external=False, apply_internal=False))
    assert e.value.code == "no_scope"


def test_dedup_expressions_include_legacy_when_requested():
    both = gsr.dedup_expressions(MARKER, True)
    assert [e.content for e in both] == [MARKER, sr.LEGACY_MARKER]
    assert all(e.location == "Body" and e.match_type == "Not contains text" for e in both)
    only = gsr.dedup_expressions(MARKER, False)
    assert [e.content for e in only] == [MARKER]


def test_build_and_runbook_contain_config_and_marker():
    result = gsr.build(req())
    assert result.footer_html and result.footer_plain
    assert result.scope.outbound and not result.scope.internal_outbound
    assert result.pilot_ou == "/Pilot"
    assert any("pilot" in w.lower() or "Legacy" in w for w in result.warnings) or result.warnings
    md = gsr.runbook_markdown(result)
    assert "Content compliance" in md
    assert "Append footer" in md
    assert MARKER in md
    assert sr.LEGACY_MARKER in md
    assert "zero extra" in md.lower() or "no new Google" in md
    assert result.rule_description in md
    assert "Rollback" in md
    assert "/Pilot" in md


def test_build_warns_when_near_size_limit(monkeypatch):
    # Force a soft warning by lowering the warn threshold for this test.
    monkeypatch.setattr(gsr, "GOOGLE_FOOTER_WARN_CHARS", 10)
    result = gsr.build(req())
    assert any("soft limit warning" in w for w in result.warnings)


def test_pilot_ou_validation():
    assert gsr.clean_pilot_ou(None) == ""
    assert gsr.clean_pilot_ou("  /Sales  ") == "/Sales"
    with pytest.raises(sr.RuleError) as e:
        gsr.clean_pilot_ou("a\nb")
    assert e.value.code == "bad_pilot_ou"
    with pytest.raises(sr.RuleError):
        gsr.clean_pilot_ou("x" * 300)


def test_bundle_filename_and_deterministic_markdown():
    b1 = gsr.generate_bundle(req())
    b2 = gsr.generate_bundle(req())
    assert b1["filename"] == gsr.BUNDLE_FILENAME
    assert b1["markdown"] == b2["markdown"]
    assert b1["markdown"].startswith("# SignOps Google Workspace")


# ---- endpoints ---------------------------------------------------------------------------------


def test_google_flag_off_is_404(env):
    for path in ("/api/server-rule/google", "/api/server-rule/google/bundle"):
        assert env.get(path, headers=_auth()).status_code == 404


def test_google_needs_admin(client, monkeypatch):
    from app.config import get_settings
    from tests.session_fixtures import configure_sso

    configure_sso(monkeypatch)
    monkeypatch.setenv("SERVER_RULE_ENABLED", "true")
    get_settings.cache_clear()
    assert client.get("/api/server-rule/google").status_code in (401, 403)
    assert client.get("/api/server-rule/google/bundle").status_code in (401, 403)


def test_google_preview_missing_marker_and_notice(on):
    st = on.get("/api/server-rule/google", headers=_auth()).json()
    assert st["platform"] == "google_workspace"
    assert st["marker"]["state"] == "missing"
    assert st["preview_error"]["code"] == "bad_marker"
    assert st["footer_html"] is None
    assert st["zero_extra_permissions"] is True
    assert st["footer_max_chars"] == gsr.GOOGLE_FOOTER_MAX_CHARS


def test_google_preview_and_bundle_flow(on):
    r = on.post("/api/server-rule/marker", json={}, headers=_auth())
    assert r.status_code == 200
    st = on.get("/api/server-rule/google?pilot_ou=/Pilot", headers=_auth()).json()
    assert st["preview_error"] is None
    assert st["footer_html"] and MARKER[:12] not in json.dumps(st["marker"])
    # Full marker appears in footer HTML / dedup expressions for IT to paste.
    assert st["footer_html"].count(st["dedup_expressions"][0]["content"]) == 1
    assert st["scope"]["outbound"] is True
    assert st["scope"]["internal_outbound"] is False
    assert st["pilot_ou"] == "/Pilot"
    assert st["dedup_expressions"][0]["match_type"] == "Not contains text"
    assert any(e["content"] == sr.LEGACY_MARKER for e in st["dedup_expressions"])
    assert st["checklist"] and st["rollback"]

    bundle = on.get(
        "/api/server-rule/google/bundle?pilot_ou=/Pilot&legacy_marker_exception=false",
        headers=_auth(),
    )
    assert bundle.status_code == 200, bundle.text
    assert "markdown" in bundle.headers.get("content-type", "")
    assert 'filename="signops-google-legal-notice.md"' in bundle.headers.get("content-disposition", "")
    body = bundle.text
    assert "Content compliance" in body and "Append footer" in body
    assert st["dedup_expressions"][0]["content"] in body
    assert sr.LEGACY_MARKER not in body or "legacy" in body.lower()
    # Audited without dumping notice body or marker.
    from tests.test_it_signin import audits

    rows = audits("server_rule_google")
    assert rows
    for _, _, detail in rows:
        assert "confidential" not in detail
        assert st["dedup_expressions"][0]["content"] not in detail


def test_google_bundle_refuses_without_marker(on):
    r = on.get("/api/server-rule/google/bundle", headers=_auth())
    assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_marker"


def test_google_apply_internal_mapping(on):
    from app import models
    from tests.rules_fixtures import session

    on.post("/api/server-rule/marker", json={}, headers=_auth())
    db = session()
    notice = db.query(models.LegalNotice).filter(models.LegalNotice.is_active.is_(True)).one()
    notice.apply_internal = True
    notice.apply_external = True
    db.commit()
    db.close()
    st = on.get("/api/server-rule/google", headers=_auth()).json()
    assert st["scope"]["outbound"] and st["scope"]["internal_outbound"]
    assert st["scope"]["append_footer_internal"] is True


def test_google_viewer_refused(client, monkeypatch, idp):
    from tests import test_it_signin as t

    t.configure(monkeypatch, SERVER_RULE_ENABLED="true")
    client.base_url = "https://testserver"
    t.add_user("viewer@contoso.example", "viewer")
    assert t.sign_in(client, idp, preferred_username="viewer@contoso.example", oid="oid-v").status_code == 303
    assert client.get("/api/server-rule/google").status_code == 403
    assert client.get("/api/server-rule/google/bundle").status_code == 403


def test_m365_endpoints_unchanged_still_work(on):
    """Regression: Google work must not break slice 3a."""
    assert on.get("/api/server-rule/status", headers=_auth()).status_code == 200
    assert on.post("/api/server-rule/marker", json={}, headers=_auth()).status_code == 200
    r = on.post("/api/server-rule/scripts", json={"group": "signops-pilot@example.org"}, headers=_auth())
    assert r.status_code == 200
    assert [f["name"] for f in r.json()["files"]] == list(sr.SCRIPT_ORDER)
