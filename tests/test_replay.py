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
