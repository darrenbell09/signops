"""Link fields are checked when saved (org website, template CTA, person LinkedIn/X, CSV import):
empty or an https:// URL with a host name. Rendering still drops anything else (defense in depth)."""

import logging

import pytest

from tests.rules_fixtures import AUTH, session

BAD = [
    "http://www.example.com", "javascript:alert(1)", "data:text/html,x", "//evil.example/x", "/relative",
    "www.example.com", "https:///nohost", "https://:443/x", "ftp://example.com", "https://exa mple.com",
    "https://example.com/\x07", "vbscript:x", "https://[",
    # DEL, C0 and C1 controls
    "https://example.com/\x00", "https://example.com/\x1f", "https://example.com/\x7f",
    "https://example.com/\x85", "https://example.com/\x9f",
    # quotes, angle brackets, backtick, backslash
    'https://example.com/"onmouseover=x', "https://example.com/'x", "https://example.com/<script>",
    "https://example.com/>", "https://example.com/`x", "https://evil.example\\@good.example",
    "https://evil.example\\.good.example/",
    # whitespace inside (ASCII and Unicode)
    "https://example.com/a b", "https://example.com/a\tb", "https://example.com/a\u00a0b",
    "https://example.com/a\u2028b", "https://exa\u3000mple.com",
    # userinfo
    "https://user@example.com", "https://user:pw@example.com", "https://good.example@evil.example/",
    "https://@example.com",
    # bad ports
    "https://example.com:99999/", "https://example.com:abc/",
]
# Devin's #23 follow-ups: invisible format characters (Cf) and port 0.
MORE_BAD = [
    "https://pay\u200bpal.com", "https://example.com/\u202egnp.exe", "\ufeffhttps://example.com",
    "https://example.com/\u00adx", "https://exa\u200dmple.com", "https://example.com/\u2066x",
    "https://example.com:0/", "https://example.com:00/", "https://example.com:65536/",
]
MORE_GOOD = ["https://example.com:1/", "https://example.com:65535/x"]

GOOD = [
    "", "https://www.example.com", "HTTPS://Example.com/path?q=1#f", "https://www.linkedin.com/in/ada-l%C3%B6vel",
    "https://example.com:8443/x?a=1&b=2", "https://bücher.example/", "https://x.com/example",
    "https://example.com/" + "a" * (500 - len("https://example.com/")),
]


def test_save_and_render_use_one_rule():
    """render._https keeps exactly what save accepts (trimmed the same way) and drops the rest."""
    from app.links import https_link_or_empty, is_valid_link
    from app.render import _https

    for value in GOOD + BAD + MORE_BAD:
        expected = https_link_or_empty(value) if is_valid_link(value) else ""
        assert _https(value) == expected, repr(value)
    assert all(not is_valid_link(v) for v in BAD + MORE_BAD)
    assert all(is_valid_link(v) for v in GOOD + MORE_GOOD)


def test_link_length_is_capped_at_500(env):
    ok = GOOD[-1]
    assert len(ok) == 500
    assert env.patch("/api/org", json={"website_url": ok}, headers=AUTH).status_code == 200
    d = _detail_any(env.patch("/api/org", json={"website_url": ok + "b"}, headers=AUTH))
    assert "at most 500 characters" in d[0]["msg"]


def _detail_any(r):
    assert r.status_code == 422, r.text
    return r.json()["detail"]


def _detail(r):
    assert r.status_code == 422, r.text
    msgs = " ".join(e["msg"] for e in r.json()["detail"])
    assert "https://" in msgs
    return r.json()["detail"]


@pytest.mark.parametrize("bad", BAD)
def test_org_website_rejects_bad_links(env, bad):
    before = env.get("/api/org", headers=AUTH).json()["website_url"]
    d = _detail(env.patch("/api/org", json={"website_url": bad}, headers=AUTH))
    assert d[0]["loc"][-1] == "website_url"
    assert env.get("/api/org", headers=AUTH).json()["website_url"] == before


