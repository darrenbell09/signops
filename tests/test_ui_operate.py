"""Employee inspector, rules draft bar, deploy confirmation and the directory shell."""

import json
import re

from tests.rules_fixtures import AUTH, seed_world
from tests.ui_helpers import code, css_rule, needs_node, read, run_js


@needs_node
def test_person_facts_skip_empty_fields():
    emp = {"email": "a@acme.example", "job_title": "CTO", "department": "", "phone": ""}
    got = run_js("inspector.js", f'm.personFacts({json.dumps(emp)}, {{template: "Main", assignedBy: "Default"}})')
    assert got == [["Email", "a@acme.example"], ["Title", "CTO"], ["Signature", "Main"], ["Assigned by", "Default"]]


def test_inspector_is_sandboxed_and_closes_on_lock():
    src = code("inspector.js")
    assert "sandboxFrame(data.preview_html || data.html" in src and "if (open === dlg)" in src
    assert "closeInspector();" in code("app.js")


def test_draft_bar_floats_and_keeps_review_flow():
    src = code("rules.js")
    assert src.count('"status draft-bar"') == 2 and 'startReview("rules")' in src
    assert "position: sticky" in css_rule(".status.draft-bar", "console.css")


def test_department_pin_needs_confirmation():
    html = read("index.html")
    assert html.index('id="rolloutConnectors"') < html.index('id="assignForm"')
    handler = code("app.js").split('$("#assignForm").addEventListener')[1]
    assert handler.index("if (!confirmed) return;") < handler.index("/api/employees/assign-department")


def test_directory_shares_the_sidebar():
    nav = lambda page: re.search(r'<nav class="console-nav".*?</nav>', read(page), re.S).group(0)
    labels = lambda s: re.findall(r'data-icon="(\w+)" aria-hidden="true"></span>([^<]+)<', s)
    assert re.findall(r'data-tab="(\w+)"', nav("index.html")) == re.findall(r'href="/#(\w+)"', nav("directory.html"))
    assert labels(nav("index.html")) == labels(nav("directory.html"))
    html = read("directory.html")
    for target in re.findall(r'class="subtab" href="#(\w+)"', html):
        assert f'id="{target}"' in html
    assert html.index('id="tokenForm"') < html.index("data-sections")


@needs_node
def test_directory_sections_from_hash():
    expr = ('["", "#gmailPush", "#serverRuleGoogle", "#serverRule", "#nope"]'
            '.map((h) => m.sectionFromHash(h, ["sync", "gmailPush", "serverRule"]))')
    assert run_js("directory-nav.js", expr) == ["sync", "gmailPush", "serverRule", "serverRule", "sync"]
    assert run_js("directory-nav.js", 'm.sectionFromHash("#serverRule", ["sync", "gmailPush"])') == "sync"


def test_inspector_api_contract(env):
    seed_world()
    emp = env.get("/api/employees", headers=AUTH).json()[0]
    assert {"source", "office", "phone", "mobile", "template_assigned_at"} <= set(emp)
    assert env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["preview_html"]
