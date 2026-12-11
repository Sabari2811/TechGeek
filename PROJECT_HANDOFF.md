## INDstocks empty-index response follow-up — 2026-12-11

- User's latest Windows run confirms compile success and **310 passed in 7.25s** on the checked-out code before the provider-error follow-up changes.
- Runtime PAPER output confirms both historical calls return HTTP 200 and `success=True`, but `data` contains no instrument keys; both `NSE_40000001` keys are absent and no candles are parsed. The 5m/15m regime gate correctly rejects the signal and no order is submitted.
- The provider response includes a top-level `errors` field, but the previous diagnostics did not render it. Added a bounded, defensive, secret-masked provider-error summary to both interval diagnostics and a regression test.
- The INDstocks docs state that instruments with no candles in the requested window, or unrecognized instruments, are omitted from `data`; the `errors` field is therefore the next evidence needed to distinguish those cases. Do not assume the index token is invalid before reading the returned provider error.
- The private research repository 404 is a separate optional upload failure and does not explain the empty historical candle response.
- Latest provider-error instrumentation commits must be compiled and tested locally before further runtime validation. PAPER-only and fail-closed regime controls remain unchanged; no trading state was changed.

## NIFTY historical feed request investigation — 2026-12-11
- Latest implementation head after adding provider error-code and per-row rejection counters: `f2e8a6b639df3d467ca536af24179070b92eaf80`. The full suite and compile checks have not yet been rerun on this exact head; previous user-confirmed 309-test result predates these changes.

- Checked the official INDstocks Historical Data and Instruments documentation. The documented live-instrument request is `GET /market/historical/{interval}` with `scrip-codes=NSE_40000001`, `start_time`/`end_time` in epoch milliseconds, and a response keyed by `NSE_40000001`; candle `ts` values are epoch seconds. The documented index master identifies NIFTY 50 as security ID `40000001`.
- The existing application request already used the correct code prefix, interval labels, and timestamp units. Therefore no speculative ID or timestamp conversion was introduced.
- Updated the PAPER diagnostic path to request the provider's full supported seven-day window for 5m and 15m, while the parser continues to admit only completed candles from the current IST session. This lets the next run distinguish an absent/unsupported instrument key from a valid instrument with no current-session bars.
- Added safe request metadata (endpoint, interval, scrip code, request window, HTTP status) and provider response keys/message to feed diagnostics. No auth header, access token, or raw market payload is logged.
- Added a regression test for the documented request contract and metadata.
- This is diagnostic instrumentation, not confirmation that INDstocks is returning valid candles. The next PAPER session must show whether the response contains the expected key and historical rows. Do not weaken the six 5m / three 15m regime minimums, synthesize candles, or bypass the regime gate.
- PAPER-only behavior unchanged; no order, journal, position, campaign, or kill-switch state was modified. Real-money routing remains disabled.

## NIFTY historical candle feed diagnostics — validation update 2026-12-11

- User checked out `fix/nifty-candle-feed-diagnostics` on Windows and confirmed `python -m compileall -q app backtest tests` completed cleanly.
- User confirmed the full test suite: **309 passed in 11.51s**, zero failures.
- This is local validation of the diagnostic branch. It does not establish that the provider returns valid NIFTY 5-minute and 15-minute candle payloads or that a PAPER market-session run is ready.
- PR #52 remains draft and unmerged. Its base is PR #51's feature branch; the current GitHub Actions workflow only triggers pull requests targeting `main`, so CI has not automatically run for this stacked PR.
- Next runtime validation should be a controlled PAPER-only market-session observation: verify 5m and 15m raw rows, expected NSE instrument key, sample field names, timestamp unit, completed-bar counts, and the resulting regime. Do not loosen the classifier or synthesize candles if the feed remains unavailable.
- The optional private research upload 404 is separate from market-data and order evaluation. Correct `GH_RESEARCH_REPOSITORY` only if uploads are wanted; otherwise disable the optional sync variables.
- PAPER-only invariant unchanged; real broker routing remains disabled. No orders, journals, positions, campaign files, or kill-switch state were modified during this validation.

## NIFTY historical candle feed diagnostics — 2026-12-10

- Investigated the PAPER startup log: NIFTY spot LTP updates were arriving, but the independent historical 5-minute and 15-minute regime feeds parsed to zero completed candles. The classifier correctly failed closed and submitted no order.
- Expanded `_candle_feed_diagnostics` to distinguish unsuccessful/malformed provider envelopes, absent instrument keys, empty candle arrays, invalid timestamps, epoch-millisecond versus epoch-second timestamp mismatch, wrong-session/date rows, off-interval rows, and incomplete bars. It records raw versus parser-accepted completed-bar counts and safe sample metadata; it does not log tokens or full market payloads.
- Updated the rejection renderer to wrap actual and required diagnostic text instead of truncating it mid-word.
- The reported private research upload HTTP 404 is separate from the trading data path: research upload is best-effort and exceptions are caught without changing risk, kill-switch, or execution state. The local `GH_RESEARCH_REPOSITORY` must point to an existing private repository, or both research-sync environment variables should be unset to disable the optional upload.
- No feed data was fabricated, no gate was weakened, no order was submitted, and no journal, position, campaign, or kill-switch state was changed.
- Next validation: run compile and full pytest locally, then start PAPER mode only during the next NSE session and share the now-untruncated feed diagnostics. Do not merge or enable live routing until the provider envelope and parser counts identify a valid fix.

# QuantNifty Project Handoff

## Terminal rejection diagnostics — 2026-12-10

- Updated app/terminal.py to keep the live screen compact: no full checklist dump on every polling cycle; active and closed views show a single gate summary.
- A no-signal scan shows evaluated/ready/rejected counts, the most frequent blocking reason, and one representative rejected candidate with its measured value and required threshold.
- Selected-candidate rejection paths show concise actual-versus-required details for regime direction, quote age, spread, option ATR, five-level microstructure, quote consistency, lot size, position sizing, remaining daily risk, and final preflight.
- Added tests/test_terminal_rejections.py for concise scan output, measured rejection details, and failed-gate-only summaries.
- Validation confirmed by the user on the current terminal-output branch: `python -m compileall -q app backtest tests` completed cleanly and `python -m pytest -q` reported **303 passed in 9.98s** (0 failures).
- PAPER-only execution and disabled live-broker-routing invariants are unchanged. No journal, position, kill-switch, or trading thresholds were modified.


## Active project status — 2026-12-04

- **Current objective:** prepare a fresh real-time-market-data PAPER campaign for Monday, 2026-12-07. This is simulated trading only; real-money broker order routing remains permanently disabled.
- **Historical journal reporting rule:** unresolved entries in the legacy historical order journal are excluded from current project progress summaries, readiness scoring, and routine validation checklists. Historical files remain untouched and are not imported into the fresh campaign. The active campaign's own newly generated order journal remains subject to the existing fail-closed reconciliation safeguards.
- **Current baseline:** PR #49 merged to `main` at `c995c2b4c61298719d5c36c45aac6a4fb1d99842`; the user reported Windows compile success and **256 passing tests**. GitHub Actions run `47308948704` passed on the merge commit.
- **Readiness work:** branch `feat/monday-paper-readiness`; see `docs/MONDAY_PAPER_READINESS.md` for the scope, confirmed code findings, and Monday go/no-go gates.
- **Do not start the application** until the active campaign configuration, prior-position guard, active-campaign kill switch, market-data integrity, and exact-commit validations have been reviewed and the user explicitly approves startup.
- **Never call broker order submission or cancellation endpoints.** Do not weaken the five-level microstructure gate, mathematical checklist, risk controls, or new-session reconciliation protections to make the Monday target.


## Scope and safety
- Repository: `Sabari2811/TechGeek`
- Working branch: `fix/execution-safety-audit`
- Strategy rules and the five-level live microstructure requirement must not be weakened without evidence.
- Real-money order routing must remain disabled during development and validation.
- Do not modify `data/instruments/fno.csv`.
- No live market connection or API token is required for unit tests.

