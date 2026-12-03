"""Daily trade intelligence reports built from local QuantNifty evidence.

Reports are local artifacts under .quantnifty/reports and are never committed.
Recorded fills are distinguished from quote-based diagnostic estimates.
"""
import json
from collections import Counter
from datetime import date
from pathlib import Path

from .raw_data import RAW_ROOT, AUDIT_ROOT, load_option_chain_records
from .storage import DATA_ROOT
from .session_state import load_today_trades
from backtest.execution_replay import load_audit_events, reconcile_recorded_fills

REPORT_ROOT = DATA_ROOT / "reports"


def _redact(value):
    sensitive = ("token", "authorization", "password", "secret", "api_key", "apikey")
    if isinstance(value, dict):
        return {
            str(k): ("[REDACTED]" if any(word in str(k).lower() for word in sensitive)
                     else _redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _trade_dict(trade):
    return {
        "symbol": trade.symbol, "option_type": trade.option_type,
        "strike": trade.strike, "entry_price": trade.entry_price,
        "stop_price": trade.stop_price, "exit_price": trade.exit_price,
        "quantity": trade.quantity, "opened_at": trade.opened_at.isoformat(),
        "closed_at": trade.closed_at.isoformat(), "gross_or_recorded_pnl": trade.pnl,
        "exit_reason": trade.exit_reason,
        "gross_pnl": trade.pnl,
        "charges_estimate": trade.charges_estimate,
        "estimated_charges": ((trade.charges_estimate or {}).get("total_estimated_charges")),
        "net_pnl_estimate": trade.net_pnl_estimate,
        "pnl_quality": ("GROSS_RECORDED_PLUS_INDmoney_CHARGE_ESTIMATE"
                        if trade.charges_estimate and trade.net_pnl_estimate is not None
                        else "GROSS_RECORDED; CHARGE_ESTIMATE_UNAVAILABLE"),
    }


def build_daily_report(day: date, include_raw: bool = True) -> dict:
    audit_path = AUDIT_ROOT / f"{day.isoformat()}.jsonl"
    chain_path = RAW_ROOT / f"{day.isoformat()}.jsonl"
    events = load_audit_events(audit_path)
    event_counts = Counter(str(e.get("event_type", "unknown")) for e in events)
    trades = [_trade_dict(t) for t in load_today_trades(day)]
    fills = reconcile_recorded_fills(audit_path) if audit_path.exists() else []
    realized = round(sum(float(t["gross_or_recorded_pnl"]) for t in trades), 2)
    estimated_trades = [t for t in trades if t.get("estimated_charges") is not None and t.get("net_pnl_estimate") is not None]
    total_estimated_charges = round(sum(float(t["estimated_charges"]) for t in estimated_trades), 2)
    net_pnl_estimate = (
        round(sum(float(t["net_pnl_estimate"]) for t in estimated_trades), 2)
        if len(estimated_trades) == len(trades) and trades else None
    )

    accepted = [
        e for e in events
        if e.get("event_type") in {"signal_accepted_for_execution", "signal_accepted_for_monitoring"}
    ]
    rejected = [
        e for e in events
        if e.get("event_type") in {"signal_rejected", "candidate_blocked"}
    ]
    micro = [e for e in events if e.get("event_type") == "microstructure_check"]
    candidate_evaluations = [e for e in events if e.get("event_type") == "candidate_evaluations"]
    quote_consistency = [e for e in events if e.get("event_type") == "quote_source_consistency"]
    market_regimes = [e for e in events if e.get("event_type") == "market_regime"]
    regime_reversal_exits = [e for e in events if e.get("event_type") == "position_regime_reversal"]
    option_atr_stops = [e for e in events if e.get("event_type") == "option_atr_stop"]
    option_atr_universe = [e for e in events if e.get("event_type") == "option_atr_universe"]
    option_premium_candles = [e for e in events if e.get("event_type") == "option_premium_candle"]
    nifty_regime_candles = [e for e in events if e.get("event_type") == "nifty_regime_candle"]
    micro_payloads = [e.get("payload", {}) for e in micro]
    sweep_values = [float(p["sweep_score"]) for p in micro_payloads
                    if isinstance(p.get("sweep_score"), (int, float))]
    absorption_values = [float(p["absorption_score"]) for p in micro_payloads
                          if isinstance(p.get("absorption_score"), (int, float))]
    liquidity_values = [float(p["liquidity_score"]) for p in micro_payloads
                        if isinstance(p.get("liquidity_score"), (int, float))]
    candidate_count = sum(
        int(e.get("payload", {}).get("candidate_count", 0) or 0)
        for e in candidate_evaluations
    )
    quote_mismatches = sum(
        1 for e in quote_consistency
        if e.get("payload", {}).get("consistent") is False
    )
    chain_records = load_option_chain_records(chain_path)
    raw_events = _redact(events) if include_raw else None

    warnings = []
    if not audit_path.exists():
        warnings.append("No audit file exists for this date; trade reasoning cannot be reconstructed.")
    if not chain_path.exists():
        warnings.append("No raw option-chain file exists for this date.")
    if not trades and not fills:
        warnings.append("No closed session-ledger trades or recorded fill events were found; this does not prove no trade occurred.")
    if any(not f.get("pnl_is_realized_in_recorded_events") for f in fills):
        warnings.append("At least one recorded entry is not fully reconciled with recorded exit fills.")
    if quote_mismatches:
        warnings.append(f"{quote_mismatches} chain/depth quote consistency check(s) failed.")
    if len(estimated_trades) != len(trades):
        warnings.append("Some ledger trades have no charge estimate (for example, legacy records); daily net P&L is withheld rather than mixing incomplete coverage.")
    warnings.append("INDmoney charges and net P&L are estimates from the published NSE options tariff; reconcile every trade against the broker contract note.")

    report = {
        "report_type": "quantnifty_daily_trade_intelligence",
        "schema_version": 1,
        "trading_date": day.isoformat(),
        "generated_from": {
            "audit_file": str(audit_path), "audit_file_exists": audit_path.exists(),
            "option_chain_file": str(chain_path), "option_chain_file_exists": chain_path.exists(),
            "report_is_local_only": True,
        },
        "summary": {
            "closed_session_ledger_trades": len(trades),
            "recorded_entry_fill_positions": len(fills),
            "accepted_execution_candidates": sum(1 for e in accepted if e.get("event_type") == "signal_accepted_for_execution"),
            "signal_rejection_cycles": sum(1 for e in rejected if e.get("event_type") == "signal_rejected"),
            "accepted_execution_or_monitoring_candidates": len(accepted),
            "signal_rejection_and_candidate_block_events": len(rejected),
            "candidate_evaluation_batches": len(candidate_evaluations),
            "candidates_evaluated": candidate_count,
            "quote_source_consistency_checks": len(quote_consistency),
            "quote_source_mismatches": quote_mismatches,
            "microstructure_checks": len(micro),
            "microstructure_sweep_score_mean": (sum(sweep_values) / len(sweep_values)) if sweep_values else None,
            "microstructure_absorption_score_mean": (sum(absorption_values) / len(absorption_values)) if absorption_values else None,
            "microstructure_liquidity_score_mean": (sum(liquidity_values) / len(liquidity_values)) if liquidity_values else None,
            "market_regime_observations": len(market_regimes),
            "regime_reversal_exits": len(regime_reversal_exits),
            "option_atr_stop_calculations": len(option_atr_stops),
            "option_atr_universe_snapshots": len(option_atr_universe),
            "option_premium_candle_records": len(option_premium_candles),
            "nifty_regime_candle_records": len(nifty_regime_candles),
            "option_chain_snapshots": len(chain_records),
            "recorded_session_ledger_pnl": realized,
            "gross_pnl": realized,
            "charge_estimate_coverage_trades": len(estimated_trades),
            "total_estimated_charges": total_estimated_charges if estimated_trades else None,
            "net_pnl_estimate": net_pnl_estimate,
            "net_pnl_estimate_status": "ESTIMATE" if net_pnl_estimate is not None else "INCOMPLETE_OR_NO_CLOSED_TRADES",
            "audit_event_counts": dict(event_counts),
        },
        "trades": trades,
        "recorded_fill_reconciliation": fills,
        "accepted_candidates": [_redact(e) for e in accepted],
        "rejection_decisions": [_redact(e) for e in rejected],
        "microstructure_evidence": [_redact(e) for e in micro],
        "microstructure_diagnostics_summary": {
            "sweep_score_mean": (sum(sweep_values) / len(sweep_values)) if sweep_values else None,
            "absorption_score_mean": (sum(absorption_values) / len(absorption_values)) if absorption_values else None,
            "liquidity_score_mean": (sum(liquidity_values) / len(liquidity_values)) if liquidity_values else None,
            "interpretation": "sweep_score is a quote-depletion/repricing proxy, not observed hidden stop orders",
        },
        "market_regime_evidence": [_redact(e) for e in market_regimes],
        "regime_reversal_exits": [_redact(e) for e in regime_reversal_exits],
        "option_atr_stops": [_redact(e) for e in option_atr_stops],
        "option_atr_universe": [_redact(e) for e in option_atr_universe],
        "option_premium_candle_evidence": [_redact(e) for e in option_premium_candles],
        "nifty_regime_candle_evidence": [_redact(e) for e in nifty_regime_candles],
        "candidate_evaluations": [_redact(e) for e in candidate_evaluations],
        "quote_source_consistency": [_redact(e) for e in quote_consistency],
        "warnings": warnings,
        "raw_audit_events": raw_events,
        "raw_option_chain_snapshots": _redact(chain_records) if include_raw else None,
        "raw_data_manifest": {
            "option_chain_snapshot_count": len(chain_records),
            "option_chain_timestamps": [r.get("timestamp") for r in chain_records],
            "audit_event_count": len(events),
            "audit_event_types": dict(event_counts),
        },
    }
    return report


def write_daily_report(day: date) -> dict:
    # Raw snapshots and full audit history are already stored as JSONL evidence.
    # Keep this convenience report compact; duplicating both datasets can create
    # multi-hundred-megabyte files and block the incremental research uploader.
    report = build_daily_report(day, include_raw=False)
    folder = REPORT_ROOT / day.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "daily_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    analysis = [
        f"# QuantNifty Daily Trade Report — {day.isoformat()}",
        "",
        f"- Closed ledger trades: {report['summary']['closed_session_ledger_trades']}",
        f"- Gross P&L: ₹{report['summary']['gross_pnl']:,.2f}",
        f"- Estimated charges: ₹{report['summary']['total_estimated_charges']:,.2f}" if report['summary']['total_estimated_charges'] is not None else "- Estimated charges: incomplete",
        f"- Net P&L estimate: ₹{report['summary']['net_pnl_estimate']:,.2f}" if report['summary']['net_pnl_estimate'] is not None else "- Net P&L estimate: unavailable",
        f"- Accepted execution/monitoring events: {report['summary']['accepted_execution_or_monitoring_candidates']}",
        f"- Candidates evaluated: {report['summary']['candidates_evaluated']}",
        f"- Rejection/block events: {report['summary']['signal_rejection_and_candidate_block_events']}",
        f"- Quote-source mismatches: {report['summary']['quote_source_mismatches']}",
        f"- Option-chain snapshots: {report['summary']['option_chain_snapshots']}",
        f"- Multi-timeframe regime observations: {report['summary']['market_regime_observations']}",
        f"- ATR stop calculations: {report['summary']['option_atr_stop_calculations']}",
        f"- Microstructure checks: {report['summary']['microstructure_checks']}",
        "",
        "## Trade ledger",
    ]
    if report["trades"]:
        for i, t in enumerate(report["trades"], 1):
            analysis.append(
                f"{i}. {t['symbol']} — entry ₹{t['entry_price']:.2f}, exit ₹{t['exit_price']:.2f}, "
                f"qty {t['quantity']}, gross ₹{t['gross_pnl']:.2f}, charges {t['estimated_charges'] if t['estimated_charges'] is not None else 'n/a'}, net estimate {t['net_pnl_estimate'] if t['net_pnl_estimate'] is not None else 'n/a'}; {t['exit_reason']}."
            )
    else:
        analysis.append("No closed trades found in the session ledger.")
    analysis += ["", "## Warnings"] + [f"- {w}" for w in report["warnings"]]
    analysis += ["", "## Evidence", "See daily_report.json for candidate decisions, quote-source checks, microstructure evidence, fill reconciliation and raw audit events."]
    (folder / "analysis.md").write_text("\n".join(analysis) + "\n", encoding="utf-8")
    return report
