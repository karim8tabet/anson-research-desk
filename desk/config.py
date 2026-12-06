"""All settings in one place. Secrets and scope knobs come from .env / environment."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Secrets (never logged; SecretStr hides the value in repr)
    sec_user_agent: SecretStr
    groq_api_key: SecretStr | None = None

    # Scope
    anson_cik: int = 1491072
    top_n_holdings: int = 15
    filing_lookback_days: int = 90
    filing_forms: set[str] = {"8-K", "6-K"}  # 6-K: news reports from non-US companies
    # 13F titleOfClass values that count as common equity (filer-specific free text;
    # Anson uses "Equity" and "ADR"). Options, warrants, ETFs and units are skipped.
    equity_classes: set[str] = {"Equity", "ADR"}
    match_min_score: float = 92.0
    match_min_gap: float = 3.0

    # SEC client
    sec_max_rps: float = Field(8.0, gt=0, le=10)  # SEC limit is 10/s; keep a margin
    http_timeout_s: float = 20.0
    http_max_retries: int = 3
    http_backoff_base_s: float = 1.0
    index_cache_ttl_hours: float = 6.0  # submissions JSON etc. change; Archives never do
    data_dir: Path = Path("data")

    # LLM (provider is swappable; only Groq is implemented)
    llm_provider: Literal["groq"] = "groq"
    llm_model: str = "openai/gpt-oss-120b"
    llm_requests_per_minute: int = 30
    llm_max_json_retries: int = 2
    llm_max_rate_limit_retries: int = 5
    llm_max_wait_s: float = 120.0  # a longer wait (e.g. daily cap) stops the run instead
    llm_max_output_tokens: int = 4096  # includes the model's hidden reasoning tokens
    llm_reasoning_effort: Literal["low", "medium", "high"] = "low"
    # USD per million tokens. Groq's free tier costs nothing, so 0 by default; set your
    # paid-tier price here to see what a run would cost.
    llm_price_in_per_m: float = 0.0
    llm_price_out_per_m: float = 0.0
    # Characters of each document sent to the LLM (about 4 characters per token)
    llm_primary_chars: int = 6000
    llm_ex99_chars: int = 8000
    quote_min_score: float = 90.0

    # FinBERT sentiment
    finbert_max_sentences: int = 150  # keeps CPU time bounded on very long releases
    finbert_threshold: float = 0.1  # |score| above this is positive/negative, else neutral

    # Daily run inside the API process (off by default so tests and dev runs stay quiet)
    schedule_enabled: bool = False
    schedule_time: str = "06:30"  # HH:MM, weekdays, before the market opens
    schedule_timezone: str = "America/Toronto"

    @field_validator("sec_user_agent")
    @classmethod
    def _ua_has_contact(cls, v: SecretStr) -> SecretStr:
        # SEC requires "Name email@domain" in the User-Agent.
        s = v.get_secret_value().strip()
        if "@" not in s or " " not in s:
            raise ValueError("SEC_USER_AGENT must look like 'Your Name you@example.com'")
        return SecretStr(s)

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
