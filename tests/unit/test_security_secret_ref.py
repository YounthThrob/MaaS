"""Unit tests for REG-01 upstream secret reference resolution and non-leakage."""

import pytest

from maas_gateway.core.security import SecretRefError, resolve_secret_ref


def test_reg01_resolve_secret_ref_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """REG-01: Resolve upstream API key value by environment variable name."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-fake-deepseek-value")
    assert resolve_secret_ref("DEEPSEEK_API_KEY") == "sk-test-fake-deepseek-value"


def test_reg01_resolve_secret_ref_none_for_local_model() -> None:
    """REG-01: Empty or None api_key_ref returns None for unauthenticated local models."""
    assert resolve_secret_ref(None) is None
    assert resolve_secret_ref("") is None


def test_reg01_resolve_secret_ref_missing_env_raises_without_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REG-01: Unset or empty referenced env var raises SecretRefError without leaking secrets."""
    monkeypatch.delenv("MISSING_UPSTREAM_KEY", raising=False)
    monkeypatch.setenv("OTHER_SENSITIVE_KEY", "sk-do-not-leak-me")

    with pytest.raises(SecretRefError) as exc_info:
        resolve_secret_ref("MISSING_UPSTREAM_KEY")

    err_text = str(exc_info.value)
    assert "MISSING_UPSTREAM_KEY" in err_text
    assert "sk-do-not-leak-me" not in err_text
    assert "OTHER_SENSITIVE_KEY" not in err_text

    monkeypatch.setenv("EMPTY_UPSTREAM_KEY", "")
    with pytest.raises(SecretRefError) as empty_exc:
        resolve_secret_ref("EMPTY_UPSTREAM_KEY")
    assert "EMPTY_UPSTREAM_KEY" in str(empty_exc.value)

    with pytest.raises(SecretRefError) as bad_ref_exc:
        resolve_secret_ref("sk-raw-secret-key")
    assert "sk-raw-secret-key" not in str(bad_ref_exc.value)
