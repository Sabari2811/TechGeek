from datetime import date
import json

import app.session_state as session_state


def test_save_and_load_today(tmp_path, monkeypatch):
    path = tmp_path / "session_state.json"
    monkeypatch.setattr(session_state, "STATE_PATH", path)

    session_state.save_today([23300, 23301, 23301, 23302], date(2026, 9, 15))

    assert session_state.load_today(date(2026, 9, 15)) == [23300.0, 23301.0, 23302.0]


def test_previous_day_is_never_restored(tmp_path, monkeypatch):
    path = tmp_path / "session_state.json"
    monkeypatch.setattr(session_state, "STATE_PATH", path)

    session_state.save_today([23300, 23310], date(2026, 9, 14))

    assert session_state.load_today(date(2026, 9, 15)) == []


def test_corrupt_state_fails_closed(tmp_path, monkeypatch):
    import pytest

    path = tmp_path / "session_state.json"
    monkeypatch.setattr(session_state, "STATE_PATH", path)
    path.write_text("not-json", encoding="utf-8")

    with pytest.raises(ValueError, match="unreadable"):
        session_state.load_today(date(2026, 9, 15))
    with pytest.raises(ValueError, match="unreadable"):
        session_state.load_today_trades(date(2026, 9, 15))


def test_invalid_current_day_trade_ledger_fails_closed(tmp_path, monkeypatch):
    import pytest

    path = tmp_path / "session_state.json"
    monkeypatch.setattr(session_state, "STATE_PATH", path)
    path.write_text(json.dumps({
        "date": "2026-09-15",
        "spot_history": [23300],
        "closed_trades": [{"not": "a trade"}],
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid record"):
        session_state.load_today_trades(date(2026, 9, 15))


def test_invalid_current_day_trade_ledger_schema_fails_closed(tmp_path, monkeypatch):
    import pytest

    path = tmp_path / "session_state.json"
    monkeypatch.setattr(session_state, "STATE_PATH", path)
    path.write_text(json.dumps({
        "date": "2026-09-15",
        "spot_history": [23300],
        "closed_trades": {"unexpected": "object"},
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid structure"):
        session_state.load_today_trades(date(2026, 9, 15))


def test_history_is_bounded_and_invalid_values_are_removed(tmp_path, monkeypatch):
    path = tmp_path / "session_state.json"
    monkeypatch.setattr(session_state, "STATE_PATH", path)

    session_state.save_today([float(i) for i in range(1, 1000)] + [0, -1, "bad"], date(2026, 9, 15))
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert len(payload["spot_history"]) == 597
    assert payload["spot_history"][0] == 403.0
    assert payload["spot_history"][-1] == 999.0
    assert all(float(x) > 0 for x in payload["spot_history"])

def test_invalid_session_date_fails_closed(tmp_path, monkeypatch):
    import pytest

    path = tmp_path / "session_state.json"
    monkeypatch.setattr(session_state, "STATE_PATH", path)
    path.write_text(json.dumps({
        "date": "not-a-date",
        "spot_history": [],
        "closed_trades": [],
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid date"):
        session_state.load_today_trades(date(2026, 9, 15))

