from pathlib import Path

import pytest

from desk.config import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # _env_file=None: tests never read the real .env or its secrets.
    return Settings(
        sec_user_agent="Test User test@example.com",  # type: ignore[arg-type]
        groq_api_key=None,
        data_dir=tmp_path,
        _env_file=None,  # type: ignore[call-arg]
    )
