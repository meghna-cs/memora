"""Small configuration bug used by the repeatable MEMORA demo."""
import os
from pathlib import Path


def artifact_directory() -> Path:
    directory = os.environ.get("MEMORA_DEMO_ASSET_DIR", "./assets")
    return Path(directory)


def read_artifact() -> str:
    return (artifact_directory() / "manifest.txt").read_text(encoding="utf-8")
