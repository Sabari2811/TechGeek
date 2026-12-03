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
    def waiting(spot: float = 0.0, reason: str = "Waiting for mathematical edge...", checks=None,
                active=None, closed=None, total_taken=0):
        # Trade state is rendered centrally by _header(). The optional
        # arguments are retained for backward compatibility with callers.
        if active is not None or closed is not None or total_taken:
            Terminal.set_trade_state(active, closed or [], total_taken)
        Terminal._header(spot)
        print("\nSIGNAL")
        print(f"  {Terminal._paint('●', YELLOW)} {Terminal._paint('WAIT', YELLOW)}")
        print(f"  {reason}")
        print("\nCHECKLIST")
        if checks:
            for label, passed in checks.items():
                print(Terminal._check(label, passed))
        else:
            print(Terminal._check("Session / risk", CONFIG.session_active()))
            print(Terminal._check("Mathematical edge", False))
        print("\nNo order. Waiting for the next mathematical edge.")

    @staticmethod
    def waiting_audit(spot: float, audit, min_net_ev: float):
        Terminal._header(spot)
        print("\nSIGNAL")
        print(f"  {Terminal._paint('●', YELLOW)} {Terminal._paint('WAIT', YELLOW)}")
        print(f"  Blocking stage: {audit.blocking_reason}")
        print(f"  Phase: {audit.phase} | Direction: {audit.phase_direction} | Confidence: {audit.phase_confidence:.2f}")
        print(f"  5M points: {audit.regime_points} | 1M points: {audit.fast_points} | "
              f"Fast move: {audit.fast_move_pct:+.3%} | Fast range: {audit.fast_range_pct:.3%}")
        print(f"  Regime move: {audit.regime_move_pct:+.3%} | Regime range: {audit.regime_range_pct:.3%} | "
              f"Efficiency: {audit.directional_efficiency:.1%} | Reversals: {audit.sign_changes}")
        print(f"  Entry thresholds: early ≥ {audit.early_threshold_pct:.3%} | breakout ≥ {audit.breakout_threshold_pct:.3%}")
        print("\nOPTION CHAIN")
        print(f"  Contracts: {audit.total_options} (CE {audit.calls} / PE {audit.puts})")
        print(f"  Evaluated: {audit.evaluated} | Candidates above engine gates: {audit.eligible_before_min_ev} | Final ≥ ₹{min_net_ev:.2f}: {audit.final_candidates}")
        print(f"  Microstructure: {audit.microstructure_evaluated} evaluated | {audit.microstructure_passed} PASS | {audit.microstructure_rejected} REJECT")
        if audit.microstructure_last_reason:
            print(f"  Depth decision: {audit.microstructure_last_reason}")
        print("\nREJECTION COUNTS")
        if audit.rejected:
            for reason, count in sorted(audit.rejected.items(), key=lambda x: (-x[1], x[0]))[:8]:
                print(f"  {reason:<29} {count}")
        else:
            print("  No option contracts were available.")
        if audit.best_rejected_symbol:
            ev = audit.best_rejected_net_ev
            ev_text = f"₹{ev:.2f}" if ev != float("-inf") else "--"
            print("\nBEST REJECTED CANDIDATE")
            print(f"  {audit.best_rejected_symbol} | reason={audit.best_rejected_reason}")
            print(f"  netEV={ev_text} | probability={audit.best_rejected_probability:.1%} | phase={audit.best_rejected_phase} | direction={audit.best_rejected_direction}")
        print("\nCHECKLIST")
        Terminal._check("Session / risk", CONFIG.session_active())
        Terminal._check("Spot history", audit.spot_points >= 12)
        Terminal._check("Entry phase", audit.phase in {"EARLY_CONFIRMATION", "BREAKOUT"})
        Terminal._check("Option contracts", audit.total_options > 0)
        Terminal._check("Engine candidate", audit.final_candidates > 0)
        print("\nNo order. Waiting for the next mathematical edge.")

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

        print("\nCHECKLIST")
        for label, passed in getattr(s, "checks", {}).items():
            print(Terminal._check(label, passed))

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
        print("\nCHECKLIST")
        for label, passed in getattr(s, "checks", {}).items():
            print(Terminal._check(label, passed))
