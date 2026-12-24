from app.config import get_settings
from app.providers.assets_local import LocalAssetProvider
from app.providers.assets_url import UrlAssetProvider
from app.providers.base import AssetProvider, DeployProvider, DirectoryProvider
from app.providers.deploy_export import ExportDeployProvider
from app.providers.directory_csv import CsvDirectoryProvider


def get_directory_provider() -> DirectoryProvider:
    settings = get_settings()
    if settings.directory_provider == "csv":
        return CsvDirectoryProvider()
    raise ValueError(f"Unknown directory provider: {settings.directory_provider}")


def get_asset_provider() -> AssetProvider:
    settings = get_settings()
    if settings.asset_provider == "local":
        return LocalAssetProvider()
    if settings.asset_provider == "url":
        return UrlAssetProvider()
    raise ValueError(f"Unknown asset provider: {settings.asset_provider}")


def get_url_asset_provider() -> UrlAssetProvider:
    """Always available — SharePoint guest / CDN URLs alongside local uploads."""
    return UrlAssetProvider()


def get_deploy_provider() -> DeployProvider:
    settings = get_settings()
    if settings.deploy_provider == "export":
        return ExportDeployProvider()
    if settings.deploy_provider == "gmail":
        # Rendering a signature must never write to a mailbox. Gmail push runs only
        # through the admin preview -> confirm flow (app/gmail_push.py).
        raise ValueError("DEPLOY_PROVIDER=gmail is not supported; use the Gmail push preview on /directory")
    raise ValueError(f"Unknown deploy provider: {settings.deploy_provider}")
