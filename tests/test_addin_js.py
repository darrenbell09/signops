"""Runs the Outlook add-in's JS tests (addin/outlook/test, node:test, no npm deps): behavioural
tests of src/launchevent.js and the committed bundle's Office.onReady / NAA smoke test.

Skipped when Node.js isn't installed; the tests need Node 20+ (node:test, node:vm only).
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ADDIN_DIR = Path(__file__).resolve().parent.parent / "addin" / "outlook"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js not installed")
def test_launchevent_js_behaviour():
    proc = subprocess.run(
        [NODE, "--test", "test/launchevent.test.js", "test/bundle-naa.test.js"],
        cwd=ADDIN_DIR,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    # Node 20 prints "# fail 0"; Node 24 uses the unicode info prefix "ℹ fail 0".
    assert "# fail 0" in proc.stdout or "ℹ fail 0" in proc.stdout
