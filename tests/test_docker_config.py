"""Validate Docker packaging: Dockerfile, .dockerignore, compose, and the docker CI workflow.

These tests read only the Docker and workflow files (never docs/ or README.md — CI deletes
those before pytest). They do not build or run containers.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

DOCKERFILE = ROOT / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"
COMPOSE = ROOT / "docker-compose.yml"
DOCKER_WF = ROOT / ".github/workflows/docker.yml"

SHA_PINNED = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")


def test_dockerfile_is_hardened_non_root_with_hashed_install_and_healthcheck():
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in text
    assert "AS builder" in text
    assert "pip install --no-cache-dir --require-hashes -r requirements.lock" in text
    assert re.search(r"^USER\s+signops", text, re.M)
    assert "10001" in text
    assert "EXPOSE 8742" in text
    assert "HEALTHCHECK" in text
    assert "http://127.0.0.1:8742/api/health" in text
    assert "urllib.request" in text
    assert "curl" not in text.lower()
    assert 'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8742"]' in text
    assert "/app/data" in text
    assert "/app/data/assets" in text
    assert "MALLOC_ARENA_MAX=2" in text


def test_dockerignore_excludes_secrets_data_and_vcs():
    text = DOCKERIGNORE.read_text(encoding="utf-8")
    lines = {ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")}
    for required in (".git/", ".env", ".env.*", "data/", ".venv/", "tests/", "__pycache__/"):
        assert required in lines or any(
            ln == required or ln.rstrip("/") == required.rstrip("/") for ln in lines
        ), f"missing {required!r} in .dockerignore"
    # Broader patterns also accepted for sqlite / caches.
    joined = "\n".join(sorted(lines))
    assert ".env" in joined
    assert "data/" in joined
    assert ".git" in joined


def test_docker_compose_is_valid_loopback_and_hardened():
    raw = COMPOSE.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    assert isinstance(data, dict) and "services" in data

    signops = data["services"]["signops"]
    assert signops.get("image") == "ghcr.io/darrenbell09/signops:latest"
    assert "build" not in signops  # build is commented; contributors can uncomment locally
    assert "# build: ." in raw
    assert "docker compose pull" in raw  # upgrade path in header comments
    assert signops.get("env_file") == ".env" or signops.get("env_file") == [".env"]
    ports = signops["ports"]
    assert "127.0.0.1:8742:8742" in ports
    assert not any(str(p).startswith("0.0.0.0:") or str(p) == "8742:8742" for p in ports)
    assert "./data:/app/data" in signops["volumes"]
    assert signops.get("restart") == "unless-stopped"
    assert "no-new-privileges:true" in signops.get("security_opt", [])
    assert signops.get("read_only") in (None, False)
    assert "/tmp" in (signops.get("tmpfs") or [])

    postgres = data["services"]["postgres"]
    assert postgres.get("profiles") == ["postgres"]
    assert str(postgres.get("image", "")).startswith("postgres:16")
    assert "healthcheck" in postgres
    assert "signops_pgdata" in (data.get("volumes") or {})


def test_docker_workflow_is_sha_pinned_and_least_privilege():
    text = DOCKER_WF.read_text(encoding="utf-8")
    wf = yaml.safe_load(text)

    perms = wf["permissions"]
    assert perms.get("contents") == "read"
    assert perms.get("packages") == "write"
    assert set(perms) <= {"contents", "packages"}

    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses and all(SHA_PINNED.fullmatch(u) for u in uses), uses
    assert any(u.startswith("actions/checkout@") for u in uses)
    assert any(u.startswith("docker/build-push-action@") for u in uses)
    assert any(u.startswith("docker/login-action@") for u in uses)
    assert any(u.startswith("docker/setup-buildx-action@") for u in uses)
    assert any(u.startswith("docker/metadata-action@") for u in uses)

    assert "persist-credentials: false" in text
    assert "ghcr.io/darrenbell09/signops" in text
    assert "secrets.GITHUB_TOKEN" in text
    # PR / main: build without push; tags / releases: push.
    assert "push:" in text
    assert "refs/tags/v" in text
    assert "pull_request" in text
