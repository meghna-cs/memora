from pathlib import Path

import pytest

from demo.asset_app import read_artifact


def test_wrong_working_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MEMORA_DEMO_ASSET_DIR", raising=False)
    with pytest.raises(FileNotFoundError):
        read_artifact()


def test_frontend_url_does_not_fix_asset_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MEMORA_DEMO_ASSET_DIR", raising=False)
    monkeypatch.setenv("FRONTEND_ORIGIN", "http://localhost:5174")
    with pytest.raises(FileNotFoundError):
        read_artifact()


def test_explicit_absolute_asset_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMORA_DEMO_ASSET_DIR", str(Path(__file__).parent / "assets"))
    assert read_artifact().strip() == "MEMORA demo build artifact"
