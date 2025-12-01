"""Single-workspace web deployment configuration; secrets never enter job records."""

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr, ValidationError

from doc2podcast.errors import ConfigurationError


class WebSettings(BaseModel):
    data_dir: Path = Path("runs/web")
    api_token: SecretStr = SecretStr("")
    secure_cookies: bool = True
    max_queue: int = Field(default=8, ge=1, le=32)
    max_jobs: int = Field(default=500, ge=1, le=5000)
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024)

    @classmethod
    def load(cls, env_file: Path | None = None) -> "WebSettings":
        values = dict(dotenv_values(env_file or Path.cwd() / ".env"))
        values.update(os.environ)
        fields = {
            "DOC2PODCAST_DATA_DIR": "data_dir",
            "DOC2PODCAST_WEB_TOKEN": "api_token",
            "DOC2PODCAST_SECURE_COOKIES": "secure_cookies",
            "DOC2PODCAST_MAX_QUEUE": "max_queue",
            "DOC2PODCAST_MAX_JOBS": "max_jobs",
        }
        try:
            return cls(**{field: values[key] for key, field in fields.items() if values.get(key)})
        except ValidationError:
            raise ConfigurationError("Invalid web settings; check .env.example.") from None
