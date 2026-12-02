from datetime import datetime
from zoneinfo import ZoneInfo

from backtest import replay


def test_replay_passes_snapshot_timestamp_to_quant_engine(monkeypatch):
    snapshot_time = datetime(2026, 9, 18, 11, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
    chain = {
        "underlying_ltp": 100.0,
        "expiry": "2026-09-22",
        "strikes": {
            "100": {
                "ce": {
                    "security_id": "1",
                    "trading_symbol": "NIFTY100CE",
                    "last_price": 10.0,
                    "top_bid_price": 9.9,
                    "top_ask_price": 10.1,
                    "iv": 20.0,
                }
            }
        },
    }
    monkeypatch.setattr(
        replay, "load_option_chain_records",
        lambda path: [{"timestamp": snapshot_time.isoformat(), "data": chain}],
    )
    captured = {}

    def fake_best_signal(state, min_net_ev, learner=None, audit=None, as_of=None):
        captured["as_of"] = as_of
        return None

    monkeypatch.setattr(
        replay.QuantEngine, "best_signal", staticmethod(fake_best_signal)
    )
    replay.replay_file("unused.jsonl")

    assert captured["as_of"] == snapshot_time


def test_replay_uses_only_recorded_completed_option_and_nifty_candles(monkeypatch):
    from datetime import timedelta
    from types import SimpleNamespace

    snapshot_time = datetime(2026, 12, 2, 10, 26, tzinfo=ZoneInfo("Asia/Kolkata"))
    chain = {
        "underlying_ltp": 101.2,
        "expiry": "2026-12-08",
        "strikes": {
            "100": {
                "ce": {
                    "security_id": "123",
                    "trading_symbol": "NIFTY100CE",
                    "last_price": 100.0,
                    "top_bid_price": 99.5,
                    "top_ask_price": 100.5,
                    "volume": 1000,
                    "oi": 10000,
                    "previous_oi": 9000,
                    "iv": 20.0,
                }
            }
        },
    }
    monkeypatch.setattr(
        replay, "load_option_chain_records",
        lambda path: [{"timestamp": snapshot_time.isoformat(), "data": chain}],
    )
    ist = ZoneInfo("Asia/Kolkata")
    start = datetime(2026, 12, 2, 9, 15, tzinfo=ist)
    events = []
    for i in range(14):
        stamp = start + timedelta(minutes=5 * i)
        close_at = stamp + timedelta(minutes=5)
        candle = {
            "timestamp": stamp.isoformat(), "open": 100.0, "high": 101.0,
            "low": 99.0, "close": 100.0, "volume": 1000,
        }
        events.append({
            "timestamp": (close_at + timedelta(seconds=1)).isoformat(),
            "event_type": "option_premium_candle",
            "payload": {"security_id": "123", "interval": "5minute", **candle},
        })
    for i in range(9):
        stamp = start + timedelta(minutes=5 * i)
        base = 100.0 + 0.15 * i
        events.append({
            "timestamp": (stamp + timedelta(minutes=5, seconds=1)).isoformat(),
            "event_type": "nifty_regime_candle",
            "payload": {
                "security_id": "40000001", "interval": "5minute",
                "timestamp": stamp.isoformat(), "open": base,
                "high": base + 1, "low": base - 1,
                "close": base, "volume": 1000,
            },
        })
    monkeypatch.setattr(replay, "load_audit_events", lambda path: events)
    captured = {}

    def fake_best_signal(state, min_net_ev, learner=None, audit=None, as_of=None):
        quote = next(iter(state.options.values()))
        captured["atr_ready"] = quote.atr_ready
        captured["atr"] = quote.atr_5m
        captured["as_of"] = as_of
        return SimpleNamespace(option_type="CE") if quote.atr_ready else None

    monkeypatch.setattr(replay.QuantEngine, "best_signal", staticmethod(fake_best_signal))
    result = replay.replay_file("unused.jsonl")

    assert captured["atr_ready"] is True
    assert captured["atr"] == 2.0
    assert captured["as_of"] == snapshot_time
    assert result.signal_snapshots == 1
    assert result.blocked_by_regime == 0
