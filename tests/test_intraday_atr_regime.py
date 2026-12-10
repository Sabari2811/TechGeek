from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.option_atr import (
    ATR_PERIOD, BAR_SECONDS, Candle, atr_from_payload, calculate_atr, parse_candles,
)
from app.regime import aggregate_15m, classify_market_regime, option_direction_matches
from app.risk import calculate_atr_stop_target, calculate_atr_trailing_stop

IST = ZoneInfo("Asia/Kolkata")
DAY = datetime(2026, 12, 2, 9, 15, tzinfo=IST)


def make_bars(count=15, start=DAY, prices=None):
    bars = []
    for i in range(count):
        base = prices[i] if prices is not None else 100.0
        bars.append(Candle(
            start + timedelta(seconds=i * BAR_SECONDS),
            base, base + 1.0, base - 1.0, base, 1000.0,
        ))
    return bars


def test_wilder_atr14_uses_option_candle_true_ranges_and_smoothing():
    bars = make_bars(15)
    bars[-1] = Candle(bars[-1].timestamp, 100.0, 102.0, 98.0, 100.0, 1000.0)

    result = calculate_atr(bars, period=14)

    assert result.ready is True
    assert result.period == 14
    assert result.interval == "5minute"
    assert result.bars_used == 15
    assert result.atr == pytest.approx((2.0 * 13 + 4.0) / 14)


def test_atr_fails_closed_when_latest_contiguous_run_is_too_short():
    bars = make_bars(15)
    bars = [bar for i, bar in enumerate(bars) if i != 5]

    result = calculate_atr(bars, period=14)

    assert result.ready is False
    assert "consecutive" in result.reason


def test_atr_rejects_invalid_period():
    with pytest.raises(ValueError):
        calculate_atr(make_bars(), period=1)


def test_parse_candles_excludes_incomplete_and_malformed_bars():
    rows = []
    for i in range(15):
        stamp = DAY + timedelta(seconds=i * BAR_SECONDS)
        rows.append({
            "ts": int(stamp.timestamp()), "o": 100, "h": 101,
            "l": 99, "c": 100, "v": 1000,
        })
    rows.append({
        "ts": int((DAY + timedelta(seconds=15 * BAR_SECONDS)).timestamp()),
        "o": 100, "h": 90, "l": 99, "c": 100, "v": 1000,
    })
    payload = {"success": True, "data": {"NFO_123": {"candles": rows}}}
    as_of = DAY + timedelta(seconds=14 * BAR_SECONDS + 60)

    candles = parse_candles(payload, "123", as_of, segment="NFO")

    # The bar opening at 10:25 is incomplete at 10:26; the malformed row is ignored.
    assert len(candles) == 14
    assert candles[-1].timestamp == DAY + timedelta(seconds=13 * BAR_SECONDS)
    result = atr_from_payload(payload, "123", as_of, period=14)
    assert result.ready is True


def test_parse_candles_rejects_unsuccessful_provider_envelope():
    with pytest.raises(ValueError, match="success=true"):
        parse_candles({"success": False, "data": {}}, "123", DAY, segment="NFO")


def test_15m_aggregation_uses_only_complete_groups():
    bars = make_bars(10)
    aggregated = aggregate_15m(bars)

    assert len(aggregated) == 3
    assert aggregated[0].timestamp == DAY
    assert aggregated[0].open == bars[0].open
    assert aggregated[0].close == bars[2].close


def test_regime_classifier_confirms_aligned_bullish_15m_structure_and_5m_momentum():
    prices = [100.0 + 0.15 * i for i in range(9)]
    regime = classify_market_regime(make_bars(9, prices=prices))

    assert regime["regime"] == "BULLISH_TREND"
    assert regime["direction"] == "BULLISH"
    assert regime["entry_allowed"] is True
    assert option_direction_matches("CE", regime)
    assert not option_direction_matches("PE", regime)


def test_regime_classifier_confirms_aligned_bearish_structure():
    prices = [101.2 - 0.15 * i for i in range(9)]
    regime = classify_market_regime(make_bars(9, prices=prices))

    assert regime["regime"] == "BEARISH_TREND"
    assert regime["direction"] == "BEARISH"
    assert regime["entry_allowed"] is True
    assert option_direction_matches("PE", regime)
    assert not option_direction_matches("CE", regime)


