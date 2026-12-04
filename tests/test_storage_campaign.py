import importlib

import pytest

from app import storage


def test_campaign_storage_uses_configured_isolated_root(monkeypatch):
    monkeypatch.setenv("QUANTNIFTY_DATA_ROOT", ".quantnifty/campaigns/2026-11-30-paper")
    monkeypatch.setenv("QUANTNIFTY_CAMPAIGN_ID", "2026-11-30-paper")
    loaded = importlib.reload(storage)
    assert loaded.DATA_ROOT.as_posix() == ".quantnifty/campaigns/2026-11-30-paper"
    assert loaded.CAMPAIGN_ID == "2026-11-30-paper"
    assert loaded.LEGACY_DATA_ROOT.as_posix() == ".quantnifty"


@pytest.mark.parametrize("campaign_id", ["../escape", "bad/name", "contains spaces"])
def test_campaign_id_rejects_unsafe_values(monkeypatch, campaign_id):
    monkeypatch.setenv("QUANTNIFTY_CAMPAIGN_ID", campaign_id)
    with pytest.raises(ValueError, match="QUANTNIFTY_CAMPAIGN_ID"):
        importlib.reload(storage)
    monkeypatch.setenv("QUANTNIFTY_DATA_ROOT", ".quantnifty")
    monkeypatch.setenv("QUANTNIFTY_CAMPAIGN_ID", "legacy")
    importlib.reload(storage)



def test_prior_campaign_position_guard_finds_legacy_and_sibling_campaigns(tmp_path):
    legacy = tmp_path / ".quantnifty"
    current = legacy / "campaigns" / "2026-12-04-paper"
    old_campaign = legacy / "campaigns" / "2026-11-30-paper"
    legacy.mkdir(parents=True)
    old_campaign.mkdir(parents=True)
    current.mkdir(parents=True)
    (legacy / "open_position.json").write_text("{}", encoding="utf-8")
    old_position = old_campaign / "open_position.json"
    old_position.write_text("{}", encoding="utf-8")
    (current / "open_position.json").write_text("{}", encoding="utf-8")

    found = storage.prior_campaign_open_position_paths(current, legacy)

    assert found == [legacy / "open_position.json", old_position]
    assert (current / "open_position.json").exists()
    assert old_position.exists()


def test_prior_campaign_position_guard_allows_fresh_root_when_no_prior_position_exists(tmp_path):
    legacy = tmp_path / ".quantnifty"
    current = legacy / "campaigns" / "2026-12-04-paper"
    current.mkdir(parents=True)

    assert storage.prior_campaign_open_position_paths(current, legacy) == []
