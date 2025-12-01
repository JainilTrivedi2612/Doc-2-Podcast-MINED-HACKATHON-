"""Explicit configuration loading; no environment mutation or import-time I/O."""

from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr, ValidationError

from doc2podcast.errors import ConfigurationError


class Settings(BaseModel):
    api_key: SecretStr = SecretStr("")
    model: str = ""
    review_model: str = ""
    reasoning_effort: Literal["none", "low", "medium", "high"] | None = None
    review_reasoning_effort: Literal["none", "low", "medium", "high"] | None = None
    elevenlabs_api_key: SecretStr = SecretStr("")
    timeout_seconds: float = Field(default=90, ge=1, le=300)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_calls: int = Field(default=200, ge=1, le=1000)
    max_input_bytes: int = Field(default=48000, ge=4000, le=200000)
    max_retry_delay_seconds: float = Field(default=30, ge=0, le=60)

    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        import os

        values = dict(dotenv_values(env_file or Path.cwd() / ".env"))
        values.update(os.environ)  # Existing process values take precedence, even if empty.
        mapping = {
            "GROQ_API_KEY": "api_key",
            "GROQ_MODEL": "model",
            "GROQ_REVIEW_MODEL": "review_model",
            "GROQ_REASONING_EFFORT": "reasoning_effort",
            "GROQ_REVIEW_REASONING_EFFORT": "review_reasoning_effort",
            "ELEVENLABS_API_KEY": "elevenlabs_api_key",
            "DOC2PODCAST_TIMEOUT_SECONDS": "timeout_seconds",
            "DOC2PODCAST_MAX_RETRIES": "max_retries",
            "DOC2PODCAST_MAX_CALLS": "max_calls",
            "DOC2PODCAST_MAX_INPUT_BYTES": "max_input_bytes",
            "DOC2PODCAST_MAX_RETRY_DELAY_SECONDS": "max_retry_delay_seconds",
        }
        try:
            return cls(
                **{
                    field: values[key]
                    for key, field in mapping.items()
                    if values.get(key) is not None
                }
            )
        except ValidationError:
            raise ConfigurationError(
                "Invalid settings. Check numeric limits in .env.example."
            ) from None

    def require_key(self) -> None:
        if not self.api_key.get_secret_value().strip():
            raise ConfigurationError("Set GROQ_API_KEY in your environment or local .env file.")

    def for_review(self) -> "Settings":
        return self.model_copy(
            update={
                "model": self.review_model,
                "reasoning_effort": self.review_reasoning_effort,
            }
        )

    def require_generation(self) -> None:
        self.require_key()
        if not self.model.strip():
            raise ConfigurationError(
                "Set GROQ_MODEL; use 'doc2podcast models' to check account access."
            )
