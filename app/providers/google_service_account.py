"""Customer-owned Google service account: key loading and signed JWT assertions.

Shared by the read-only directory adapter and the Gmail signature push adapter.
Keys are read from a file path given in an environment variable; the key, the
assertion and any access token are never logged or returned.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from app.providers.directory_http import DirectoryConfigError, encode_jwt

TOKEN_URL = "https://oauth2.googleapis.com/token"  # fixed: never taken from the key file
JWT_BEARER_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"


def load_service_account_key(path: str | None, provider: str, env_name: str) -> dict:
    if not path:
        raise DirectoryConfigError(f"{provider}: missing configuration: {env_name}")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise DirectoryConfigError(f"{provider}: cannot read the JSON key at {env_name}") from None
    if not isinstance(data, dict) or data.get("type") != "service_account":
        raise DirectoryConfigError(f"{provider}: key file is not a service account key")
    if not data.get("client_email") or not data.get("private_key"):
        raise DirectoryConfigError(f"{provider}: key file is missing client_email or private_key")
    return data


def build_assertion(
    key_data: dict, scopes: list[str], provider: str, subject: str | None = None
) -> str:
    """RS256 JWT for the OAuth 2.0 JWT-bearer grant. ``subject`` = DWD impersonation."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    try:
        key = serialization.load_pem_private_key(key_data["private_key"].encode(), password=None)
    except (ValueError, TypeError):
        raise DirectoryConfigError(f"{provider}: service account private key could not be loaded") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise DirectoryConfigError(f"{provider}: service account key must be RSA")
    now = int(time.time())
    claims = {
        "iss": key_data["client_email"],
        "scope": " ".join(scopes),
        "aud": TOKEN_URL,
        "iat": now,
        "exp": now + 3600,
    }
    if subject:
        claims["sub"] = subject
    header = {"alg": "RS256", "typ": "JWT"}
    if key_data.get("private_key_id"):
        header["kid"] = key_data["private_key_id"]
    return encode_jwt(header, claims, lambda data: key.sign(data, padding.PKCS1v15(), hashes.SHA256()))