## Current work
### Execution reconciliation and partial fills
- Updated `app/execution.py` to correlate order-book records by broker order ID only, validate quantities, avoid treating a cancellation request as proof of terminal state, and re-check the order book after cancellation.
- Entry is blocked if an in-memory position already exists.
- Confirmed partial entry fills are represented using the actual traded quantity returned by the reconciled terminal order.
- Exit fills are accumulated. If an exit fills only part of the position, the remaining quantity stays open and the trade is not added to the closed-trade ledger yet.
- Updated `app/models.py` to track initial quantity and cumulative exit fills/proceeds, calculate aggregate realised P&L, and record weighted-average exit price for a fully closed position.
- Updated `app/trader.py` to handle a partial exit without treating it as a completed trade or training the learner on a partial result.
- Added `calculate_stop_target` in `app/risk.py`; the stop and target are now derived from the executable entry ask, keeping position sizing and reward/risk calculations on the same price basis. Invalid/non-finite inputs are rejected.
- Added `tests/test_risk_levels.py` to cover stop/target calculation and invalid inputs.
- Added `tests/test_execution_partial_fills.py` for partial-exit accounting and duplicate-entry rejection. Tests use simulated broker responses and do not place orders.
- Hardened `app/microstructure.py`: zero/negative-size levels no longer count as liquidity, and locked/crossed best bid/ask snapshots are rejected. The five-level live requirement remains unchanged; regression tests were added.
- Added `app/kill_switch.py`, a persistent fail-closed entry kill switch. The missing file means OFF; corrupt/unreadable state means ON. `ExecutionEngine.enter` enforces it before any broker call, the terminal monitor displays status, and unresolved order state trips it. Operator controls: `python -m app.kill_switch --on --reason "reason"`, `python -m app.kill_switch --off --reason "reviewed"`, or `python -m app.kill_switch --status`.
- Added separate `.quantnifty/audit/YYYY-MM-DD.jsonl` capture for signal rejections, microstructure payloads/gate outcomes, and confirmed entry/exit fills. It is separate from chain replay files so chain loaders do not confuse audit events for market snapshots. Added tests for JSON-safe audit capture.
- Fixed replay blocking attribution: EV blocks are now counted only when a candidate actually reached the minimum-EV gate; other no-candidate outcomes are tracked separately. Added regression tests.

## Validation status
- Branch head must be checked before further edits; current recent commit is `57a175e7817fc21e88ef2dbc4a57912d87b50142` before any subsequent documentation updates.
- GitHub Actions run 39652726221 passed for commit `52f00b51297403628a092d5cd09b049607f8a055` on Python 3.11, 3.12, and 3.14, including kill-switch and audit tests.
- Replay attribution changes and their tests were added afterward; latest CI must be confirmed for the current head before merge.
- Automated tests have not been executed in the user's Windows-local runtime.
- Automated tests have **not been executed in the user's Windows-local runtime** in this work session.
- No deployment or production validation has been performed.
- No API token was requested or used.
- These changes must not be described as production-ready until automated tests and review are complete.

## Known remaining risks / pending items
1. **Unresolved order state:** a broker order with no returned ID or an unconfirmed terminal state trips the persistent entry kill switch. This prevents new entries but does not itself discover or flatten an unknown broker-side position. Manual broker reconciliation is still mandatory; durable order journal/recovery is still required before live routing.
2. **Stale square-off quotes:** stop/target monitoring blocks price-triggered exits when the dedicated live quote call fails, but session square-off still has fallback paths using chain bid/current price. Define and test a fail-safe square-off workflow without pretending stale prices are executable.
3. **Market-data timestamps:** provider/source timestamps are not yet validated end-to-end. Local receive time must not be mistaken for provider event time.
4. **Contract lot-size matching:** the endpoint is queried with expiry/strike/type filters, but returned rows are not yet independently matched against exact contract identity/security ID. Provider schema needs fixture/response confirmation.
5. **Replay correctness:** `backtest/replay.py` is signal-level, not a full execution simulation. It does not model realistic bid/ask fills, partial fills, stop/target/session exits, fees/slippage, or exact counterfactual trade outcomes. Audit events now capture more evidence but do not replace depth history or full replay.
6. **Learning / walk-forward validation:** verify outcome idempotency and use chronological out-of-sample evaluation with no look-ahead leakage.
7. **Operational health:** health endpoint still reports process availability only; market-feed freshness and trader-task health need separate indicators.
8. **Execution durability:** position and order state are still in memory; restart recovery for open broker positions is intentionally not guessed. A durable order journal/reconciliation procedure remains required.
9. **Final validation:** rerun latest CI, review full PR diff, and run the suite in the user's Windows environment if needed. No deployment or production validation has been performed.

## Required next workflow
1. Inspect current branch head and diff.
2. Verify CI for the latest branch head, not only the earlier commit.
3. Add regression coverage for unresolved broker states, partial entry fills, and recovery; kill switch now trips on key unknown-order paths.
4. Add exact contract identity checks and provider timestamp/freshness validation once the response schema is confirmed.
5. Build deterministic replay with explicit fill/slippage/fee assumptions and counterfactual candidate attribution; do not present chain-only replay as execution P&L.
6. Improve operational health reporting and learning idempotency/walk-forward validation.
7. Run full CI and review the complete diff before merging.
8. Keep live order routing disabled throughout.


## CI failure analysis and correction — 2026-10-21

- PR #3 initially failed in `Compile Python sources`; the exact error was `app/execution.py:121`, an unterminated f-string in the terminal no-fill reconciliation branch.
- Fixed the syntax error in commit `cc3065123e39938598d7ceb5c2b1cdeb160f168a`.
- Review identified a more important journal policy edge: a filled order must not be considered reconciled merely because its order is terminal. Updated `unresolved_orders` so filled/partially filled order events remain unresolved until an explicit operator `reconciled` event is recorded. Added `mark_reconciled` with a mandatory reason and tests.
- Added fail-closed handling when broker order-book lookup fails during reconciliation: it records the error, trips the entry kill switch, and raises instead of assuming the order state.
- Added offline regression tests for filled-order reconciliation and broker order-book outage.
- Latest commits: `71e843d7639c113069024ad14804a20f72766314` (explicit reconciliation), `b10698a7b6c729d8192ed3f6b857f18e238396dc` (tests), `7440fa8b2e0f09f456058681306bb95dcb52aff9` (order-book failures), `d3cdca4f27fa973c21037480c46ca5db0409c6f0` (failure regression test).
- Validation: GitHub Actions run 39657557383 passed compile and the full test suite on Python 3.11, 3.12, and 3.14 for head `71544bb1c9264c3f7aa727e63072a568ec3e3256`. No local test suite has been run from the user's Windows environment. PR #3 was merged into main; follow-up recovery limitations are tracked below.


## Execution replay instrumentation — 2026-10-22

- Branch: `fix/execution-replay`, based on current `main`.
- `app/trader.py` now writes `signal_accepted_for_execution` audit events with contract identity, entry/stop/target, size, EV, and explicit microstructure confirmation/depth-level count after all existing entry gates pass and before execution is attempted.
- While a position is open and a dedicated live quote succeeds, the trader records a `position_quote` audit event containing LTP, bid/ask, stop/target, quantity, source, and position open time. Failed/stale quote events are not falsely written as fresh quote observations.
- Added `backtest/execution_replay.py`: groups recorded position quotes by security ID/open time, detects the first observed LTP stop/target threshold, estimates exit gross P&L using the captured bid, and marks positions without a trigger as open-at-end mark-to-market. CLI writes JSON under `.quantnifty/reports/`.
- Important: this is explicitly **diagnostic estimate only**, not broker-fill reconstruction or validated strategy backtest. It cannot reconstruct partial fills, depth, fees, slippage, queue priority, order latency, or broker-confirmed exits. P&L estimates are not realized P&L.
- Added `tests/test_execution_replay.py` for stop detection, open-at-end mark-to-market labelling, malformed inputs, and report disclaimer.
- Existing raw option-chain history remains insufficient to retroactively reproduce live five-level depth confirmation; no historical trades should be classified as strategy-valid unless matching depth/audit evidence exists.
- No live token, market API, or order submission used. Live routing remains disabled. `data/instruments/fno.csv` and the five-level gate are unchanged.
- CI pending for this branch head. Do not merge before all Python matrix jobs pass and the replay limitations are reviewed.


