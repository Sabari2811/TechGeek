import asyncio
import json
import math
from datetime import datetime, time as datetime_time, timedelta
import os
import subprocess
import time
from pathlib import Path
from .config import CONFIG, IST
from .models import MarketState, SignalAudit
from .market import IndstocksClient, load_chain_into_state, extract_market_depth, summarize_market_depth_payload, quote_source_consistency
from .strike_selection import select_strategy_option_chain
from .math_engine import QuantEngine
from .microstructure import MicrostructureEngine, MicrostructureState
from .risk import RiskManager, calculate_atr_trailing_stop, cap_quantity_to_lots, daily_risk_check
from .option_atr import AtrResult, atr_from_payload, parse_candles
from .regime import classify_market_regime, option_direction_matches
from .execution import ExecutionEngine
from .learning import IncrementalLearner
from .session_state import load_today, load_today_trades, save_today, load_open_position
from .raw_data import record_option_chain, record_audit_event
from .daily_reports import write_daily_report
from .terminal import Terminal
from .order_journal import enforce_startup_reconciliation, fetch_read_only_broker_reconciliation
from .kill_switch import status as kill_switch_status, is_paper_valuation_hold
from .research_sync import upload_pending_batches
from .storage import DATA_ROOT, CAMPAIGN_ID, prior_campaign_open_position_paths


def _candle_feed_diagnostics(
    payload: dict,
    security_id: str,
    segment: str,
    interval_seconds: int,
    as_of: datetime,
) -> dict:
    """Explain why a provider candle response did not produce completed bars."""
    payload = payload if isinstance(payload, dict) else {}
    data = payload.get("data")
    data = data if isinstance(data, dict) else {}
    request = payload.get("_request_diagnostics")
    request = request if isinstance(request, dict) else {}
    key = f"{segment.upper()}_{security_id}"
    instrument = data.get(key)
    rows = instrument.get("candles") if isinstance(instrument, dict) else None
    rows = rows if isinstance(rows, list) else []
    sample = rows[0] if rows and isinstance(rows[0], dict) else {}
    counts = {
        "malformed_rows": 0, "invalid_timestamps": 0,
        "timestamp_unit_mismatch": 0, "wrong_session_or_date": 0,
        "off_interval": 0, "incomplete_bars": 0, "invalid_ohlc": 0,
    }
    now = as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=IST)
    for row in rows:
        if not isinstance(row, dict):
            counts["malformed_rows"] += 1
            continue
        try:
            raw_ts = int(row["ts"])
        except (KeyError, TypeError, ValueError, OverflowError):
            counts["invalid_timestamps"] += 1
            continue
        # The parser expects epoch seconds; identify milliseconds rather than
        # silently coercing an undocumented provider representation.
        if abs(raw_ts) >= 100_000_000_000:
            counts["timestamp_unit_mismatch"] += 1
            continue
        try:
            stamp = datetime.fromtimestamp(raw_ts, IST)
        except (ValueError, OverflowError, OSError):
            counts["invalid_timestamps"] += 1
            continue
        if stamp.date() != now.date() or stamp.time() < datetime_time(9, 15):
            counts["wrong_session_or_date"] += 1
            continue
        session_open = stamp.replace(hour=9, minute=15, second=0, microsecond=0)
        if (stamp - session_open).total_seconds() % interval_seconds:
            counts["off_interval"] += 1
            continue
        if stamp.timestamp() + interval_seconds > now.timestamp():
            counts["incomplete_bars"] += 1
        try:
            o, high, low, close = (float(row[field]) for field in ("o", "h", "l", "c"))
            valid_prices = all(math.isfinite(value) and value > 0 for value in (o, high, low, close))
            valid_range = valid_prices and high >= max(o, low, close) and low <= min(o, high, close)
        except (KeyError, TypeError, ValueError, OverflowError):
            valid_range = False
        if not valid_range:
            counts["invalid_ohlc"] += 1
    try:
        parsed_count = len(parse_candles(
            payload, security_id, now, segment=segment,
            interval_seconds=interval_seconds,
        ))
    except Exception:
        parsed_count = 0
    sample_ts = sample.get("ts") if sample else None
    try:
        sample_number = int(sample_ts)
    except (TypeError, ValueError, OverflowError):
        sample_number = None
    if sample_number is None:
        timestamp_unit = "unavailable"
    elif abs(sample_number) >= 100_000_000_000:
        timestamp_unit = "milliseconds"
    elif abs(sample_number) >= 1_000_000_000:
        timestamp_unit = "seconds"
    else:
        timestamp_unit = "unexpected_magnitude"
    return {
        "success": payload.get("success"),
        "top_level_keys": sorted(str(item) for item in payload.keys()
                                 if item != "_request_diagnostics")[:8],
        "data_is_object": isinstance(payload.get("data"), dict),
        "request": request,
        "provider_message": str(payload.get("message") or "")[:160],
        "provider_error_code": str(payload.get("error_code") or "")[:80],
        "provider_errors": _provider_error_summary(payload.get("errors")),
        "expected_key": key,
        "key_present": isinstance(instrument, dict),
        "available_keys": sorted(str(item) for item in data.keys())[:8],
        "raw_rows": len(rows),
        "parsed_completed_rows": parsed_count,
        "sample_fields": sorted(str(item) for item in sample.keys())[:12],
        "sample_ts": str(sample_ts)[:24] if sample else None,
        "timestamp_unit": timestamp_unit,
        **counts,
    }


def _provider_error_summary(errors) -> str:
    """Return a bounded, secret-safe summary of provider per-instrument errors."""
    if errors is None:
        return "unavailable"
    if isinstance(errors, dict):
        items = list(errors.items())[:4]
        summary = {
            str(key)[:48]: str(value)[:120]
            for key, value in items
        }
        rendered = json.dumps(summary, ensure_ascii=True, default=str)
    elif isinstance(errors, list):
        # Keep provider dictionaries as JSON objects in the diagnostic text;
        # avoid double-encoding them as quoted strings inside an outer array.
        rendered_items = [
            json.dumps(item, ensure_ascii=True, default=str)[:160]
            if isinstance(item, (dict, list)) else json.dumps(str(item)[:120])
            for item in errors[:4]
        ]
        rendered = "[" + ", ".join(rendered_items) + "]"
    else:
        rendered = json.dumps(str(errors)[:240], ensure_ascii=True)
    # Defensive masking in case a provider error unexpectedly echoes a token.
    for marker in ("access_token=", "token=", "Authorization:"):
        while marker.lower() in rendered.lower():
            start = rendered.lower().find(marker.lower())
            end = rendered.find(",", start)
            if end < 0:
                end = rendered.find("}", start)
            if end < 0:
                end = len(rendered)
            rendered = rendered[:start] + marker + "[REDACTED]" + rendered[end:]
    return rendered[:320]


def _entry_audit_policy(
    startup_monitor_only: bool,
    kill_switch_enabled: bool,
    kill_switch_reason: str,
) -> tuple[str, str]:
    """Classify an eligible candidate without implying execution is permitted."""
    if startup_monitor_only:
        return "signal_accepted_for_monitoring", "startup reconciliation safety hold"
    if kill_switch_enabled:
        reason = str(kill_switch_reason or "enabled").strip()
        paper_valuation_override = (
            CONFIG.mode == "PAPER"
            and not CONFIG.live_enabled()
            and is_paper_valuation_hold(reason)
        )
        if not paper_valuation_override:
            return "signal_accepted_for_monitoring", f"persistent entry kill switch: {reason}"
        # Only the exact historical valuation-bypass lock is eligible. The
        # execution boundary rechecks the full mandatory checklist and journal.
        return "signal_accepted_for_execution", ""
    return "signal_accepted_for_execution", ""


