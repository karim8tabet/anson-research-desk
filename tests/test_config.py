import pytest
from pydantic import ValidationError

from desk.config import Settings


def test_user_agent_needs_name_and_email() -> None:
    with pytest.raises(ValidationError):
        Settings(sec_user_agent="no-email", _env_file=None)  # type: ignore[arg-type,call-arg]


def test_missing_user_agent_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_secrets_hidden_in_repr(settings: Settings) -> None:
    assert "test@example.com" not in repr(settings)
