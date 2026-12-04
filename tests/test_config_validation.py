from datetime import time

import pytest

from app.config import Config


def test_default_paper_configuration_is_valid():
    config = Config()
    assert config.mode == "PAPER"
    assert config.risk_capital > 0
    assert config.max_trades >= 1
    assert config.option_atr_period >= 2
    assert config.live_enabled() is False


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"risk_capital": 0}, "risk_capital"),
    ({"risk_per_trade": 1.5}, "risk_per_trade"),
    ({"max_daily_loss": -1}, "max_daily_loss"),
    ({"max_trades": 0}, "max_trades"),
    ({"max_lots_per_trade": 0}, "max_lots_per_trade"),
    ({"option_atr_period": 1}, "option_atr_period"),
    ({"poll_seconds": 0}, "poll_seconds"),
    ({"max_spread_pct": 1.0}, "max_spread_pct"),
])
def test_invalid_risk_and_market_configuration_is_rejected(kwargs, message):
    with pytest.raises(ValueError, match=message):
        Config(**kwargs)


def test_invalid_session_time_order_is_rejected():
    with pytest.raises(ValueError, match="session times"):
        Config(
            start_time=time(15, 20),
            squareoff_time=time(15, 10),
            new_entry_cutoff=time(15, 15),
            end_time=time(15, 15),
        )
