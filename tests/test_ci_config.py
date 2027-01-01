"""The test harness itself: per-test timeout (pytest-timeout) and the full-suite CI workflow."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_pytest_timeout_is_pinned_hashed_and_on(request):
    assert "pytest-timeout==2.4.0" in (ROOT / "requirements-dev.txt").read_text().splitlines()
    lock = (ROOT / "requirements-dev.lock").read_text()
    entry = re.search(r"^pytest-timeout==2\.4\.0 \\\n((?:    --hash=sha256:[0-9a-f]{64}(?: \\)?\n)+)", lock, re.M)
    assert entry and entry.group(1).count("--hash=sha256:") == 2
    assert "pytest-timeout" not in (ROOT / "requirements.lock").read_text()  # test-only
    assert request.config.pluginmanager.hasplugin("timeout")
    assert request.config.getini("timeout") == "60"


def test_tests_workflow_is_locked_down():
    wf = (ROOT / ".github/workflows/tests.yml").read_text()
    assert re.search(r"^permissions:\n  contents: read\n", wf, re.M)
    assert "secrets." not in wf and "pull_request_target" not in wf
    uses = re.findall(r"uses: (\S+)", wf)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses
    assert "persist-credentials: false" in wf
    assert 'python-version: ["3.11", "3.12", "3.13"]' in wf
    assert "--require-hashes -r requirements-dev.lock" in wf
    assert "installs pwsh" not in wf and "Tests that need pwsh skip here" not in wf
    assert "git diff --no-renames --name-only" in wf
    for name in ("addin-bundle.yml", "designer-bundle.yml"):
        bundle = (ROOT / ".github/workflows" / name).read_text()
        assert "git diff --no-renames --name-only" in bundle
        assert "Could not compare this pull request with its base." in bundle


CI_WORKFLOWS = ["tests.yml", "addin-bundle.yml", "designer-bundle.yml"]


@pytest.mark.parametrize("name", CI_WORKFLOWS)
def test_workflows_run_once_per_change_and_are_bounded(name):
    """Minutes: pull_request runs, push only on main (a PR branch is never run twice), a newer
    PR push cancels the older run (a main run in progress never), every job has a time limit, read-only token."""
    wf = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
    on = wf[True]  # PyYAML reads the bare key `on` as True
    assert set(on) == {"pull_request", "push"}
    assert on["push"]["branches"] == ["main"]
    # Pull requests always run so required checks report on docs-only PRs. Pushes to main may skip.
    pr = on["pull_request"] or {}
    assert "branches" not in pr and "paths" not in pr and "paths-ignore" not in pr
    push_filters = {k: v for k, v in on["push"].items() if k in ("paths", "paths-ignore")}
    assert push_filters
    assert wf["permissions"] == {"contents": "read"}
    assert wf["concurrency"] == {"group": "${{ github.workflow }}-${{ github.ref }}",
                                 "cancel-in-progress": "${{ github.event_name == 'pull_request' }}"}
    for job in wf["jobs"].values():
        assert 0 < job["timeout-minutes"] <= 15


def test_the_suite_runs_with_pwsh_required_and_without_docs():
    """tests.yml is the only Python CI job: pwsh must be there (a check step, plus
    SIGNOPS_REQUIRE_PWSH=1 so a missing pwsh fails instead of skipping), and the suite runs with
    docs/ and README.md deleted, which is what makes skipping docs-only changes safe: a test that
    needs those files fails in CI rather than going unrun on a docs-only PR."""
    wf = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())
    assert wf[True]["pull_request"] is None
    assert wf[True]["push"]["paths-ignore"] == ["docs/**", "README.md"]
    assert not (ROOT / ".github/workflows/server-rule-pwsh.yml").exists()  # folded in here
    (job,) = wf["jobs"].values()
    steps = job["steps"]
    names = [s.get("name", s.get("uses", "")) for s in steps]
    suite = names.index("Full suite")
    check = names.index("Check PowerShell 7 is present")
    hide = names.index("Hide docs/ and README.md (docs-only changes skip this workflow)")
    scope = names.index("Docs-only pull requests still report this check")
    assert scope < check < suite and hide < suite
    assert steps[check]["shell"] == "pwsh"  # run by PowerShell itself: no pwsh, the step fails
    assert "if ($PSVersionTable.PSVersion.Major -lt 7) { exit 1 }" in steps[check]["run"]
    assert "continue-on-error" not in steps[check]
    assert steps[check]["if"] == "steps.scope.outputs.code == 'true'"
    assert steps[hide]["run"] == "rm -rf docs README.md"
    assert steps[suite]["env"] == {"SIGNOPS_REQUIRE_PWSH": "1"}
    assert steps[suite]["run"] == ".venv/bin/python -m pytest -q"
    assert all("continue-on-error" not in s for s in steps)
    addin = yaml.safe_load((ROOT / ".github/workflows/addin-bundle.yml").read_text())
    designer = yaml.safe_load((ROOT / ".github/workflows/designer-bundle.yml").read_text())
    assert addin[True]["pull_request"] is None
    assert designer[True]["pull_request"] is None
    assert addin["jobs"]["rebuild-and-diff"]
    assert designer["jobs"]["rebuild-and-diff"]


def test_a_missing_pwsh_fails_when_required(tmp_path):
    """SIGNOPS_REQUIRE_PWSH=1 with no pwsh on PATH fails the run, not a skip. Run end to end in a
    subprocess because conftest's isolation deletes SIGNOPS_* variables before tests import."""
    env = os.environ.copy()
    env["PATH"] = str(tmp_path)
    env["SIGNOPS_REQUIRE_PWSH"] = "1"
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--co",
                        "tests/test_server_rule.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "SIGNOPS_REQUIRE_PWSH=1 but pwsh is not on PATH" in r.stdout + r.stderr
    env["PATH"] = os.environ["PATH"]  # control: with pwsh present the same command collects
    if shutil.which("pwsh"):
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--co",
                            "tests/test_server_rule.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
