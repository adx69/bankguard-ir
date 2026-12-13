"""Paths, runtime settings and versioned configuration."""

import os
import tomllib
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Settings:
    home: Path = field(default_factory=lambda: Path(os.environ.get("BANKGUARD_HOME", "var")))
    host: str = field(default_factory=lambda: os.environ.get("BANKGUARD_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("BANKGUARD_PORT", "8000")))
    allowed_hosts: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            h.strip()
            for h in os.environ.get("BANKGUARD_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",")
            if h.strip()
        )
    )
    # Agent mode is off unless a model name is configured. Nothing is ever downloaded.
    ollama_url: str = field(
        default_factory=lambda: os.environ.get("BANKGUARD_OLLAMA_URL", "http://127.0.0.1:11434")
    )
    ollama_model: str | None = field(default_factory=lambda: os.environ.get("BANKGUARD_OLLAMA_MODEL") or None)

    results_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("BANKGUARD_RESULTS", "benchmarks/results"))
    )

    @property
    def db_path(self) -> Path:
        return self.home / "bankguard.db"

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def model_dir(self) -> Path:
        return self.home / "model"

    @property
    def export_dir(self) -> Path:
        return self.home / "exports"


@cache
def load_config(name: str) -> dict[str, Any]:
    """Load a packaged TOML file, e.g. load_config('rules')."""
    text = resources.files("bankguard.config").joinpath(f"{name}.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)
