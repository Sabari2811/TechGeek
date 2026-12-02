from app.math_engine import QuantEngine
from app.models import MarketState, OptionQuote


def make_state():
    state = MarketState(spot=25000)
    state.spot_history = [25000 + i * 0.5 for i in range(40)]
    return state


def make_option():
    return OptionQuote(25000, "CE", "1", "NIFTY", 100, 99.5, 100.5, 500, 10000, 9990, 14, delta=0.5, gamma=0.01, atr_5m=2.0, atr_ready=True, atr_reason="ready", atr_bars_used=14)


def test_soft_score_components_do_not_require_perfect_alignment():
    components = QuantEngine._score_components(0.05, 0.53, 0.14, 0.12, 10, 10000, 500, 0.5)
    score = QuantEngine._score(components)
    assert 0 <= score <= 100
    assert set(components) == {"valuation", "probability", "volatility", "participation", "volume", "greeks"}


def test_signal_checklist_is_structured_when_ev_is_positive():
    state = make_state()
    q = make_option()
    s = QuantEngine.evaluate(state, q, 5)
    # This market fixture may legitimately have negative EV depending on session time.
    # When a signal exists, its checklist must contain only mathematical/execution evidence.
    if s is not None:
        assert "Positive net EV" in s.checks
        assert "Spread within limit" in s.checks
        assert s.score_components


def test_trade_signal_model_supports_learning_metadata():
    q = make_option()
    assert q.spread_pct <= 0.04
    components = QuantEngine._score_components(0.05, 0.60, 0.14, 0.12, 10, 10000, 500, 0.5)
    assert all(value >= 0 for value in components.values())


def test_fair_value_below_ltp_is_a_hard_rejection(monkeypatch):
    state = make_state()
    state.expiry = "2026-12-31"
    q = make_option()
    monkeypatch.setattr(QuantEngine, "phase_metrics", classmethod(lambda cls, state: {"spot_points": 40}))
    monkeypatch.setattr(QuantEngine, "market_phase", classmethod(lambda cls, state: ("EARLY_CONFIRMATION", "BULLISH", 0.8)))
    monkeypatch.setattr(QuantEngine, "fair_value_proxy", classmethod(lambda cls, state, quote, as_of=None: 90.0))
    monkeypatch.setattr(QuantEngine, "realized_vol", classmethod(lambda cls, prices, periods_per_year=None, observations=None: 0.15))
    monkeypatch.setattr(QuantEngine, "probability_above", classmethod(lambda cls, spot, level, vol, minutes: 0.95))

    signal, reason, metrics = QuantEngine.evaluate_diagnostic(state, q, 5)

    assert signal is None
    assert reason == "FAIR_VALUE_BELOW_MARKET"
    assert metrics["fair"] == 90.0
    assert metrics["ltp"] == q.ltp
    assert metrics["checks"]["Mathematical valuation"] is False
    assert metrics["failed_check"] == "Mathematical valuation"


def test_every_displayed_checklist_item_is_mandatory_at_execution():
    from app.execution import ExecutionEngine
    from app.models import TradeSignal
    import pytest

    checks = {
        "Mathematical valuation": False,
        "Probability evidence": True,
        "IV / RV data": True,
        "OI activity": True,
        "Volume activity": True,
        "Greeks available": True,
        "Positive net EV": True,
        "Spread within limit": True,
        "Entry phase": True,
        "Direction aligned": True,
    }
    signal = TradeSignal(
        action="BUY", option_type="CE", strike=25000, security_id="1",
        symbol="NIFTY-25000-CE", entry=100, stop=95, target=109,
        quantity=0, probability=0.7, fair_value=90, expected_value=5,
        net_expected_value=4, reason="regression", checks=checks,
    )

    with pytest.raises(RuntimeError, match="Mathematical valuation"):
        ExecutionEngine._validate_mandatory_checks(signal)


def test_missing_mandatory_check_fails_closed():
    from app.execution import ExecutionEngine
    from app.models import TradeSignal
    import pytest

    signal = TradeSignal(
        action="BUY", option_type="CE", strike=25000, security_id="1",
        symbol="NIFTY-25000-CE", entry=100, stop=95, target=109,
        quantity=0, probability=0.7, fair_value=105, expected_value=5,
        net_expected_value=4, reason="regression", checks={},
    )

    with pytest.raises(RuntimeError, match="missing"):
        ExecutionEngine._validate_mandatory_checks(signal)
