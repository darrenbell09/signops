"""Same-org checks for brand kits and images referenced by a schema-2 document."""

from __future__ import annotations

import posixpath
import unicodedata
from urllib.parse import unquote, urlsplit

from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.visual_v2_fields import ASSET_PATH


def iter_blocks(doc: dict):
    for tree in ("newMessage", "reply"):
        for row in doc.get(tree) or []:
            for col in row["columns"]:
                yield from col["blocks"]


def _host(url: str) -> str:
    host = unicodedata.normalize("NFKC", unquote(urlsplit(url).hostname or "")).lower()
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        pass
    return host.rstrip(".")


def _decoded_path(url: str) -> str:
    path = urlsplit(url).path
    for _ in range(3):
        path = unquote(path)
    path = "/" + path.replace("\\", "/").lstrip("/")
    return posixpath.normpath(path)


def local_asset_ref(src: str, public_base_url: str) -> str | None:
    """``{org}/{file}`` when ``src`` points at this install's ``/assets/``. Other hosts → None."""
    if not src or src.startswith("{{"):
        return None
    path = src
    if not src.startswith("/"):
        base = (public_base_url or "").rstrip("/")
        if not base or _host(src) != _host(base):
            return None
        prefix = urlsplit(base).path.rstrip("/")
        path = _decoded_path(src)
        if prefix and path.startswith(prefix + "/"):
            path = path[len(prefix):]
        if path.lower() != "/assets" and not path.lower().startswith("/assets/"):
            return None
    if not ASSET_PATH.fullmatch(path) or ".." in path:
        raise ValueError("unknown_asset")
    return path[len("/assets/"):]


def _require(db: Session, model, ident, org_id: int, error: str) -> None:
    row = db.get(model, ident)
    if not row or row.organization_id != org_id:
        raise ValueError(error)


def reject_cross_org_refs(db: Session, org: models.Organization, doc: dict) -> None:
    """Refuse brand kits and local assets that are not this org's (S6)."""
    if doc.get("brand_kit_id") is not None:
        _require(db, models.BrandKit, doc["brand_kit_id"], org.id, "unknown_brand_kit")
    base = get_settings().public_base_url
    for block in iter_blocks(doc):
        if block.get("brand_kit_id") is not None:
            _require(db, models.BrandKit, block["brand_kit_id"], org.id, "unknown_brand_kit")
        if block.get("logo_asset_id") is not None:
            _require(db, models.Asset, block["logo_asset_id"], org.id, "unknown_asset")
        for key in ("src", "imageUrl"):
            ref = local_asset_ref(block.get(key) or "", base)
            if ref is None:
                continue
            asset = db.query(models.Asset).filter(
                models.Asset.organization_id == org.id,
                models.Asset.provider == "local",
                models.Asset.provider_ref == ref,
            ).first()
            if not asset:
                raise ValueError("unknown_asset")
