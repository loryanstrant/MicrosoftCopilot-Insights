"""Production refuses to start on a guessable signing key or placeholder secrets."""
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from shared.config import DEFAULT_SECRET_KEY, Settings

_GOOD = {
    "APP_ENV": "production",
    "SECRET_KEY": "x" * 64,
    "FERNET_KEY": Fernet.generate_key().decode(),
    "ADMIN_PASSWORD": "a-long-unguessable-passphrase",
}


def _settings(**overrides: str) -> Settings:
    # _env_file=None: ignore any .env on the machine running the tests.
    return Settings(_env_file=None, **{**_GOOD, **overrides})


def test_production_with_proper_secrets_starts() -> None:
    assert _settings().is_production


@pytest.mark.parametrize("secret", [DEFAULT_SECRET_KEY, "", "   ", "short", "y" * 31])
def test_production_refuses_a_weak_signing_key(secret: str) -> None:
    with pytest.raises(ValueError, match="SECRET_KEY"):
        _settings(SECRET_KEY=secret)


@pytest.mark.parametrize("key", ["", "   ", "mykey", "z" * 31])
def test_production_refuses_a_missing_or_short_fernet_key(key: str) -> None:
    with pytest.raises(ValueError, match="FERNET_KEY"):
        _settings(FERNET_KEY=key)


def test_production_accepts_the_key_shapes_the_installers_and_template_make() -> None:
    from uuid import uuid4

    # The installers write a real Fernet key (44 characters); the Azure template's
    # own default is two GUIDs (72). Both must keep starting.
    assert _settings(FERNET_KEY=Fernet.generate_key().decode()).is_production
    assert _settings(FERNET_KEY=f"{uuid4()}{uuid4()}").is_production


@pytest.mark.parametrize("password", ["change-me", "Change-Me", " changeme "])
def test_production_refuses_the_placeholder_admin_password(password: str) -> None:
    with pytest.raises(ValueError, match="ADMIN_PASSWORD"):
        _settings(ADMIN_PASSWORD=password)


def test_prod_alias_is_held_to_the_same_standard() -> None:
    with pytest.raises(ValueError, match="SECRET_KEY"):
        _settings(APP_ENV="prod", SECRET_KEY=DEFAULT_SECRET_KEY)


def test_development_keeps_the_placeholder_working() -> None:
    s = _settings(APP_ENV="development", SECRET_KEY="", FERNET_KEY="", ADMIN_PASSWORD="change-me")
    assert s.secret_key == DEFAULT_SECRET_KEY
