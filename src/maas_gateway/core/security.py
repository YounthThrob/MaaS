"""Security helpers: secret reference resolution and virtual key cryptographic utilities."""

import hashlib
import hmac
import os
import re
import secrets

from maas_gateway.core.errors import InternalServerError

ENV_VAR_NAME_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")
VIRTUAL_KEY_PREFIX = "sk-maas-"
ADMIN_SESSION_PREFIX = "adm-maas-"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def generate_virtual_key() -> str:
    """Generate a high-entropy virtual API key in the format sk-maas-<32hex>."""
    return f"{VIRTUAL_KEY_PREFIX}{secrets.token_hex(16)}"


def generate_admin_session_token() -> str:
    """Generate a high-entropy admin session token in the format adm-maas-<64hex>."""
    return f"{ADMIN_SESSION_PREFIX}{secrets.token_hex(32)}"


def hash_password(password: str) -> str:
    """Hash a password with per-password random salt using stdlib hashlib.scrypt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return False
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def hash_virtual_key(plaintext: str, salt: str) -> str:
    """Compute a salted SHA-256 hex digest for a virtual API key."""
    return hashlib.sha256(f"{salt}:{plaintext}".encode()).hexdigest()


def mask_key_prefix(plaintext: str) -> str:
    """Return a non-sensitive masked prefix such as 'sk-maas-4c8a...'."""
    return f"{plaintext[:12]}..."


def verify_secret_token(provided: str, expected: str) -> bool:
    """Compare two secret strings in constant time; returns False if either is empty."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


class SecretRefError(InternalServerError):
    """Raised when an upstream secret reference is invalid or unset in the environment."""

    code = "secret_ref_error"


def validate_secret_ref_name(ref: str) -> str:
    """Validate that a secret reference is a valid uppercase environment variable name."""
    if not ENV_VAR_NAME_PATTERN.match(ref):
        raise ValueError(
            "api_key_ref must be an uppercase environment variable name matching ^[A-Z_][A-Z0-9_]*$"
        )
    return ref


def resolve_secret_ref(ref: str | None) -> str | None:
    """Resolve an upstream API key from the process environment by variable name.

    Returns None when ref is None or empty (for unauthenticated local engines).
    Raises SecretRefError without leaking any environment values when invalid or unset.
    """
    if ref is None or ref == "":
        return None

    if not ENV_VAR_NAME_PATTERN.match(ref):
        raise SecretRefError(
            "Invalid secret reference format: must match ^[A-Z_][A-Z0-9_]*$",
            code="invalid_secret_ref",
        )

    value = os.environ.get(ref)
    if not value:
        raise SecretRefError(
            f"Referenced environment variable '{ref}' is not set or empty",
            code="missing_secret_ref",
        )
    return value
