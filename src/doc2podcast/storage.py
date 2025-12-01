"""Atomic, per-run artifacts and an exclusive cross-platform run lock."""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from filelock import FileLock, Timeout
from pydantic import BaseModel, ValidationError

from doc2podcast.errors import InputError

Model = TypeVar("Model", bound=BaseModel)


class RunStore:
    def __init__(self, directory: Path):
        self.directory = directory

    @contextmanager
    def locked(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(self.directory / ".lock", timeout=0):
                yield self
        except Timeout:
            raise InputError("Another process is using this run directory.") from None

    def write_text(self, name: str, text: str) -> None:
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete=False
            ) as stream:
                temporary = stream.name
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    def write(self, name: str, value: BaseModel | dict | list) -> None:
        data = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
        self.write_text(name, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def read(self, name: str, schema: type[Model]) -> Model | None:
        path = self.directory / name
        if not path.exists():
            return None
        try:
            return schema.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, ValidationError):
            raise InputError(f"Invalid checkpoint '{name}'. Use a fresh run directory.") from None

    def manifest(self) -> dict | None:
        path = self.directory / "manifest.json"
        if not path.exists():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError
            return value
        except (OSError, ValueError):
            raise InputError("Invalid run manifest. Use a fresh run directory.") from None
