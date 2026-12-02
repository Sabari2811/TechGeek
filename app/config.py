import os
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
        # Deliberate two-key safety: LIVE mode alone can never activate live orders.
        return self.mode == "LIVE" and os.getenv("ENABLE_LIVE_TRADING", "NO").upper() == "YES"

CONFIG = Config()