## Confirmed-fill reconciliation follow-up — 2026-10-22

- Follow-up branch: `fix/confirmed-fill-reconciliation`, based on merged main commit `c205c82c64ab289948bfe64c1032abfc777e269f`.
- Added stable position identity (`position_opened_at`) and stop/target metadata to `entry_filled` and `exit_fill` audit events.
- Added `reconcile_recorded_fills()` to the diagnostic replay. It uses recorded entry/exit fill prices and quantities rather than treating a quote-trigger as proof of an exit. Partial exits remain unresolved; gross P&L is computed only for the quantity with a recorded exit fill.
- Distinguishes paper-mode simulated fills from recorded live fill events. Even LIVE event reconciliation does not query the broker and must be compared with broker order book/positions before accounting or restart recovery is considered complete.
- Added tests for partial live exit, complete multi-fill live exit, and paper-mode classification.
- This work does not recover positions from a restart, query broker truth, or change the microstructure gate. No live connection/order used; live routing remains disabled; `data/instruments/fno.csv` remains unchanged.
- PR #6 merged to main as commit `594ea1f6d13fa51ddcacd6ab36565936638145aa`; all Python 3.11/3.12/3.14 matrix jobs passed on the final PR head and post-merge main CI run `39662361715` passed.


### PR #6 CI issue and fix — 2026-10-22

- First PR #6 CI run failed with 3 failures in `tests/test_execution_replay.py`; 91 tests passed. The added fixtures joined JSON objects with the literal characters `\\n` rather than actual newline separators, so the JSONL loader correctly ignored the combined invalid line.
- Fixed all three fixture writers to join with actual newline characters in commit `458b1d70853ad36f375487330efa56c958419d11`.
- The corrected final PR head passed all three Python 3.11/3.12/3.14 CI jobs in run `39662099853`; the post-merge main workflow is tracked separately.


## Market-data integrity ported to current main — 2026-10-22

- Original PR #4 could not merge because its handoff changes conflicted with later main updates. A clean port branch `fix/market-data-integrity-v2` was created from current main and the code/tests/workflow changes were reapplied without overwriting current execution-replay changes in `app/trader.py`.
- Includes fail-closed quote validation, exact contract identity and lot-size checks, stale-price square-off guard, regression tests, and CI action/runner maintenance.
- Provider event-time schema is still unverified; receive time is not provider event freshness. No live API/token/orders used. Five-level gate and `data/instruments/fno.csv` unchanged.
- PR #7 merged to main as commit `986881bb1a94d9eb24e622088c229590b630ccac` after its Python 3.11/3.12/3.14 CI run `39662819234` passed. Post-merge main CI run `39663019084` was queued when this handoff update began; verify it before claiming final green status.


## Current repository state — 2026-10-22

- PR #7 is merged to `main`; it ports the market-data integrity, exact contract matching, quote sanity, and stale-price square-off guard changes onto the latest base.
- PR #4 is closed as superseded by PR #7 to avoid keeping a conflicting duplicate open.
- Live routing remains disabled. The provider's event-time schema is not verified, so the recorded quote receive time is not proof of market-event freshness.
- Important remaining safety limitation: startup deliberately blocks on unresolved order journal entries, but open broker positions are not automatically reconstructed or flattened. No broker positions endpoint has been verified in this repo; do not invent one. Next work should add a read-only reconciliation report only against documented/verified broker responses, and keep manual position confirmation required.


## Read-only broker order reconciliation report — 2026-10-22

- Added `read_only_broker_order_reconciliation()` to compare unresolved local journal order IDs with a caller-supplied broker order-book snapshot from the existing client method.
- Report is strictly read-only: no submit/cancel calls, no journal auto-reconciliation, and no kill-switch clearing. Missing/ambiguous order IDs and corrupt/unreadable journals fail closed for manual review.
- An order-book match is not proof the account is flat. Broker positions are not queried because a verified provider positions endpoint/schema is not established in this repository. Manual position confirmation remains mandatory.
- Added tests for partial-fill matching, missing/ambiguous order IDs, corrupt journal, and input validation. PR #8 merged to main as `cb9c3dd9383ff1153950b1c74187812d46d3e031` after all Python 3.11/3.12/3.14 jobs passed in run `39663185063`.
- No live token/API connection/orders used; live routing remains disabled; the five-level microstructure gate and `data/instruments/fno.csv` are unchanged.


## Latest verification — 2026-10-22

- PR #8 merged to main after Python 3.11, 3.12 and 3.14 CI passed: run `39663185063`.
- Read-only order-book reconciliation reports local journal/order-book matches but intentionally does not reconcile the account's position inventory or clear the kill switch.
- The latest merged code still needs post-merge CI validation; check the newest main run before further merge actions.
- Remaining work is not safe to call complete: provider event timestamp schema and account positions API schema are unverified. Do not invent either endpoint or enable live routing. Restart recovery must remain fail-closed until verified broker order AND position reconciliation is available.


## Operator CLI for read-only broker order report — 2026-10-22

- Added `python -m app.order_journal --report-broker-order-book` to fetch the existing documented order-book endpoint and print the read-only reconciliation report.
- This command performs only an HTTP GET through the existing `order_book()` client method. It does not submit/cancel orders, mutate the journal, or clear the kill switch. It requires the user's local `INDSTOCKS_ACCESS_TOKEN`; no token was requested or used during implementation.
- `--reconcile` now requires an explicit non-empty `--reason` and its help text reminds the operator to verify both orders and positions. This manual action remains separate from the report.
- Broker position inventory remains unverified because the provider position endpoint/schema is not confirmed in this repository. The report explicitly says positions were not checked.
- CI pending for branch `feat/read-only-order-reconciliation-cli`. Live routing remains disabled; five-level gate and `data/instruments/fno.csv` unchanged.


## Read-only broker position reconciliation — 2026-10-22

- Verified the INDstocks documented `GET /portfolio/positions?segment=derivative&product=intraday` endpoint and response fields `security_id`, `net_qty`, `symbol`, `segment`, `product`, `drv_instrument`, `drv_expiry_date`, `drv_option_type`, and `drv_strike_price`. Reference: https://api-docs.indstocks.com/portfolio_funds/
- Added `IndstocksClient.intraday_derivative_positions()` with strict success-envelope, list, required-field, and finite-net-quantity validation.
- Extended the report CLI to fetch both the order book and derivative intraday position snapshot. Non-zero positions are listed as requiring operator review; malformed snapshots block the report. The report is explicitly scoped to derivative intraday positions and is a point-in-time snapshot.
- The CLI remains read-only. It does not submit/cancel orders, mutate journal state, or clear the kill switch. A zero-position snapshot alone is not proof against stale responses, subsequent fills, or positions in other segments/products.
- Added regression tests for the endpoint schema, query parameters, non-zero position flags, clean scoped snapshots, and invalid quantities. PR #10 merged as `a448c974f4a165410b113b20eded28049ba44977`; all Python 3.11/3.12/3.14 jobs passed on the PR head in run `39663789162`.
- No live token was used. Five-level gate and `data/instruments/fno.csv` unchanged.


## Startup read-only reconciliation visibility — 2026-10-22

- When the local order journal has unresolved entries and an access token is configured, startup now attempts the same read-only order-book + derivative-intraday-position report before exiting in a safety hold.
- The startup path prints the report and summary only; it never submits/cancels orders, auto-reconciles journal entries, clears the kill switch, or resumes trading. If either snapshot fails, startup remains blocked and says manual reconciliation is required.
- If no access token is configured, startup still blocks and reports that the broker snapshot was not attempted.
- Added tests for both-snapshot retrieval and fail-closed propagation of a positions endpoint failure.
- PR #10 merged as `a448c974f4a165410b113b20eded28049ba44977`; all Python 3.11/3.12/3.14 jobs passed on its PR head, and post-merge main CI run `39663868581` passed.
- Live routing remains disabled. The report only covers derivative intraday positions; this is not a guarantee about all products/segments or future account state. Five-level gate and `data/instruments/fno.csv` unchanged.


