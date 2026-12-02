from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Optional


@dataclass
class OptionQuote:
    strike: float
    option_type: str
    security_id: str
    symbol: str
    ltp: float
    bid: float
    ask: float
    volume: float
    oi: float
    previous_oi: float
    iv: float
    delta: float = 0.0
    gamma: float = 0.0
    theta: float = 0.0
    vega: float = 0.0
    lot_size: int = 1
    observed_at: Optional[datetime] = None
    atr_5m: float = 0.0
    atr_ready: bool = False
    atr_reason: str = "not loaded"
    atr_bars_used: int = 0
    atr_last_candle_close: Optional[datetime] = None

    @property
    def oi_change(self) -> float:
        return self.oi - self.previous_oi

    @property
    def spread(self) -> float:
        return max(0.0, self.ask - self.bid)

    @property
    def spread_pct(self) -> float:
        return self.spread / self.ltp if self.ltp > 0 else 1.0


@dataclass
class MarketState:
    timestamp: Optional[datetime] = None
    spot: float = 0.0
    futures: float = 0.0
    vix: float = 0.0
    expiry: Optional[str] = None
    options: Dict[str, OptionQuote] = field(default_factory=dict)
    spot_history: list[float] = field(default_factory=list)
    spot_observations: list[tuple[datetime, float]] = field(default_factory=list)
    last_tick_epoch_ms: int = 0
    market_regime: str = "UNKNOWN"
    market_regime_direction: str = "NEUTRAL"
    market_regime_confidence: float = 0.0
    market_regime_entry_allowed: bool = False

    def set_spot(self, price: float, timestamp: datetime) -> None:
        if price > 0:
            self.spot = price
            self.timestamp = timestamp
            if not self.spot_history or self.spot_history[-1] != price:
                self.spot_history.append(price)
                self.spot_observations.append((timestamp, price))
                if len(self.spot_history) > 600:
                    self.spot_history.pop(0)
                if len(self.spot_observations) > 600:
                    self.spot_observations.pop(0)

    def key(self, strike: float, option_type: str) -> str:
        return f"{strike:.2f}:{option_type.upper()}"

    def get_option(self, strike: float, option_type: str) -> Optional[OptionQuote]:
        return self.options.get(self.key(strike, option_type))


@dataclass
class SignalAudit:
    total_options: int = 0
    calls: int = 0
    puts: int = 0
    rejected: Dict[str, int] = field(default_factory=dict)
    best_rejected_reason: str = ""
    best_rejected_symbol: str = ""
    best_rejected_net_ev: float = float("-inf")
    best_rejected_probability: float = 0.0
    best_rejected_phase: str = "UNKNOWN"
    best_rejected_direction: str = "NEUTRAL"
    phase: str = "UNKNOWN"
    phase_direction: str = "NEUTRAL"
    phase_confidence: float = 0.0
    spot_points: int = 0
    fast_move_pct: float = 0.0
    regime_move_pct: float = 0.0
    regime_range_pct: float = 0.0
    fast_range_pct: float = 0.0
    fast_points: int = 0
    regime_points: int = 0
    directional_efficiency: float = 0.0
    sign_changes: int = 0
    early_threshold_pct: float = 0.0
    breakout_threshold_pct: float = 0.0
    evaluated: int = 0
    eligible_before_min_ev: int = 0
    final_candidates: int = 0
    microstructure_evaluated: int = 0
    microstructure_passed: int = 0
    microstructure_rejected: int = 0
    microstructure_last_reason: str = ""
    candidate_events: list[dict] = field(default_factory=list)

    def reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1

    @property
    def blocking_reason(self) -> str:
        if self.final_candidates:
            return "SIGNAL_READY"
        if self.total_options == 0:
            return "NO_OPTION_CONTRACTS"
        if self.phase not in {"EARLY_CONFIRMATION", "BREAKOUT", "BULLISH_TREND", "BEARISH_TREND", "BULLISH_BREAKOUT", "BEARISH_BREAKDOWN"}:
            return "MARKET_PHASE"
        if self.rejected:
            return max(self.rejected.items(), key=lambda item: item[1])[0]
        return "NO_VALID_OPTION"


@dataclass
class TradeSignal:
    action: str
    option_type: str
    strike: float
    security_id: str
    symbol: str
    entry: float
    stop: float
    target: float
    quantity: int
    probability: float
    fair_value: float
    expected_value: float
    net_expected_value: float
    reason: str
    score: float = 0.0
    checks: Dict[str, bool] = field(default_factory=dict)
    score_components: Dict[str, float] = field(default_factory=dict)
    market_phase: str = "UNKNOWN"
    direction_bias: str = "NEUTRAL"
    stop_model: str = "LEGACY"
    atr_value: float = 0.0
    atr_period: int = 0
    atr_interval: str = ""
    reward_risk: float = 1.8


@dataclass
class Position:
    signal: TradeSignal
    entry_price: float
    quantity: int
    opened_at: datetime
    current_price: float = 0.0
    quote_bid: float = 0.0
    quote_ask: float = 0.0
    quote_age_seconds: float = 0.0
    quote_source: str = ""
    quote_stale: bool = True
    exit_price: float = 0.0
    exit_reason: str = ""
    initial_quantity: int = 0
    exit_filled_quantity: int = 0
    exit_proceeds: float = 0.0
    exit_order_count: int = 0
    high_water_mark: float = 0.0
    current_atr: float = 0.0

    def __post_init__(self) -> None:
        if self.initial_quantity <= 0:
            self.initial_quantity = self.quantity
        if self.high_water_mark <= 0:
            self.high_water_mark = max(self.entry_price, self.current_price)
        if self.current_atr <= 0 and self.signal.atr_value > 0:
            self.current_atr = self.signal.atr_value

    @property
    def unrealized_pnl(self) -> float:
        return (self.current_price - self.entry_price) * self.quantity

    @property
    def realized_pnl(self) -> float:
        if self.exit_filled_quantity > 0:
            return self.exit_proceeds - self.entry_price * self.exit_filled_quantity
        # Compatibility for callers constructing an already-closed legacy
        # Position directly in tests or persisted-data migration paths.
        if self.exit_price > 0:
            return (self.exit_price - self.entry_price) * self.quantity
        return 0.0


@dataclass
class TradeRecord:
    symbol: str
    option_type: str
    strike: float
    entry_price: float
    stop_price: float
    exit_price: float
    quantity: int
    opened_at: datetime
    closed_at: datetime
    pnl: float
    exit_reason: str
    charges_estimate: dict | None = None
    net_pnl_estimate: float | None = None

    @classmethod
    def from_position(cls, position: Position, closed_at: datetime | None = None) -> "TradeRecord":
        closed_at = closed_at or datetime.now()
        from .fees import estimate_nse_option_charges
        charges = estimate_nse_option_charges(
            position.entry_price, position.exit_price,
            position.initial_quantity or position.quantity,
            buy_orders=1, sell_orders=max(1, position.exit_order_count),
        )
        return cls(
            symbol=position.signal.symbol,
            option_type=position.signal.option_type,
            strike=position.signal.strike,
            entry_price=position.entry_price,
            stop_price=position.signal.stop,
            exit_price=position.exit_price,
            quantity=position.initial_quantity or position.quantity,
            opened_at=position.opened_at,
            closed_at=closed_at,
            pnl=position.realized_pnl,
            exit_reason=position.exit_reason,
            charges_estimate=charges,
            net_pnl_estimate=charges["net_pnl_estimate"],
        )