@pytest.mark.parametrize("good", GOOD)
def test_org_website_accepts_https_or_empty(env, good):
    r = env.patch("/api/org", json={"website_url": f"  {good}  "}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["website_url"] == good  # stored stripped


@pytest.mark.parametrize("bad", BAD)
def test_template_cta_rejects_bad_links_on_create_and_patch(env, bad):
    tpls = env.get("/api/templates", headers=AUTH).json()
    _detail(env.post("/api/templates", json={"name": "T", "cta_url": bad}, headers=AUTH))
    assert len(env.get("/api/templates", headers=AUTH).json()) == len(tpls)
    tid = tpls[0]["id"]
    _detail(env.patch(f"/api/templates/{tid}", json={"cta_url": bad}, headers=AUTH))
    assert env.get("/api/templates", headers=AUTH).json()[0]["cta_url"] == tpls[0]["cta_url"]


def test_template_cta_accepts_https_or_empty(env):
    r = env.post("/api/templates", json={"name": "T", "cta_url": "https://shop.example"}, headers=AUTH)
    assert r.status_code == 200 and r.json()["cta_url"] == "https://shop.example"
    r = env.patch(f"/api/templates/{r.json()['id']}", json={"cta_url": ""}, headers=AUTH)
    assert r.status_code == 200 and r.json()["cta_url"] == ""


def _import(env, text):
    return env.post("/api/employees/import", files={"file": ("p.csv", text.encode(), "text/csv")}, headers=AUTH)


@pytest.mark.parametrize("field", ["linkedin_url", "x_url"])
def test_person_links_rejected_on_patch(env, field):
    assert _import(env, "email,first_name\nada@acme.example,Ada\n").status_code == 200
    emp = env.get("/api/employees", headers=AUTH).json()[0]
    d = _detail(env.patch(f"/api/employees/{emp['id']}", json={field: "http://linkedin.com/in/ada"}, headers=AUTH))
    assert d[0]["loc"][-1] == field
    r = env.patch(f"/api/employees/{emp['id']}", json={field: "https://www.linkedin.com/in/ada"}, headers=AUTH)
    assert r.status_code == 200 and r.json()[field] == "https://www.linkedin.com/in/ada"


def test_csv_with_a_bad_link_is_refused_whole_and_writes_nothing(env):
    assert _import(env, "email,first_name,linkedin\nada@acme.example,Ada,https://www.linkedin.com/in/ada\n").status_code == 200
    r = _import(env, "email,first_name,linkedin,x\n"
                     "ada@acme.example,Ada Changed,https://www.linkedin.com/in/ada,\n"
                     "bob@acme.example,Bob,http://linkedin.com/in/bob,javascript:alert(1)\n")
    assert r.status_code == 400
    msg = r.json()["detail"]
    assert "CSV not imported" in msg and "bob@acme.example (LinkedIn)" in msg and "bob@acme.example (X)" in msg
    people = env.get("/api/employees", headers=AUTH).json()
    assert [p["email"] for p in people] == ["ada@acme.example"]
    assert people[0]["first_name"] == "Ada"  # the valid row before the bad one was not applied either


def test_csv_with_valid_or_empty_links_imports(env):
    r = _import(env, "email,linkedin,x\nada@acme.example, https://www.linkedin.com/in/ada ,\n")
    assert r.status_code == 200 and r.json()["created"] == 1
    assert env.get("/api/employees", headers=AUTH).json()[0]["linkedin_url"] == "https://www.linkedin.com/in/ada"


def test_bootstrap_and_sample_data_pass_the_check(env):
    from app import main, services
    from app.links import is_valid_link

    db = session()
    try:
        assert services.stored_invalid_links(db) == {}
    finally:
        db.close()
    assert is_valid_link(main.SAMPLE_PERSON["linkedin_url"]) and is_valid_link(main.SAMPLE_PERSON["x_url"])


def test_links_stored_before_the_check_are_counted_at_startup_and_not_rendered(env, caplog):
    from app import main, models

    db = session()
    db.query(models.Organization).first().website_url = "http://acme.example"
    db.query(models.SignatureTemplate).first().cta_url = "javascript:alert(1)"
    db.add(models.Employee(organization_id=db.query(models.Organization).first().id, email="old@acme.example",
                           linkedin_url="http://linkedin.com/in/old", x_url="https://x.com/old"))
    db.commit()
    db.close()
    caplog.set_level(logging.WARNING, logger="signops.main")
    main.on_startup()
    assert ("org website_url=1, template cta_url=1, person linkedin_url=1" in caplog.text)
    assert "http://acme.example" not in caplog.text  # counts only, no values
    emp = next(e for e in env.get("/api/employees", headers=AUTH).json() if e["email"] == "old@acme.example")
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "http://acme.example" not in html and "javascript:" not in html and "linkedin.com/in/old" not in html


def test_shipped_sample_csv_still_imports(env):
    from pathlib import Path

    raw = (Path(__file__).resolve().parents[1] / "static" / "sample-employees.csv").read_text()
    r = _import(env, raw)
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 3


@pytest.mark.parametrize("bad", MORE_BAD)
def test_format_characters_and_port_zero_are_refused_on_save(env, bad):
    d = _detail(env.patch("/api/org", json={"website_url": bad}, headers=AUTH))
    assert d[0]["loc"][-1] == "website_url"


@pytest.mark.parametrize("good", MORE_GOOD)
def test_ports_1_to_65535_are_accepted(env, good):
    r = env.patch("/api/org", json={"website_url": good}, headers=AUTH)
    assert r.status_code == 200 and r.json()["website_url"] == good


STORED_BAD = {
    "website": "https://SECRET@evil.example",         # userinfo: render used to keep it
    "cta": "https://shop.example/x\x85",              # trailing NEL: render used to strip and keep it
    "linkedin": "https://www.linkedin.com/in/a\u200bda",  # zero-width space
    "x": "https://x.com:0/ada",                       # port 0
}


def test_stored_values_that_fail_the_rule_are_left_out_of_every_render(env):
    """Rows written directly (as before the rule was tightened): the signature, its plain-text
    fallback and the template preview leave each link out; valid links still render (control)."""
    from app import models

    assert _import(env, "email,first_name,linkedin,x\nada@acme.example,Ada,https://www.linkedin.com/in/ada,"
                        "https://x.com/ada\n").status_code == 200
    default = env.get("/api/templates", headers=AUTH).json()[0]
    assert env.patch(f"/api/templates/{default['id']}", headers=AUTH, json={"editor_mode": "classic"}).status_code == 200
    db = session()
    org = db.query(models.Organization).first()
    org.website_url = "https://www.acme.example"
    tpl = db.query(models.SignatureTemplate).filter_by(is_default=True).first()
    tpl.social_x = True
    tpl.cta_label = "Shop"
    tpl.cta_url = "https://shop.example/ok"
    db.commit()
    tid = tpl.id
    db.close()
    emp = env.get("/api/employees", headers=AUTH).json()[0]

    def outputs():
        sig = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()
        pv = env.get(f"/api/templates/{tid}/preview", headers=AUTH).json()
        return sig["html"] + sig["plain_text"], pv["html"] + pv["plain_text"]

    sig, pv = outputs()  # control: valid links render
    for good in ("https://www.acme.example", "https://shop.example/ok", "https://www.linkedin.com/in/ada",
                 "https://x.com/ada"):
        assert good in sig, good

    db = session()
    db.query(models.Organization).first().website_url = STORED_BAD["website"]
    tpl = db.get(models.SignatureTemplate, tid)
    tpl.cta_url = STORED_BAD["cta"]
    e = db.get(models.Employee, emp["id"])
    e.linkedin_url = STORED_BAD["linkedin"]
    e.x_url = STORED_BAD["x"]
    db.commit()
    db.close()
    sig, pv = outputs()
    for text in (sig, pv):
        assert "SECRET" not in text and "evil.example" not in text
        assert "shop.example" not in text and ">Shop<" not in text
    assert "linkedin.com" not in sig and "x.com" not in sig
    # The Gmail push body comes from the same renderer.
    from app import gmail_push

    db = session()
    try:
        pushed = gmail_push.desired_signature(db, db.query(models.Organization).first(),
                                              db.get(models.Employee, emp["id"]))
    finally:
        db.close()
    assert pushed.html and "ada@acme.example" in pushed.html
    for bad in ("SECRET", "evil.example", "shop.example", "linkedin.com", "x.com"):
        assert bad not in pushed.html, bad