## Startup reconciliation follow-up — 2026-10-22

- PR #11 merged to main as `cf58ba58c06029c50348d8bb733b6f546f02310c` after Python 3.11/3.12/3.14 CI passed on the final PR head in run `39663987345`.
- When unresolved journal entries exist and a local token is configured, startup now attempts the read-only order-book + derivative intraday-position report, prints it, and still exits in a safety hold. If any snapshot fails, it stays blocked. No token means no snapshot attempt and still blocks.
- No automatic journal reconciliation, kill-switch clearing, order submit/cancel, or trading resumption. The report only covers DERIVATIVE/INTRADAY and is a point-in-time view.
- Next work: improve quote-event timestamp validation against documented fields and harden order/trade fill reconciliation. Do not enable live routing. Five-level gate and `data/instruments/fno.csv` remain unchanged.


## Quote response latency guard — 2026-10-22

- Official INDstocks full-quote documentation shows `live_price` and market depth but does not document a provider event timestamp for REST full quotes: https://api-docs.indstocks.com/MarketQuote/
- Added measured request/response latency to `live_quote()`; responses taking longer than `CONFIG.stale_seconds` are rejected after retry rather than treated as fresh.
- Position monitoring records latency and `freshness_basis=request_round_trip_time_only`. This is a transport-latency guard, not proof of exchange-event age; do not describe it as provider timestamp validation.
- Added tests for latency metadata and stale-threshold rejection. PR #13 merged as `bc183d4909a5fc3548270ee10ac72a760b95e412`; all Python 3.11/3.12/3.14 jobs passed on its exact head in run `39664281748`.
- No live token used. Live routing remains disabled; five-level gate and `data/instruments/fno.csv` unchanged.


## Latest merged quote-latency guard — 2026-10-22

- PR #13 merged to main as `bc183d4909a5fc3548270ee10ac72a760b95e412`; its final-head Python 3.11/3.12/3.14 matrix passed (run `39664281748`). Draft duplicate PR #12 is closed as superseded.
- Latest quote guard rejects slow REST full-quote responses based on round-trip latency only. Official provider docs do not specify an event timestamp for this REST response; provider event-time freshness remains unresolved.
- Continue only with documented provider endpoints, offline tests and read-only reconciliation. No live token used. Live order routing remains disabled; five-level microstructure gate and `data/instruments/fno.csv` unchanged.


## Read-only per-order fill reconciliation — 2026-10-22

- Official INDstocks order docs specify `GET /order/trades` with JSON body `order_id` and `segment`, returning individual `quantity`, `price`, and `trade_date` fields: https://api-docs.indstocks.com/normal_orders/
- Added strict `IndstocksClient.order_trades()` validation for response envelope, fill list, positive integer quantities, and finite positive prices.
- Extended the read-only report to retrieve fill details for unresolved journaled order IDs, compute total fill quantity and weighted average price, and compare fill quantity against the order-book traded quantity. Mismatches require review; this does not auto-resolve journal state or prove position flatness.
- Added tests for GET body shape, fill schema, multi-fill totals, and mismatch detection. PR #15 merged as `30e630a7c2a3b02d967f7fd75b31af47a47aa103`; all Python 3.11/3.12/3.14 jobs passed on its exact head in run `39664690399`.
- No live token used. Live routing remains disabled; five-level gate and `data/instruments/fno.csv` unchanged.


## Latest fill-reconciliation update — 2026-10-22

- PR #15 merged to main as `30e630a7c2a3b02d967f7fd75b31af47a47aa103` after all Python 3.11/3.12/3.14 jobs passed on its final head (run `39664690399`). Draft duplicate PR #14 is closed as superseded.
- Read-only reconciliation now checks order-book status, documented derivative-intraday position snapshot, and per-order trade fills for unresolved journaled order IDs. It compares fill quantity against the order book and flags mismatches for manual review.
- It still does not auto-clear the kill switch or mark journal records reconciled. Startup stays blocked until operator verification. The position snapshot only covers DERIVATIVE/INTRADAY; review all relevant segments/products and current broker state before manually clearing.
- Live routing remains disabled. No live token or broker account was used during development. Five-level gate and `data/instruments/fno.csv` unchanged.


## Local startup reconciliation fix — 2026-10-22

- Fixed `order_trades()` to use `httpx.AsyncClient.request("GET", ...)` with the documented JSON body; `AsyncClient.get()` rejects the `json` argument and caused a TypeError during startup reconciliation.
- Added a regression assertion that the fill endpoint is invoked using GET while preserving its JSON payload and fill-schema validation.
- Startup remains fail-closed: this fix does not clear the kill switch or reconcile orders automatically. Verify broker orders, fills, and positions before operator reconciliation.


## Per-order fill lookup failure handling — 2026-10-22

- Read-only broker reconciliation now continues to report the order book and derivative intraday positions if an individual per-order fill lookup fails.
- Failed fill lookups are listed under `trade_fetch_errors`, `reconciliation_complete` is false, and `manual_review_required` is true. This is diagnostic only and never clears unresolved journal records or the kill switch.


## One-lot sizing cap — 2026-11-02

- Added `MAX_LOTS_PER_TRADE` with a default of `1`. QuantNifty now rounds the risk-approved quantity down to a valid contract lot and caps it at one lot by default.
- If the risk budget cannot support a full lot, the candidate is skipped; the cap never forces a larger risk size. Contract lot-size lookup, five-level microstructure confirmation, daily limits, duplicate protection, kill switch, and reconciliation are unchanged.
- No live order routing was enabled. No local app restart or runtime validation was performed by the repository change itself; verify CI and restart locally in PAPER mode after reviewing broker state.

## Startup monitor-only safety hold — 2026-11-25

- PR #28 adds a persistent monitor-only loop when startup detects unresolved order-journal entries.
- The app keeps polling read-only market data at `CONFIG.poll_seconds` during market hours, evaluates the mathematical strategy, and displays candidate details without calling `ExecutionEngine.enter`.
- Outside market hours, the monitor-only terminal refreshes at the configured polling interval rather than exiting or waiting 30 seconds.
- The terminal displays `MONITOR ONLY — ORDER EXECUTION DISABLED` and the startup safety-hold reason on each refresh.
- The startup broker reconciliation remains read-only and runs once. No order submit/cancel/modify, journal reconciliation, position mutation, or kill-switch clearing is performed by monitor-only mode.
- Candidates found in this mode are audited as `signal_accepted_for_monitoring`, not `signal_accepted_for_execution`.
- Added `tests/test_terminal_safety_hold.py` to verify the persistent safety banner.
- GitHub Actions run 45610128536 passed on Python 3.11, 3.12, and 3.14 for head `99ec5018a39b49669fa86192f35fc4ef5b79581c`.
- PR #28 is open and ready for review; it has not been merged. Local Windows runtime validation is still required.
- Keep the kill switch ON until the 10 unresolved journal records are independently verified and manually reconciled. PAPER-only; live routing remains disabled.

---

## 2026-11-25 — Position recovery and quote-integrity milestones

**Current main code commit before this handoff update:** `b99739b66a6c271e071b80fe94fb7dbf4ea40738`

### Merged milestones

- **PR #29:** Added `PROJECT_HANDOFF_CONTINUATION_2026-11-25.md` and replaced the JWT-shaped value in `.env.example` with a harmless placeholder. The old credential remains in Git history; account owner must rotate/revoke it.
- **PR #30:** Added separate PAPER open-position persistence at `.quantnifty/open_position.json`, IST date and data-integrity validation, restoration with stale quote state, persistence after entry/partial exit, cleanup after full close, and startup monitor-only safety holds for persistence failures.
- **PR #31:** Added local option-chain receive timestamps, stale quote rejection, complete option-window replacement, exact security-ID contract checks for lot size, five-level chain/depth quote consistency, ask-based EV, structured candidate-evaluation audit records, per-fill gross P&L fields, and token redaction.

