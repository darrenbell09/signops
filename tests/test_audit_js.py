"""static/audit.js appliedChangeCount, run in node: the per-user changes link on a rules_applied row."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

AUDIT_JS = Path(__file__).resolve().parent.parent / "static" / "audit.js"
NODE = shutil.which("node")


def _function_source() -> str:
    js = AUDIT_JS.read_text()
    m = re.search(r"^export function appliedChangeCount\(detail\) \{\n.*?^\}\n", js, re.M | re.S)
    assert m, "appliedChangeCount not found in audit.js"
    return m.group(0).removeprefix("export ")


def test_the_row_uses_appliedChangeCount():
    js = AUDIT_JS.read_text()
    assert "const n = appliedChangeCount(e.detail);\n      if (n) td.append(userChanges(e.plan_id, n));" in js
    assert "return c && r ? Number(c[1]) + Number(r[1]) : 0;" in _function_source()


CASES = [
    ("plan=p1 evaluated=9 changes=3 reassignments=2 conflicts=0 orphaned=0", 5),
    ("reassignments=2 conflicts=0 changes=3", 5),  # field order doesn't matter
    ("sync_run=r changes=7 reassignments=0 orphaned=0", 7),
    ("changes=0 reassignments=0", 0),
    ("changes=3 conflicts=0", 0),  # reassignments missing: no link, no throw
    ("reassignments=2 conflicts=0", 0),  # changes missing
    ("drift_changes=4 reassignments=1", 0),  # not the changes= key
    ("", 0),
    (None, 0),
    (42, 0),
    (["changes=3 reassignments=2"], 0),  # only a string detail is read, not anything that stringifies
    ({"detail": "changes=3 reassignments=2"}, 0),
]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_appliedChangeCount_in_node():
    inputs = [c for c, _ in CASES]
    script = _function_source() + f"\nconsole.log(JSON.stringify({json.dumps(inputs)}.map(appliedChangeCount)));\n"
    script += "console.log(JSON.stringify([appliedChangeCount(undefined), appliedChangeCount()]));\n"
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout
    got, undef = (json.loads(line) for line in out.splitlines())
    assert got == [n for _, n in CASES]
    assert undef == [0, 0]
