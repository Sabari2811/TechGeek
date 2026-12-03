import asyncio

from app.config import CONFIG
from app.execution import ExecutionEngine
from app.models import TradeSignal


def test_live_orders_require_explicit_second_key(monkeypatch):
    monkeypatch.setenv("ENABLE_LIVE_TRADING", "NO")
    assert CONFIG.live_enabled() is False


def test_paper_entry_never_calls_broker_order(monkeypatch, tmp_path, isolated_execution_paper_journal):
    import app.kill_switch as kill_switch
    monkeypatch.setattr(kill_switch, "KILL_SWITCH_PATH", tmp_path / "kill_switch.json")
    import app.session_state as session_state
    monkeypatch.setattr(session_state, "OPEN_POSITION_PATH", tmp_path / "open_position.json")
    import app.execution as execution_module
    monkeypatch.setattr(execution_module, "record_audit_event", lambda *args, **kwargs: None)
    monkeypatch.setenv("ENABLE_LIVE_TRADING", "NO")
    calls = []

    class Client:
        async def place_order(self, *args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("paper mode must not place a broker order")

    signal = TradeSignal(
        action="BUY", option_type="CE", strike=23400, security_id="1", symbol="NIFTY",
        entry=100, stop=90, target=120, quantity=1, probability=0.6,
        fair_value=105, expected_value=12, net_expected_value=10, reason="test",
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
    position = asyncio.run(ExecutionEngine(Client()).enter(signal, 1))
    assert position.entry_price == 100
    assert calls == []
