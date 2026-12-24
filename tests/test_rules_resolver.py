"""Slice 2c resolver: pure precedence logic, no database."""

import pytest

from app.rules import Emp, Group, RuleSet, RuleSpec, World, compute_rows, ou_ancestors, resolve

DEFAULT, SALES, SUPPORT, LEGAL, EMEA = 1, 2, 3, 4, 5


def world(employees, groups=(), ous=None):
    """ous: {path: (external_id, [member ids])} for Google OUs."""
    gmap = {(g.kind, g.source, g.external_id): g for g in groups}
    ou_ext, emp_paths = {}, {}
    for path, (ext, members) in (ous or {}).items():
        gmap[("orgunit", "google", ext)] = Group(len(gmap) + 100, "google", "orgunit", ext, path, "", set(members))
        ou_ext[path] = ext
        for m in members:
            emp_paths.setdefault(m, []).append(path)
    return World(
        org_id=1,
        employees={e.id: e for e in employees},
        groups=gmap,
        ou_ext_by_path=ou_ext,
        emp_ou_paths=emp_paths,
        templates={DEFAULT: "Default", SALES: "Sales", SUPPORT: "Support", LEGAL: "Legal", EMEA: "EMEA"},
        rule_key_by_id={},
        rule_label_by_id={},
    )


def emp(i, source="google", tsrc="default", tid=DEFAULT, active=True):
    return Emp(i, f"u{i}@acme.example", f"User {i}", source, active, f"x{i}", tid, tsrc, None)


def grule(ext, tid, prio, source="google", enabled=True, rid=None):
    return RuleSpec("group", source, ext, tid, prio, True, enabled, rid, ext)


def ourule(ext, tid, sub=True, enabled=True):
    return RuleSpec("orgunit", "google", ext, tid, None, sub, enabled, None, ext)


def grp(ext, members, source="google"):
    return Group(hash(ext) % 1000, source, "group", ext, ext, f"{ext}@acme.example", set(members))


def test_ou_ancestors_walks_segments_exactly():
    assert ou_ancestors("/Sales/EMEA/UK") == ["/Sales/EMEA/UK", "/Sales/EMEA", "/Sales", "/"]
    assert ou_ancestors("/") == ["/"]
    assert ou_ancestors("/SalesOps") == ["/SalesOps", "/"]


def test_precedence_override_then_legacy_then_group_then_ou_then_default():
    w = world(
        [emp(1, tsrc="override", tid=LEGAL), emp(2, tsrc="legacy", tid=DEFAULT), emp(3), emp(4), emp(5)],
        [grp("sales", [1, 2, 3])],
        {"/": ("root", [5]), "/Sales": ("ou-sales", [1, 2, 3, 4])},
    )
    rs = RuleSet((grule("sales", SALES, 1), ourule("ou-sales", SUPPORT)), DEFAULT)
    got = {e: resolve(w.employees[e], rs, w) for e in w.employees}
    assert (got[1].template_id, got[1].source) == (LEGAL, "override")
    assert (got[2].template_id, got[2].source) == (DEFAULT, "legacy")
    assert (got[3].template_id, got[3].source, got[3].rule_key) == (SALES, "rule", "group:google:sales")
    assert (got[4].template_id, got[4].ou_path) == (SUPPORT, "/Sales")
    assert (got[5].template_id, got[5].source) == (DEFAULT, "default")


def test_release_legacy_lets_rules_apply():
    w = world([emp(2, tsrc="legacy")], [grp("sales", [2])])
    rs = RuleSet((grule("sales", SALES, 1),), DEFAULT)
    assert resolve(w.employees[2], rs, w).source == "legacy"
    assert resolve(w.employees[2], rs, w, release_legacy=True).template_id == SALES


def test_multi_group_highest_priority_wins_and_is_flagged():
    w = world([emp(1)], [grp("a", [1]), grp("b", [1])])
    rs = RuleSet((grule("a", SALES, 2), grule("b", SUPPORT, 1)), DEFAULT)
    r = resolve(w.employees[1], rs, w)
    assert r.template_id == SUPPORT and "multi_group" in r.flags
    assert r.matched_group_keys == ("group:google:b", "group:google:a")


