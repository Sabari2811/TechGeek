from datetime import datetime
from zoneinfo import ZoneInfo
from .config import CONFIG
from .models import Position, TradeRecord
from .kill_switch import status as kill_switch_status, is_paper_valuation_hold


IST = ZoneInfo("Asia/Kolkata")
RESET = "\033[0m"
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BOLD = "\033[1m"


class Terminal:
    """Single-screen terminal UI with ANSI color-coded status states."""

    _active_trade = None
    _closed_trades = []
    _total_trades = 0
    _safety_hold_reason = ""

    @staticmethod
    def set_safety_hold(enabled: bool, reason: str = ""):
        Terminal._safety_hold_reason = reason if enabled else ""

    @staticmethod
    def set_trade_state(active, closed, total_trades):
        Terminal._active_trade = active
        Terminal._closed_trades = list(closed or [])
        Terminal._total_trades = total_trades

    @staticmethod
    def _trade_state():
        active = Terminal._active_trade
        closed = Terminal._closed_trades
        realized = sum(t.pnl for t in closed)
        estimated = [t for t in closed if t.net_pnl_estimate is not None and t.charges_estimate]
        charges = sum(float(t.charges_estimate["total_estimated_charges"]) for t in estimated)
        net = sum(float(t.net_pnl_estimate) for t in estimated) if len(estimated) == len(closed) and closed else None
        print("\nTRADES TODAY")
        print(f"  Taken {Terminal._total_trades} | Closed {len(closed)} | Open {1 if active else 0}")
        print(f"  Gross P&L ₹{realized + (active.unrealized_pnl if active else 0.0):,.2f}")
        if closed:
            print(f"  Estimated charges ₹{charges:,.2f} | Net P&L estimate " +
                  (f"₹{net:,.2f}" if net is not None else "INCOMPLETE"))
        if active:
            s = active.signal
            print("\nCURRENT TRADE")
            print(f"  {s.symbol} | Entry ₹{active.entry_price:,.2f} | Current ₹{active.current_price:,.2f}")
            print(f"  SL ₹{s.stop:,.2f} | Exit -- | Live P&L ₹{active.unrealized_pnl:,.2f}")
        if closed:
            print("\nCLOSED TRADES")
            for i, t in enumerate(closed, 1):
                result = "PROFIT" if t.pnl >= 0 else "LOSS"
                charge = (t.charges_estimate or {}).get("total_estimated_charges")
                net_value = t.net_pnl_estimate
                charge_text = f"₹{charge:,.2f}" if charge is not None else "n/a"
                net_text = f"₹{net_value:,.2f}" if net_value is not None else "n/a"
                print(f"  #{i} {t.symbol} | Entry ₹{t.entry_price:,.2f} | Exit ₹{t.exit_price:,.2f} | "
                      f"Gross {result} ₹{t.pnl:,.2f} | Charges {charge_text} | Net est. {net_text} | {t.exit_reason}")

    @staticmethod
    def clear():
        print("\033[2J\033[H", end="")

    @staticmethod
    def _paint(text: str, color: str) -> str:
        return f"{color}{text}{RESET}"

    @staticmethod
    def _check(label: str, passed: bool) -> str:
        if passed:
            return f"  {Terminal._paint('✓', GREEN)} {label:<29} {Terminal._paint('PASS', GREEN)}"
        return f"  {Terminal._paint('✗', RED)} {label:<29} {Terminal._paint('WAIT', RED)}"

    @staticmethod
    def _header(spot: float = 0.0):
        Terminal.clear()
        mode = CONFIG.mode.upper()
        now = datetime.now(IST).strftime("%H:%M:%S")
        print("╔══════════════════════════════════════════════════════╗")
        print(f"║              {Terminal._paint(f'QUANTNIFTY | {mode:<12}', BOLD + CYAN)}             ║")
        print("╠══════════════════════════════════════════════════════╣")
        if Terminal._safety_hold_reason:
            print(f"║ {Terminal._paint('MONITOR ONLY — ORDER EXECUTION DISABLED', YELLOW)}")
            print(f"║ {Terminal._safety_hold_reason[:54]}")
        kill_enabled, kill_reason = kill_switch_status()
        paper_override = (
            kill_enabled
            and not Terminal._safety_hold_reason
            and CONFIG.mode == "PAPER"
            and not CONFIG.live_enabled()
            and is_paper_valuation_hold(kill_reason)
        )
        if Terminal._safety_hold_reason:
            switch_label = "ON — STARTUP HOLD; ALL ENTRIES BLOCKED"
            switch_color = RED
        elif paper_override:
            switch_label = "ON — PAPER VALIDATED ENTRIES ALLOWED"
            switch_color = YELLOW
        else:
            switch_label = "ON — NEW ENTRIES BLOCKED" if kill_enabled else "OFF"
            switch_color = RED if kill_enabled else GREEN
        print(f"║ ENTRY KILL SWITCH: {Terminal._paint(switch_label, switch_color)}")
        if kill_enabled and kill_reason:
            print(f"║ Reason: {kill_reason[:44]}")
        if spot:
            print(f"║ TIME     {now} IST     NIFTY     {spot:,.2f}          ║")
        else:
            print(f"║ TIME     {now} IST     NIFTY     --               ║")
        print("╚══════════════════════════════════════════════════════╝")
        Terminal._trade_state()

    @staticmethod
    def _check_summary(checks) -> str:
        if not isinstance(checks, dict) or not checks:
            return ""
        passed = sum(value is True for value in checks.values())
        total = len(checks)
        failed = [str(name) for name, value in checks.items() if value is not True]
        if failed:
            names = ", ".join(failed[:2])
            extra = f" +{len(failed) - 2}" if len(failed) > 2 else ""
            return f"Gates {passed}/{total} PASS | blocked: {names}{extra}"
        return f"Gates {passed}/{total} PASS"

    @staticmethod
    def rejected(spot: float, symbol: str, check: str, actual: str, required: str):
        """Render one concise, measured rejection without dumping the full checklist."""
        Terminal._header(spot)
        symbol_text = " ".join(str(symbol).split())[:42]
        check_text = " ".join(str(check).split())[:32]
        import textwrap

        actual_text = " ".join(str(actual).split())
        required_text = " ".join(str(required).split())
        print("\nSIGNAL")
        print(f"  {Terminal._paint('● REJECTED', RED)} | {symbol_text}")
        combined = f"Failed: {check_text} | Actual: {actual_text} | Required: {required_text}"
        if len(combined) <= 88:
            print(f"  {combined}")
        else:
            print(f"  Failed: {check_text}")
            for line in textwrap.wrap(f"Actual: {actual_text}", width=88, subsequent_indent="         ") or ["Actual: unavailable"]:
                print(f"  {line}")
            for line in textwrap.wrap(f"Required: {required_text}", width=88, subsequent_indent="            ") or ["Required: unavailable"]:
                print(f"  {line}")
        print("  NO ORDER — waiting for the next valid candidate.")

    @staticmethod
    def _candidate_failure_detail(event: dict, min_net_ev: float) -> tuple[str, str, str]:
        reason = str(event.get("blocking_reason") or event.get("evaluation_reason") or "UNKNOWN")
        metrics = event.get("metrics") if isinstance(event.get("metrics"), dict) else {}
        if reason == "MIN_NET_EV_NOT_MET":
            value = event.get("net_expected_value")
            actual = f"netEV ₹{float(value):.2f}" if isinstance(value, (int, float)) else "netEV unavailable"
            return "Net expected value", actual, f"≥ ₹{min_net_ev:.2f}"
        if reason == "SPREAD_TOO_WIDE":
            value = event.get("spread_pct")
            actual = f"{float(value):.2%}" if isinstance(value, (int, float)) else "unavailable"
            return "Bid-ask spread", actual, f"≤ {CONFIG.max_spread_pct:.2%}"
        if reason == "PROBABILITY_BELOW_55":
            value = metrics.get("probability", event.get("probability"))
            actual = f"{float(value):.1%}" if isinstance(value, (int, float)) else "unavailable"
            return "Probability", actual, "≥ 55.0%"
        if reason == "FAIR_VALUE_BELOW_MARKET":
            fair = metrics.get("fair", event.get("fair_value"))
            ltp = metrics.get("ltp", event.get("ltp"))
            return "Fair value", f"₹{fair:.2f} vs LTP ₹{ltp:.2f}" if isinstance(fair, (int, float)) and isinstance(ltp, (int, float)) else "unavailable", "fair value ≥ LTP"
        if reason == "IV_MISSING":
            value = metrics.get("iv", event.get("iv"))
            return "Implied volatility", f"{value:.2%}" if isinstance(value, (int, float)) else "unavailable", "> 0"
        if reason == "RV_INSUFFICIENT":
            value = metrics.get("rv")
            return "Realized volatility", f"{value:.2%}" if isinstance(value, (int, float)) else "0 / unavailable", "> 0"
        if reason == "MARKET_PHASE_WAIT":
            return "Market regime", str(metrics.get("phase", event.get("market_phase", "UNKNOWN"))), "confirmed directional regime"
        if reason == "DIRECTION_MISMATCH":
            return "Direction alignment", f"{metrics.get('direction', event.get('direction_bias', 'UNKNOWN'))}", f"{metrics.get('required_direction', 'option-side direction')}"
        if reason in {"OPTION_ATR_NOT_READY", "OPTION_ATR_INVALID"}:
            value = metrics.get("atr")
            actual = f"ATR ₹{value:.2f}" if isinstance(value, (int, float)) else str(metrics.get("atr_reason", "not ready"))
            return "Option premium ATR", actual, f"ready {CONFIG.option_atr_period}-period / 5-minute"
        if reason in {"NEGATIVE_NET_EV", "NON_POSITIVE_NET_EV"}:
            value = metrics.get("net_expected_value", event.get("net_expected_value"))
            return "Net expected value", f"₹{value:.2f}" if isinstance(value, (int, float)) else "unavailable", "> ₹0"
        if reason == "VOLUME_ACTIVITY_MISSING":
            return "Traded volume", str(event.get("volume", "unavailable")), "> 0"
        if reason == "OI_ACTIVITY_MISSING":
            return "OI change", str(event.get("oi_change", "unavailable")), "non-zero"
        if reason == "GREEKS_MISSING":
            return "Greeks", f"delta={event.get('delta', 0)} gamma={event.get('gamma', 0)}", "at least one non-zero"
        if reason == "INVALID_LTP":
            return "Option LTP", str(event.get("ltp", "unavailable")), "> 0"
        if reason == "INVALID_BID_ASK":
            return "Bid / ask", f"{event.get('bid')} / {event.get('ask')}", "both > 0"
        return reason.replace("_", " ").title(), str(metrics.get("blocking_reason", reason)), "mandatory gate must pass"

    @staticmethod
    def waiting(spot: float = 0.0, reason: str = "Waiting for mathematical edge...", checks=None,
                active=None, closed=None, total_taken=0):
        # Keep the live screen compact: show only failed gates, never the full checklist.
        if active is not None or closed is not None or total_taken:
            Terminal.set_trade_state(active, closed or [], total_taken)
        Terminal._header(spot)
        print("\nSIGNAL")
        print(f"  {Terminal._paint('●', YELLOW)} {Terminal._paint('WAIT', YELLOW)}")
        print(f"  {reason}")
        summary = Terminal._check_summary(checks)
        if summary:
            print(f"  {summary}")
        print("\nNo order. Waiting for the next mathematical edge.")

    @staticmethod
    def waiting_audit(spot: float, audit, min_net_ev: float):
        Terminal._header(spot)
        events = list(getattr(audit, "candidate_events", []) or [])
        blockers = {}
        for event in events:
            reason = str(event.get("blocking_reason") or "UNKNOWN")
            if reason not in {"PASS", "SIGNAL_READY"} and event.get("eligible_for_execution") is not True:
                blockers[reason] = blockers.get(reason, 0) + 1
        rejected_count = sum(blockers.values())
        ready_count = sum(bool(event.get("eligible_for_execution")) for event in events)
        print("\nSIGNAL")
        print(f"  {Terminal._paint('● WAIT', YELLOW)} | evaluated {len(events)} | ready {ready_count} | rejected {rejected_count}")
        if blockers:
            top_reason, top_count = max(blockers.items(), key=lambda item: (item[1], item[0]))
            print(f"  Top blocker: {top_reason} ({top_count})")
        best = None
        if audit.best_rejected_symbol:
            matches = [event for event in events if event.get("symbol") == audit.best_rejected_symbol]
            if matches:
                best = matches[0]
        if best is None:
            rejected_events = [event for event in events if event.get("eligible_for_execution") is not True]
            if rejected_events:
                best = max(
                    rejected_events,
                    key=lambda event: (
                        float(event.get("net_expected_value"))
                        if isinstance(event.get("net_expected_value"), (int, float)) else float("-inf")
                    ),
                )
        if best:
            check, actual, required = Terminal._candidate_failure_detail(best, min_net_ev)
            symbol = best.get("symbol") or audit.best_rejected_symbol or "candidate"
            print(f"  Best rejected: {symbol}")
            print(f"  Failed: {check} | Actual: {actual} | Required: {required}")
        elif not events:
            print("  No option contracts were evaluated.")
        print("  NO ORDER — waiting for the next valid candidate.")

    @staticmethod
    def active(position: Position, spot: float = 0.0, closed=None, total_taken=0):
        Terminal._header(spot)
        s = position.signal
        pnl = position.unrealized_pnl
        base = position.entry_price * position.quantity
        pct = (pnl / base * 100) if base else 0.0

        print("\nSIGNAL")
        print(f"  {Terminal._paint('●', GREEN)} {Terminal._paint(f'{s.action} NIFTY {s.strike:g} {s.option_type}', GREEN)}")
        print(f"  Entry ₹{position.entry_price:.2f}   SL ₹{s.stop:.2f}   Target ₹{s.target:.2f}")
        print(f"  Qty {position.quantity}   Probability {s.probability:.1%}   Net EV ₹{s.net_expected_value:.2f}   Score {getattr(s, 'score', 0.0):.1f}")

        print("\nLIVE TRADE")
        print(f"  Entry       ₹{position.entry_price:,.2f}")
        print(f"  Current     ₹{position.current_price:,.2f}")
        pnl_color = GREEN if pnl >= 0 else RED
        print(f"  Live P&L    {Terminal._paint(f'₹{pnl:,.2f} ({pct:+.2f}%)', pnl_color)}")
        if position.quote_stale:
            print(f"  Quote       {Terminal._paint('STALE / REFRESHING', YELLOW)}")
        else:
            bid = f"₹{position.quote_bid:,.2f}" if position.quote_bid > 0 else "--"
            ask = f"₹{position.quote_ask:,.2f}" if position.quote_ask > 0 else "--"
            print(f"  Bid / Ask   {bid} / {ask} | Age {position.quote_age_seconds:.1f}s")
        print(f"  Stop        ₹{s.stop:,.2f}")
        print(f"  Target      ₹{s.target:,.2f}")
        status = '● ACTIVE' if not position.quote_stale else '● ACTIVE — QUOTE WAIT'
        print(f"  Status      {Terminal._paint(status, GREEN if not position.quote_stale else YELLOW)}")

        summary = Terminal._check_summary(getattr(s, "checks", {}))
        if summary:
            print(f"  {summary}")

    @staticmethod
    def closed(position: Position, spot: float = 0.0, closed=None, total_taken=0):
        Terminal._header(spot)
        s = position.signal
        pnl = position.realized_pnl
        pnl_color = GREEN if pnl >= 0 else RED
        print("\nSIGNAL")
        print(f"  CLOSED {s.option_type} {s.strike:g}")
        print("\nLIVE TRADE")
        print(f"  Entry       ₹{position.entry_price:,.2f}")
        print(f"  Exit        ₹{position.exit_price:,.2f}")
        print(f"  Gross P&L   {Terminal._paint(f'₹{pnl:,.2f}', pnl_color)}")
        from .fees import estimate_nse_option_charges
        charges = estimate_nse_option_charges(
            position.entry_price, position.exit_price,
            position.initial_quantity or position.quantity,
            sell_orders=max(1, position.exit_order_count),
        )
        net_value = charges["net_pnl_estimate"]
        net_color = GREEN if net_value >= 0 else RED
        print(f"  Charges est. ₹{charges['total_estimated_charges']:,.2f}")
        print(f"  Net P&L est. {Terminal._paint(f'₹{net_value:,.2f}', net_color)}")
        print(f"  Reason      {position.exit_reason}")
        print(f"  Status      {Terminal._paint('✓ CLOSED', GREEN if pnl >= 0 else RED)}")
        summary = Terminal._check_summary(getattr(s, "checks", {}))
        if summary:
            print(f"  {summary}")