def test_regime_classifier_blocks_incomplete_history():
    regime = classify_market_regime(make_bars(5))

    assert regime["regime"] == "INSUFFICIENT_DATA"
    assert regime["entry_allowed"] is False


def test_atr_stop_target_uses_selected_option_premium_and_r_multiple():
    stop, target = calculate_atr_stop_target(330.0, 8.0, 1.5, 1.8)

    assert stop == 318.0
    assert target == 351.6


def test_atr_stop_target_rejects_stop_that_exceeds_option_premium():
    with pytest.raises(ValueError, match="ATR stop distance"):
        calculate_atr_stop_target(10.0, 8.0, 1.5, 1.8)


def test_atr_trailing_stop_only_moves_up_and_never_widens_risk():
    assert calculate_atr_trailing_stop(318.0, 340.0, 8.0, 1.5, 351.6) == 328.0
    assert calculate_atr_trailing_stop(318.0, 320.0, 8.0, 1.5, 351.6) == 318.0


def test_atr_trailing_stop_is_capped_below_fixed_target():
    assert calculate_atr_trailing_stop(318.0, 400.0, 8.0, 1.5, 351.6) == 351.55


def test_execution_boundary_requires_valid_option_atr_evidence():
    from app.execution import ExecutionEngine
    from app.models import TradeSignal

    checks = {
        "Mathematical valuation": True,
        "Probability evidence": True,
        "IV / RV data": True,
        "OI activity": True,
        "Volume activity": True,
        "Greeks available": True,
        "Positive net EV": True,
        "Spread within limit": True,
        "Entry phase": True,
        "Direction aligned": True,
        "Option premium ATR": False,
    }
    signal = TradeSignal(
        action="BUY", option_type="CE", strike=25000, security_id="123",
        symbol="NIFTY-25000-CE", entry=330, stop=318, target=351.6,
        quantity=65, probability=0.7, fair_value=340, expected_value=15,
        net_expected_value=12, reason="test", checks=checks,
        stop_model="OPTION_PREMIUM_ATR", atr_value=8,
        atr_period=14, atr_interval="5minute", reward_risk=1.8,
    )
    with pytest.raises(RuntimeError, match="Option premium ATR"):
        ExecutionEngine._validate_mandatory_checks(signal)


def test_historical_candle_client_uses_documented_endpoint_and_millisecond_window():
    import asyncio
    from app.market import IndstocksClient

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"success": True, "data": {"NFO_123": {"candles": []}}}

    class Http:
        def __init__(self):
            self.call = None
        async def get(self, path, **kwargs):
            self.call = (path, kwargs)
            return Response()
        async def aclose(self):
            return None

    async def scenario():
        client = IndstocksClient()
        fake = Http()
        client.http = fake
        result = await client.historical_candles("5minute", ["NFO_123"], 1000, 2000)
        assert result["success"] is True
        assert fake.call[0] == "/market/historical/5minute"
        assert fake.call[1]["params"] == {
            "scrip-codes": "NFO_123", "start_time": 1000, "end_time": 2000,
        }
        await client.close()

    asyncio.run(scenario())


def test_historical_candle_client_rejects_more_than_five_instruments():
    import asyncio
    from app.market import IndstocksClient

    async def scenario():
        client = IndstocksClient()
        with pytest.raises(ValueError, match="1-5"):
            await client.historical_candles(
                "5minute", [f"NFO_{i}" for i in range(6)], 1000, 2000
            )
        await client.close()

    asyncio.run(scenario())


def test_atr_trailing_stop_rounds_up_to_option_tick_without_widening():
    result = calculate_atr_trailing_stop(318.03, 340.02, 8.0, 1.5, 351.6)
    assert result == 328.05
    assert result >= 318.03


def make_custom_bars(prices, highs, lows):
    return [
        Candle(DAY + timedelta(seconds=i * BAR_SECONDS), price, highs[i], lows[i], price, 1000)
        for i, price in enumerate(prices)
    ]


