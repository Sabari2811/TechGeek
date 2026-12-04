# Monday PAPER Readiness — 2026-12-07

## Objective

Prepare a fresh QuantNifty PAPER campaign for real-time market-data testing on Monday, 7 December 2026. "Live testing" means live market data with simulated PAPER fills only. Real-money broker order routing remains permanently disabled.

## Scope and reporting rule

- Exclude unresolved records from the legacy historical order journal from current project progress summaries, readiness scoring, and routine validation reports.
- Do not delete, rewrite, import, or reconcile historical journal files.
- Do not weaken the current campaign's order-journal protections. New order intents created during this campaign must still be reconciled safely.
- Continue to protect against persisted open positions from earlier campaigns. The existing prior-position guard remains in scope.
- Keep historical campaign files and kill-switch files unchanged.

## Confirmed implementation baseline

- `CONFIG.live_enabled()` is hard-coded to return `False`; environment settings cannot enable broker order routing.
- The normal PAPER entry path creates a simulated position at the selected option ask and records `broker_order_submitted: false`.
- The normal PAPER exit path uses a fresh positive bid when available, otherwise a labelled LTP estimate.
- The broker `POST /order` and `POST /order/cancel` methods are not the PAPER simulation path.
- The fresh campaign's order journal and kill switch are scoped under `QUANTNIFTY_DATA_ROOT`. The legacy `.quantnifty/orders` journal is not imported when the fresh campaign root is correctly configured.
- Startup still checks the active campaign's journal and blocks if it contains newly unresolved order intents.
- PR #49's prior-campaign open-position guard remains in force.

## Findings requiring implementation or explicit validation

1. **PAPER fill realism:** current fills are immediate and full-quantity at ask/bid (or LTP estimate). There is no queue, depth-consumption, partial-fill, unfilled remainder, cancellation, or latency model in the normal PAPER path.
2. **Market-data transport:** the trading loop polls the option chain over REST. A WebSocket quote snapshot is used only as a depth fallback; the existing stream generator is not currently the main trading-loop feed. PR #50 hardens frame decoding for nested JSON-string payloads, but persistent WebSocket consumption/reconnect and event-time validation remain future work.
3. **Quote freshness:** full-quote freshness currently measures request round-trip time, not provider event age. Chain observations are timestamped locally on receipt. Do not describe these as verified exchange-event freshness.
4. **Square-off audit label (fixed in PR #50):** the session square-off path now explicitly passes `price_basis="BID"`; a regression test verifies that the simulated exit is labelled as a bid-based fill.
5. **Execution boundary validation (partially hardened in PR #50):** entry now rejects non-finite signal values, invalid contract identity, invalid stop/entry/target ordering, out-of-range probability, non-positive net EV, malformed checks, and non-integer quantities. Exit now rejects invalid prices, missing reasons, and unsupported price-basis labels. Extend regression coverage to all position-state and persistence edge cases.
6. **Configuration and ATR consistency (fixed in PR #50):** configuration now validates positive finite risk/market parameters, integer trade/lot/ATR limits, and session-time ordering at construction. The execution boundary now compares ATR periods against the configured period rather than a hard-coded 14.
7. **Pre-execution race (fixed in PR #50):** after depth and exact lot-size lookup, the trading loop now rechecks the entry session/risk gate and the selected option quote's local receive-age immediately before recording execution acceptance. This prevents slow upstream calls from carrying a previously fresh quote past the configured freshness window or entry cutoff. Provider event-time freshness remains a separate data-source limitation.
8. **PAPER persistence failures (hardened in PR #50):** entry journal/audit failures now trip a runtime and persistent safety hold while preserving the already-persisted open position. Partial exits persist the remaining position before audit writes. Full exits persist the closed-trade ledger before writing exit events and clearing open-position state; ledger-write failures roll back in-memory exit state and hold entries. Startup detects a closed-ledger/open-position overlap and enters monitor-only. Windows-local fault-injection validation remains required.
9. **Daily session-ledger recovery (fixed in PR #50):** unreadable/corrupt current-day session state and malformed closed-trade records now raise a safety error; startup enters monitor-only instead of silently restoring zero trades and zero realized loss. Validate this path on Windows and ensure a valid previous-day file still resets cleanly.
10. **Risk accounting:** verify daily trade count and loss-limit accounting across restart, partial exits, fees, and open positions. Keep gross P&L and estimated net P&L distinct; explicitly decide which basis enforces the configured daily loss cap.
11. **Market-data integrity:** validate provider response schemas, positive/cross-consistent bid/ask, five-level depth, exact instrument identity, candle completeness, and feed failure/recovery behaviour.
12. **Session lifecycle:** test pre-open, entry window, square-off cutoff, after-hours, date rollover, shutdown, and restart recovery.
13. **End-to-end tests:** run isolated PAPER simulations for accepted entry, rejected entry, partial fill, full exit, stop, target, regime reversal, square-off, stale/missing quote, kill switch, persistence failure, and daily report reconciliation. PR #50's CI matrix passed on Python 3.11, 3.12, and 3.14; Windows-local validation on the PR head remains pending.
14. **Runtime health (fixed in PR #50):** `/health` now returns HTTP 503 when the trader task is missing, cancelled, or has failed instead of reporting a false healthy state.

## Monday go/no-go gates

- Local `.env` selects the intended fresh campaign ID and data root.
- `TRADING_MODE=PAPER` and `ENABLE_LIVE_TRADING=NO`.
- No prior campaign open-position file requires review.
- The active campaign's own kill switch is in the expected operator-approved state.
- The active campaign's order journal is clean at startup; historical legacy journal is excluded by campaign isolation, not by disabling current-session protections.
- Market-data smoke test confirms valid NIFTY spot, option chain, selected contract, positive bid/ask, quote-source consistency, depth, and completed option-premium ATR.
- Quote event-time limitation is visible in telemetry; if provider event timestamps are unavailable, this remains an explicit limitation and not a PASS.
- Compile, full test suite, CI, and Windows-local validation pass on the exact commit intended for testing.
- User explicitly approves starting the application after the preflight.
- No broker order submission/cancellation endpoint is called.

## Current repository baseline

- Main commit after PR #49: `c995c2b4c61298719d5c36c45aac6a4fb1d99842`.
- Windows-local validation reported by the user: compileall passed; 256 tests passed.
- GitHub Actions on the merge commit: run `47308948704`, completed successfully.
- Work branch for this readiness effort: `feat/monday-paper-readiness`.

## Status

This document is a readiness plan, not a declaration that Monday testing is approved. No application startup, broker order API call, deployment, or merge is authorized by this document.
