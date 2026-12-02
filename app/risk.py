from dataclasses import dataclass
import math
from datetime import datetime
from .config import CONFIG
from .models import MarketState, TradeSignal

OPTION_TICK_SIZE = 0.05

@dataclass
class RiskState:
    trades_today: int = 0
    realized_pnl: float = 0.0
    halted: bool = False
    halt_reason: str = ""


def calculate_stop_target(entry_price: float, spot_price: float, reward_risk: float = 1.8) -> tuple[float, float]:
    """Calculate option stop/target from the executable entry price.

    The stop-distance policy retains the existing formula, but uses entry
    rather than last-traded price so risk sizing and the target use the same
    price basis as the proposed trade.
    """
    values = (entry_price, spot_price, reward_risk)
    if not all(
        isinstance(value, (int, float)) and math.isfinite(value) and value > 0
        for value in values
    ):
        raise ValueError("entry price, spot price, and reward/risk must be positive")
    stop = max(entry_price * 0.75, entry_price - spot_price * 0.001)
    if stop <= 0 or stop >= entry_price:
        raise ValueError("calculated stop must be positive and below entry")
    target = entry_price + (entry_price - stop) * reward_risk
    return stop, target


def calculate_atr_stop_target(entry_price: float, option_atr: float,
                               atr_multiplier: float = 1.5,
                               reward_risk: float = 1.8) -> tuple[float, float]:
    """Set a long-option stop and fixed target from that contract premium ATR."""
    values = (entry_price, option_atr, atr_multiplier, reward_risk)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in values):
        raise ValueError("entry, option ATR, ATR multiplier and reward/risk must be positive")
    distance = option_atr * atr_multiplier
    stop = entry_price - distance
    if not math.isfinite(stop) or stop <= 0 or stop >= entry_price:
        raise ValueError("ATR stop distance is invalid for the selected option premium")
    target = entry_price + distance * reward_risk
    if not math.isfinite(target) or target <= entry_price:
        raise ValueError("ATR target is invalid")
    stop = round(round(stop / OPTION_TICK_SIZE) * OPTION_TICK_SIZE, 2)
    target = round(round(target / OPTION_TICK_SIZE) * OPTION_TICK_SIZE, 2)
    if not (0 < stop < entry_price < target):
        raise ValueError("ATR levels are invalid after option tick-size rounding")
    return stop, target


def calculate_atr_trailing_stop(current_stop: float, high_water_mark: float,
                                option_atr: float, atr_multiplier: float = 1.5,
                                target_price: float | None = None) -> float:
    """Ratchet a long-option premium stop upward only; never widen initial risk."""
    values = (current_stop, high_water_mark, option_atr, atr_multiplier)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in values):
        raise ValueError("trailing-stop inputs must be positive finite numbers")
    if high_water_mark < current_stop:
        raise ValueError("high-water mark cannot be below the current stop")
    candidate = high_water_mark - option_atr * atr_multiplier
    if target_price is not None:
        if not isinstance(target_price, (int, float)) or not math.isfinite(target_price) or target_price <= current_stop:
            raise ValueError("target must be finite and above the current stop")
        candidate = min(candidate, target_price - OPTION_TICK_SIZE)
    rounded = math.ceil(max(current_stop, candidate) / OPTION_TICK_SIZE - 1e-12) * OPTION_TICK_SIZE
    return round(rounded, 2)


def cap_quantity_to_lots(raw_quantity: int, lot_size: int, max_lots: int) -> int:
    """Round risk-sized quantity down to a valid lot, capped at max_lots."""
    if any(not isinstance(value, int) or isinstance(value, bool) for value in (raw_quantity, lot_size, max_lots)):
        raise ValueError("quantity, lot size, and lot cap must be integers")
    if raw_quantity < 0 or lot_size <= 0 or max_lots <= 0:
        raise ValueError("quantity must be non-negative; lot size and lot cap must be positive")
    return min(raw_quantity // lot_size, max_lots) * lot_size


def daily_risk_check(entry, stop, quantity, realized_pnl, max_daily_loss):
    """Check planned stop loss against remaining daily loss allowance."""
    values = (entry, stop, realized_pnl, max_daily_loss)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError("risk inputs must be finite numbers")
    if entry <= 0 or stop <= 0 or stop >= entry or quantity <= 0 or max_daily_loss <= 0:
        raise ValueError("invalid entry, stop, quantity, or daily loss limit")
    planned_risk = (entry - stop) * quantity
    remaining_budget = max(0.0, max_daily_loss + realized_pnl)
    return planned_risk <= remaining_budget, planned_risk, remaining_budget


class RiskManager:
    def __init__(self):
        self.state = RiskState()

    def check_market(self, market: MarketState) -> tuple[bool, str]:
        if not CONFIG.entries_allowed():
            return False, "outside entry window"
        if market.spot <= 0:
            return False, "invalid spot"
        if len(market.spot_history) >= 10:
            recent = market.spot_history[-1]
            prev = market.spot_history[-10]
            move = abs(recent / prev - 1) if prev else 1
            if move > 0.01:
                return False, "abnormal spot move"
        if self.state.halted:
            return False, self.state.halt_reason
        if self.state.trades_today >= CONFIG.max_trades:
            return False, "maximum trades reached"
        if self.state.realized_pnl <= -CONFIG.max_daily_loss:
            self.state.halted = True
            self.state.halt_reason = "daily loss limit reached"
            return False, self.state.halt_reason
        return True, "ok"

    def size(self, signal: TradeSignal) -> int:
        risk_budget = CONFIG.risk_capital * CONFIG.risk_per_trade
        per_unit = max(signal.entry - signal.stop, 0.01)
        return max(0, int(risk_budget // per_unit))

    def record_trade(self, pnl: float):
        self.state.trades_today += 1
        self.state.realized_pnl += pnl
        if self.state.realized_pnl <= -CONFIG.max_daily_loss:
            self.state.halted = True
            self.state.halt_reason = "daily loss limit reached"
