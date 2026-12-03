"""Test isolation: never touch the user's real ~/.config/poker."""

import pytest

import poker_app.config as cfg


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cfg, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(cfg, "STATS_FILE", tmp_path / "stats.json")
    monkeypatch.setattr(cfg, "SAVE_FILE", tmp_path / "saved_game.json")
    monkeypatch.setattr(cfg, "ONLINE_SAVE_FILE", tmp_path / "saved_online.json")
    monkeypatch.setattr(cfg, "HISTORY_FILE", tmp_path / "games.jsonl")
