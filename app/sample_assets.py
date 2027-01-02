"""Install vendored designer sample images as ordinary org assets.

Designer starters point at ``/static/designer/assets/``. Saved signatures may only
use uploaded ``/assets/`` files or https URLs, so those sample paths are copied
into the org asset store before the document is parsed. SVG logos are stored as
the PNG copies beside the designer, because SVG uploads are refused.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from sqlalchemy.orm import Session

from app import models
from app.config import ROOT, get_settings
from app.images import detect_image_type
from app.providers import get_asset_provider

STATIC_PREFIX = "/static/designer/assets/"
_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*\.(?:svg|png|jpe?g|gif|webp)$", re.I)
DESIGNER_ASSETS = ROOT / "static" / "designer" / "assets"
LOGO_PNG = ROOT / "static" / "designer" / "logo-png"


def is_sample_path(value: str) -> bool:
    return isinstance(value, str) and value.startswith(STATIC_PREFIX)


def sample_file(src: str) -> tuple[Path, str]:
    """Return the file to store and the filename to store it under."""
    rel = src[len(STATIC_PREFIX):]
    if not _SAFE.fullmatch(rel) or ".." in rel or rel.startswith("/"):
        raise ValueError("Sample image path is not allowed")
    path = (DESIGNER_ASSETS / rel).resolve()
    root = DESIGNER_ASSETS.resolve()
    if root not in path.parents and path != root:
        raise ValueError("Sample image path is not allowed")
    if path.suffix.lower() == ".svg":
        png = LOGO_PNG / f"{path.stem}.png"
        if not png.is_file():
            raise ValueError("Sample logo is missing its PNG copy")
        return png, f"{path.stem}.png"
    if not path.is_file():
        raise ValueError("Sample image is missing")
    return path, path.name


def install_sample(db: Session, org: models.Organization, src: str) -> str:
    """Copy one sample image into the org and return its ``/assets/`` path."""
    path, filename = sample_file(src)
    content = path.read_bytes()
    mime = detect_image_type(content)
    if not mime:
        raise ValueError("Sample image is not a PNG, JPEG, GIF, or WebP")
    digest = hashlib.sha256(content).hexdigest()
    existing = (
        db.query(models.Asset)
        .filter(
            models.Asset.organization_id == org.id,
            models.Asset.provider == "local",
            models.Asset.content_hash == digest,
        )
        .first()
    )
    if existing and existing.provider_ref:
        return f"/assets/{existing.provider_ref}"
    try:
        stored = get_asset_provider().store(
            organization_id=org.id,
            filename=filename,
            content=content,
            content_type=mime,
            public_base_url=get_settings().public_base_url,
        )
    except OSError as exc:
        raise OSError(f"Could not store sample image {filename}") from exc
    asset = models.Asset(
        organization_id=org.id,
        provider=stored.provider,
        provider_ref=stored.provider_ref,
        filename=stored.filename,
        content_type=stored.content_type,
        public_url=stored.public_url,
        content_hash=stored.content_hash,
    )
    db.add(asset)
    db.flush()
    return f"/assets/{stored.provider_ref}"


def rewrite_sample_images(db: Session, org: models.Organization, doc: dict) -> dict:
    """Replace designer sample image paths with installed ``/assets/`` paths."""
    cache: dict[str, str] = {}

    def swap(value):
        if isinstance(value, dict):
            return {key: swap(item) for key, item in value.items()}
        if isinstance(value, list):
            return [swap(item) for item in value]
        if is_sample_path(value):
            if value not in cache:
                cache[value] = install_sample(db, org, value)
            return cache[value]
        return value

    return swap(doc)


def sample_public_url(db: Session, org: models.Organization, src: str) -> str:
    """Public URL of an installed sample image, installing it when needed."""
    ref = install_sample(db, org, src).removeprefix("/assets/")
    asset = (
        db.query(models.Asset)
        .filter(models.Asset.organization_id == org.id, models.Asset.provider_ref == ref)
        .one()
    )
    return asset.public_url