### Safety preserved

- PAPER-only development; real-money routing remains disabled.
- PR #28 startup monitor-only mode remains intact.
- Daily remaining-loss budget check remains in the candidate path.
- Five-level microstructure confirmation remains mandatory.
- Persistent kill switch and order journal remain fail-closed.
- The one-lot default remains unchanged.
- `.env.example` contains only a placeholder, not the old token.

### PR status

- PR #30 merged; PR #24 closed as superseded.
- PR #31 merged; PR #23 closed as superseded.
- PR #25 closed as superseded by the separate-file design in #30.
- No open PRs were present at the time of this update.

### CI

- PR #30 final head: Python 3.11, 3.12 and 3.14 passed (run 45617884487).
- PR #31 final head: Python 3.11, 3.12 and 3.14 passed (run 45618417820).
- Main post-merge run for code commit `b99739b66a6c271e071b80fe94fb7dbf4ea40738`: run 45618535657; check its final status before further code changes.

### Remaining work

1. Windows-local PAPER restart validation with isolated test state.
2. Inspect actual local open-position state, kill switch, order journal and broker evidence before any manual reconciliation.
3. Investigate the 2026-11-02 22750 CE trade/exit discrepancy using local raw data, audit, journal and broker evidence.
4. Verify provider exchange-event timestamp semantics; current option freshness is based on local receive time, and REST quote latency is round-trip time only.
5. Build deterministic execution backtesting with historical bid/ask/depth, fees, slippage, latency and partial-fill assumptions.
6. Validate learner idempotency and chronological walk-forward calibration.
7. Improve operational health and feed/persistence/audit monitoring.
8. Rotate the INDstocks credential that was previously committed in Git history; consider history cleanup only after rotation.

**Next-session workflow:** inspect current GitHub state → validate PAPER restart locally → investigate the 2 November trade → verify provider timestamp documentation → improve backtesting/learning/operations. Never enable live trading or infer broker flatness.

---

## 2026-11-25 — Learner and daily-report milestones

