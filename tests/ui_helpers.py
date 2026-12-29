"""Helpers for the redesigned console tests."""

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "static"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not installed")


def read(name):
    return (STATIC / name).read_text()


def code(name):
    """Module source without full-line comments."""
    return "\n".join(line for line in read(name).splitlines() if not line.strip().startswith("//"))


def css_rule(selector, sheet="styles.css"):
    m = re.search(rf"(?:^|\n){re.escape(selector)}\s*\{{([^}}]*)\}}", read(sheet))
    assert m, f"{selector} not found in {sheet}"
    return m.group(1)


def run_js(module, expr):
    """Evaluate expr in node with the module's exports bound to `m`.

    The module is copied to .mjs so older Node versions load it as ESM without package.json.
    """
    with tempfile.TemporaryDirectory() as tmp:
        for src in STATIC.glob("*.js"):
            body = re.sub(r'(from "\./[\w-]+)\.js"', r'\1.mjs"', src.read_text())
            Path(tmp, src.stem + ".mjs").write_text(body)
        url = Path(tmp, module.removesuffix(".js") + ".mjs").as_uri()
        script = f"import * as m from {json.dumps(url)};\nconsole.log(JSON.stringify(await ({expr})));\n"
        out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                             timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)
