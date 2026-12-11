from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.trader import _candle_feed_diagnostics

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 10, 14, 40, tzinfo=IST)


def test_feed_diagnostics_identifies_millisecond_timestamp_mismatch():
    stamp = int((NOW - timedelta(minutes=10)).timestamp() * 1000)
    payload = {"success": True, "data": {"NSE_40000001": {"candles": [{
        "ts": stamp, "o": 100, "h": 101, "l": 99, "c": 100, "v": 10,
    }]}}}
    result = _candle_feed_diagnostics(payload, "40000001", "NSE", 300, NOW)
    assert result["key_present"] is True
    assert result["raw_rows"] == 1
    assert result["timestamp_unit"] == "milliseconds"
    assert result["timestamp_unit_mismatch"] == 1
    assert result["parsed_completed_rows"] == 0


def test_feed_diagnostics_distinguishes_missing_instrument_key():
    payload = {"success": True, "data": {"NFO_40000001": {"candles": []}}}
    result = _candle_feed_diagnostics(payload, "40000001", "NSE", 300, NOW)
    assert result["key_present"] is False
    assert result["expected_key"] == "NSE_40000001"
    assert result["available_keys"] == ["NFO_40000001"]
    assert result["raw_rows"] == 0


def test_feed_diagnostics_counts_incomplete_and_completed_bars():
    completed = int((NOW - timedelta(minutes=10)).timestamp())
    incomplete = int(NOW.timestamp())
    payload = {"success": True, "data": {"NSE_40000001": {"candles": [
        {"ts": completed, "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
        {"ts": incomplete, "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
    ]}}}
    result = _candle_feed_diagnostics(payload, "40000001", "NSE", 300, NOW)
    assert result["raw_rows"] == 2
    assert result["parsed_completed_rows"] == 1
    assert result["incomplete_bars"] == 1



def test_feed_diagnostics_exposes_bounded_provider_instrument_errors():
    payload = {
        "success": True,
        "data": {},
        "errors": [
            {"scrip_code": "NSE_40000001", "error_type": "DataException",
             "message": "Instrument token not supported for historical candles"}
        ],
    }
    result = _candle_feed_diagnostics(payload, "40000001", "NSE", 300, NOW)
    assert '"error_type": "DataException"' in result["provider_errors"]
    assert "NSE_40000001" in result["provider_errors"]
    assert "not supported" in result["provider_errors"]
