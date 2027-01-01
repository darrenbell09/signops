"""Vendor-agnostic ports. Adapters implement these; core never imports Graph/Google SDKs."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class DirectoryPerson:
    email: str
    first_name: str = ""
    last_name: str = ""
    job_title: str = ""
    department: str = ""
    phone: str = ""
    mobile: str = ""
    linkedin_url: str = ""
    x_url: str = ""
    photo_url: str = ""
    # Directory-sync fields (Phase 2a). CSV leaves these empty.
    display_name: str = ""
    office: str = ""
    company: str = ""
    external_id: str = ""
    # M365 shared-mailbox heuristic (Graph-only sync); other providers leave defaults.
    is_shared_mailbox: bool = False
    # True = enabled, False = disabled, None = unknown (property missing from directory).
    account_enabled: bool | None = True


@dataclass
class DirectoryGroup:
    """A group or organizational unit, used later for group -> template rules."""

    external_id: str
    name: str
    kind: str = "group"  # "group" or "orgunit"
    email: str = ""
    member_external_ids: list[str] = field(default_factory=list)


@dataclass
class DirectorySnapshot:
    """Everything a read-only directory sync returns in one pass."""

    provider: str
    people: list[DirectoryPerson]
    groups: list[DirectoryGroup] = field(default_factory=list)
    skipped: int = 0  # accounts deliberately left out (no mailbox, guest, disabled)


@dataclass
class StoredAsset:
    provider: str
    provider_ref: str
    filename: str
    content_type: str
    public_url: str
    content_hash: str


@dataclass
class DeployResult:
    provider: str
    mode: str
    detail: str
    payload: str = ""


class DirectoryProvider(Protocol):
    name: str

    def import_people(self, raw: bytes) -> list[DirectoryPerson]:
        """Parse vendor/source payload into normalized people."""


class DirectorySyncProvider(Protocol):
    """Read-only pull from a live directory (Entra ID, Google Workspace, ...).

    Adapters must never write to the directory and must never expose credentials
    through ``status()`` or exceptions.
    """

    name: str

    def status(self) -> dict:
        """Configuration state: env var *names* only, never values."""

    def fetch(self) -> DirectorySnapshot:
        """Return active people plus groups/OUs with their member external IDs."""


class AssetProvider(Protocol):
    name: str

    def store(
        self,
        *,
        organization_id: int,
        filename: str,
        content: bytes,
        content_type: str,
        public_base_url: str,
    ) -> StoredAsset:
        """Persist file and return a recipient-reachable HTTPS/HTTP URL."""


class DeployProvider(Protocol):
    name: str

    def deploy_html(self, *, email: str, html: str) -> DeployResult:
        """Apply or package a rendered signature for a mailbox."""
