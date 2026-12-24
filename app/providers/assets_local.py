import hashlib
import re
import uuid
from pathlib import Path

from app.config import ASSETS_DIR
from app.providers.base import StoredAsset


class LocalAssetProvider:
    """Filesystem asset adapter. Swap for SharePoint/S3/Drive without changing render."""

    name = "local"

    def store(
        self,
        *,
        organization_id: int,
        filename: str,
        content: bytes,
        content_type: str,
        public_base_url: str,
    ) -> StoredAsset:
        safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename).name) or "asset.bin"
        ref = f"{organization_id}/{uuid.uuid4().hex}_{safe}"
        path = ASSETS_DIR / ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        base = public_base_url.rstrip("/")
        return StoredAsset(
            provider=self.name,
            provider_ref=ref,
            filename=safe,
            content_type=content_type,
            public_url=f"{base}/assets/{ref}",
            content_hash=digest,
        )
