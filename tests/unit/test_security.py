"""Unit tests for virtual key generation, salted SHA-256 hashing, and prefix masking (GW-02)."""

import re

from maas_gateway.core.security import (
    generate_virtual_key,
    hash_virtual_key,
    mask_key_prefix,
    verify_secret_token,
)

KEY_PATTERN = re.compile(r"^sk-maas-[0-9a-f]{32}$")
HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def test_gw02_generate_virtual_key_format_and_uniqueness() -> None:
    """GW-02: Generated virtual keys match sk-maas-<32hex> and are unique."""
    k1 = generate_virtual_key()
    k2 = generate_virtual_key()
    assert KEY_PATTERN.match(k1)
    assert KEY_PATTERN.match(k2)
    assert k1 != k2


def test_gw02_hash_virtual_key_deterministic_and_salt_sensitive() -> None:
    """GW-02: Salted SHA-256 hash is deterministic for same salt and differs across salts."""
    key = generate_virtual_key()
    h1 = hash_virtual_key(key, "salt-alpha")
    h2 = hash_virtual_key(key, "salt-alpha")
    h3 = hash_virtual_key(key, "salt-beta")
    assert HASH_PATTERN.match(h1)
    assert h1 == h2
    assert h1 != h3
    assert key not in h1


def test_gw02_mask_key_prefix_hides_full_secret() -> None:
    """GW-02: Masked prefix exposes only 'sk-maas-<4hex>...' and never the full plaintext."""
    key = "sk-maas-4c8a9f0123456789abcdef0123456789"
    prefix = mask_key_prefix(key)
    assert prefix == "sk-maas-4c8a..."
    assert key not in prefix


def test_verify_secret_token_constant_time() -> None:
    """Verify constant-time token comparison rejects empty and mismatched inputs."""
    assert verify_secret_token("abc", "abc") is True
    assert verify_secret_token("abc", "abd") is False
    assert verify_secret_token("", "abc") is False
    assert verify_secret_token("abc", "") is False
