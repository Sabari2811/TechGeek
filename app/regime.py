"""Multi-timeframe NIFTY regime classifier using completed 5-minute OHLC candles."""
from __future__ import annotations
from datetime import timedelta
from .option_atr import Candle, IST, BAR_SECONDS, SESSION_OPEN

def aggregate_15m(candles: list[Candle]) -> list[Candle]:
    """Aggregate only complete, contiguous groups of three session-anchored 5m bars."""
    grouped: dict = {}
    for candle in candles:
        session_open = candle.timestamp.replace(hour=9, minute=15, second=0, microsecond=0)
        offset = int((candle.timestamp - session_open).total_seconds())
        if offset < 0 or offset % BAR_SECONDS:
            continue
        bucket = session_open + timedelta(seconds=(offset // 900) * 900)
        grouped.setdefault(bucket, []).append(candle)
    result = []
    for bucket, rows in sorted(grouped.items()):
        rows = sorted(rows, key=lambda c: c.timestamp)
        expected = [bucket + timedelta(seconds=i * BAR_SECONDS) for i in range(3)]
        if len(rows) != 3 or [c.timestamp for c in rows] != expected:
            continue
        result.append(Candle(bucket, rows[0].open, max(c.high for c in rows),
                             min(c.low for c in rows), rows[-1].close,
                             sum(c.volume for c in rows)))
    return result

def _ordered_unique(candles: list[Candle]) -> list[Candle]:
    unique = {c.timestamp: c for c in candles if isinstance(c, Candle)}
    return [unique[key] for key in sorted(unique)]


def classify_market_regime(
    candles: list[Candle],
    candles_15m: list[Candle] | None = None,
) -> dict:
    """Classify NIFTY 15m structure plus 5m momentum from independent feeds.

    Runtime callers supply provider-native completed 15m bars. The aggregation
    fallback is retained for deterministic legacy callers; live trading does
    not depend on 5m-to-15m aggregation.
    """
    bars = _ordered_unique(candles)
    if len(bars) < 6:
        return {
            "regime": "INSUFFICIENT_DATA", "direction": "NEUTRAL",
            "confidence": 0.0, "entry_allowed": False,
            "candle_count_5m": len(bars), "candle_count_15m": 0,
            "reason": f"need 6 completed 5-minute NIFTY spot candles; have {len(bars)}",
        }
    recent5 = bars[-6:]
    if any((b.timestamp-a.timestamp).total_seconds() != BAR_SECONDS
           for a, b in zip(recent5, recent5[1:])):
        return {
            "regime": "TRANSITION", "direction": "NEUTRAL",
            "confidence": 0.0, "entry_allowed": False,
            "candle_count_5m": len(bars), "candle_count_15m": 0,
            "reason": "gap in latest 5-minute NIFTY spot candles",
        }

    direct_15m = candles_15m is not None
    bars15 = _ordered_unique(candles_15m or []) if direct_15m else aggregate_15m(bars)
    source_15m = "provider_15minute" if direct_15m else "aggregated_5minute_compatibility"
    if len(bars15) < 3:
        return {
            "regime": "INSUFFICIENT_DATA", "direction": "NEUTRAL",
            "confidence": 0.0, "entry_allowed": False,
            "candle_count_5m": len(bars), "candle_count_15m": len(bars15),
            "source_15m": source_15m,
            "reason": f"need 3 completed 15-minute NIFTY spot candles; have {len(bars15)}",
        }
    recent15 = bars15[-3:]
    if any((b.timestamp-a.timestamp).total_seconds() != 900
           for a, b in zip(recent15, recent15[1:])):
        return {
            "regime": "TRANSITION", "direction": "NEUTRAL",
            "confidence": 0.0, "entry_allowed": False,
            "candle_count_5m": len(bars), "candle_count_15m": len(bars15),
            "source_15m": source_15m,
            "reason": "gap in latest completed 15-minute NIFTY spot candles",
        }

    closes = [b.close for b in recent5]
    move5 = closes[-1] / closes[0] - 1.0
    path = sum(abs(b-a) for a, b in zip(closes, closes[1:]))
    efficiency = abs(closes[-1]-closes[0]) / path if path > 0 else 0.0
    range5 = (max(b.high for b in recent5)-min(b.low for b in recent5)) / max(closes[0], 1e-9)
    net15 = recent15[-1].close / recent15[0].close - 1.0
    higher = all(recent15[i].high >= recent15[i-1].high and
                 recent15[i].low >= recent15[i-1].low for i in (1, 2))
    lower = all(recent15[i].high <= recent15[i-1].high and
                recent15[i].low <= recent15[i-1].low for i in (1, 2))
    prior_high = max(b.high for b in bars15[-4:-1]) if len(bars15) >= 4 else None
    prior_low = min(b.low for b in bars15[-4:-1]) if len(bars15) >= 4 else None

    def result(regime: str, direction: str, confidence: float,
               entry_allowed: bool, reason: str) -> dict:
        return {
            "regime": regime, "direction": direction, "confidence": confidence,
            "entry_allowed": entry_allowed, "reason": reason,
            "candle_count_5m": len(bars), "candle_count_15m": len(bars15),
            "source_15m": source_15m, "move_5m_pct": move5,
            "net_15m_pct": net15, "directional_efficiency": efficiency,
            "range_5m_pct": range5,
        }

    if prior_high and closes[-1] > prior_high and move5 > 0.0003 and efficiency >= 0.35:
        return result("BULLISH_BREAKOUT", "BULLISH",
                      min(0.95, 0.65+abs(move5)*50+efficiency*0.15), True,
                      "completed 5m close above prior 15m range")
    if prior_low and closes[-1] < prior_low and move5 < -0.0003 and efficiency >= 0.35:
        return result("BEARISH_BREAKDOWN", "BEARISH",
                      min(0.95, 0.65+abs(move5)*50+efficiency*0.15), True,
                      "completed 5m close below prior 15m range")
    if net15 >= 0.0008 and move5 >= 0.0003 and higher and efficiency >= 0.35:
        return result("BULLISH_TREND", "BULLISH",
                      min(0.95, 0.60+abs(net15)*35+efficiency*0.20), True,
                      "15m higher-high/higher-low structure and aligned 5m momentum")
    if net15 <= -0.0008 and move5 <= -0.0003 and lower and efficiency >= 0.35:
        return result("BEARISH_TREND", "BEARISH",
                      min(0.95, 0.60+abs(net15)*35+efficiency*0.20), True,
                      "15m lower-high/lower-low structure and aligned 5m momentum")
    if len(bars15) >= 4:
        prior, latest = bars15[-2], bars15[-1]
        prior3, latest3 = bars[-6:-3], bars[-3:]
        prior_momentum = prior3[-1].close-prior3[0].close
        latest_momentum = latest3[-1].close-latest3[0].close
        if latest.high > prior.high and latest_momentum < prior_momentum:
            return result("BEARISH_DIVERGENCE", "NEUTRAL", 0.60, False,
                           "higher 15m high with weakening 5m momentum")
        if latest.low < prior.low and latest_momentum > prior_momentum:
            return result("BULLISH_DIVERGENCE", "NEUTRAL", 0.60, False,
                           "lower 15m low with improving 5m momentum")
    compressed = range5 <= 0.0025 and efficiency <= 0.30
    if compressed and net15 < -0.0008:
        return result("ACCUMULATION_CANDIDATE", "NEUTRAL", 0.55, False,
                      "compressed range after a 15m decline; breakout confirmation required")
    if compressed and net15 > 0.0008:
        return result("DISTRIBUTION_CANDIDATE", "NEUTRAL", 0.55, False,
                      "compressed range after a 15m advance; breakdown confirmation required")
    if compressed:
        return result("RANGE", "NEUTRAL", 0.65, False,
                      "compressed, low-efficiency market")
    return result("TRANSITION", "NEUTRAL", 0.45, False,
                  "15m structure and 5m momentum are not aligned")

def option_direction_matches(option_type: str, regime: dict) -> bool:
    side = str(option_type).upper()
    if side not in {"CE", "PE"}:
        return False
    expected = "BULLISH" if side == "CE" else "BEARISH"
    return regime.get("entry_allowed") is True and regime.get("direction") == expected