def test_regime_classifier_identifies_range_as_non_entry():
    prices = [100.0, 100.02, 100.0, 99.98, 100.0, 100.02, 100.0, 99.98, 100.0]
    bars = make_custom_bars(prices, [p + 0.03 for p in prices], [p - 0.03 for p in prices])
    regime = classify_market_regime(bars)
    assert regime["regime"] == "RANGE"
    assert regime["entry_allowed"] is False


def test_regime_classifier_labels_accumulation_and_distribution_candidates():
    accumulation_prices = [100.0, 100.0, 100.0, 99.8, 99.7, 99.8, 99.7, 99.8, 99.7]
    distribution_prices = [100.0, 100.0, 100.0, 100.2, 100.3, 100.2, 100.3, 100.2, 100.3]
    accumulation = classify_market_regime(make_custom_bars(
        accumulation_prices,
        [p + 0.03 for p in accumulation_prices],
        [p - 0.03 for p in accumulation_prices],
    ))
    distribution = classify_market_regime(make_custom_bars(
        distribution_prices,
        [p + 0.03 for p in distribution_prices],
        [p - 0.03 for p in distribution_prices],
    ))
    assert accumulation["regime"] == "ACCUMULATION_CANDIDATE"
    assert accumulation["entry_allowed"] is False
    assert distribution["regime"] == "DISTRIBUTION_CANDIDATE"
    assert distribution["entry_allowed"] is False


def test_regime_classifier_labels_bearish_momentum_divergence_as_non_entry():
    prices = [
        100.0, 100.1, 100.2,
        100.5, 100.6, 100.7,
        101.0, 101.1, 101.2,
        101.2, 101.0, 100.8,
    ]
    highs = [
        101.0, 101.1, 101.2,
        101.5, 101.6, 101.7,
        102.0, 102.1, 102.2,
        102.5, 102.6, 102.7,
    ]
    lows = [
        99.0, 99.1, 99.2,
        99.5, 99.6, 99.7,
        100.0, 100.1, 100.2,
        100.5, 100.4, 100.3,
    ]
    regime = classify_market_regime(make_custom_bars(prices, highs, lows))
    assert regime["regime"] == "BEARISH_DIVERGENCE"
    assert regime["entry_allowed"] is False


def test_regime_uses_independent_provider_15m_bars_with_only_six_5m_bars():
    five_minute = make_bars(
        6, start=DAY + timedelta(minutes=30),
        prices=[100.0, 100.1, 100.2, 100.3, 100.4, 100.5],
    )
    fifteen_minute = [
        Candle(DAY + timedelta(minutes=15 * i), close - 0.05,
               close + 0.10, close - 0.10, close, 3000.0)
        for i, close in enumerate([100.1, 100.3, 100.5])
    ]

    regime = classify_market_regime(five_minute, fifteen_minute)

    assert regime["regime"] == "BULLISH_TREND"
    assert regime["direction"] == "BULLISH"
    assert regime["entry_allowed"] is True
    assert regime["candle_count_5m"] == 6
    assert regime["candle_count_15m"] == 3
    assert regime["source_15m"] == "provider_15minute"


def test_regime_does_not_fabricate_15m_bars_when_direct_feed_is_empty():
    five_minute = make_bars(
        6, start=DAY + timedelta(minutes=30),
        prices=[100.0, 100.1, 100.2, 100.3, 100.4, 100.5],
    )

    regime = classify_market_regime(five_minute, [])

    assert regime["regime"] == "INSUFFICIENT_DATA"
    assert regime["entry_allowed"] is False
    assert regime["candle_count_15m"] == 0
    assert regime["source_15m"] == "provider_15minute"


def test_parse_candles_supports_provider_native_15minute_interval():
    rows = []
    for i in range(4):
        stamp = DAY + timedelta(seconds=i * 900)
        rows.append({
            "ts": int(stamp.timestamp()), "o": 100, "h": 101,
            "l": 99, "c": 100 + i * 0.1, "v": 3000,
        })
    payload = {"success": True, "data": {"NSE_40000001": {"candles": rows}}}
    as_of = DAY + timedelta(minutes=45)

    candles = parse_candles(
        payload, "40000001", as_of, segment="NSE", interval_seconds=900,
    )

    assert len(candles) == 3
    assert candles[0].timestamp == DAY
    assert candles[-1].timestamp == DAY + timedelta(minutes=30)