def _exit_price_estimate_transition(
    position_key: str,
    bid: float,
    previous_key: str | None,
) -> tuple[str | None, str | None]:
    """Emit one audit event per contiguous missing-bid episode for a position."""
    if not bid > 0:
        if previous_key != position_key:
            return "exit_price_estimated", position_key
        return None, position_key
    if previous_key == position_key:
        return "exit_price_estimate_ended", None
    return None, None


def _closed_trade_matches_position(position, closed_trades) -> bool:
    """Detect a crash-recovery overlap between the closed ledger and open state."""
    if position is None:
        return False
    return any(
        trade.symbol == position.signal.symbol
        and trade.opened_at == position.opened_at
        for trade in closed_trades
    )


def _pre_execution_gate(
    quote_timestamp: datetime | None,
    now: datetime,
    stale_seconds: float,
    risk_allowed: bool,
    risk_reason: str,
) -> tuple[bool, str, float | None]:
    """Recheck session/risk and quote age immediately before a PAPER entry."""
    if not risk_allowed:
        return False, f"risk/session gate changed before execution: {risk_reason}", None
    if quote_timestamp is None:
        return False, "selected option quote timestamp is unavailable", None
    stamp = quote_timestamp
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=IST)
    current = now if now.tzinfo is not None else now.replace(tzinfo=IST)
    age = max(0.0, (current - stamp).total_seconds())
    if age > stale_seconds:
        return False, f"selected option quote became stale before execution ({age:.3f}s)", age
    return True, "", age


def _runtime_git_revision() -> str | None:
    """Identify the source revision used by this running process when possible."""
    configured = os.environ.get("APP_GIT_SHA", "").strip()
    if configured:
        return configured
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    revision = result.stdout.strip()
    return revision or None


async def next_expiry(client: IndstocksClient) -> str:
    r = await client.http.get("/market/instruments/expiries", params={"underlying": "NIFTY", "segment": "DERIVATIVE"})
    r.raise_for_status()
    data = r.json().get("data", [])
    if not data:
        raise RuntimeError("No upcoming NIFTY expiry returned")
    return data[0]