def test_equal_priority_breaks_ties_by_rule_id():
    w = world([emp(1)], [grp("a", [1]), grp("b", [1])])
    rs = RuleSet((grule("a", SALES, 1, rid=9), grule("b", SUPPORT, 1, rid=3)), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == SUPPORT


def test_disabled_group_rule_is_skipped():
    w = world([emp(1)], [grp("a", [1]), grp("b", [1])])
    rs = RuleSet((grule("a", SALES, 1, enabled=False), grule("b", SUPPORT, 2)), DEFAULT)
    r = resolve(w.employees[1], rs, w)
    assert r.template_id == SUPPORT and "multi_group" not in r.flags


def test_group_rule_only_matches_its_own_source():
    w = world([emp(1, source="m365"), emp(2)], [grp("g", [1], source="m365")])
    rs = RuleSet((grule("g", SALES, 1, source="google"),), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == DEFAULT


def test_nearest_ou_wins():
    ous = {"/": ("root", []), "/Sales": ("s", []), "/Sales/EMEA": ("se", [1]), "/Sales/EMEA/UK": ("seu", [2])}
    w = world([emp(1), emp(2)], ous=ous)
    rs = RuleSet((ourule("root", LEGAL), ourule("s", SALES), ourule("se", EMEA)), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == EMEA
    r2 = resolve(w.employees[2], rs, w)
    assert (r2.template_id, r2.ou_path) == (EMEA, "/Sales/EMEA")
    assert "inherited" in r2.reason


def test_include_sub_ous_false_skips_that_rule_and_keeps_walking():
    ous = {"/": ("root", []), "/Sales": ("s", [1]), "/Sales/EMEA": ("se", [2])}
    w = world([emp(1), emp(2)], ous=ous)
    rs = RuleSet((ourule("root", LEGAL), ourule("s", SALES, sub=False)), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == SALES  # placed directly
    r2 = resolve(w.employees[2], rs, w)
    assert (r2.template_id, r2.ou_path) == (LEGAL, "/")


def test_disabled_ou_rule_is_skipped_and_walk_continues():
    ous = {"/": ("root", []), "/Sales": ("s", []), "/Sales/EMEA": ("se", [1])}
    w = world([emp(1)], ous=ous)
    rs = RuleSet((ourule("s", SALES), ourule("se", EMEA, enabled=False)), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == SALES


def test_sales_rule_never_matches_salesops():
    ous = {"/": ("root", []), "/Sales": ("s", [1]), "/SalesOps": ("so", [2]), "/sales": ("lower", [3])}
    w = world([emp(1), emp(2), emp(3)], ous=ous)
    rs = RuleSet((ourule("s", SALES),), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == SALES
    assert resolve(w.employees[2], rs, w).template_id == DEFAULT  # prefix is not ancestry
    assert resolve(w.employees[3], rs, w).template_id == DEFAULT  # case-sensitive


def test_ancestor_missing_from_mirror_is_skipped():
    ous = {"/": ("root", []), "/A/B/C": ("abc", [1])}  # /A/B and /A not mirrored
    w = world([emp(1)], ous=ous)
    rs = RuleSet((ourule("root", LEGAL),), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == LEGAL


def test_users_with_zero_or_several_ous_are_flagged_and_skip_ou_rules():
    ous = {"/": ("root", [2]), "/Sales": ("s", [2])}
    w = world([emp(1), emp(2)], ous=ous)
    rs = RuleSet((ourule("root", LEGAL),), DEFAULT)
    r1, r2 = resolve(w.employees[1], rs, w), resolve(w.employees[2], rs, w)
    assert "no_ou" in r1.flags and r1.template_id == DEFAULT
    assert "multi_ou" in r2.flags and r2.template_id == DEFAULT


def test_m365_and_csv_users_never_match_ou_rules():
    ous = {"/": ("root", [1, 2])}
    w = world([emp(1, source="m365"), emp(2, source="csv")], ous=ous)
    rs = RuleSet((ourule("root", LEGAL),), DEFAULT)
    assert all(resolve(e, rs, w).template_id == DEFAULT for e in w.employees.values())
    assert all("no_ou" not in resolve(e, rs, w).flags for e in w.employees.values())


def test_rule_on_missing_group_matches_no_one():
    w = world([emp(1)])
    rs = RuleSet((grule("gone", SALES, 1),), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == DEFAULT


def test_rule_pointing_at_unknown_template_is_ignored():
    w = world([emp(1)], [grp("a", [1])])
    rs = RuleSet((grule("a", 999, 1),), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == DEFAULT


def test_override_on_unknown_template_falls_through_to_rules():
    w = world([emp(1, tsrc="override", tid=999)], [grp("a", [1])])
    rs = RuleSet((grule("a", SALES, 1),), DEFAULT)
    assert resolve(w.employees[1], rs, w).template_id == SALES


@pytest.mark.parametrize("override,expected", [(None, SALES), (LEGAL, LEGAL)])
def test_proposed_override_set_or_cleared(override, expected):
    w = world([emp(1, tsrc="override", tid=SUPPORT)], [grp("a", [1])])
    rs = RuleSet((grule("a", SALES, 1),), DEFAULT)
    assert resolve(w.employees[1], rs, w, override=override).template_id == expected


def test_compute_rows_skips_inactive_and_counts_changes_vs_reassignments():
    w = world([emp(1), emp(2, active=False), emp(3, tid=SALES)], [grp("a", [1, 2, 3])])
    rs = RuleSet((grule("a", SALES, 1),), DEFAULT)
    rows, stats = compute_rows(w, RuleSet((), DEFAULT), rs)
    by_id = {r.emp.id: r.kind for r in rows}
    assert by_id == {1: "change", 3: "reassign"}  # 3 already renders Sales; only the reason moves
    assert stats["evaluated"] == 2 and stats["changes"] == 1 and stats["reassignments"] == 1


def test_no_default_template_resolves_to_none():
    w = world([emp(1, tid=None)])
    assert resolve(w.employees[1], RuleSet((), None), w).template_id is None
