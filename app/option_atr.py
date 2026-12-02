"""Strict intraday ATR from completed, provider-supplied option-premium candles."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import math
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = time(9, 15)
SESSION_CLOSE = time(15, 30)
BAR_SECONDS = 300
ATR_PERIOD = 14

@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

@dataclass(frozen=True)
class AtrResult:
    ready: bool
    atr: float = 0.0
    period: int = ATR_PERIOD
    interval: str = "5minute"
    bars_used: int = 0
    last_candle_close: datetime | None = None
    reason: str = ""

def _as_ist(value: datetime) -> datetime:
    return value.replace(tzinfo=IST) if value.tzinfo is None else value.astimezone(IST)

def parse_candles(payload: dict, security_id: str, as_of: datetime,
                  segment: str = "NFO", interval_seconds: int = BAR_SECONDS,
                  require_volume: bool = False) -> list[Candle]:
    """Parse provider candles; ts is epoch seconds and denotes candle open time."""
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise ValueError("historical candle response did not report success=true")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("historical candle response data is not an object")
    key = f"{str(segment).upper()}_{str(security_id)}"
    instrument = data.get(key)
    if not isinstance(instrument, dict) or not isinstance(instrument.get("candles"), list):
        return []
    now = _as_ist(as_of)
    session_start = datetime.combine(now.date(), SESSION_OPEN, tzinfo=IST)
    session_end = datetime.combine(now.date(), SESSION_CLOSE, tzinfo=IST)
    parsed: dict[datetime, Candle] = {}
    for row in instrument["candles"]:
        if not isinstance(row, dict):
            continue
        try:
            stamp = datetime.fromtimestamp(int(row["ts"]), IST)
            o, h, low, close = (float(row[k]) for k in ("o", "h", "l", "c"))
            volume = float(row.get("v") or 0.0)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        values = (o, h, low, close, volume)
        if not all(math.isfinite(v) for v in values):
            continue
        if min(o, h, low, close) <= 0 or volume < 0:
            continue
        if require_volume and volume <= 0:
            continue
        if h < max(o, low, close) or low > min(o, h, close):
            continue
        if stamp.date() != now.date() or stamp < session_start:
            continue
        if (stamp - session_start).total_seconds() % interval_seconds != 0:
            continue
        candle_end = stamp + timedelta(seconds=interval_seconds)
        if candle_end > now or candle_end > session_end:
            continue
        parsed[stamp] = Candle(stamp, o, h, low, close, volume)
    return [parsed[key] for key in sorted(parsed)]

def calculate_atr(candles: list[Candle], period: int = ATR_PERIOD) -> AtrResult:
    """Wilder ATR over the latest period consecutive completed bars."""
    if not isinstance(period, int) or isinstance(period, bool) or period < 2:
        raise ValueError("ATR period must be an integer of at least 2")
    ordered = sorted((c for c in candles if isinstance(c, Candle)), key=lambda c: c.timestamp)
    deduped = {c.timestamp: c for c in ordered}
    ordered = [deduped[key] for key in sorted(deduped)]
    if not ordered:
        return AtrResult(False, period=period, bars_used=0, reason="no completed candles")
    # Wilder smoothing must be seeded by an initial period of true ranges,
    # then recursively updated with every subsequent contiguous session bar.
    # If the provider has a gap, restart from the latest contiguous suffix.
    run_start = len(ordered) - 1
    while run_start > 0 and (
        ordered[run_start].timestamp - ordered[run_start - 1].timestamp
    ).total_seconds() == BAR_SECONDS:
        run_start -= 1
    run = ordered[run_start:]
    if len(run) < period:
        return AtrResult(False, period=period, bars_used=len(run),
                         reason=f"need {period} consecutive completed bars; have {len(run)}")
    true_ranges = []
    previous_close = None
    for candle in run:
        tr = (candle.high - candle.low) if previous_close is None else max(
            candle.high - candle.low, abs(candle.high - previous_close),
            abs(candle.low - previous_close))
        if not math.isfinite(tr) or tr <= 0:
            return AtrResult(False, period=period, bars_used=len(run),
                             reason="invalid true range in ATR window")
        true_ranges.append(tr)
        previous_close = candle.close
    atr = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        atr = ((atr * (period - 1)) + tr) / period
    if not math.isfinite(atr) or atr <= 0:
        return AtrResult(False, period=period, bars_used=len(run),
                         reason="ATR is non-positive or non-finite")
    return AtrResult(True, atr, period, "5minute", len(run),
                     run[-1].timestamp + timedelta(seconds=BAR_SECONDS), "ready")

def atr_from_payload(payload: dict, security_id: str, as_of: datetime,
                     period: int = ATR_PERIOD, segment: str = "NFO",
                     require_volume: bool = False) -> AtrResult:
    return calculate_atr(
        parse_candles(payload, security_id, as_of, segment=segment, require_volume=require_volume),
        period,
    )
