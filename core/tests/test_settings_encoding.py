"""settings.json must survive the encodings Windows tools actually write.

A BOM used to send `Settings.load` down the exception path and return defaults, which
presents to the user as every provider having disconnected itself — with the real cause
only in a log line. Notepad and PowerShell 5.1's `Out-File -Encoding utf8` both write
one, so this is the normal case, not an exotic one.
"""

from __future__ import annotations

import json

import pytest

from helios.config import Settings


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    monkeypatch.setattr("helios.config.data_dir", lambda: tmp_path)
    monkeypatch.setattr("helios.env.loaded_files", lambda: ["stub"])
    return tmp_path / "settings.json"


PAYLOAD = {
    "providers": {"openrouter": {"enabled": True, "default_model": "some/model"}},
    "routing": {"max_privacy_tier": 2, "prefer_local": True},
}


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_settings_load_with_and_without_a_bom(settings_file, encoding):
    settings_file.write_text(json.dumps(PAYLOAD), encoding=encoding)

    loaded = Settings.load()

    assert "openrouter" in loaded.providers, "a BOM must not cost the user their config"
    assert loaded.providers["openrouter"].enabled is True
    assert loaded.routing.max_privacy_tier == 2


def test_a_corrupt_file_is_not_overwritten(settings_file):
    """Falling back to defaults is tolerable; destroying the original is not."""
    settings_file.write_text("{ this is not json", encoding="utf-8")

    Settings.load()

    assert settings_file.read_text(encoding="utf-8") == "{ this is not json"


def test_saving_writes_no_bom(settings_file):
    Settings().save()

    assert not settings_file.read_bytes().startswith(b"\xef\xbb\xbf")
    json.loads(settings_file.read_text(encoding="utf-8"))
