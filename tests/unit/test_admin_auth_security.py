"""Unit tests for admin password hashing and session token helpers (GW-02)."""

from maas_gateway.core.security import (
    ADMIN_SESSION_PREFIX,
    generate_admin_session_token,
    hash_password,
    verify_password,
)


def test_gw02_scrypt_password_hash_and_verify() -> None:
    """GW-02: scrypt password hash uses random salt and verifies in constant time."""
    h1 = hash_password("S3cur3!Pass")
    h2 = hash_password("S3cur3!Pass")
    assert h1.startswith("scrypt$")
    assert h1 != h2
    assert verify_password("S3cur3!Pass", h1) is True
    assert verify_password("S3cur3!Pass", h2) is True
    assert verify_password("wrong-pass", h1) is False
    assert verify_password("", h1) is False
    assert verify_password("S3cur3!Pass", "malformed-hash") is False


def test_gw02_generate_admin_session_token_format() -> None:
    """GW-02: generated admin session tokens carry adm-maas- prefix and high entropy."""
    t1 = generate_admin_session_token()
    t2 = generate_admin_session_token()
    assert t1.startswith(ADMIN_SESSION_PREFIX)
    assert len(t1) == len(ADMIN_SESSION_PREFIX) + 64
    assert t1 != t2
