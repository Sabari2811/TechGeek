# Maths Trading — Mandatory Trade Entry Checklist

This checklist documents the current QuantNifty PAPER entry contract. Every mandatory item must pass; missing data is a rejection, not a neutral pass. Real-money order routing remains permanently disabled.

## 1. Data-source separation

| Data | Source | Used for |
|---|---|---|
| NIFTY spot observations | NSE index live feed | Spot phase, realized volatility, spot-to-strike probability |
| NIFTY 5-minute OHLC | NSE index historical candles | Short-term momentum, range, directional efficiency |
| NIFTY 15-minute OHLC | NSE index historical candles | Market structure, higher-high/higher-low or lower-high/lower-low, regime |
| Selected option quote | Exact NFO contract option chain | LTP, bid, ask, spread, IV, OI, OI change, volume, Greeks |
| Selected option 5-minute OHLC | Exact NFO contract historical candles | 14-period Wilder premium ATR, stop and target |

NIFTY regime must never be calculated from CE/PE premium. Option premium must never substitute for NIFTY spot in market-direction classification. The live regime path obtains 5-minute and 15-minute underlying candles independently; 15-minute bars are not synthesized from the 5-minute feed in the live path.

## 2. Underlying-data readiness

- At least 21 unique NIFTY spot observations for the 20-return realized-volatility warm-up.
- At least 6 completed, contiguous NIFTY spot 5-minute candles for short-term momentum and efficiency.
- At least 3 completed, contiguous NIFTY spot 15-minute candles for market structure.
- No incomplete candle, duplicate timestamp, malformed OHLC, session misalignment, or gap in the required latest windows.
- Provider response must be successful and contain the expected NSE instrument key. Empty or malformed feeds remain blocked and are surfaced in regime diagnostics.

## 3. Mathematical and contract checks

All checks below are mandatory:

1. Valid option LTP greater than zero.
2. Valid best bid and ask, both greater than zero.
3. Bid/ask spread within configured maximum (default 4%).
4. Confirmed NIFTY market regime: bullish trend/breakout for CE, bearish trend/breakdown for PE. Range, accumulation/distribution candidates, divergence, transition, gaps, and insufficient data do not authorize entry.
5. Option direction must match the confirmed NIFTY direction.
6. Implied volatility (IV) must be available and positive.
7. Realized volatility (RV), calculated from NIFTY spot returns, must be available and positive.
8. Mathematical fair value must be at least the option's current LTP.
9. Modelled probability must be at least 55%.
10. Open-interest activity must be present (non-zero OI change).
11. Option traded volume must be positive.
12. At least one usable Greek must be available (non-zero Delta or Gamma).
13. Selected contract must have a valid 14-period Wilder ATR from its own 5-minute premium candles, using the latest contiguous completed bars.
14. Stop must use the configured option-premium ATR multiplier (default 1.5 × ATR); target must respect configured reward/risk (default 1.8R).
15. Expected value after configured execution assumptions must be positive.
16. Net expected value must meet the configured minimum (default ₹10).
17. All mathematical checklist fields must be explicitly true; missing fields fail closed.

## 4. Market microstructure and execution-quality checks

- Exact selected contract identity and security ID must be present.
- Option-chain quote must be fresh (default maximum age 3 seconds at the preflight boundary; this is based on local receive time, not verified exchange event time).
- Option-chain bid/ask must agree with the separately fetched market-depth top of book within the configured difference (default 0.5%).
- Full five-level bid and ask depth must be available; missing levels are not fabricated.
- Liquidity score must be at least 0.35.
- Strong absorption score above 0.75 blocks entry.
- Strong negative buy-pressure below -0.75 blocks entry.
- Spread and ask must remain valid after contract selection and immediately before execution.
- Sweep score is a quote-depletion/repricing proxy only; it does not reveal hidden stop orders.

## 5. Risk, session, and execution-boundary checks

- Session and strategy entry window must be open; no new entries once the square-off window begins (configured 15:10 IST).
- Risk manager must not be halted; daily trade count must remain below the configured maximum (default 3).
- Planned stop risk must fit remaining daily loss allowance (default daily loss limit ₹20,000).
- Quantity must be risk-sized, at least one contract lot, and capped at the configured maximum (default one lot).
- No existing open position may be present.
- Quote freshness and risk/session permission must be rechecked immediately before accepting the entry.
- Startup reconciliation must not be monitor-only; unresolved order intents, persistence failures, or recovery conflicts block entries.
- Persistent kill-switch holds remain enforced except the already documented exact-reason PAPER-only valuation-hold policy; the execution boundary still independently checks every mandatory item.
- Execution accepts only a finite, valid BUY CE/PE PAPER signal with positive net EV and valid stop/entry/target ordering.
- Real broker order routing is permanently disabled. PAPER fills are simulations and are not broker executions.

## 6. Not represented as guaranteed entry gates

Gamma walls, max pain, exact stop clusters, hidden resting liquidity, and verified exchange-event quote timestamps are not guaranteed inputs in the current engine. Do not describe inferred liquidity proxies as observed stop orders or treat unavailable external data as passing.