**Main code commit before this documentation update:** `68eb85b50e436bcc84dacbf9fd4238688bb8c4f8` (PR #32); latest merged code commit: `f9d55270358122463810ca3af5301b904a7b9a5c` (PR #33).

### PR #32 — learner correctness

- Completed trade learning records now use a stable identity composed of the option security ID and original position-open timestamp.
- Repeated calls for the same completed trade are ignored, including after a process restart.
- Learner updates are applied only to outcomes whose trading date is strictly earlier than the current date. Same-day and future-dated outcomes remain pending.
- Processed IDs are persisted in a bounded list. Existing probability calibration and feature-weight limits remain unchanged.
- CI passed Python 3.11, 3.12 and 3.14 (run 45618984970).

### PR #33 — daily audit coverage

- Daily reports include execution and monitor-only acceptances, candidate-blocked events, candidate evaluation batch/count totals, and chain/depth quote consistency checks/mismatches.
- Explicit warnings are added when chain/depth consistency checks fail.
- Existing summary keys were retained for backward compatibility.
- CI passed Python 3.11, 3.12 and 3.14 (run 45619450707).

### INDstocks timestamp documentation review

Official documentation reviewed:
- API Conventions: https://api-docs.indstocks.com/conventions/
- Market Quotes: https://api-docs.indstocks.com/MarketQuote/
- WebSocket Streaming: https://api-docs.indstocks.com/Websockets/

The conventions page states that API timestamps use IST and Unix epoch milliseconds unless specified otherwise. The WebSocket LTP example contains a timestamp field. However, the REST option-chain and full-quote response schemas do not list a quote timestamp, and the WebSocket quote-mode response schema is not specified on the documentation page. Therefore PR #31 correctly uses local option-chain receive time; REST full-quote request round-trip latency must not be represented as exchange-event time. Do not change freshness semantics until INDstocks confirms the relevant option quote timestamp field and meaning.

### Remaining pending work

1. Windows-local PAPER restart validation with isolated test state.
2. Inspect actual local open-position state, kill switch, order journal and broker evidence before any manual reconciliation.
3. Investigate the 2026-11-02 22750 CE trade/exit discrepancy using local raw data, audit, journal and broker evidence.
4. Rotate the INDstocks credential that was previously committed in Git history; consider history cleanup only after rotation.
5. Build deterministic execution backtesting using historical bid/ask/depth, slippage, fees, latency and partial-fill assumptions. This requires suitable historical market data and explicit fill assumptions.
6. Validate chronological walk-forward calibration with no look-ahead leakage; learner idempotency and prior-day-only training are now implemented in PR #32.
7. Improve operational health beyond process liveness, including feed freshness, audit write health, persistence health and safety-hold visibility.

No live order routing was enabled or used during these changes.

---

## 2026-11-26 — Private PAPER research archive (PR #35)

- Merged PR #35 (merge commit `caa3f7901bc453fa6cdf57c6cfd42c3fcf01dee6`): added GitHub batch sync for local PAPER research evidence.
- Destination repository: `Sabari2811/Mathematical-Trading-Research` (verified private).
- The app captures raw option-chain snapshots, decision/execution audit events and daily report summaries under local `.quantnifty/`; configured sync uploads newly appended bytes every 300 seconds and uploads the post-market report.
- Upload verifies destination privacy on every run, redacts credential-like fields, enforces a 20 MiB archive cap and advances local byte cursors only after GitHub confirms upload.
- Explicitly supplied empty cursor state is honored; regression test added.
- The sync refuses non-PAPER mode or enabled live routing. It does not submit, cancel or reconcile broker orders. It excludes `.env`, local order journal, open-position state and kill-switch state. Existing kill-switch, monitor-only and reconciliation safeguards remain unchanged.
- Setup is documented in `docs/PRIVATE_PAPER_RESEARCH_ARCHIVE.md`. Local `.env` must contain `GH_RESEARCH_REPOSITORY=Sabari2811/Mathematical-Trading-Research`, `GH_RESEARCH_TOKEN` (fine-grained token scoped to this repo with Contents read/write), and `GH_RESEARCH_SYNC_INTERVAL_SECONDS=300`.
- GitHub Actions final head run 45808856184 passed on Python 3.11, 3.12 and 3.14.
- Not yet validated: Windows-local startup, actual token authentication, or first upload. Do not claim data is already in the private repository until a successful local upload is confirmed.
- Keep the GitHub token only in local `.env`; never paste it into chat or commit it. Rotate any credential accidentally exposed outside its intended secret store.
- Next: validate locally in PAPER mode, confirm the first batch appears in the private repository, inspect ZIP contents, then verify subsequent batches advance without duplication. Never enable live routing.


## 2026-11-27 — Research archive backfill and bounded batching (PR pending)

- Added automatic discovery of local raw, audit and report trading dates with pending bytes, oldest-date-first. Fully uploaded files are skipped using durable byte cursors.
- Added bounded JSONL batches (2 MiB source bytes per batch, complete-record boundaries) and a maximum of five successful uploads per sync invocation. Each successful upload advances its cursor only after GitHub confirms the Contents API write.
- Kept the 20 MiB compressed ZIP guard. Non-JSONL reports larger than the source-batch limit fail closed without advancing cursors; oversized individual JSONL records remain subject to the compressed ZIP cap.
- Updated the five-minute, post-market and after-hours idle paths to call the pending-date uploader, so backfill continues every configured interval while the process remains running; stopping the app pauses collection/sync and restarting PAPER mode resumes backfill.
- Added tests for cursor-aware date discovery, complete-line chunking and safe refusal of oversized report files.
- Existing PAPER-only guard, private-repository verification, credential redaction, local-only state, order journal exclusion, kill-switch and live-routing restrictions are unchanged.
- Validation still pending on the exact PR head: GitHub Actions matrix and local Windows test run. Do not claim historical September data has been uploaded until the backfill actually progresses; this implementation processes at most five chunks per invocation.
- Operational note: use Ctrl+C once for normal stop. Do not force-close the process while it may be writing local capture files.


## 2026-11-27 — ATM 16-contract universe and explicit PAPER fill audit (PR pending)

- Added a deterministic strategy selector: CE uses five listed strikes below nearest ATM, ATM, and two above; PE uses two below, ATM, and five above. The ATM strike is shared. Exactly 8 CE + 8 PE = 16 contracts are passed to the mathematical engine.
- The INDstocks option-chain API documents `strike_count` as the number of strikes on each side of ATM. Requesting five each side supplies the 11-strike ladder needed by the asymmetric selector. Full provider responses are still captured before filtering; the selected strike universe is recorded as an audit event.
- Added explicit `paper_order_simulated` audit events for simulated BUY-at-ASK and SELL-at-fresh-BID (or labelled LTP estimate) fills, including contract, quantity, price, notional, stop/target, EV/probability, score, strategy reason, checks, exit reason and charges-status disclosure. These events flow through the existing private research archive uploader.
- PAPER simulation continues to use the existing kill switch, startup unresolved-order hold, position persistence, daily risk limits, one-lot cap, stale quote checks and five-level microstructure gate. No unresolved journal item is auto-reconciled and no real-money order routing is enabled.
- Pending validation: GitHub Actions matrix and user's Windows-local run. The current ten unresolved journal items remain a hard entry block until independently reconciled.


## 2026-11-27 — Research uploader oversized report fix

- Root cause: daily_report.json duplicated the complete raw audit events and raw option-chain snapshots already stored in dedicated JSONL files. Today's report reached 587,856,505 bytes, exceeding the uploader's 2 MiB safe non-JSONL limit and aborting the date batch.
- The uploader now treats raw option-chain JSONL and audit JSONL as canonical raw evidence and excludes the duplicate daily_report.json from GitHub batches. The compact analysis.md remains uploadable.
- Future daily reports omit duplicated raw arrays but retain summaries, selected candidate/rejection/microstructure evidence, fill reconciliation and raw-data manifest. Raw JSONL is still retained locally and synced incrementally.
- Regression coverage confirms report directories remain discoverable, analysis.md is included, and daily_report.json is excluded.
- No changes to strategy, entry gates, kill switch, order journal, or broker routing. Existing unresolved startup journal hold remains in force.


## Fresh PAPER research campaign — 2026-11-30 start

- Campaign ID: `2026-11-30-paper`; intended first market session: Monday, 30 November 2026.
- The campaign uses an isolated local root configured by `QUANTNIFTY_DATA_ROOT`, with a separate campaign ID configured by `QUANTNIFTY_CAMPAIGN_ID`.
- Order journal, kill switch, raw option-chain data, audit events, session/position state, learner state, daily reports and research-sync cursors are scoped to that root. Existing `.quantnifty/` data is preserved in place and is not imported into the new campaign.
- Research uploads are stored under `campaigns/<campaign_id>/batches/<date>/` in the configured private research repository; each batch manifest includes the campaign ID.
- Startup explicitly refuses non-PAPER mode or live routing. A legacy `.quantnifty/open_position.json` blocks isolated campaign startup and must be reviewed rather than silently ignored.
- PAPER simulated BUY/SELL fills continue to use the existing simulation path; BUY fills are based on option ASK, SELL fills on fresh BID or explicitly labelled LTP estimate. No broker order is submitted in PAPER mode.
- Campaign startup emits a `paper_campaign_started` audit event. The six-month research objective is to retain raw market snapshots, full decision/rejection/microstructure evidence, simulated order/fill/exit journal, stop/target, risk, P&L and post-market reports for later walk-forward and strategy comparison.
- The old ten unresolved journal records are legacy evidence only and are not automatically validated, reconciled, deleted or imported into the campaign. Existing local files remain untouched.
- Safety invariant: live order routing remains disabled for this campaign; strategy gates, five-level microstructure confirmation, one-lot cap and risk controls are unchanged.
- Before Monday: set local `.env` values from the campaign section in `.env.example`, run full tests, confirm no legacy open-position file exists, verify the private research repository setting, and perform a read-only startup check. Do not manually edit old journal rows.


## 2026-12-02 — Mandatory checklist fail-closed correction (PR validation pending)

- Root cause confirmed from the 2026-12-02 11:00:41 PAPER position: the stored 25350 CE signal had fair value ₹363.49, LTP ₹376.50, and `Mathematical valuation: false`, yet it was accepted and persisted.
- Branch `fix/mandatory-math-valuation-gate` changes `QuantEngine.evaluate_diagnostic()` so every displayed strategy checklist item is mandatory. Existing formulas and thresholds are unchanged; failed checks return a blocking reason and structured check evidence.
- `ExecutionEngine.enter()` now independently fails closed if any required checklist item is false or missing, protecting against callers bypassing the mathematical engine.
- Added regressions for fair-value-below-market rejection, false valuation at execution, and missing checklist fields.
- Validation and CI pending on PR head. Do not restart the local app or clear the kill switch until CI and local validation are complete.
- The existing PAPER position (NIFTY Dec 2026 25350 CE, 65 units, entry ₹376.50) was still persisted with zero exit-filled quantity at the last inspection. Keep the first terminal running to manage this position; do not edit/delete its state file. Kill switch remains ON and blocks new entries.
- PAPER-only invariant remains: real-money routing stays disabled/read-only. No legacy records were altered.

## 2026-12-02 — Kill-switch audit and missing-bid telemetry (PR #43)

- PR #43 updates candidate audit classification so a persistent entry kill switch is treated as monitor-only. The candidate records its blocking reason and does not call `ExecutionEngine.enter`; existing open-position exit monitoring remains active.
- The same PR deduplicates `exit_price_estimated` audit events: one event marks the start of each contiguous missing-positive-bid episode for a position, and `exit_price_estimate_ended` records the return of a positive bid. Per-poll `position_quote` telemetry and exit monitoring cadence are preserved.
- Estimated LTP exits remain explicitly labelled as estimates; this change does not turn an LTP estimate into an executable bid or alter stop/target triggers.
- Regression tests cover startup and persistent kill-switch audit policy, missing-bid episode start/repeat/recovery, new positions, and non-finite bid values.
- GitHub Actions run 46843734920 passed the full test suite on Python 3.11, 3.12 and 3.14 for PR head `273ffec8d5c26af1e2ca2002c926163791cbba7a`.
- User's Windows-local validation: `python -m compileall -q app tests` passed; `python -m pytest -q` passed with **200 passed in 8.06s** on the same head.
- Local working tree has two untracked items, `QuantNifty/` and `quantnifty_diagnostics.zip`; they were not staged, modified or deleted.
- PR #43 is ready for review but has not been merged. No app runtime was started and no campaign, position, journal or kill-switch state was modified.
- Safety invariant: daily trade limit remains 3, persistent kill switch remains ON, and real-money routing remains disabled/read-only.
- Next engineering priority: add transparent brokerage/transaction-charge estimates and net-P&L reporting, preserving the existing gross-P&L and estimated-fill disclosures. Validate fee assumptions against documented broker schedules before treating estimates as final.


## 2026-12-02 — INDmoney brokerage charge estimates and net P&L (PR pending)

- Added app/fees.py with an explicit INDmoney NSE index-options charge model, reviewed against the official pricing page on 2026-12-02: https://www.indmoney.com/pricing
- Model rates: ₹20 per executed order; options STT 0.15% on sell premium; NSE options transaction charge 0.03553% on buy + sell premium turnover; SEBI 0.0001% on turnover; IPFT 0.0000001% on turnover; stamp duty 0.003% on buy premium; GST 18% on brokerage, exchange transaction and SEBI charges, following the published GST scope.
- Normal completed trade assumes one BUY and one SELL executed order. Exit-order count is persisted and increments per successfully filled exit order; partial fills within one order do not multiply brokerage. Broker auto-square-off fees and DP charges are excluded for this NIFTY index-options model.
- Closed TradeRecord now stores gross P&L, a detailed charge estimate and estimated net P&L. Session-state serialization remains backward-compatible: legacy trades without fee fields remain gross-only and are not retroactively repriced using today's tariff.
- Daily JSON report includes gross P&L, estimated charges, estimated net P&L and coverage count. It withholds a daily net total when any closed ledger trade lacks a fee estimate. Terminal displays gross, estimated charges and net estimate separately.
- A trade_cost_estimate audit event records the model version, breakdown and estimate status after a completed trade. Per-fill gross audit events remain unchanged.
- Charge estimates are not broker-confirmed contract-note values. Actual charges can differ due to contract-note rounding, executed-order count, tariff changes or broker auto-square-off. Reconcile with INDmoney contract notes.
- The fee calculator does not change strategy formulas, entry/exit rules, kill switch, daily risk-budget accounting, learning labels or order routing. Existing risk and learner P&L continue to use recorded gross P&L; this PR is reporting/accounting only.
- Regression tests cover published rate calculations, invalid inputs, multiple exit orders, ledger compatibility and daily report completeness. GitHub Actions run 46845239142 passed compile and the full test suite on Python 3.11, 3.12 and 3.14 for code/test head cd838e83914e32ad059500cc41b1433f40a23908. The subsequent handoff-only documentation update does not change code or tests. Windows-local validation remains pending.
- PAPER-only invariant unchanged: kill switch remains ON, daily trade limit remains 3, real-money routing remains disabled/read-only. Do not start the app or modify campaign state as part of fee-model validation.

## 2026-12-02 post-market audit follow-up

- Follow-up work is isolated on `fix/paper-journal-isolation-audit-dedupe`, based on current remote `main` at `0fbda9370d8c2ad3ad638ab69a2ada9b553d116b` (PR #45 merged). The local checkout previously reported by the user was still at `302c10e`; fetch remote refs before any local update, and do not pull over local untracked data.
- Added a shared pytest fixture that redirects `ExecutionEngine` PAPER-journal writes into each test's temporary directory. This prevents synthetic tests from contaminating the campaign journal while retaining journal-writing behaviour.
- Removed the duplicate `candidate_blocked` audit write for a single failed microstructure check.
- Campaign-start audit now records `runtime_git_sha` using `APP_GIT_SHA` when supplied, otherwise a read-only local `git rev-parse HEAD`; it is null when revision discovery is unavailable.
- The 2026-12-02 evidence shows the historical process did not behave consistently with current source: the entry checklist gate, trade-cost audit events, and daily-report size differ. Runtime revision was not recorded in that campaign, so the exact running revision cannot be proven retrospectively.
- Quote event-time freshness remains an external-data limitation: current REST full-quote latency is request round-trip time, not provider event age. Do not claim event-time freshness until INDstocks documents and supplies a verifiable timestamp for the relevant quote endpoint.
- Missing VIX/futures values and raw polling gaps cannot be reconstructed from the supplied files. They require a verified provider source or a separate historical data feed.
- Price-basis decision is pending user confirmation. Current code takes `q.ask` from the selected option-chain quote as proposed entry, uses the selected option's LTP to trigger stop/target, and uses fresh bid (or labelled LTP estimate) for the PAPER exit price. `market_depth()` is separately used for microstructure confirmation and quote-source consistency. The stop distance formula still incorporates underlying spot; do not change it until the user confirms the desired premium-based stop model.
- Do not start the application, clear safety controls, merge, deploy, or enable live routing. All execution remains PAPER-only and real broker order submission remains disabled.

## Premium ATR and liquidity-cluster review — 2026-12-02

> The findings and 1-minute ATR proposal in this historical review describe the pre-implementation baseline. The later implementation section below supersedes them with the verified 5-minute OHLC pipeline and 14-period Wilder ATR.

- User selected an ATR-based stop calculated from the selected option contract's own premium history. Do not use NIFTY spot ATR or the current spot-derived stop distance for this policy.
- Current `MarketState` stores only NIFTY spot observations; `OptionQuote` is a single option-chain snapshot with LTP/bid/ask and local observation time. There is no per-contract option OHLC history or candle API wired into `IndstocksClient`. Therefore a genuine ATR stop cannot yet be calculated safely from current persisted inputs.
- Implementation prerequisite: verify an official historical/intraday candle source for the exact option security ID, or build time-bucketed option OHLC bars from continuous LTP observations. If aggregating, mark incomplete/gapped bars and block ATR-based entries until the selected contract has sufficient valid completed bars. A reasonable proposed baseline to confirm is 14 completed 1-minute bars with a 1.5 ATR stop multiplier; retain the existing 1.8R target only after the stop methodology and sizing are consistently applied.
- Existing liquidity-related logic is limited to five-level option order-book imbalance, quote depletion/repricing proxy (`sweep_score`), absorption and spread/liquidity scoring. `sweep_score` is currently calculated but is not used by the entry confirmation gate. It is not detection of actual stop-loss orders or stop clusters.
- No current implementation was found for swing-high/low liquidity pools, equal-high/equal-low clusters, stop-run/reclaim detection, gamma walls, max pain, or strike-level OI walls. Hidden stop orders are not directly observable in public market depth; any future zones must be labelled as inferred liquidity concentrations, not exact resting stop inventory.
- Do not add overlapping indicators yet. First expose and validate existing sweep/absorption diagnostics in post-market reports, then decide whether a dedicated liquidity-pool detector is justified by evidence.
- No strategy logic, risk settings, or trade state was changed as part of this review.


## 2026-12-02 — Intraday option-premium ATR and multi-timeframe regime engine (implementation branch; validation pending)

- Added the INDstocks historical OHLCV client for the documented `/market/historical/{interval}` endpoint. Requests use `scrip-codes` (maximum five per call), millisecond request timestamps, and validate the provider's `success=true` response.
- Added strict completed-candle parsing for current-session 5-minute bars. Incomplete candles, malformed OHLC, duplicate timestamps and bars outside the 09:15–15:30 IST session are excluded.
- Added 14-period Wilder ATR on each selected option contract's own 5-minute premium candles. The calculation requires at least 14 consecutive completed bars; gaps restart the valid run and insufficient history blocks candidate selection. No NIFTY spot ATR or point-sampled quote substitute is used.
- The full 16-contract option universe is warmed in provider-compliant batches of five, cached for 60 seconds, and passed into mathematical candidate evaluation. Stop distance is 1.5 × selected-contract ATR; target is fixed at 1.8R from the executable ask. Candidate EV and risk sizing use these ATR-derived levels.
- Initial stop is 1.5 × ATR and the target is fixed at 1.8R at entry; both are rounded to the NFO option tick size (₹0.05). A one-way premium ATR trailing stop is also implemented: it follows the option premium high-water mark, rounds upward to tick size, and can only raise the stop, never widen initial risk; it is capped one tick below the fixed target.
- Added NIFTY 15-minute structure (aggregated only from three complete, contiguous 5-minute bars) plus 5-minute momentum classification. This regime is now the authoritative phase/direction gate inside the mathematical engine: only confirmed bullish trend/breakout permits CE entries; only confirmed bearish trend/breakdown permits PE entries. Accumulation, distribution, divergence, range, transition, gaps and unavailable data are non-entry states. A confirmed opposite regime exits an open option position using its fresh bid (or explicitly labelled LTP estimate in PAPER mode).
- Added execution-boundary checks for ATR model integrity and persisted ATR metadata with open PAPER position state.
- Exposed market-regime, ATR and existing order-book sweep/absorption/liquidity diagnostics in audit evidence and daily reports. Existing sweep score remains a quote-depletion/repricing proxy; it is not proof of hidden stop orders. No separate stop-cluster/gamma/OI-wall detector was added.
- Added timestamped OHLC audit capture for each option contract and NIFTY regime input. Post-market replay reconstructs ATR and regime using only candles both completed and recorded by each snapshot time, preventing look-ahead. Added unit coverage for Wilder ATR, candle completeness, gap handling, 15-minute aggregation, bullish/bearish regime alignment, stop/target arithmetic and one-way trailing-stop safety.
- Because ATR requires 14 completed 5-minute bars from the current session, the earliest normal entry is after 10:25 IST (assuming all bars are present); this deliberately avoids using prior-session gaps or fabricated quote samples. If any required candle is missing, the latest contiguous run is too short, or provider history is unavailable, the candidate is blocked.
- This branch is based on PR #46 head `a63bce7b04c2162de8a800944fa532939214f163`; PR #46 remains a prerequisite. Run CI and local Windows tests before any merge. No app startup, live broker routing, deployment, merge or persistent trading-state changes were performed.


## 2026-12-03 — PAPER entry permission under historical valuation hold

- User clarified that a valid, fully checked strategy signal should be allowed to create a simulated PAPER position; the persistent safety lock must not silently turn all PAPER signal handling into monitor-only mode for this one known historical reason.
- Added a narrow, exact-reason exception for `HOLD: mandatory mathematical valuation gate bypass detected`. It applies only when mode is PAPER and live routing is disabled. The persistent kill-switch file remains ON and is not edited or cleared.
- The execution boundary independently revalidates all mandatory mathematical/strategy checklist items. The PAPER exception also rechecks the order journal; any unresolved order intent continues to block entry. Startup monitor-only and PAPER-position persistence/recovery holds remain blocking.
- Unknown, unreadable, corrupt, operator, unresolved-order, and persistence-related kill-switch reasons remain fail-closed. The terminal banner distinguishes the narrow PAPER-only validated-entry exception from a full startup hold.
- Market-regime policy is unchanged: accumulation, distribution, range, transition, divergence and unavailable regimes remain non-entry states; only confirmed aligned trend/breakout candidates can proceed.
- Real-money broker order routing is hard-disabled in configuration; setting `TRADING_MODE=LIVE` or `ENABLE_LIVE_TRADING=YES` cannot enable it. Startup remains PAPER-only.
- Added tests for the exact-reason override, unresolved journal blocking, unknown-reason blocking, trader audit policy and permanent live-routing disablement. CI and Windows-local tests are pending. No local app startup, campaign/position/journal/kill-switch mutation, deployment or merge was performed.


## 2026-12-03 — PR #47 CI repair and validation update

- PR #48 has been merged into the ATR/regime feature branch. Its PAPER-only historical valuation-hold exception keeps the persistent kill switch ON and only permits the exact legacy valuation-hold reason to pass through when the application is in PAPER mode, startup is not monitor-only, and the order journal is clear. The execution boundary independently validates all required checks.
- The first integrated CI run exposed five stale test assumptions: fixtures omitted the newly mandatory quote/liquidity/microstructure/risk checks, and one legacy test expected non-PAPER execution to create a simulated position. Updated those fixtures and changed the non-PAPER test to assert rejection, matching the permanent PAPER-only execution boundary.
- Latest GitHub Actions run for the updated PR #47 head passed: 253 tests on each of Python 3.11, 3.12 and 3.14; compilation and dependency installation also passed.
- Windows-local validation remains outstanding. Do not merge PR #47 or start the application until the user runs the Windows test suite against the updated feature branch and confirms the result. No live routing, kill-switch state, position state, order journal or campaign files were modified.


## 2026-12-04 — Fresh PAPER campaign isolation and prior-position guard

- Prepared a new isolated campaign identity: `2026-12-04-paper`, with data root `.quantnifty/campaigns/2026-12-04-paper`. Historical campaign directories, order journals, paper-trade journals, audits, reports and kill-switch files are preserved; no historical files are deleted, moved, or edited.
- The existing campaign-scoped `DATA_ROOT` design keeps new order journals and the new campaign kill switch separate from prior campaign data. An absent new-campaign kill-switch file retains the existing documented default-off behavior; this does not edit or clear any historical kill-switch file.
- Added a startup guard that scans the legacy root and sibling campaign directories for persisted `open_position.json` state. Any prior campaign position file blocks fresh-campaign startup pending review. The active campaign's own position file is excluded so ordinary restart recovery remains supported.
- Existing mandatory mathematical, liquidity, quote freshness, microstructure, spread, risk and session checks remain unchanged and enforced. Liquidity protection is not disabled.
- Real-money broker routing remains hard-disabled; this campaign is PAPER simulation only. No broker order endpoint is called by the fresh-session setup.
- Validation status: GitHub Actions run `47306478127` passed compile and all **256 tests** on Python 3.11, 3.12 and 3.14. Windows-local tests and prior-position inventory remain required before startup. No app startup, local `.env` modification, kill-switch mutation, journal deletion, deployment or merge performed.


## 2026-12-10 — Independent NIFTY regime feeds and entry checklist

- Created branch `feat/independent-nifty-regime-feeds` from `feat/monday-paper-readiness` at `a79e5c327f655684193e3d00822eda96bb66fee9`.
- Refactored `classify_market_regime` to accept provider-native NIFTY 5-minute momentum candles and independently supplied NIFTY 15-minute structure candles. The live path no longer derives 15-minute bars from the 5-minute feed. The old aggregation helper remains only as a compatibility fallback for existing deterministic callers/tests.
- Updated the live trader to request NSE NIFTY `5minute` and `15minute` historical candles independently, parse only completed bars at the matching interval, audit both candle streams, and report separate 5m/15m counts and source metadata.
- Added safe provider-envelope diagnostics when either regime feed parses empty: expected instrument key, available data keys, raw candle count, sample field names and timestamp type. This is intended to distinguish an absent provider instrument key from an empty response or a parser/filtering issue without logging credentials.
- Added tests for direct provider-native 15-minute parsing, independent 5m/15m classification using six 5m bars plus three 15m bars, and fail-closed handling when the direct 15m feed is empty.
- Added `docs/TRADE_ENTRY_CHECKLIST.md` documenting the current data-source split, mathematical gates, microstructure checks, risk/session controls and execution-boundary requirements.
- Validation status: code has been committed to the feature branch, but CI and Windows-local pytest/compile validation have not yet been run. Do not merge, deploy, or treat the change as paper-live-ready until both validations pass.
- Safety invariants unchanged: PAPER-only startup; real broker routing remains permanently disabled; no strategy thresholds, risk limits, persistent journals, open positions, or kill-switch state were changed by this work.

## 2026-12-11 — NIFTY historical index instrument rejected by INDstocks

- Windows validation on the latest PR #52 head passed: `python -m compileall -q app backtest tests` succeeded and `python -m pytest -q` reported **311 passed in 8.58s**.
- PAPER runtime was observed at 15:06–15:07 IST. Both `/market/historical/5minute` and `/market/historical/15minute` returned HTTP 200 with `success=true`, but omitted `NSE_40000001` from `data` and returned the per-instrument error `DATA_NOT_AVAILABLE`: “Data not available for this instrument. Check it is a valid, active instrument.” No candle rows were returned; parser/timestamp/OHLC counters remained zero.
- The application remained fail-closed: regime rejection due to zero completed 5m candles, zero trades, zero open positions, ₹0 gross P&L, and no order submitted. PAPER mode and the existing valuation hold were not changed.
- INDstocks' current official docs identify `40000001` as the NIFTY 50 index-underlying ID in `/market/instruments?source=index`, specifically for Option Chain `underlying-scrip`. The Historical Data API documents `scrip-codes` using `NSE_` for cash instruments and `NFO_` for F&O; it does not document an index-specific REST historical-candle code. This strongly suggests the current request is using an index-underlying identifier in a historical endpoint whose documented identifiers are cash/F&O, but provider support for NIFTY index history must be confirmed before changing the source.
- Next investigation: obtain written INDstocks confirmation of the supported REST identifier/endpoint for NIFTY 50 5m and 15m historical candles. In parallel, read-only inspection of the current `source=index` and `source=fno` instrument masters can confirm the account's returned NIFTY identifiers. Do not guess an `NIDX` REST prefix; current docs use `NIDX:` only for WebSocket and distinguish WebSocket tokens from REST instrument codes.
- Do not substitute NIFTY futures candles for spot regime candles without an explicit design decision, basis treatment, and regression tests. Do not synthesize candles from sparse quotes, weaken regime requirements, bypass the valuation gate, change the kill switch, or enable live routing.
- PR #52 remains open/draft and unmerged. Further code changes depend on confirmed provider instrument support. No campaign/journal/position/kill-switch state was modified.