async def run():
    if CONFIG.mode != "PAPER" or CONFIG.live_enabled():
        raise RuntimeError("This research campaign is PAPER-only; refusing to start outside PAPER mode.")

    # A fresh campaign isolates historical journals and reports, but it must
    # never abandon an open PAPER position from the legacy root or another
    # campaign. The current campaign's own position is excluded so normal
    # restart recovery can restore it below.
    prior_positions = prior_campaign_open_position_paths()
    if prior_positions:
        paths = ", ".join(str(path) for path in prior_positions[:5])
        suffix = " ..." if len(prior_positions) > 5 else ""
        raise RuntimeError(
            "Prior campaign open-position state requires review before starting "
            f"this campaign: {paths}{suffix}"
        )

    Terminal.set_safety_hold(False)
    record_audit_event("paper_campaign_started", {
        "campaign_id": CAMPAIGN_ID,
        "data_root": str(DATA_ROOT),
        "mode": CONFIG.mode,
        "live_order_routing_enabled": CONFIG.live_enabled(),
        "runtime_git_sha": _runtime_git_revision(),
        "legacy_data_preserved": True,
        "legacy_journal_imported": False,
    })
    # Resolve any order intent left unfinished by a prior process before the
    # application can consider new entries. Never infer broker flatness.
    unresolved_orders = enforce_startup_reconciliation()
    monitor_only = bool(unresolved_orders)
    # Persistence failures can leave the last durable file missing or stale.
    # Keep those specific states in manual-review monitor-only mode on restart.
    switch_enabled, switch_reason = kill_switch_status()
    persistence_recovery_failure = switch_enabled and (
        "failed to persist open PAPER position" in switch_reason
        or "failed to persist partially open PAPER position" in switch_reason
        or "failed to clear closed PAPER position state" in switch_reason
        or "failed to persist closed PAPER trade ledger" in switch_reason
    )
    if persistence_recovery_failure:
        monitor_only = True
        hold_reason = (
            "PAPER POSITION PERSISTENCE SAFETY HOLD — "
            f"{switch_reason}. Verify the position and local state manually; no orders will be submitted."
        )
        Terminal.set_safety_hold(True, hold_reason)
    if monitor_only:
        if unresolved_orders:
            hold_reason = (
                f"STARTUP SAFETY HOLD — {len(unresolved_orders)} unresolved journal item(s). "
                "Market analysis is read-only; all order execution is disabled."
            )
            Terminal.set_safety_hold(True, hold_reason)
        report_summary = "Broker snapshot not attempted (access token missing)."
        if CONFIG.access_token:
            reconciliation_client = IndstocksClient()
            try:
                report = await fetch_read_only_broker_reconciliation(reconciliation_client)
                print("STARTUP READ-ONLY BROKER RECONCILIATION")
                print(json.dumps(report, indent=2, sort_keys=True))
                report_summary = (
                    f"read-only report status={report.get('status')}; "
                    f"unresolved journal items={len(unresolved_orders)}; "
                    f"non-zero derivative intraday positions={len(report.get('open_positions', []))}"
                )
            except Exception as exc:
                # A failed or incomplete snapshot must never unblock startup.
                report_summary = f"read-only broker snapshot failed ({type(exc).__name__}); manual reconciliation required"
            finally:
                await reconciliation_client.close()
        Terminal.waiting(
            reason=(
                f"{hold_reason} {report_summary} No orders were submitted; "
                "position/journal state was not changed."
            )
        )

    if not CONFIG.access_token:
        # Keep the terminal alive even when market data cannot be requested.
        # This loop is display-only and never changes order or position state.
        while True:
            Terminal.waiting(
                reason=(
                    "MONITOR ONLY — INDSTOCKS_ACCESS_TOKEN is missing. "
                    "Configure the local .env file to resume read-only market monitoring."
                )
            )
            await asyncio.sleep(CONFIG.poll_seconds)

    client = IndstocksClient()
    state = MarketState()
    session_today = datetime.now(IST).date()
    try:
        closed_trades = load_today_trades(session_today)
        # Restore only today's spot observations. Options, positions and secrets
        # are intentionally never persisted, so a restart cannot resurrect stale orders.
        state.spot_history = load_today(session_today)
    except ValueError as exc:
        # A corrupt current-day ledger must not silently reset the daily trade
        # count or realized loss to zero. Continue only in monitor-only mode.
        closed_trades = []
        state.spot_history = []
        monitor_only = True
        hold_reason = f"SESSION STATE SAFETY HOLD — {exc}"
        Terminal.set_safety_hold(True, hold_reason)
        try:
            record_audit_event("session_state_recovery_failed", {
                "reason": str(exc),
                "state_file": str(DATA_ROOT / "session_state.json"),
                "manual_review_required": True,
            })
        except Exception:
            pass
    if state.spot_history:
        state.spot = state.spot_history[-1]
    micro_state = MicrostructureState()
    risk = RiskManager()
    risk.state.trades_today = len(closed_trades)
    risk.state.realized_pnl = sum(t.pnl for t in closed_trades)
    if risk.state.realized_pnl <= -CONFIG.max_daily_loss:
        risk.state.halted = True
        risk.state.halt_reason = "daily loss limit reached"
    learning = IncrementalLearner()
    execution = ExecutionEngine(client)
    execution.closed_trades = list(closed_trades)
    # Restore only PAPER positions and only after unresolved order-journal
    # checks have passed. A recovered position is deliberately marked stale.
    if CONFIG.mode == "PAPER" and not monitor_only:
        try:
            restored_position = load_open_position(datetime.now(IST).date())
            if _closed_trade_matches_position(restored_position, closed_trades):
                # A crash may occur after the closed-trade ledger is saved but
                # before the separate open-position file is cleared. Do not
                # restore a position already represented as closed.
                monitor_only = True
                hold_reason = (
                    "PAPER CLOSE RECOVERY SAFETY HOLD — session ledger records this "
                    "position as closed but open-position state still exists; manual review required."
                )
                Terminal.set_safety_hold(True, hold_reason)
                execution.position = None
                try:
                    record_audit_event("paper_close_recovery_conflict", {
                        "symbol": restored_position.signal.symbol,
                        "security_id": restored_position.signal.security_id,
                        "opened_at": restored_position.opened_at.isoformat(),
                        "manual_review_required": True,
                    })
                except Exception:
                    pass
            else:
                execution.position = restored_position
        except ValueError as exc:
            monitor_only = True
            hold_reason = f"PAPER POSITION RECOVERY SAFETY HOLD — {exc}"
            Terminal.set_safety_hold(True, hold_reason)
            record_audit_event("position_recovery_failed", {
                "reason": str(exc),
                "state_file": str(DATA_ROOT / "open_position.json"),
                "manual_review_required": True,
            })
        if execution.position is not None:
            record_audit_event("position_restored_after_restart", {
                "symbol": execution.position.signal.symbol,
                "security_id": execution.position.signal.security_id,
                "quantity": execution.position.quantity,
                "entry_price": execution.position.entry_price,
                "stop_price": execution.position.signal.stop,
                "target_price": execution.position.signal.target,
                "opened_at": execution.position.opened_at.isoformat(),
                "quote_required_before_exit": True,
                "mode": CONFIG.mode,
            })
    expiry = None
    risk_day = datetime.now(IST).date()
    reported_day = None
    last_research_sync = 0.0
    research_sync_interval = max(60, int(os.getenv('GH_RESEARCH_SYNC_INTERVAL_SECONDS', '300')))
    last_exit_estimate_key = None
    last_regime_fetch = 0.0
    regime_result = None
    last_option_atr_fetch = 0.0
    option_atr_cache = {}
    last_position_atr_fetch = 0.0
    position_atr_result = None
    position_atr_security_id = ""
    last_recorded_nifty_candle = None
    last_recorded_nifty_candle_15m = None
    last_recorded_option_candle = {}

    try:
        while True:
            today = datetime.now(IST).date()
            if today != risk_day:
                risk.state.trades_today = 0
                risk.state.realized_pnl = 0.0
                risk.state.halted = False
                risk.state.halt_reason = ""
                risk_day = today
                state.spot_history.clear()
                state.spot = 0.0
                state.timestamp = None
                expiry = None
                regime_result = None
                last_regime_fetch = 0.0
                state.market_regime = "UNKNOWN"
                state.market_regime_direction = "NEUTRAL"
                state.market_regime_confidence = 0.0
                state.market_regime_entry_allowed = False
                last_option_atr_fetch = 0.0
                option_atr_cache.clear()
                last_position_atr_fetch = 0.0
                position_atr_result = None
                position_atr_security_id = ""
                last_recorded_nifty_candle = None
                last_recorded_nifty_candle_15m = None
                last_recorded_option_candle.clear()
                execution.closed_trades.clear()
                save_today([], today, execution.closed_trades)
            learning.learn_if_new_day()

            Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
            if not CONFIG.session_active():
                # Keep draining locally captured research batches after market close.
                # This is a read-only upload path and does not require market data.
                if (os.getenv('GH_RESEARCH_TOKEN') and os.getenv('GH_RESEARCH_REPOSITORY')
                        and time.monotonic() - last_research_sync >= research_sync_interval):
                    last_research_sync = time.monotonic()
                    try:
                        result = await asyncio.to_thread(upload_pending_batches)
                        print(f'PRIVATE RESEARCH UPLOAD: {result}')
                    except Exception as sync_exc:
                        print(f'PRIVATE RESEARCH UPLOAD FAILED: {type(sync_exc).__name__}: {sync_exc}')
                if datetime.now(IST).time() > CONFIG.end_time and reported_day != today:
                    try:
                        report = write_daily_report(today)
                        summary = report["summary"]
                        print(
                            f"DAILY REPORT SAVED: .quantnifty/reports/{today.isoformat()}/daily_report.json "
                            f"| closed_trades={summary['closed_session_ledger_trades']} "
                            f"| recorded_pnl=₹{summary['recorded_session_ledger_pnl']:,.2f}"
                        )
                        reported_day = today
                        if os.getenv('GH_RESEARCH_TOKEN') and os.getenv('GH_RESEARCH_REPOSITORY'):
                            try:
                                result = await asyncio.to_thread(upload_pending_batches)
                                print(f'PRIVATE RESEARCH UPLOAD: {result}')
                            except Exception as sync_exc:
                                print(f'PRIVATE RESEARCH UPLOAD FAILED: {type(sync_exc).__name__}: {sync_exc}')
                    except Exception as exc:
                        print(f"DAILY REPORT GENERATION FAILED: {type(exc).__name__}: {exc}")
                Terminal.waiting(state.spot, "Outside market session. Run during 09:30–15:15 IST.")
                await asyncio.sleep(CONFIG.poll_seconds if monitor_only else 30)
                continue

            try:
                if expiry is None:
                    expiry = await next_expiry(client)
                chain = await client.option_chain(expiry)
                # Preserve the complete provider response for raw research first.
                record_option_chain(chain, expiry=expiry)
                strategy_chain, strike_selection = select_strategy_option_chain(chain)
                record_audit_event("strike_universe_selected", strike_selection)
                if (os.getenv('GH_RESEARCH_TOKEN') and os.getenv('GH_RESEARCH_REPOSITORY')
                        and time.monotonic() - last_research_sync >= research_sync_interval):
                    last_research_sync = time.monotonic()
                    try:
                        result = await asyncio.to_thread(upload_pending_batches)
                        print(f'PRIVATE RESEARCH UPLOAD: {result}')
                        last_research_sync = time.monotonic()
                    except Exception as sync_exc:
                        # Research sync is best-effort and never changes trading/risk state.
                        print(f'PRIVATE RESEARCH UPLOAD FAILED: {type(sync_exc).__name__}: {sync_exc}')
                load_chain_into_state(state, strategy_chain)
                save_today(state.spot_history, today, execution.closed_trades)
            except Exception as exc:
                Terminal.waiting(state.spot, f"Data feed warning: {exc}")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            unique_points = len(QuantEngine._unique_prices(state.spot_history))
            if unique_points < 21:
                Terminal.waiting(
                    state.spot,
                    f"Market data warming up — spot_points={unique_points}/21; RV needs 20 returns.",
                    {
                        "Session / risk": True,
                        "Market data warm-up": False,
                        "Realized volatility data": False,
                    },
                )
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            # Refresh the NIFTY regime before monitoring an open position as
            # well as before selecting a new one. A confirmed opposite regime
            # can close the position; neutral/uncertain regimes never force an exit.
            now_ist = datetime.now(IST)
            if (regime_result is None or
                    time.monotonic() - last_regime_fetch >= CONFIG.regime_refresh_seconds):
                # INDstocks caps 5m/15m requests at seven days. Query the
                # full permitted lookback, then parse only today's completed
                # session bars. This distinguishes an unrecognized/unsupported
                # instrument (no returned key at all) from an instrument whose
                # historical data exists but has no current-session bars.
                history_start = now_ist - timedelta(days=7)
                try:
                    regime_payload = await client.historical_candles(
                        "5minute", [f"NSE_{CONFIG.nifty_underlying_id}"],
                        int(history_start.timestamp() * 1000), int(now_ist.timestamp() * 1000),
                    )
                    regime_payload_15m = await client.historical_candles(
                        "15minute", [f"NSE_{CONFIG.nifty_underlying_id}"],
                        int(history_start.timestamp() * 1000), int(now_ist.timestamp() * 1000),
                    )
                    nifty_bars = parse_candles(
                        regime_payload, CONFIG.nifty_underlying_id, now_ist,
                        segment="NSE", interval_seconds=300,
                    )
                    nifty_bars_15m = parse_candles(
                        regime_payload_15m, CONFIG.nifty_underlying_id, now_ist,
                        segment="NSE", interval_seconds=900,
                    )
                    for candle in nifty_bars:
                        if last_recorded_nifty_candle is None or candle.timestamp > last_recorded_nifty_candle:
                            record_audit_event("nifty_regime_candle", {
                                "security_id": CONFIG.nifty_underlying_id,
                                "interval": "5minute",
                                "timestamp": candle.timestamp.isoformat(),
                                "open": candle.open, "high": candle.high,
                                "low": candle.low, "close": candle.close,
                                "volume": candle.volume,
                            })
                            last_recorded_nifty_candle = candle.timestamp
                    for candle in nifty_bars_15m:
                        if last_recorded_nifty_candle_15m is None or candle.timestamp > last_recorded_nifty_candle_15m:
                            record_audit_event("nifty_regime_candle", {
                                "security_id": CONFIG.nifty_underlying_id,
                                "interval": "15minute",
                                "timestamp": candle.timestamp.isoformat(),
                                "open": candle.open, "high": candle.high,
                                "low": candle.low, "close": candle.close,
                                "volume": candle.volume,
                            })
                            last_recorded_nifty_candle_15m = candle.timestamp
                    regime_result = classify_market_regime(nifty_bars, nifty_bars_15m)
                    regime_result["candle_count_5m"] = len(nifty_bars)
                    regime_result["candle_count_15m"] = len(nifty_bars_15m)
                    if not nifty_bars or not nifty_bars_15m:
                        feed5 = _candle_feed_diagnostics(
                            regime_payload, CONFIG.nifty_underlying_id, "NSE", 300, now_ist
                        )
                        feed15 = _candle_feed_diagnostics(
                            regime_payload_15m, CONFIG.nifty_underlying_id, "NSE", 900, now_ist
                        )
                        regime_result["feed_diagnostics"] = {"5m": feed5, "15m": feed15}
                        regime_result["reason"] += (
                            " | 5m feed: "
                            f"success={feed5['success']} key={feed5['key_present']} "
                            f"raw={feed5['raw_rows']} parsed={feed5['parsed_completed_rows']} "
                            f"wrong_date={feed5['wrong_session_or_date']} off_interval={feed5['off_interval']} "
                            f"incomplete={feed5['incomplete_bars']} malformed={feed5['malformed_rows']} "
                            f"invalid_ts={feed5['invalid_timestamps']} invalid_ohlc={feed5['invalid_ohlc']} "
                            f"ts={feed5['timestamp_unit']} ms_mismatch={feed5['timestamp_unit_mismatch']} "
                            f"keys={feed5['available_keys']} fields={feed5['sample_fields']} "
                            f"request={feed5['request']} response_keys={feed5['top_level_keys']} "
                            f"provider_message={feed5['provider_message']!r} "
                            f"provider_error_code={feed5['provider_error_code']!r} "
                            f"errors={feed5['provider_errors']}; "
                            "15m feed: "
                            f"success={feed15['success']} key={feed15['key_present']} "
                            f"raw={feed15['raw_rows']} parsed={feed15['parsed_completed_rows']} "
                            f"wrong_date={feed15['wrong_session_or_date']} off_interval={feed15['off_interval']} "
                            f"incomplete={feed15['incomplete_bars']} malformed={feed15['malformed_rows']} "
                            f"invalid_ts={feed15['invalid_timestamps']} invalid_ohlc={feed15['invalid_ohlc']} "
                            f"ts={feed15['timestamp_unit']} ms_mismatch={feed15['timestamp_unit_mismatch']} "
                            f"keys={feed15['available_keys']} fields={feed15['sample_fields']} "
                            f"request={feed15['request']} response_keys={feed15['top_level_keys']} "
                            f"provider_message={feed15['provider_message']!r} "
                            f"provider_error_code={feed15['provider_error_code']!r} "
                            f"errors={feed15['provider_errors']}"
                        )
                except Exception as regime_exc:
                    regime_result = {
                        "regime": "DATA_UNAVAILABLE", "direction": "NEUTRAL",
                        "confidence": 0.0, "entry_allowed": False,
                        "reason": f"historical NIFTY candles unavailable: {type(regime_exc).__name__}",
                    }
                state.market_regime = regime_result.get("regime", "DATA_UNAVAILABLE")
                state.market_regime_direction = regime_result.get("direction", "NEUTRAL")
                state.market_regime_confidence = float(regime_result.get("confidence", 0.0) or 0.0)
                state.market_regime_entry_allowed = regime_result.get("entry_allowed") is True
                last_regime_fetch = time.monotonic()
                record_audit_event("market_regime", {
                    "timestamp_ist": now_ist.isoformat(),
                    "underlying": "NIFTY",
                    "timeframes": ["5minute_provider", "15minute_provider"],
                    **regime_result,
                })

            if (execution.position
                    and execution.position.signal.stop_model == "OPTION_PREMIUM_ATR"):
                held_security_id = execution.position.signal.security_id
                if (position_atr_security_id != held_security_id
                        or time.monotonic() - last_position_atr_fetch >= CONFIG.option_atr_refresh_seconds):
                    session_open = datetime.combine(today, datetime_time(9, 15), tzinfo=IST)
                    try:
                        held_payload = await client.historical_candles(
                            "5minute", [f"NFO_{held_security_id}"],
                            int(session_open.timestamp() * 1000),
                            int(datetime.now(IST).timestamp() * 1000),
                        )
                        position_atr_result = atr_from_payload(
                            held_payload, held_security_id, datetime.now(IST),
                            period=CONFIG.option_atr_period, segment="NFO", require_volume=True,
                        )
                    except Exception as held_atr_exc:
                        position_atr_result = AtrResult(
                            False, period=CONFIG.option_atr_period,
                            reason=f"position ATR refresh unavailable: {type(held_atr_exc).__name__}",
                        )
                    position_atr_security_id = held_security_id
                    last_position_atr_fetch = time.monotonic()

            if execution.position:
                p = execution.position
                q = state.get_option(p.signal.strike, p.signal.option_type)
                live_quote = {}
                quote_error = ""
                try:
                    # Open-position monitoring uses a dedicated real-time quote,
                    # not the option-chain snapshot used by the strategy engine.
                    live_quote = await client.live_quote(p.signal.security_id)
                    p.current_price = live_quote["ltp"]
                    p.quote_bid = live_quote.get("bid", 0.0)
                    p.quote_ask = live_quote.get("ask", 0.0)
                    p.quote_age_seconds = float(live_quote.get("response_latency_seconds", 0.0))
                    p.quote_source = live_quote.get("source", "full_quote")
                    p.quote_stale = p.quote_age_seconds > CONFIG.stale_seconds
                except Exception as exc:
                    # Never silently treat the old option-chain LTP as current.
                    # Keep the last observed price for display, but block
                    # price-triggered exits until a fresh quote is available.
                    p.quote_age_seconds = max(p.quote_age_seconds, CONFIG.stale_seconds + 1.0)
                    p.quote_source = "stale"
                    p.quote_stale = True
                    quote_error = str(exc)

                if not p.quote_stale:
                    live_ltp = p.current_price
                    exit_price_basis = "BID" if p.quote_bid > 0 else "LTP_ESTIMATE"
                    exit_price = p.quote_bid if p.quote_bid > 0 else live_ltp

                    # Maintain a one-way ATR trail on the selected option premium.
                    # The original stop can only rise, never widen; target remains
                    # the fixed 1.8R level calculated at entry.
                    if p.signal.stop_model == "OPTION_PREMIUM_ATR":
                        p.high_water_mark = max(p.high_water_mark, live_ltp)
                        if position_atr_result and position_atr_result.ready:
                            p.current_atr = position_atr_result.atr
                            # Persist the latest premium high-water mark and ATR
                            # at the refresh cadence so restart recovery preserves
                            # trailing-stop context without per-tick disk writes.
                            save_open_position(p, today)
                            trail_candidate = calculate_atr_trailing_stop(
                                p.signal.stop, p.high_water_mark, p.current_atr,
                                CONFIG.option_atr_multiplier, p.signal.target,
                            )
                            if trail_candidate > p.signal.stop:
                                previous_stop = p.signal.stop
                                p.signal.stop = trail_candidate
                                save_open_position(p, today)
                                record_audit_event("atr_trailing_stop_raised", {
                                    "security_id": p.signal.security_id,
                                    "symbol": p.signal.symbol,
                                    "previous_stop": previous_stop,
                                    "new_stop": p.signal.stop,
                                    "high_water_mark": p.high_water_mark,
                                    "current_option_atr": p.current_atr,
                                    "atr_period": CONFIG.option_atr_period,
                                    "atr_interval": "5minute",
                                    "target_price_unchanged": p.signal.target,
                                    "reason": "one-way premium ATR trail; stop never widened",
                                })

                    record_audit_event("position_quote", {
                        "security_id": p.signal.security_id,
                        "symbol": p.signal.symbol,
                        "option_type": p.signal.option_type,
                        "strike": p.signal.strike,
                        "opened_at": p.opened_at.isoformat(),
                        "quantity": p.quantity,
                        "entry_price": p.entry_price,
                        "stop_price": p.signal.stop,
                        "target_price": p.signal.target,
                        "ltp": p.current_price,
                        "bid": p.quote_bid,
                        "ask": p.quote_ask,
                        "quote_source": p.quote_source,
                        "quote_age_seconds": p.quote_age_seconds,
                        "quote_freshness_basis": live_quote.get("freshness_basis", "unknown"),
                        "quote_stale": False,
                        "exit_price_basis": ("BID" if p.quote_bid > 0 else "LTP_ESTIMATE"),
                        "exit_price_executable": p.quote_bid > 0,
                    })

                    if (regime_result
                            and regime_result.get("entry_allowed") is True
                            and not option_direction_matches(p.signal.option_type, regime_result)):
                        closed = await execution.exit(exit_price, "REGIME REVERSAL", price_basis=exit_price_basis)
                        if closed is None:
                            record_audit_event("position_regime_reversal_partial", {
                                "security_id": p.signal.security_id,
                                "symbol": p.signal.symbol,
                                "opened_at": p.opened_at.isoformat(),
                                "remaining_quantity": execution.position.quantity if execution.position else 0,
                                "regime": regime_result,
                                "reason": "opposing regime exit did not fully close the PAPER position",
                            })
                            Terminal.waiting(
                                state.spot,
                                f"Partial regime-reversal exit fill; {execution.position.quantity} units remain open.",
                            )
                            await asyncio.sleep(CONFIG.poll_seconds)
                            continue
                        record_audit_event("position_regime_reversal", {
                            "security_id": p.signal.security_id,
                            "symbol": p.signal.symbol,
                            "option_type": p.signal.option_type,
                            "opened_at": p.opened_at.isoformat(),
                            "quantity": closed.quantity,
                            "regime": regime_result,
                            "exit_price_basis": exit_price_basis,
                            "exit_price": exit_price,
                            "reason": "confirmed NIFTY regime moved against the open option direction",
                        })
                        risk.record_trade(closed.realized_pnl)
                        learning.record(
                            p.signal, closed.realized_pnl,
                            outcome_id=f"{p.signal.security_id}:{p.opened_at.isoformat()}",
                        )
                        save_today(state.spot_history, today, execution.closed_trades)
                        Terminal.set_trade_state(
                            execution.position, execution.closed_trades,
                            len(execution.closed_trades) + (1 if execution.position else 0),
                        )
                        Terminal.closed(closed, state.spot, execution.closed_trades, risk.state.trades_today)
                        await asyncio.sleep(1)
                        continue

                    position_key = f"{p.signal.security_id}:{p.opened_at.isoformat()}"
                    estimate_event, last_exit_estimate_key = _exit_price_estimate_transition(
                        position_key, p.quote_bid, last_exit_estimate_key
                    )
                    if estimate_event == "exit_price_estimated":
                        record_audit_event("exit_price_estimated", {
                            "security_id": p.signal.security_id,
                            "symbol": p.signal.symbol,
                            "opened_at": p.opened_at.isoformat(),
                            "reason": "No positive bid in fresh quote; PAPER exit uses LTP estimate, not executable bid",
                            "observation": "first_missing_bid_in_contiguous_episode",
                            "ltp": live_ltp,
                            "bid": p.quote_bid,
                            "ask": p.quote_ask,
                            "quote_source": p.quote_source,
                            "quote_age_seconds": p.quote_age_seconds,
                        })
                    elif estimate_event == "exit_price_estimate_ended":
                        record_audit_event("exit_price_estimate_ended", {
                            "security_id": p.signal.security_id,
                            "symbol": p.signal.symbol,
                            "opened_at": p.opened_at.isoformat(),
                            "reason": "Positive bid returned; subsequent PAPER exits can use the bid",
                            "bid": p.quote_bid,
                            "ltp": live_ltp,
                            "quote_source": p.quote_source,
                            "quote_age_seconds": p.quote_age_seconds,
                        })
                    if live_ltp <= p.signal.stop:
                        closed = await execution.exit(exit_price, "STOP LOSS", price_basis=exit_price_basis)
                        if closed is None:
                            Terminal.waiting(
                                state.spot,
                                f"Partial stop exit fill; {execution.position.quantity} units remain open.",
                            )
                            await asyncio.sleep(CONFIG.poll_seconds)
                            continue
                        risk.record_trade(closed.realized_pnl)
                        learning.record(p.signal, closed.realized_pnl, outcome_id=f"{p.signal.security_id}:{p.opened_at.isoformat()}")
                        save_today(state.spot_history, today, execution.closed_trades)
                        Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
                        Terminal.closed(closed, state.spot)
                        await asyncio.sleep(1)
                        continue
                    if live_ltp >= p.signal.target:
                        closed = await execution.exit(exit_price, "TARGET", price_basis=exit_price_basis)
                        if closed is None:
                            Terminal.waiting(
                                state.spot,
                                f"Partial target exit fill; {execution.position.quantity} units remain open.",
                            )
                            await asyncio.sleep(CONFIG.poll_seconds)
                            continue
                        risk.record_trade(closed.realized_pnl)
                        learning.record(p.signal, closed.realized_pnl, outcome_id=f"{p.signal.security_id}:{p.opened_at.isoformat()}")
                        save_today(state.spot_history, today, execution.closed_trades)
                        Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
                        Terminal.closed(closed, state.spot)
                        await asyncio.sleep(1)
                        continue

                else:
                    record_audit_event("position_quote", {
                        "security_id": p.signal.security_id,
                        "symbol": p.signal.symbol,
                        "option_type": p.signal.option_type,
                        "strike": p.signal.strike,
                        "opened_at": p.opened_at.isoformat(),
                        "quantity": p.quantity,
                        "entry_price": p.entry_price,
                        "stop_price": p.signal.stop,
                        "target_price": p.signal.target,
                        "ltp": p.current_price,
                        "bid": p.quote_bid,
                        "ask": p.quote_ask,
                        "quote_source": p.quote_source,
                        "quote_age_seconds": p.quote_age_seconds,
                        "quote_freshness_basis": live_quote.get("freshness_basis", "unknown") if live_quote else "unavailable",
                        "quote_stale": True,
                        "exit_price_basis": ("BID" if p.quote_bid > 0 else "LTP_ESTIMATE"),
                        "exit_price_executable": p.quote_bid > 0,
                    })

                if not CONFIG.entries_allowed():
                    # A stale chain quote or last-traded price is not an
                    # executable sell limit. Do not submit a guessed square-off
                    # price; block new entries and require a fresh bid/review.
                    price = squareoff_limit_price(p)
                    if price is None:
                        set_kill_switch(True, "session square-off pending: no fresh positive bid")
                        record_audit_event("squareoff_blocked_stale_quote", {
                            "security_id": p.signal.security_id,
                            "quote_stale": p.quote_stale,
                            "quote_bid": p.quote_bid,
                            "quote_source": p.quote_source,
                            "reason": "fresh positive bid unavailable; manual reconciliation required",
                        })
                        Terminal.waiting(
                            state.spot,
                            "SQUARE-OFF SAFETY HOLD — no fresh executable bid. New entries blocked; position remains open.",
                        )
                        await asyncio.sleep(CONFIG.poll_seconds)
                        continue
                    closed = await execute_session_squareoff(execution, price)
                    if closed is None:
                        Terminal.waiting(
                            state.spot,
                            f"Partial square-off fill; {execution.position.quantity} units remain open.",
                        )
                        await asyncio.sleep(CONFIG.poll_seconds)
                        continue
                    risk.record_trade(closed.realized_pnl)
                    learning.record(p.signal, closed.realized_pnl, outcome_id=f"{p.signal.security_id}:{p.opened_at.isoformat()}")
                    save_today(state.spot_history, today, execution.closed_trades)
                    Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
                    Terminal.closed(closed, state.spot, execution.closed_trades, risk.state.trades_today)
                    await asyncio.sleep(1)
                    continue

                Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
                Terminal.active(p, state.spot, execution.closed_trades, risk.state.trades_today)
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            allowed, reason = risk.check_market(state)
            if not allowed:
                Terminal.rejected(state.spot, "NIFTY", "Risk / session", reason, "session open; daily risk and trade limits within bounds")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            if not regime_result or regime_result.get("entry_allowed") is not True:
                Terminal.rejected(
                    state.spot, "NIFTY", "15m / 5m market regime",
                    f"{regime_result.get('regime', 'UNKNOWN')} — {regime_result.get('reason', 'unavailable')}",
                    "confirmed directional regime",
                )
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            # Warm the 5-minute ATR for the complete 16-contract strategy
            # universe in batches of at most five (provider API limit). This
            # ensures candidate ranking and EV use each contract's own premium ATR.
            monotonic_now = time.monotonic()
            option_quotes = list(state.options.values())
            refresh_option_atr = (
                monotonic_now - last_option_atr_fetch >= CONFIG.option_atr_refresh_seconds
                or any(q.security_id and q.security_id not in option_atr_cache for q in option_quotes)
            )
            if refresh_option_atr:
                session_open = datetime.combine(today, datetime_time(9, 15), tzinfo=IST)
                end_ms = int(datetime.now(IST).timestamp() * 1000)
                codes = list(dict.fromkeys(q.security_id for q in option_quotes if q.security_id))
                active_ids = set(codes)
                option_atr_cache = {sid: item for sid, item in option_atr_cache.items() if sid in active_ids}
                last_recorded_option_candle = {
                    sid: stamp for sid, stamp in last_recorded_option_candle.items()
                    if sid in active_ids
                }
                for offset in range(0, len(codes), 5):
                    batch_ids = codes[offset:offset + 5]
                    try:
                        option_payload = await client.historical_candles(
                            "5minute", [f"NFO_{sid}" for sid in batch_ids],
                            int(session_open.timestamp() * 1000), end_ms,
                        )
                        for sid in batch_ids:
                            candle_as_of = datetime.now(IST)
                            option_candles = parse_candles(
                                option_payload, sid, candle_as_of, segment="NFO", require_volume=True
                            )
                            last_recorded = last_recorded_option_candle.get(sid)
                            for candle in option_candles:
                                if last_recorded is None or candle.timestamp > last_recorded:
                                    record_audit_event("option_premium_candle", {
                                        "security_id": sid, "interval": "5minute",
                                        "timestamp": candle.timestamp.isoformat(),
                                        "open": candle.open, "high": candle.high,
                                        "low": candle.low, "close": candle.close,
                                        "volume": candle.volume,
                                    })
                                    last_recorded = candle.timestamp
                            if last_recorded is not None:
                                last_recorded_option_candle[sid] = last_recorded
                            result = atr_from_payload(
                                option_payload, sid, candle_as_of,
                                period=CONFIG.option_atr_period, segment="NFO", require_volume=True,
                            )
                            option_atr_cache[sid] = {
                                "fetched_at": time.monotonic(), "result": result,
                            }
                    except Exception as atr_feed_exc:
                        for sid in batch_ids:
                            option_atr_cache[sid] = {
                                "fetched_at": time.monotonic(),
                                "result": AtrResult(
                                    False, period=CONFIG.option_atr_period,
                                    reason=f"historical option candles unavailable: {type(atr_feed_exc).__name__}",
                                ),
                            }
                last_option_atr_fetch = time.monotonic()

            atr_ready_count = 0
            for option_quote in option_quotes:
                cached = option_atr_cache.get(option_quote.security_id)
                result = cached["result"] if cached else AtrResult(
                    False, period=CONFIG.option_atr_period, reason="option ATR cache missing"
                )
                option_quote.atr_5m = result.atr
                option_quote.atr_ready = result.ready
                option_quote.atr_reason = result.reason
                option_quote.atr_bars_used = result.bars_used
                option_quote.atr_last_candle_close = result.last_candle_close
                if result.ready:
                    atr_ready_count += 1
            if refresh_option_atr:
                record_audit_event("option_atr_universe", {
                    "timestamp_ist": datetime.now(IST).isoformat(),
                    "contracts": len(option_quotes),
                    "atr_ready_contracts": atr_ready_count,
                    "atr_period": CONFIG.option_atr_period,
                    "atr_interval": "5minute",
                    "atr_multiplier": CONFIG.option_atr_multiplier,
                    "reward_risk": CONFIG.reward_risk,
                })

            audit = SignalAudit()
            signal = QuantEngine.best_signal(state, CONFIG.min_net_ev, learner=learning, audit=audit)
            for candidate in audit.candidate_events:
                candidate["selected_for_execution"] = bool(
                    signal
                    and candidate.get("security_id") == signal.security_id
                    and candidate.get("symbol") == signal.symbol
                )
            record_audit_event("candidate_evaluations", {
                "timestamp_ist": datetime.now(IST).isoformat(),
                "spot": state.spot,
                "futures": state.futures if state.futures > 0 else None,
                "vix": state.vix if state.vix > 0 else None,
                "expiry": state.expiry,
                "market_phase": audit.phase,
                "direction": audit.phase_direction,
                "phase_confidence": audit.phase_confidence,
                "directional_efficiency": audit.directional_efficiency,
                "multi_timeframe_regime": regime_result,
                "risk_budget": CONFIG.risk_capital * CONFIG.risk_per_trade,
                "max_daily_loss": CONFIG.max_daily_loss,
                "max_trades": CONFIG.max_trades,
                "candidate_count": len(audit.candidate_events),
                "candidates": audit.candidate_events,
            })
            if not signal:
                record_audit_event("signal_rejected", {
                    "spot": state.spot,
                    "expiry": state.expiry,
                    "blocking_reason": audit.blocking_reason,
                    "phase": audit.phase,
                    "direction": audit.phase_direction,
                    "evaluated": audit.evaluated,
                    "eligible_before_min_ev": audit.eligible_before_min_ev,
                    "final_candidates": audit.final_candidates,
                    "rejected": audit.rejected,
                    "best_rejected_symbol": audit.best_rejected_symbol,
                    "best_rejected_net_ev": audit.best_rejected_net_ev,
                })
                Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
                Terminal.waiting_audit(state.spot, audit, CONFIG.min_net_ev)
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            if not option_direction_matches(signal.option_type, regime_result):
                record_audit_event("candidate_blocked", {
                    "symbol": signal.symbol, "security_id": signal.security_id,
                    "stage": "market_regime_direction",
                    "reason": "selected option direction does not match confirmed NIFTY regime",
                    "regime": regime_result,
                })
                Terminal.rejected(state.spot, signal.symbol, "Direction alignment", regime_result.get("direction", "UNKNOWN"), "match selected option side")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            q = state.get_option(signal.strike, signal.option_type)
            quote_timestamp = q.observed_at if q else None
            if quote_timestamp is not None and quote_timestamp.tzinfo is None:
                quote_timestamp = quote_timestamp.replace(tzinfo=IST)
            quote_age_seconds = (
                max(0.0, (datetime.now(IST) - quote_timestamp).total_seconds())
                if quote_timestamp is not None else None
            )
            if not q or quote_age_seconds is None or quote_age_seconds > CONFIG.stale_seconds:
                record_audit_event("candidate_blocked", {
                    "symbol": signal.symbol,
                    "security_id": signal.security_id,
                    "stage": "option_quote_freshness",
                    "reason": "option-chain quote missing or older than configured freshness limit",
                    "quote_timestamp": quote_timestamp.isoformat() if quote_timestamp else None,
                    "quote_age_seconds": quote_age_seconds,
                    "stale_seconds": CONFIG.stale_seconds,
                })
                Terminal.rejected(state.spot, signal.symbol, "Option quote freshness", "missing" if quote_age_seconds is None else f"{quote_age_seconds:.2f}s", f"≤ {CONFIG.stale_seconds:.2f}s")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue
            if q.ask <= 0 or q.spread_pct > CONFIG.max_spread_pct:
                checks = dict(signal.checks)
                checks["Liquidity / spread"] = False
                record_audit_event("candidate_blocked", {
                    "symbol": signal.symbol,
                    "security_id": signal.security_id,
                    "stage": "execution_quality",
                    "reason": "invalid ask or spread above configured maximum",
                    "ltp": q.ltp,
                    "bid": q.bid,
                    "ask": q.ask,
                    "spread_pct": q.spread_pct,
                    "max_spread_pct": CONFIG.max_spread_pct,
                    "checks": checks,
                })
                Terminal.rejected(state.spot, signal.symbol, "Bid-ask spread", f"{q.spread_pct:.2%} (bid ₹{q.bid:.2f} / ask ₹{q.ask:.2f})", f"≤ {CONFIG.max_spread_pct:.2%}")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            if signal.stop_model != "OPTION_PREMIUM_ATR" or not q.atr_ready:
                record_audit_event("candidate_blocked", {
                    "symbol": signal.symbol, "security_id": q.security_id,
                    "stage": "option_premium_atr",
                    "reason": q.atr_reason or "selected option premium ATR unavailable",
                    "atr_period": CONFIG.option_atr_period,
                    "atr_interval": "5minute", "bars_used": q.atr_bars_used,
                })
                Terminal.rejected(state.spot, signal.symbol, "Option premium ATR", f"₹{q.atr_5m:.2f}; {q.atr_reason}", f"ready {CONFIG.option_atr_period}-period / 5-minute")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            signal.market_phase = regime_result["regime"]
            signal.direction_bias = regime_result["direction"]
            record_audit_event("option_atr_stop", {
                "security_id": q.security_id, "symbol": q.symbol,
                "entry_price": signal.entry, "option_atr": q.atr_5m,
                "atr_period": CONFIG.option_atr_period, "atr_interval": "5minute",
                "atr_multiplier": CONFIG.option_atr_multiplier,
                "stop_distance": signal.entry - signal.stop,
                "stop_price": signal.stop, "reward_risk": signal.reward_risk,
                "target_price": signal.target,
                "last_completed_candle_close": (
                    q.atr_last_candle_close.isoformat()
                    if q.atr_last_candle_close else None
                ),
                "market_regime": regime_result,
                "expected_value": signal.expected_value,
                "net_expected_value": signal.net_expected_value,
                "target_policy": "fixed at entry at configured R multiple; no post-entry risk widening",
            })

            depth_diag = ""
            depth_data = {}
            raw_depth = {}
            micro = None
            try:
                # market_depth() owns the documented REST/full-quote/WebSocket
                # fallback chain. Do not issue a second duplicate fallback here.
                depth_data = await client.market_depth([q.security_id])
                raw_depth = extract_market_depth(depth_data, q.security_id)
                depth_diag = summarize_market_depth_payload(depth_data, q.security_id)
                # Live entry confirmation requires the complete five-level
                # ladder documented by INDstocks. Short ladders remain valid for
                # replay/unit tests but can never authorize a live entry.
                micro = MicrostructureEngine.from_depth(
                    q.security_id, raw_depth, micro_state, require_levels=5
                )
                confirmed, micro_reason = MicrostructureEngine.confirmation(micro)
            except Exception as exc:
                confirmed, micro_reason = False, f"depth feed unavailable: {exc}"

            quote_consistent, quote_consistency_reason, quote_consistency_details = quote_source_consistency(
                q, raw_depth, CONFIG.max_quote_source_diff_pct
            )
            record_audit_event("microstructure_check", {
                "security_id": q.security_id,
                "strike": q.strike,
                "option_type": q.option_type,
                "provider_payload": depth_data,
                "normalized_depth": raw_depth,
                "confirmed": confirmed,
                "reason": micro_reason,
                "depth_diagnostic": depth_diag,
                "quote_source_consistent": quote_consistent,
                "quote_source_reason": quote_consistency_reason,
                "quote_source_details": quote_consistency_details,
                "sweep_score": micro.sweep_score if micro else None,
                "absorption_score": micro.absorption_score if micro else None,
                "liquidity_score": micro.liquidity_score if micro else None,
                "imbalance": micro.imbalance if micro else None,
                "buy_pressure": micro.buy_pressure if micro else None,
            })
            record_audit_event("quote_source_consistency", {
                "security_id": q.security_id,
                "symbol": q.symbol,
                "quote_timestamp": quote_timestamp.isoformat(),
                "quote_age_seconds": quote_age_seconds,
                "reason": quote_consistency_reason,
                "consistent": quote_consistent,
                "details": quote_consistency_details,
            })
            audit.microstructure_evaluated += 1
            audit.microstructure_last_reason = micro_reason
            if confirmed:
                audit.microstructure_passed += 1
            else:
                audit.microstructure_rejected += 1

            checks = dict(signal.checks)
            checks["Liquidity / spread"] = q.spread_pct <= CONFIG.max_spread_pct
            checks["Option quote freshness"] = quote_age_seconds <= CONFIG.stale_seconds
            checks["Quote source consistency"] = quote_consistent
            checks["Microstructure confirmation"] = confirmed
            checks["Risk / session"] = True
            signal.checks = checks

            if not confirmed:
                reason_text = f"Candidate rejected — {micro_reason} (security_id={q.security_id})"
                if micro_reason == "microstructure unavailable" and depth_diag:
                    reason_text += f" | {depth_diag}"
                record_audit_event("candidate_blocked", {
                    "symbol": signal.symbol,
                    "security_id": q.security_id,
                    "stage": "microstructure",
                    "reason": micro_reason,
                    "provider_payload": depth_data,
                    "normalized_depth": raw_depth,
                    "checks": checks,
                })
                Terminal.rejected(state.spot, signal.symbol, "Five-level microstructure", micro_reason, "confirmed")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            if not quote_consistent:
                record_audit_event("candidate_blocked", {
                    "symbol": signal.symbol,
                    "security_id": q.security_id,
                    "stage": "quote_source_consistency",
                    "reason": quote_consistency_reason,
                    "details": quote_consistency_details,
                    "checks": checks,
                })
                Terminal.rejected(state.spot, signal.symbol, "Quote source consistency", quote_consistency_reason, "consistent within configured tolerance")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            signal.entry = q.ask
            # The mathematical engine already calculated stop/target and EV
            # from this selected contract's completed 5-minute premium ATR.
            signal.reason += (
                f" | regime={regime_result['regime']} | option ATR14(5m)={signal.atr_value:.2f} "
                f"| stop={signal.stop:.2f} target={signal.target:.2f} | depth={micro_reason}"
            )

            lot_size = await client.contract_lot_size(expiry, signal.strike, signal.option_type, signal.security_id)
            if lot_size <= 0:
                Terminal.rejected(state.spot, signal.symbol, "Contract lot size", str(lot_size), "valid lot size > 0")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            raw_qty = risk.size(signal)
            qty = cap_quantity_to_lots(raw_qty, lot_size, CONFIG.max_lots_per_trade)
            if qty <= 0:
                record_audit_event("candidate_blocked", {"symbol": signal.symbol, "security_id": signal.security_id, "stage": "quantity", "reason": "risk-sized quantity is below one contract lot", "raw_quantity": raw_qty, "lot_size": lot_size, "max_lots": CONFIG.max_lots_per_trade, "checks": checks})
                Terminal.rejected(state.spot, signal.symbol, "Position sizing", f"quantity={qty}; raw={raw_qty}; lot={lot_size}", "at least one valid lot")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            risk_allowed, planned_risk, remaining_risk = daily_risk_check(
                signal.entry, signal.stop, qty, risk.state.realized_pnl, CONFIG.max_daily_loss
            )
            if not risk_allowed:
                record_audit_event("candidate_blocked", {"symbol": signal.symbol, "security_id": signal.security_id, "stage": "daily_remaining_risk", "reason": "planned stop risk exceeds remaining daily loss allowance", "planned_stop_risk": planned_risk, "remaining_daily_loss_budget": remaining_risk, "realized_pnl": risk.state.realized_pnl, "max_daily_loss": CONFIG.max_daily_loss, "quantity": qty, "entry": signal.entry, "stop": signal.stop, "checks": checks})
                Terminal.rejected(state.spot, signal.symbol, "Remaining daily risk", f"planned ₹{planned_risk:.2f}", f"≤ remaining ₹{remaining_risk:.2f}")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            # API calls above (depth and contract lookup) can consume the
            # quote freshness budget or cross the entry cutoff. Recheck both
            # immediately before recording an executable acceptance.
            final_risk_allowed, final_risk_reason = risk.check_market(state)
            preflight_ok, preflight_reason, final_quote_age = _pre_execution_gate(
                quote_timestamp,
                datetime.now(IST),
                CONFIG.stale_seconds,
                final_risk_allowed,
                final_risk_reason,
            )
            if not preflight_ok:
                record_audit_event("candidate_blocked", {
                    "symbol": signal.symbol,
                    "security_id": signal.security_id,
                    "stage": "pre_execution_preflight",
                    "reason": preflight_reason,
                    "quote_age_seconds": final_quote_age,
                    "stale_seconds": CONFIG.stale_seconds,
                })
                Terminal.rejected(state.spot, signal.symbol, "Final preflight", preflight_reason, "risk/session approved and quote fresh")
                await asyncio.sleep(CONFIG.poll_seconds)
                continue
            quote_age_seconds = final_quote_age

            entry_kill_enabled, entry_kill_reason = kill_switch_status()
            acceptance_event, execution_block_reason = _entry_audit_policy(
                monitor_only, entry_kill_enabled, entry_kill_reason
            )
            record_audit_event(
                acceptance_event,
                {
                "execution_block_reason": execution_block_reason or None,
                "persistent_kill_switch_enabled": entry_kill_enabled,
                "paper_valuation_hold_override": bool(
                    entry_kill_enabled
                    and CONFIG.mode == "PAPER"
                    and not CONFIG.live_enabled()
                    and is_paper_valuation_hold(entry_kill_reason)
                    and not monitor_only
                ),
                "security_id": signal.security_id,
                "symbol": signal.symbol,
                "option_type": signal.option_type,
                "strike": signal.strike,
                "expiry": expiry,
                "spot": state.spot,
                "futures": state.futures if state.futures > 0 else None,
                "vix": state.vix if state.vix > 0 else None,
                "option_quote_timestamp": quote_timestamp.isoformat(),
                "option_quote_age_seconds": quote_age_seconds,
                "option_ltp": q.ltp,
                "option_bid": q.bid,
                "option_ask": q.ask,
                "spread": q.spread,
                "spread_pct": q.spread_pct,
                "entry_price": signal.entry,
                "stop_price": signal.stop,
                "target_price": signal.target,
                "raw_quantity": raw_qty,
                "quantity": qty,
                "lot_size": lot_size,
                "max_lots_per_trade": CONFIG.max_lots_per_trade,
                "risk_budget": CONFIG.risk_capital * CONFIG.risk_per_trade,
                "probability": signal.probability,
                "fair_value": signal.fair_value,
                "expected_value": signal.expected_value,
                "net_expected_value": signal.net_expected_value,
                "score": signal.score,
                "score_components": signal.score_components,
                "checks": checks,
                "market_phase": signal.market_phase,
                "direction_bias": signal.direction_bias,
                "signal_reason": signal.reason,
                "microstructure_confirmed": confirmed,
                "microstructure_reason": micro_reason,
                "quote_source_consistent": quote_consistent,
                "quote_source_details": quote_consistency_details,
                "depth_levels": len(raw_depth.get("market_depth", {}).get("depth", [])),
                "option_atr": signal.atr_value,
                "atr_period": signal.atr_period,
                "atr_interval": signal.atr_interval,
                "stop_model": signal.stop_model,
                "reward_risk": signal.reward_risk,
                "market_regime": regime_result,
            })

            if execution_block_reason:
                # Continue collecting candidate evidence while any entry hold is
                # active. Exits for an existing position are handled above.
                Terminal.waiting(
                    state.spot,
                    (
                        f"MONITOR ONLY — {execution_block_reason} | candidate {signal.symbol} | "
                        f"entry ₹{signal.entry:.2f} | netEV ₹{signal.net_expected_value:.2f} | "
                        f"probability {signal.probability:.1%}. Order execution is disabled."
                    ),
                    checks,
                )
                await asyncio.sleep(CONFIG.poll_seconds)
                continue

            try:
                p = await execution.enter(signal, qty)
                Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
                Terminal.active(p, state.spot)
            except Exception as exc:
                Terminal.set_trade_state(execution.position, execution.closed_trades, len(execution.closed_trades) + (1 if execution.position else 0))
                Terminal.waiting(state.spot, f"Execution blocked: {exc}", checks, execution.position, execution.closed_trades, risk.state.trades_today)

            await asyncio.sleep(CONFIG.poll_seconds)

    except KeyboardInterrupt:
        Terminal.waiting(state.spot, "Stopped by user.")
    finally:
        await client.close()


async def execute_session_squareoff(execution, price):
    """Execute the PAPER square-off using the already-validated fresh bid."""
    return await execution.exit(price, "SESSION SQUARE-OFF", price_basis="BID")


def squareoff_limit_price(position) -> float | None:
    """Return only a fresh positive bid for closing a long option position."""
    if position is None or position.quote_stale:
        return None
    try:
        bid = float(position.quote_bid)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(bid) or bid <= 0:
        return None
    return bid
