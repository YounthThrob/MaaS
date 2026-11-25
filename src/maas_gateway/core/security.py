"""Security helpers: upstream secret reference resolution without plaintext leakage."""

import os
import re

from maas_gateway.core.errors import InternalServerError

ENV_VAR_NAME_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")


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
