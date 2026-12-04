from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.trader import _pre_execution_gate


IST = ZoneInfo("Asia/Kolkata")


def test_pre_execution_gate_accepts_fresh_quote_and_allowed_session():
    now = datetime(2026, 12, 7, 10, 0, tzinfo=IST)
    ok, reason, age = _pre_execution_gate(
        now - timedelta(seconds=2), now, 3.0, True, "ok"
    )
    assert ok is True
    assert reason == ""
    assert age == 2.0


def test_pre_execution_gate_rejects_quote_stale_after_depth_and_contract_calls():
    now = datetime(2026, 12, 7, 10, 0, tzinfo=IST)
    ok, reason, age = _pre_execution_gate(
        now - timedelta(seconds=4.2), now, 3.0, True, "ok"
    )
    assert ok is False
    assert "became stale" in reason
    assert age == 4.2


def test_pre_execution_gate_rejects_entry_window_or_risk_change():
    now = datetime(2026, 12, 7, 15, 10, tzinfo=IST)
    ok, reason, age = _pre_execution_gate(
        now - timedelta(seconds=1), now, 3.0, False, "outside entry window"
    )
    assert ok is False
    assert "outside entry window" in reason
    assert age is None


def test_pre_execution_gate_rejects_missing_quote_timestamp():
    now = datetime(2026, 12, 7, 10, 0, tzinfo=IST)
    ok, reason, age = _pre_execution_gate(None, now, 3.0, True, "ok")
    assert ok is False
    assert "timestamp is unavailable" in reason
    assert age is None
