from app.providers.base import DeployResult


class ExportDeployProvider:
    """Vendor-neutral deploy: package HTML for IT-led install / later API push."""

    name = "export"

    def deploy_html(self, *, email: str, html: str) -> DeployResult:
        return DeployResult(
            provider=self.name,
            mode="export",
            detail=f"HTML packaged for {email}. Push adapters (Gmail/M365) plug in later.",
            payload=html,
        )


# Stubs documenting future adapters (not registered until credentials exist).


class SharePointAssetProviderStub:
    name = "sharepoint"

    def store(self, **kwargs):  # pragma: no cover - interface placeholder
        raise NotImplementedError(
            "SharePoint adapter: Graph upload + email-safe guest/public URL publish"
        )


# Gmail push lives in app/providers/deploy_gmail.py (slice 2b).


class Microsoft365DeployProviderStub:
    name = "microsoft365"

    def deploy_html(self, **kwargs):  # pragma: no cover
        raise NotImplementedError("M365 mailbox / add-in / server-side deploy")
