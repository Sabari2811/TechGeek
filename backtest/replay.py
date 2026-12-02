"""Post-market replay of captured QuantNifty option-chain snapshots.

This module intentionally reuses the live mathematical engine. It does not place
orders and it does not call the broker. Its purpose is to explain what blocked
each snapshot and to make historical sessions reproducible.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from app.models import MarketState, SignalAudit
from app.market import load_chain_into_state
from app.math_engine import QuantEngine
from app.raw_data import load_option_chain_records
from app.option_atr import Candle, calculate_atr, BAR_SECONDS
from app.regime import classify_market_regime, option_direction_matches
from backtest.execution_replay import load_audit_events

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class ReplaySummary:
    snapshots: int = 0
    option_snapshots: int = 0
    signal_snapshots: int = 0
    blocked_by_phase: int = 0
    blocked_by_ev: int = 0
    blocked_by_no_candidate: int = 0
    blocked_by_regime: int = 0
    blocked_by_atr: int = 0
    top_rejections: dict[str, int] | None = None


def replay_file(path: str | Path, min_net_ev: float = 10.0) -> ReplaySummary:
    records = load_option_chain_records(path)
    state = MarketState()
    summary = ReplaySummary(top_rejections={})
    raw_path = Path(path)
    audit_path = (
        raw_path.parent.parent / "audit" / raw_path.name
        if raw_path.parent.name == "raw" else raw_path.with_name(raw_path.stem + ".audit.jsonl")
    )
    audit_events = load_audit_events(audit_path)
    option_candles: dict[str, list[tuple[Candle, datetime]]] = {}
    nifty_candles: list[tuple[Candle, datetime]] = []
    for event in audit_events:
        payload = event.get("payload", {})
        kind = event.get("event_type")
        if kind not in {"option_premium_candle", "nifty_regime_candle"}:
            continue
        try:
            stamp = datetime.fromisoformat(str(payload["timestamp"]))
            recorded_at = datetime.fromisoformat(str(event.get("timestamp", "")))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=IST)
            if recorded_at.tzinfo is None:
                recorded_at = recorded_at.replace(tzinfo=IST)
            recorded_at = recorded_at.astimezone(IST)
            o, h, low, close = (
                float(payload["open"]), float(payload["high"]),
                float(payload["low"]), float(payload["close"]),
            )
            volume = float(payload.get("volume") or 0.0)
            if (not all(math.isfinite(v) for v in (o, h, low, close, volume))
                    or min(o, h, low, close) <= 0 or volume < 0
                    or h < max(o, low, close) or low > min(o, h, close)):
                continue
            candle = Candle(stamp, o, h, low, close, volume)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if kind == "nifty_regime_candle":
            nifty_candles.append((candle, recorded_at))
        else:
            sid = str(payload.get("security_id") or "")
            if sid:
                option_candles.setdefault(sid, []).append((candle, recorded_at))

    for row in records:
        summary.snapshots += 1
        data = row["data"]
        try:
            timestamp = datetime.fromisoformat(str(row.get("timestamp", "")))
        except (TypeError, ValueError):
            timestamp = None
        load_chain_into_state(state, data, timestamp=timestamp)
        if not state.options:
            continue
        summary.option_snapshots += 1
        as_of = timestamp or state.timestamp
        as_of_ist = (
            as_of.replace(tzinfo=IST) if as_of and as_of.tzinfo is None
            else as_of.astimezone(IST) if as_of else datetime.now(IST)
        )
        # Replay uses only candles that had fully closed by the snapshot time.
        for quote in state.options.values():
            eligible = [
                candle for candle, recorded_at in option_candles.get(quote.security_id, [])
                if candle.timestamp.date() == as_of_ist.date()
                and candle.timestamp + timedelta(seconds=BAR_SECONDS) <= as_of_ist
                and recorded_at <= as_of_ist
            ]
            atr = calculate_atr(eligible, period=14)
            quote.atr_5m = atr.atr
            quote.atr_ready = atr.ready
            quote.atr_reason = atr.reason
            quote.atr_bars_used = atr.bars_used
            quote.atr_last_candle_close = atr.last_candle_close

        available_nifty = [
            candle for candle, recorded_at in nifty_candles
            if candle.timestamp.date() == as_of_ist.date()
            and candle.timestamp + timedelta(seconds=BAR_SECONDS) <= as_of_ist
            and recorded_at <= as_of_ist
        ]
        regime = classify_market_regime(available_nifty)
        state.market_regime = regime.get("regime", "INSUFFICIENT_DATA")
        state.market_regime_direction = regime.get("direction", "NEUTRAL")
        state.market_regime_confidence = float(regime.get("confidence", 0.0) or 0.0)
        state.market_regime_entry_allowed = regime.get("entry_allowed") is True
        audit = SignalAudit()
        # Use the captured snapshot time for every valuation, Greek, probability
        # horizon and quote-age calculation. Missing timestamps fall back to the
        # timestamp assigned by load_chain_into_state.
        signal = QuantEngine.best_signal(
            state, min_net_ev, audit=audit, as_of=as_of_ist
        )
        atr_ready = any(quote.atr_ready for quote in state.options.values())
        if not atr_ready:
            summary.blocked_by_atr += 1
        if regime.get("entry_allowed") is not True:
            summary.blocked_by_regime += 1
            signal = None
        elif signal and not option_direction_matches(signal.option_type, regime):
            summary.blocked_by_regime += 1
            signal = None
        if signal:
            summary.signal_snapshots += 1
        if audit.phase not in {"EARLY_CONFIRMATION", "BREAKOUT", "BULLISH_TREND", "BEARISH_TREND", "BULLISH_BREAKOUT", "BEARISH_BREAKDOWN"}:
            summary.blocked_by_phase += 1
        if signal is None and audit.final_candidates == 0:
            # EV blocking is only counted when the mathematical engine actually
            # produced at least one candidate eligible for the minimum-EV gate.
            # Phase/quality failures must not be mislabelled as EV failures.
            if audit.eligible_before_min_ev > 0:
                summary.blocked_by_ev += 1
            else:
                summary.blocked_by_no_candidate += 1
        for reason, count in audit.rejected.items():
            summary.top_rejections[reason] = summary.top_rejections.get(reason, 0) + count

    return summary


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Replay a captured QuantNifty JSONL session")
    parser.add_argument("file", help="Path to .quantnifty/raw/YYYY-MM-DD.jsonl")
    parser.add_argument("--min-net-ev", type=float, default=10.0)
    args = parser.parse_args()
    result = replay_file(args.file, args.min_net_ev)
    print(f"snapshots={result.snapshots}")
    print(f"option_snapshots={result.option_snapshots}")
    print(f"signal_snapshots={result.signal_snapshots}")
    print(f"blocked_by_phase={result.blocked_by_phase}")
    print(f"blocked_by_ev={result.blocked_by_ev}")
    print(f"blocked_by_no_candidate={result.blocked_by_no_candidate}")
    print(f"blocked_by_regime={result.blocked_by_regime}")
    print(f"blocked_by_atr={result.blocked_by_atr}")
    print("top_rejections=" + str(sorted((result.top_rejections or {}).items(),
                                         key=lambda x: x[1], reverse=True)[:10]))
