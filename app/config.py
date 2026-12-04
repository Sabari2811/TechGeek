import os
import math
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

load_dotenv()
IST = ZoneInfo("Asia/Kolkata")

@dataclass(frozen=True)
class Config:
    mode: str = os.getenv("TRADING_MODE", "PAPER").upper()
    access_token: str = os.getenv("INDSTOCKS_ACCESS_TOKEN", "")
    base_url: str = os.getenv("INDSTOCKS_BASE_URL", "https://api.indstocks.com")
    nifty_underlying_id: str = os.getenv("NIFTY_UNDERLYING_ID", "40000001")
    risk_capital: float = float(os.getenv("RISK_CAPITAL", "2000000"))
    risk_per_trade: float = float(os.getenv("RISK_PER_TRADE", "0.005"))
    max_daily_loss: float = float(os.getenv("MAX_DAILY_LOSS", "20000"))
    max_trades: int = int(os.getenv("MAX_TRADES", "3"))
    max_lots_per_trade: int = int(os.getenv("MAX_LOTS_PER_TRADE", "1"))
    min_net_ev: float = float(os.getenv("MIN_NET_EV", "10"))
    max_spread_pct: float = float(os.getenv("MAX_SPREAD_PCT", "0.04"))
    max_quote_source_diff_pct: float = float(os.getenv("MAX_QUOTE_SOURCE_DIFF_PCT", "0.005"))
    stale_seconds: float = float(os.getenv("STALE_SECONDS", "3"))
    strike_count: int = 5
    poll_seconds: float = float(os.getenv("POLL_SECONDS", "2"))
    risk_free_rate: float = float(os.getenv("RISK_FREE_RATE", "0.06"))
    dividend_yield: float = float(os.getenv("DIVIDEND_YIELD", "0.01"))
    option_atr_period: int = int(os.getenv("OPTION_ATR_PERIOD", "14"))
    option_atr_multiplier: float = float(os.getenv("OPTION_ATR_MULTIPLIER", "1.5"))
    reward_risk: float = float(os.getenv("REWARD_RISK", "1.8"))
    regime_refresh_seconds: float = float(os.getenv("REGIME_REFRESH_SECONDS", "30"))
    option_atr_refresh_seconds: float = float(os.getenv("OPTION_ATR_REFRESH_SECONDS", "60"))
    phase_early_move_pct: float = float(os.getenv("PHASE_EARLY_MOVE_PCT", "0.0004"))
    phase_breakout_move_pct: float = float(os.getenv("PHASE_BREAKOUT_MOVE_PCT", "0.0008"))
    # QuantNifty session policy: no new entries before 09:30 or after 15:15;
    # force all positions flat from 15:10 onward.
    start_time: time = time(9, 30)
    new_entry_cutoff: time = time(15, 15)
    squareoff_time: time = time(15, 10)
    end_time: time = time(15, 15)

    def __post_init__(self):
        positive_floats = {
            "risk_capital": self.risk_capital,
            "max_daily_loss": self.max_daily_loss,
            "min_net_ev": self.min_net_ev,
            "max_spread_pct": self.max_spread_pct,
            "max_quote_source_diff_pct": self.max_quote_source_diff_pct,
            "stale_seconds": self.stale_seconds,
            "poll_seconds": self.poll_seconds,
            "option_atr_multiplier": self.option_atr_multiplier,
            "reward_risk": self.reward_risk,
            "regime_refresh_seconds": self.regime_refresh_seconds,
            "option_atr_refresh_seconds": self.option_atr_refresh_seconds,
            "phase_early_move_pct": self.phase_early_move_pct,
            "phase_breakout_move_pct": self.phase_breakout_move_pct,
        }
        invalid = [
            name for name, value in positive_floats.items()
            if not isinstance(value, (int, float)) or isinstance(value, bool)
            or not math.isfinite(value) or value <= 0
        ]
        if invalid:
            raise ValueError("configuration values must be finite and positive: " + ", ".join(invalid))
        if not math.isfinite(self.risk_per_trade) or not 0 < self.risk_per_trade <= 1:
            raise ValueError("risk_per_trade must be finite and within (0, 1]")
        if not 0 < self.max_spread_pct < 1:
            raise ValueError("max_spread_pct must be within (0, 1)")
        if not 0 < self.max_quote_source_diff_pct < 1:
            raise ValueError("max_quote_source_diff_pct must be within (0, 1)")
        if not isinstance(self.max_trades, int) or isinstance(self.max_trades, bool) or self.max_trades < 1:
            raise ValueError("max_trades must be a positive integer")
        if not isinstance(self.max_lots_per_trade, int) or isinstance(self.max_lots_per_trade, bool) or self.max_lots_per_trade < 1:
            raise ValueError("max_lots_per_trade must be a positive integer")
        if not isinstance(self.option_atr_period, int) or isinstance(self.option_atr_period, bool) or self.option_atr_period < 2:
            raise ValueError("option_atr_period must be an integer of at least 2")
        if not math.isfinite(self.risk_free_rate) or not 0 <= self.risk_free_rate < 1:
            raise ValueError("risk_free_rate must be finite and within [0, 1)")
        if not math.isfinite(self.dividend_yield) or not 0 <= self.dividend_yield < 1:
            raise ValueError("dividend_yield must be finite and within [0, 1)")
        if self.phase_breakout_move_pct < self.phase_early_move_pct:
            raise ValueError("phase_breakout_move_pct must be >= phase_early_move_pct")
        if not str(self.nifty_underlying_id).strip():
            raise ValueError("nifty_underlying_id is required")
        if not (self.start_time < self.squareoff_time <= self.end_time
                and self.new_entry_cutoff >= self.squareoff_time):
            raise ValueError("session times must satisfy start < squareoff <= end and entry cutoff >= squareoff")

    def market_time(self):
        from datetime import datetime
        return datetime.now(IST).time()

    def entries_allowed(self) -> bool:
        t = self.market_time()
        return self.start_time <= t < self.new_entry_cutoff and t < self.squareoff_time

    def session_active(self) -> bool:
        t = self.market_time()
        return self.start_time <= t <= self.end_time

    def live_enabled(self) -> bool:
        # Real-money routing is permanently disabled in this research project.
        # Environment variables cannot turn broker order submission back on.
        return False

CONFIG = Config()
