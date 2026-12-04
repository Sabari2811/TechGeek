import asyncio
from datetime import datetime

import pytest

import app.execution as execution_module
import app.kill_switch as kill_switch
import app.session_state as session_state
from app.config import CONFIG, IST
from app.execution import ExecutionEngine
from app.models import TradeSignal


class NoBrokerOrders:
    async def place_order(self, *args, **kwargs):
        raise AssertionError("PAPER execution must not call broker order placement")


def make_signal():
    return TradeSignal(
        action="BUY",
        option_type="CE",
        strike=23500,
        security_id="SEC123",
        symbol="NIFTY-23500-CE",
        entry=120.0,
        stop=105.0,
        target=150.0,
        quantity=65,
        probability=0.62,
        fair_value=130.0,
        expected_value=12.0,
        net_expected_value=10.0,
        reason="paper persistence test",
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


def setup_isolated_state(monkeypatch, tmp_path):
    monkeypatch.setattr(session_state, "OPEN_POSITION_PATH", tmp_path / "open_position.json")
    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    monkeypatch.setattr(execution_module, "record_audit_event", lambda *args, **kwargs: None)
    monkeypatch.setenv("ENABLE_LIVE_TRADING", "NO")
    assert CONFIG.mode == "PAPER"
    assert CONFIG.live_enabled() is False


def test_paper_entry_persists_and_full_exit_clears_position(tmp_path, monkeypatch, isolated_execution_paper_journal):
    setup_isolated_state(monkeypatch, tmp_path)
    engine = ExecutionEngine(NoBrokerOrders())

    position = asyncio.run(engine.enter(make_signal(), 65))
    saved = session_state.load_open_position(position.opened_at.date())
    assert saved is not None
    assert saved.signal.security_id == "SEC123"
    assert saved.quantity == 65

    closed = asyncio.run(engine.exit(140.0, "TARGET", price_basis="LTP_ESTIMATE"))
    assert closed is not None
    assert closed.quantity == 0
    assert engine.position is None
    assert session_state.load_open_position(position.opened_at.date()) is None


def test_paper_entry_persistence_failure_trips_kill_switch(tmp_path, monkeypatch, isolated_execution_paper_journal):
    setup_isolated_state(monkeypatch, tmp_path)

    def fail_save(*args, **kwargs):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(execution_module, "save_open_position", fail_save)
    engine = ExecutionEngine(NoBrokerOrders())

    try:
        asyncio.run(engine.enter(make_signal(), 65))
    except RuntimeError as exc:
        assert "durably persisted" in str(exc)
    else:
        raise AssertionError("entry should fail when PAPER position cannot be persisted")

    enabled, reason = kill_switch.status()
    assert enabled is True
    assert "persist" in reason.lower()
    assert engine.position is not None



def test_non_paper_mode_does_not_write_paper_position_state(tmp_path, monkeypatch):
    from types import SimpleNamespace

    setup_isolated_state(monkeypatch, tmp_path)
    monkeypatch.setattr(
        execution_module,
        "CONFIG",
        SimpleNamespace(mode="LIVE", live_enabled=lambda: False),
    )
    engine = ExecutionEngine(NoBrokerOrders())

    with pytest.raises(RuntimeError, match="PAPER simulation only"):
        asyncio.run(engine.enter(make_signal(), 65))

    assert not (tmp_path / "open_position.json").exists()

@pytest.mark.parametrize("bad_price", [0, -1, float("nan"), float("inf"), "not-a-price"])
def test_paper_exit_rejects_invalid_price_without_mutating_position(
    bad_price, tmp_path, monkeypatch, isolated_execution_paper_journal
):
    setup_isolated_state(monkeypatch, tmp_path)
    engine = ExecutionEngine(NoBrokerOrders())
    position = asyncio.run(engine.enter(make_signal(), 65))

    with pytest.raises(ValueError, match="positive finite number"):
        asyncio.run(engine.exit(bad_price, "TEST EXIT", price_basis="BID"))

    assert engine.position is position
    assert position.quantity == 65
    assert position.exit_filled_quantity == 0
    assert position.exit_proceeds == 0

def test_paper_entry_journal_failure_keeps_durable_position_and_holds_new_entries(
    tmp_path, monkeypatch, isolated_execution_paper_journal
):
    setup_isolated_state(monkeypatch, tmp_path)

    def fail_entry_journal(*args, **kwargs):
        raise OSError("simulated paper journal disk failure")

    monkeypatch.setattr(execution_module, "record_paper_trade_event", fail_entry_journal)
    engine = ExecutionEngine(NoBrokerOrders())

    position = asyncio.run(engine.enter(make_signal(), 65))

    assert position is engine.position
    assert position.quantity == 65
    assert session_state.load_open_position(position.opened_at.date()) is not None
    assert engine.runtime_hold_reason
    assert kill_switch.status()[0] is True

def test_paper_exit_journal_failure_keeps_closed_ledger_and_holds_next_entry(
    tmp_path, monkeypatch, isolated_execution_paper_journal
):
    setup_isolated_state(monkeypatch, tmp_path)
    monkeypatch.setattr(session_state, "STATE_PATH", tmp_path / "session_state.json")
    original_writer = execution_module.record_paper_trade_event

    def fail_exit_event(trade_id, event, details=None):
        if event == "paper_exit_filled":
            raise OSError("simulated exit journal disk failure")
        return original_writer(trade_id, event, details)

    monkeypatch.setattr(execution_module, "record_paper_trade_event", fail_exit_event)
    engine = ExecutionEngine(NoBrokerOrders())
    position = asyncio.run(engine.enter(make_signal(), 65))

    closed = asyncio.run(engine.exit(140.0, "TARGET", price_basis="BID"))

    assert closed is not None
    assert engine.position is None
    assert not (tmp_path / "open_position.json").exists()
    assert len(session_state.load_today_trades(position.opened_at.date())) == 1
    assert engine.runtime_hold_reason
    assert kill_switch.status()[0] is True


def test_closed_trade_ledger_persistence_failure_rolls_back_position_and_holds(
    tmp_path, monkeypatch, isolated_execution_paper_journal
):
    setup_isolated_state(monkeypatch, tmp_path)
    engine = ExecutionEngine(NoBrokerOrders())
    position = asyncio.run(engine.enter(make_signal(), 65))

    def fail_ledger_write(*args, **kwargs):
        raise OSError("simulated session ledger disk failure")

    monkeypatch.setattr(execution_module, "save_today", fail_ledger_write)

    with pytest.raises(RuntimeError, match="trade ledger could not be durably persisted"):
        asyncio.run(engine.exit(140.0, "TARGET", price_basis="BID"))

    assert engine.position is position
    assert position.quantity == 65
    assert position.exit_filled_quantity == 0
    assert position.exit_proceeds == 0
    assert session_state.load_open_position(position.opened_at.date()) is not None
    assert engine.closed_trades == []
    assert engine.runtime_hold_reason
    assert kill_switch.status()[0] is True

def test_closed_trade_ledger_conflict_is_detected_for_restored_position():
    from datetime import datetime
    from types import SimpleNamespace
    from app.trader import _closed_trade_matches_position

    opened_at = datetime.fromisoformat("2026-12-07T10:00:00+05:30")
    position = SimpleNamespace(
        signal=SimpleNamespace(symbol="NIFTY-25000-CE"),
        opened_at=opened_at,
    )
    matching_trade = SimpleNamespace(
        symbol="NIFTY-25000-CE",
        opened_at=opened_at,
    )
    unrelated_trade = SimpleNamespace(
        symbol="NIFTY-25000-PE",
        opened_at=opened_at,
    )

    assert _closed_trade_matches_position(position, [matching_trade]) is True
    assert _closed_trade_matches_position(position, [unrelated_trade]) is False
    assert _closed_trade_matches_position(None, [matching_trade]) is False

