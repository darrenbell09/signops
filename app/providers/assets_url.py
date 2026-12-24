"""Register email-safe absolute URLs (SharePoint guest links, CDN, company web)."""

from urllib.parse import urlparse

from app.images import ALLOWED, ALLOWED_TYPES_TEXT, safe_filename
from app.links import https_link_or_empty, is_valid_link
from app.providers.base import StoredAsset


class UrlAssetProvider:
    """No file bytes stored — IT supplies a recipient-reachable HTTPS URL."""

    name = "url"

    def store(
        self,
        *,
        organization_id: int,
        filename: str,
        content: bytes,
        content_type: str,
        public_base_url: str,
    ) -> StoredAsset:
        raise NotImplementedError("URL provider registers remote URLs; use register()")

    def register(
        self,
        *,
        organization_id: int,
        public_url: str,
        filename: str = "",
        content_type: str = "image/png",
    ) -> StoredAsset:
        # Never fetched here (no server-side requests to customer-supplied URLs), so the bytes
        # cannot be checked: the URL must pass the link rule and the declared type must be one of
        # the raster types; the stored filename takes that type's extension.
        if not is_valid_link(public_url) or not (public_url or "").strip():
            raise ValueError("public_url must be an absolute https:// image URL with a host name "
                             "(no user@ part, spaces, quotes or control characters)")
        url = https_link_or_empty(public_url)
        mime = (content_type or "image/png").strip().lower()
        if mime == "image/jpg":
            mime = "image/jpeg"
        if mime not in ALLOWED:
            raise ValueError(f"content_type must be one of {', '.join(ALLOWED)} ({ALLOWED_TYPES_TEXT})")
        name = filename.strip() or (urlparse(url).path.rsplit("/", 1)[-1] or "remote-asset")
        return StoredAsset(
            provider=self.name,
            provider_ref=url,
            filename=safe_filename(name, mime),
            content_type=mime,
            public_url=url,
            content_hash="",
        )
