import asyncio
from types import SimpleNamespace

import pytest

from app import trader


def test_campaign_refuses_non_paper_mode_before_startup(monkeypatch):
    monkeypatch.setattr(
        trader,
        "CONFIG",
        SimpleNamespace(mode="LIVE", live_enabled=lambda: False),
    )
    with pytest.raises(RuntimeError, match="PAPER-only"):
        asyncio.run(trader.run())



def test_fresh_campaign_refuses_prior_campaign_open_position_before_startup(monkeypatch, tmp_path):
    prior_position = tmp_path / "campaigns" / "2026-11-30-paper" / "open_position.json"
    monkeypatch.setattr(
        trader,
        "CONFIG",
        SimpleNamespace(mode="PAPER", live_enabled=lambda: False),
    )
    monkeypatch.setattr(
        trader,
        "prior_campaign_open_position_paths",
        lambda: [prior_position],
    )

    with pytest.raises(RuntimeError, match="Prior campaign open-position state requires review"):
        asyncio.run(trader.run())
