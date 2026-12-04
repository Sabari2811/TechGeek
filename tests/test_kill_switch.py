import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from app import kill_switch
from app.execution import ExecutionEngine
from app.models import TradeSignal


class NoOrderClient:
    async def place_order(self, *args, **kwargs):
        raise AssertionError("entry must be blocked before any broker call")


def make_signal():
    return TradeSignal(
        action="BUY", option_type="CE", strike=24500, security_id="123",
        symbol="NIFTY", entry=200.0, stop=180.0, target=236.0, quantity=1,
        probability=0.6, fair_value=210.0, expected_value=12.0,
        net_expected_value=10.0, reason="test",
        checks={
            "Mathematical valuation": True, "Probability evidence": True,
            "IV / RV data": True, "OI activity": True, "Volume activity": True,
            "Greeks available": True, "Positive net EV": True,
            "Spread within limit": True, "Entry phase": True, "Direction aligned": True,
            "Liquidity / spread": True, "Option quote freshness": True,
            "Quote source consistency": True, "Microstructure confirmation": True,
            "Risk / session": True,
        },
    )


def test_missing_kill_switch_file_defaults_off(tmp_path, monkeypatch):
    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    assert kill_switch.status() == (False, "not set")


def test_kill_switch_persists_enabled_state(tmp_path, monkeypatch):
    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    kill_switch.set_enabled(True, "operator safety hold")
    assert kill_switch.status() == (True, "operator safety hold")
    kill_switch.set_enabled(False, "review completed")
    assert kill_switch.status() == (False, "review completed")


def test_corrupt_kill_switch_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / "kill_switch.json"
    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", path)
    path.write_text("{not-json", encoding="utf-8")
    enabled, reason = kill_switch.status()
    assert enabled is True
    assert "fail-closed" in reason


def test_execution_entry_is_blocked_before_broker_call(tmp_path, monkeypatch):
    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    kill_switch.set_enabled(True, "test lock")
    engine = ExecutionEngine(NoOrderClient())

    async def scenario():
        with pytest.raises(RuntimeError, match="persistent kill switch"):
            await engine.enter(make_signal(), 1)

    asyncio.run(scenario())


def test_exact_valuation_hold_allows_only_simulated_paper_entry(tmp_path, monkeypatch):
    from app import execution

    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    kill_switch.set_enabled(True, kill_switch.PAPER_VALUATION_HOLD_REASON)
    monkeypatch.setattr(execution, "CONFIG", SimpleNamespace(
        mode="PAPER", live_enabled=lambda: False,
    ))
    monkeypatch.setattr(execution, "unresolved_orders", lambda: {})
    monkeypatch.setattr(execution, "save_open_position", lambda *args, **kwargs: None)
    monkeypatch.setattr(execution, "record_paper_trade_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(execution, "record_audit_event", lambda *args, **kwargs: None)
    engine = ExecutionEngine(NoOrderClient())

    async def scenario():
        position = await engine.enter(make_signal(), 1)
        assert position.quantity == 1
        assert engine.position is position

    asyncio.run(scenario())
    assert kill_switch.status() == (True, kill_switch.PAPER_VALUATION_HOLD_REASON)


@pytest.mark.parametrize("failed_check", [
    "Liquidity / spread",
    "Option quote freshness",
    "Quote source consistency",
    "Microstructure confirmation",
    "Risk / session",
])
def test_execution_rejects_false_displayed_execution_checks(failed_check):
    from app.execution import ExecutionEngine

    signal = make_signal()
    signal.checks[failed_check] = False
    with pytest.raises(RuntimeError, match=failed_check):
        ExecutionEngine._validate_mandatory_checks(signal)


def test_valuation_hold_override_still_blocks_unresolved_order_journal(tmp_path, monkeypatch):
    from app import execution

    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    kill_switch.set_enabled(True, kill_switch.PAPER_VALUATION_HOLD_REASON)
    monkeypatch.setattr(execution, "CONFIG", SimpleNamespace(
        mode="PAPER", live_enabled=lambda: False,
    ))
    monkeypatch.setattr(execution, "unresolved_orders", lambda: {"pending": {"event": "intent"}})
    engine = ExecutionEngine(NoOrderClient())

    async def scenario():
        with pytest.raises(RuntimeError, match="unresolved order journal"):
            await engine.enter(make_signal(), 1)

    asyncio.run(scenario())


def test_valuation_hold_override_is_not_available_for_unknown_reason(tmp_path, monkeypatch):
    from app import execution

    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    kill_switch.set_enabled(True, "operator emergency stop")
    monkeypatch.setattr(execution, "CONFIG", SimpleNamespace(
        mode="PAPER", live_enabled=lambda: False,
    ))
    engine = ExecutionEngine(NoOrderClient())

    async def scenario():
        with pytest.raises(RuntimeError, match="persistent kill switch"):
            await engine.enter(make_signal(), 1)

    asyncio.run(scenario())


def test_live_routing_is_hard_disabled_even_with_environment_opt_in(monkeypatch):
    from app.config import Config

    monkeypatch.setenv("ENABLE_LIVE_TRADING", "YES")
    assert Config(mode="LIVE").live_enabled() is False


def test_trader_policy_allows_only_exact_valuation_hold_for_paper(monkeypatch):
    from app import trader

    monkeypatch.setattr(trader, "CONFIG", SimpleNamespace(
        mode="PAPER", live_enabled=lambda: False,
    ))
    assert trader._entry_audit_policy(
        False, True, kill_switch.PAPER_VALUATION_HOLD_REASON,
    ) == ("signal_accepted_for_execution", "")
    assert trader._entry_audit_policy(
        True, True, kill_switch.PAPER_VALUATION_HOLD_REASON,
    )[0] == "signal_accepted_for_monitoring"
    assert trader._entry_audit_policy(
        False, True, "operator emergency stop",
    )[0] == "signal_accepted_for_monitoring"


def test_execution_refuses_non_paper_mode_even_when_kill_switch_is_off(monkeypatch):
    from app import execution

    monkeypatch.setattr(execution, "CONFIG", SimpleNamespace(
        mode="LIVE", live_enabled=lambda: False,
    ))
    engine = ExecutionEngine(NoOrderClient())

    async def scenario():
        with pytest.raises(RuntimeError, match="PAPER simulation only"):
            await engine.enter(make_signal(), 1)

    asyncio.run(scenario())

@pytest.mark.parametrize(("field", "value", "message"), [
    ("entry", float("nan"), "non-finite or non-numeric"),
    ("stop", 250.0, "price levels"),
    ("target", 190.0, "price levels"),
    ("probability", 1.01, "probability"),
    ("net_expected_value", 0.0, "net expected value"),
    ("security_id", "", "contract identity"),
    ("option_type", "XX", "option type"),
])
def test_execution_boundary_rejects_invalid_signal_values(field, value, message):
    signal = make_signal()
    setattr(signal, field, value)
    with pytest.raises(RuntimeError, match=message):
        ExecutionEngine._validate_mandatory_checks(signal)

def test_execution_boundary_honors_configured_option_atr_period(monkeypatch):
    from types import SimpleNamespace
    from app import execution

    monkeypatch.setattr(execution, "CONFIG", SimpleNamespace(option_atr_period=10))
    signal = make_signal()
    signal.stop_model = "OPTION_PREMIUM_ATR"
    signal.atr_value = 2.5
    signal.atr_period = 10
    signal.atr_interval = "5minute"
    signal.checks["Option premium ATR"] = True

    ExecutionEngine._validate_mandatory_checks(signal)

