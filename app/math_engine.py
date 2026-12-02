import math
from statistics import pstdev
from datetime import datetime, time
from zoneinfo import ZoneInfo
from .config import CONFIG
from .models import MarketState, OptionQuote, TradeSignal, SignalAudit
from .risk import calculate_atr_stop_target

IST = ZoneInfo("Asia/Kolkata")


class QuantEngine:
    """Deterministic quantitative signal engine.

    VWAP/EMA-style indicators are context only; they are not used as a
    mechanical entry trigger. The engine instead looks for a compressed,
    directionally developing market and then seeks early confirmation.
    """

    @staticmethod
    def _normalize_as_of(value: datetime | None) -> datetime:
        """Return an offset-aware IST timestamp for live and historical calculations."""
        if value is None:
            return datetime.now(IST)
        if value.tzinfo is None:
            return value.replace(tzinfo=IST)
        return value.astimezone(IST)

    @staticmethod
    def returns(prices: list[float]) -> list[float]:
        return [math.log(b / a) for a, b in zip(prices, prices[1:]) if a > 0 and b > 0]

    @classmethod
    def realized_vol(
        cls,
        prices: list[float],
        periods_per_year: int | None = None,
        observations: list[tuple[datetime, float]] | None = None,
    ) -> float:
        """Annualized realized volatility.

        Timestamped observations use realized variance per elapsed second, so
        irregular polling intervals and unchanged-price gaps are handled using
        their actual elapsed time. Price-only legacy/test histories retain the
        configured-poll-interval fallback for backward compatibility.
        """
        if observations:
            valid: list[tuple[datetime, float]] = []
            for timestamp, price in observations[-240:]:
                if not isinstance(timestamp, datetime):
                    continue
                try:
                    normalized = cls._normalize_as_of(timestamp)
                    value = float(price)
                except (TypeError, ValueError, OverflowError):
                    continue
                if not math.isfinite(value) or value <= 0:
                    continue
                if valid and normalized <= valid[-1][0]:
                    continue
                valid.append((normalized, value))
            if len(valid) < 21:
                return 0.0
            squared_returns = [
                math.log(current_price / previous_price) ** 2
                for (_, previous_price), (_, current_price) in zip(valid, valid[1:])
            ]
            elapsed_seconds = (valid[-1][0] - valid[0][0]).total_seconds()
            if elapsed_seconds <= 0:
                return 0.0
            trading_seconds_per_year = 252 * 375 * 60
            return math.sqrt(
                sum(squared_returns) / elapsed_seconds * trading_seconds_per_year
            )

        # Legacy histories have no timestamps; preserve the prior configured
        # polling-interval assumption rather than inventing elapsed times.
        if periods_per_year is None:
            periods_per_year = int(252 * 375 * 60 / max(CONFIG.poll_seconds, 0.5))
        r = cls.returns(prices[-240:])
        if len(r) < 20:
            return 0.0
        return pstdev(r) * math.sqrt(periods_per_year)

    @staticmethod
    def normal_cdf(x: float) -> float:
        return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

    @staticmethod
    def normal_pdf(x: float) -> float:
        return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)

    @classmethod
    def probability_above(cls, spot: float, level: float, vol: float, minutes: float) -> float:
        if spot <= 0 or level <= 0 or vol <= 0 or minutes <= 0:
            return 0.5
        t = minutes / (252 * 375)
        sigma = vol * math.sqrt(t)
        if sigma <= 0:
            return 1.0 if spot > level else 0.0
        d2 = (math.log(spot / level) - 0.5 * sigma * sigma) / sigma
        return cls.normal_cdf(d2)

    @staticmethod
    def intrinsic(spot: float, strike: float, option_type: str) -> float:
        return max(0.0, spot - strike) if option_type == "CE" else max(0.0, strike - spot)

    @staticmethod
    def time_to_expiry(expiry: str, now: datetime | None = None) -> float:
        if not expiry:
            return 0.0
        try:
            d = datetime.strptime(expiry, "%Y-%m-%d").date()
        except ValueError:
            return 0.0
        now = QuantEngine._normalize_as_of(now)
        expiry_dt = datetime.combine(d, time(15, 30), tzinfo=IST)
        seconds = max(60.0, (expiry_dt - now).total_seconds())
        return seconds / (365.0 * 24.0 * 60.0 * 60.0)

    @classmethod
    def black_scholes_greeks(cls, spot: float, strike: float, iv: float,
                             option_type: str, expiry: str,
                             risk_free_rate: float | None = None,
                             dividend_yield: float | None = None,
                             as_of: datetime | None = None) -> dict[str, float]:
        sigma = iv / 100.0 if iv > 1.0 else iv
        t = cls.time_to_expiry(expiry, as_of)
        if spot <= 0 or strike <= 0 or sigma <= 0 or t <= 0:
            return {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}

        r = CONFIG.risk_free_rate if risk_free_rate is None else risk_free_rate
        q = CONFIG.dividend_yield if dividend_yield is None else dividend_yield
        sqrt_t = math.sqrt(t)
        d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
        d2 = d1 - sigma * sqrt_t
        nd1 = cls.normal_pdf(d1)
        disc_q = math.exp(-q * t)
        disc_r = math.exp(-r * t)
        is_call = option_type.upper() == "CE"

        if is_call:
            delta = disc_q * cls.normal_cdf(d1)
            theta_year = (-spot * disc_q * nd1 * sigma / (2.0 * sqrt_t)
                          - r * strike * disc_r * cls.normal_cdf(d2)
                          + q * spot * disc_q * cls.normal_cdf(d1))
        else:
            delta = disc_q * (cls.normal_cdf(d1) - 1.0)
            theta_year = (-spot * disc_q * nd1 * sigma / (2.0 * sqrt_t)
                          + r * strike * disc_r * cls.normal_cdf(-d2)
                          - q * spot * disc_q * cls.normal_cdf(-d1))

        gamma = disc_q * nd1 / (spot * sigma * sqrt_t)
        vega = spot * disc_q * nd1 * sqrt_t / 100.0
        theta = theta_year / 365.0
        return {"delta": delta, "gamma": gamma, "theta": theta, "vega": vega}

    @classmethod
    def ensure_greeks(cls, state: MarketState, q: OptionQuote,
                      as_of: datetime | None = None) -> None:
        if q.iv <= 0 or state.spot <= 0 or not state.expiry:
            return
        if abs(q.delta) > 0 or abs(q.gamma) > 0 or abs(q.theta) > 0 or abs(q.vega) > 0:
            return
        greeks = cls.black_scholes_greeks(
            state.spot, q.strike, q.iv, q.option_type, state.expiry, as_of=as_of
        )
        q.delta = greeks["delta"]
        q.gamma = greeks["gamma"]
        q.theta = greeks["theta"]
        q.vega = greeks["vega"]

    @classmethod
    def black_scholes_price(cls, spot: float, strike: float, vol: float,
                            option_type: str, expiry: str,
                            risk_free_rate: float | None = None,
                            dividend_yield: float | None = None,
                            as_of: datetime | None = None) -> float:
        sigma = vol / 100.0 if vol > 1.0 else vol
        t = cls.time_to_expiry(expiry, as_of)
        if spot <= 0 or strike <= 0 or sigma <= 0 or t <= 0:
            return cls.intrinsic(spot, strike, option_type)

        r = CONFIG.risk_free_rate if risk_free_rate is None else risk_free_rate
        q = CONFIG.dividend_yield if dividend_yield is None else dividend_yield
        sqrt_t = math.sqrt(t)
        d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
        d2 = d1 - sigma * sqrt_t
        disc_q = math.exp(-q * t)
        disc_r = math.exp(-r * t)
        if option_type.upper() == "CE":
            return spot * disc_q * cls.normal_cdf(d1) - strike * disc_r * cls.normal_cdf(d2)
        return strike * disc_r * cls.normal_cdf(-d2) - spot * disc_q * cls.normal_cdf(-d1)

    @classmethod
    def fair_value_proxy(cls, state: MarketState, q: OptionQuote,
                         as_of: datetime | None = None) -> float:
        """Research fair value using timestamp-aware RV and the supplied valuation time."""
        rv = cls.realized_vol(
            state.spot_history, observations=state.spot_observations
        )
        iv = q.iv / 100.0 if q.iv > 1 else q.iv
        vol = max(iv, rv, 0.05)
        return cls.black_scholes_price(
            state.spot, q.strike, vol, q.option_type, state.expiry or "",
            as_of=as_of,
        )

    @staticmethod
    def executable_entry_ev(probability: float, entry: float, stop: float,
                            target: float, spread: float) -> tuple[float, float]:
        """Estimate EV from the executable ask and the stop/target derived from it."""
        win = max(0.0, target - entry)
        loss = max(0.0, entry - stop)
        ev = probability * win - (1.0 - probability) * loss
        net_ev = ev - max(0.0, spread) * 0.5 - max(0.0, entry) * 0.002
        return ev, net_ev

    @staticmethod
    def _score_components(mispricing: float, probability: float, iv: float, rv: float,
                          oi_change: float, oi: float, volume: float, delta: float) -> dict[str, float]:
        valuation = max(0.0, min(25.0, 12.5 + 25.0 * mispricing))
        probability_score = max(0.0, min(20.0, 40.0 * (probability - 0.50)))
        if rv > 0 and iv > 0:
            ratio = iv / rv
            volatility = max(0.0, 15.0 - abs(math.log(ratio)) * 8.0)
        else:
            volatility = 7.5
        participation = min(15.0, abs(oi_change) / max(oi, 1.0) * 150.0)
        volume_score = min(10.0, math.log1p(max(volume, 0.0)) / 10.0)
        greek_score = min(15.0, abs(delta) * 15.0)
        return {"valuation": valuation, "probability": probability_score, "volatility": volatility,
                "participation": participation, "volume": volume_score, "greeks": greek_score}

    @classmethod
    def _score(cls, components: dict[str, float], learner=None) -> float:
        weighted = sum(value * (learner.weight(name) if learner else 1.0)
                       for name, value in components.items())
        weight_sum = sum((learner.weight(name) if learner else 1.0) for name in components) or 1.0
        return weighted / weight_sum * 6.0

    @staticmethod
    def _unique_prices(prices: list[float]) -> list[float]:
        out = []
        for price in prices:
            if price > 0 and (not out or price != out[-1]):
                out.append(price)
        return out

    @staticmethod
    def _phase_series(state: MarketState) -> tuple[list[float], list[float]]:
        observations = getattr(state, "spot_observations", [])
        if len(observations) >= 12:
            latest = observations[-1][0]
            recent_obs = [(ts, price) for ts, price in observations if (latest - ts).total_seconds() <= 300]
            if len(recent_obs) >= 12:
                fast_obs = [(ts, price) for ts, price in recent_obs if (latest - ts).total_seconds() <= 60]
                recent = [price for _, price in recent_obs]
                fast = [price for _, price in fast_obs] if len(fast_obs) >= 5 else recent[-5:]
                return QuantEngine._unique_prices(recent), QuantEngine._unique_prices(fast)
        poll_seconds = max(CONFIG.poll_seconds, 0.5)
        regime_points = max(12, min(150, round(300.0 / poll_seconds)))
        fast_points = max(5, min(60, round(60.0 / poll_seconds)))
        prices = QuantEngine._unique_prices(state.spot_history)[-regime_points:]
        return prices, prices[-min(fast_points, len(prices)):]


    @classmethod
    def market_phase(cls, state: MarketState) -> tuple[str, str, float]:
        """Classify spot using elapsed-time windows when timestamps exist.

        Untimestamped history is legacy/test data, so it is interpreted by the
        shape of the available series rather than pretending every point is a
        live 2-second observation.
        """
        recent, fast = cls._phase_series(state)
        if len(recent) < 12:
            return "INSUFFICIENT_DATA", "NEUTRAL", 0.0

        base = max(recent[0], 1e-9)
        range_pct = (max(recent) - min(recent)) / base
        net_recent = (recent[-1] - recent[0]) / base
        net_fast = (fast[-1] - fast[0]) / max(fast[0], 1e-9)
        direction = (
            "BULLISH" if net_recent > 0.00025
            else "BEARISH" if net_recent < -0.00025
            else "NEUTRAL"
        )

        has_real_timestamps = len(getattr(state, "spot_observations", [])) >= 12

        if has_real_timestamps:
            # A broad move can be real directional development even when the
            # final 60-second window is still noisy. Efficiency measures how
            # much of the travelled distance contributed to net movement.
            deltas = [recent[i] - recent[i - 1] for i in range(1, len(recent))]
            total_abs_move = sum(abs(d) for d in deltas)
            efficiency = abs(recent[-1] - recent[0]) / total_abs_move if total_abs_move > 0 else 0.0
            if abs(net_fast) >= CONFIG.phase_breakout_move_pct:
                confidence = min(0.98, 0.65 + abs(net_fast) * 60.0)
                return (
                    "BREAKOUT" if abs(net_fast) < 0.005 else "EXTENDED",
                    "BULLISH" if net_fast > 0 else "BEARISH",
                    confidence,
                )
            if abs(net_fast) >= CONFIG.phase_early_move_pct:
                confidence = min(0.95, 0.60 + abs(net_fast) * 80.0)
                return (
                    "EARLY_CONFIRMATION",
                    "BULLISH" if net_fast > 0 else "BEARISH",
                    confidence,
                )
            # Do not wait for a full one-minute threshold when the 5-minute
            # regime is already directional and sufficiently efficient. The
            # fast window must at least agree in direction; otherwise remain
            # strict and classify the market as accumulation/transition.
            if (
                abs(net_recent) >= CONFIG.phase_early_move_pct
                and efficiency >= 0.35
                and net_fast * net_recent > 0
                and abs(net_fast) >= 0.00005
            ):
                confidence = min(0.92, 0.58 + efficiency * 0.25 + abs(net_recent) * 50.0)
                return (
                    "EARLY_CONFIRMATION",
                    "BULLISH" if net_recent > 0 else "BEARISH",
                    confidence,
                )

            if range_pct <= 0.0035 and abs(net_recent) <= 0.0012:
                confidence = min(0.95, 0.55 + max(0.0, 0.0035 - range_pct) * 60.0)
                return "ACCUMULATION", direction, confidence
            return "TRANSITION", direction, 0.50

        history_len = len(recent)
        poll_seconds = max(CONFIG.poll_seconds, 0.5)
        fast_points = max(5, min(60, round(60.0 / poll_seconds)))

        # Compact 12-point histories are classified from their overall shape.
        # A narrow range with small net drift is accumulation.
        if history_len <= 16:
            # Accumulation is characterized by compression plus repeated
            # directional reversals, not merely a small net move.
            deltas = [recent[i] - recent[i - 1] for i in range(1, len(recent))]
            signs = [1 if d > 0 else -1 if d < 0 else 0 for d in deltas]
            nonzero_signs = [s for s in signs if s]
            sign_changes = sum(
                nonzero_signs[i] != nonzero_signs[i - 1]
                for i in range(1, len(nonzero_signs))
            )
            if (
                range_pct <= 0.0035
                and abs(net_recent) <= 0.0015
                and sign_changes >= 2
            ):
                confidence = min(0.95, 0.55 + max(0.0, 0.0035 - range_pct) * 60.0)
                return "ACCUMULATION", direction, confidence

            # Sustained directional move over the compact history is early
            # confirmation; this keeps short legacy fixtures meaningful.
            if abs(net_recent) >= CONFIG.phase_early_move_pct:
                confidence = min(0.95, 0.60 + abs(net_recent) * 80.0)
                return "EARLY_CONFIRMATION", direction, confidence

            return "TRANSITION", direction, 0.50

        # For longer untimestamped histories, a full one-minute move only counts
        # as confirmation when there is enough history to establish that window.
        if history_len >= fast_points:
            legacy_fast = recent[-fast_points:]
            legacy_fast_move = (legacy_fast[-1] - legacy_fast[0]) / max(legacy_fast[0], 1e-9)
            if abs(legacy_fast_move) >= CONFIG.phase_breakout_move_pct:
                confidence = min(0.98, 0.65 + abs(legacy_fast_move) * 60.0)
                return (
                    "BREAKOUT" if abs(legacy_fast_move) < 0.005 else "EXTENDED",
                    "BULLISH" if legacy_fast_move > 0 else "BEARISH",
                    confidence,
                )
            if abs(legacy_fast_move) >= CONFIG.phase_early_move_pct:
                confidence = min(0.95, 0.60 + abs(legacy_fast_move) * 80.0)
                return (
                    "EARLY_CONFIRMATION",
                    "BULLISH" if legacy_fast_move > 0 else "BEARISH",
                    confidence,
                )

        if range_pct <= 0.0035 and abs(net_recent) <= 0.0012:
            confidence = min(0.95, 0.55 + max(0.0, 0.0035 - range_pct) * 60.0)
            return "ACCUMULATION", direction, confidence
        return "TRANSITION", direction, 0.50

    @classmethod
    def phase_metrics(cls, state: MarketState) -> dict[str, float | int | str]:
        recent, fast = cls._phase_series(state)
        if len(recent) < 12:
            return {
                "spot_points": len(recent), "fast_move_pct": 0.0,
                "regime_move_pct": 0.0, "regime_range_pct": 0.0,
                "directional_efficiency": 0.0,
            }
        base = max(recent[0], 1e-9)
        fast_base = max(fast[0], 1e-9)
        deltas = [recent[i] - recent[i - 1] for i in range(1, len(recent))]
        signs = [1 if d > 0 else -1 if d < 0 else 0 for d in deltas]
        nonzero_signs = [s for s in signs if s]
        total_abs_move = sum(abs(d) for d in deltas)
        directional_efficiency = (
            abs(recent[-1] - recent[0]) / total_abs_move
            if total_abs_move > 0 else 0.0
        )
        sign_changes = sum(
            nonzero_signs[i] != nonzero_signs[i - 1]
            for i in range(1, len(nonzero_signs))
        )
        return {
            "spot_points": len(recent),
            "fast_points": len(fast),
            "fast_move_pct": (fast[-1] - fast[0]) / fast_base,
            "fast_range_pct": (max(fast) - min(fast)) / fast_base,
            "regime_move_pct": (recent[-1] - recent[0]) / base,
            "regime_range_pct": (max(recent) - min(recent)) / base,
            "directional_efficiency": directional_efficiency,
            "sign_changes": sign_changes,
            "early_threshold_pct": CONFIG.phase_early_move_pct,
            "breakout_threshold_pct": CONFIG.phase_breakout_move_pct,
        }

    @classmethod
    def evaluate_diagnostic(cls, state: MarketState, q: OptionQuote, risk_per_share: float,
                            target_multiple: float | None = None, learner=None,
                            as_of: datetime | None = None) -> tuple[TradeSignal | None, str, dict]:
        as_of = cls._normalize_as_of(as_of or state.timestamp)
        target_multiple = CONFIG.reward_risk if target_multiple is None else target_multiple
        metrics = cls.phase_metrics(state)
        if state.market_regime != "UNKNOWN":
            phase = state.market_regime
            direction = state.market_regime_direction
            phase_confidence = state.market_regime_confidence
            regime_entry_allowed = state.market_regime_entry_allowed is True
        else:
            phase, direction, phase_confidence = cls.market_phase(state)
            regime_entry_allowed = phase in {"EARLY_CONFIRMATION", "BREAKOUT"}
        metrics.update({
            "phase": phase, "direction": direction,
            "phase_confidence": phase_confidence,
            "regime_entry_allowed": regime_entry_allowed,
        })
        gates: dict[str, bool] = {}

        def reject(gate: str, reason: str, extra: dict | None = None):
            gates[gate] = False
            result = dict(metrics)
            if extra:
                result.update(extra)
            result["gate_results"] = dict(gates)
            result["blocking_reason"] = reason
            return None, reason, result

        def passed(gate: str):
            gates[gate] = True

        if q.ltp <= 0:
            return reject("valid_ltp", "INVALID_LTP")
        passed("valid_ltp")

        if q.bid <= 0 or q.ask <= 0:
            return reject("valid_bid_ask", "INVALID_BID_ASK")
        passed("valid_bid_ask")

        if q.spread_pct > CONFIG.max_spread_pct:
            return reject("spread_limit", "SPREAD_TOO_WIDE", {"spread_pct": q.spread_pct})
        passed("spread_limit")

        # Hard market-regime gates run before fair value, probability and EV.
        # This makes the audit truthful: no mathematical edge is evaluated while
        # the market is still in accumulation or moving against the option side.
        if not regime_entry_allowed:
            return reject("market_phase", "MARKET_PHASE_WAIT")
        passed("market_phase")

        aligned = "BULLISH" if q.option_type == "CE" else "BEARISH"
        if direction not in {"NEUTRAL", aligned}:
            return reject("direction_alignment", "DIRECTION_MISMATCH", {"required_direction": aligned})
        passed("direction_alignment")

        cls.ensure_greeks(state, q, as_of=as_of)
        fair = cls.fair_value_proxy(state, q, as_of=as_of)
        rv = cls.realized_vol(
            state.spot_history, observations=state.spot_observations
        )
        iv = q.iv / 100.0 if q.iv > 1 else q.iv
        if iv <= 0:
            return reject("iv_available", "IV_MISSING", {"fair": fair, "iv": iv})
        passed("iv_available")

        vol = max(rv, iv, 0.05)
        if rv <= 0:
            return reject("realized_volatility", "RV_INSUFFICIENT", {"fair": fair, "iv": iv, "rv": rv})
        passed("realized_volatility")

        session_start = as_of.replace(hour=9, minute=30, second=0, microsecond=0)
        session_end = as_of.replace(hour=15, minute=15, second=0, microsecond=0)
        minutes = (
            345.0 if as_of < session_start
            else max(5.0, (session_end - as_of).total_seconds() / 60.0)
        )

        p_spot = cls.probability_above(state.spot, q.strike, vol, minutes)
        if q.option_type == "PE":
            p_spot = 1.0 - p_spot
        if direction == aligned:
            p_spot += 0.05 * phase_confidence
        elif direction != "NEUTRAL":
            p_spot -= 0.05 * phase_confidence

        mispricing = (fair - q.ltp) / q.ltp
        probability = min(0.90, max(0.10, 0.50 + 0.20 * (p_spot - 0.50) +
                                    0.20 * max(-0.5, min(0.5, mispricing))))
        if learner:
            probability = learner.probability(probability)
        if probability < 0.55:
            return reject("probability_threshold", "PROBABILITY_BELOW_55",
                          {"probability": probability, "fair": fair, "mispricing": mispricing})
        passed("probability_threshold")

        if not q.atr_ready or not math.isfinite(q.atr_5m) or q.atr_5m <= 0:
            return reject("option_premium_atr", "OPTION_ATR_NOT_READY", {
                "atr": q.atr_5m, "atr_bars_used": q.atr_bars_used,
                "atr_reason": q.atr_reason,
            })
        try:
            entry = q.ask
            stop, target = calculate_atr_stop_target(
                entry, q.atr_5m, CONFIG.option_atr_multiplier, target_multiple
            )
        except ValueError as atr_exc:
            return reject("option_premium_atr", "OPTION_ATR_INVALID", {
                "atr": q.atr_5m, "atr_reason": str(atr_exc),
            })
        ev, net_ev = cls.executable_entry_ev(probability, entry, stop, target, q.spread)
        metrics.update({
            "probability": probability,
            "fair": fair,
            "mispricing": mispricing,
            "entry_price_basis": "ASK",
            "entry_price": entry,
            "option_atr_5m": q.atr_5m,
            "option_atr_period": CONFIG.option_atr_period,
            "option_atr_bars_used": q.atr_bars_used,
            "stop_model": "OPTION_PREMIUM_ATR",
            "atr_multiplier": CONFIG.option_atr_multiplier,
            "stop_price": stop,
            "target_price": target,
            "expected_value": ev,
            "net_expected_value": net_ev,
        })
        if net_ev < 0:
            return reject("net_expected_value", "NEGATIVE_NET_EV")
        passed("net_expected_value")
        metrics["gate_results"] = dict(gates)

        components = cls._score_components(mispricing, probability, iv, rv, q.oi_change, q.oi, q.volume, q.delta)
        score = cls._score(components, learner)
        checks = {
            "Mathematical valuation": fair >= q.ltp,
            "Probability evidence": probability >= 0.55,
            "IV / RV data": iv > 0 and rv > 0,
            "OI activity": abs(q.oi_change) > 0,
            "Volume activity": q.volume > 0,
            "Greeks available": abs(q.delta) > 0 or abs(q.gamma) > 0,
            "Positive net EV": net_ev >= 0,
            "Spread within limit": q.spread_pct <= CONFIG.max_spread_pct,
            "Entry phase": regime_entry_allowed,
            "Direction aligned": direction == "NEUTRAL" or direction == aligned,
            "Option premium ATR": q.atr_ready and q.atr_5m > 0,
        }
        # Every item displayed in the entry checklist is a mandatory gate.
        # Keep the existing formulas/thresholds; fail closed if any check is false.
        metrics["checks"] = dict(checks)
        checklist_reasons = {
            "Mathematical valuation": ("mathematical_valuation", "FAIR_VALUE_BELOW_MARKET"),
            "Probability evidence": ("probability_evidence", "PROBABILITY_CHECK_FAILED"),
            "IV / RV data": ("iv_rv_data", "IV_RV_CHECK_FAILED"),
            "OI activity": ("oi_activity", "OI_ACTIVITY_MISSING"),
            "Volume activity": ("volume_activity", "VOLUME_ACTIVITY_MISSING"),
            "Greeks available": ("greeks_available", "GREEKS_MISSING"),
            "Positive net EV": ("positive_net_ev", "NON_POSITIVE_NET_EV"),
            "Spread within limit": ("spread_within_limit", "SPREAD_TOO_WIDE"),
            "Entry phase": ("entry_phase", "MARKET_PHASE_WAIT"),
            "Direction aligned": ("direction_aligned", "DIRECTION_MISMATCH"),
            "Option premium ATR": ("option_premium_atr", "OPTION_ATR_NOT_READY"),
        }
        for label, (gate, reason) in checklist_reasons.items():
            if not checks[label]:
                extra = {
                    "failed_check": label,
                    "checks": dict(checks),
                    "fair": fair,
                    "ltp": q.ltp,
                    "probability": probability,
                    "net_expected_value": net_ev,
                }
                return reject(gate, reason, extra)
            passed(gate)
        metrics["gate_results"] = dict(gates)
        return TradeSignal(
            action="BUY", option_type=q.option_type, strike=q.strike,
            security_id=q.security_id, symbol=q.symbol, entry=q.ask,
            stop=stop, target=target, quantity=0, probability=probability,
            fair_value=fair, expected_value=ev, net_expected_value=net_ev,
            reason=f"phase={phase}, direction={direction}, phase_conf={phase_confidence:.2f}, "
                   f"score={score:.1f}/100, prob={probability:.2%}, fair={fair:.2f}, netEV={net_ev:.2f}, "
                   f"option_ATR14_5m={q.atr_5m:.2f}, stop={stop:.2f}, target={target:.2f}",
            score=score, checks=checks, score_components=components,
            market_phase=phase, direction_bias=direction,
            stop_model="OPTION_PREMIUM_ATR", atr_value=q.atr_5m,
            atr_period=CONFIG.option_atr_period, atr_interval="5minute",
            reward_risk=target_multiple,
        ), "SIGNAL_READY", metrics

    @classmethod
    def evaluate(cls, state: MarketState, q: OptionQuote, risk_per_share: float,
                 target_multiple: float | None = None, learner=None,
                 as_of: datetime | None = None) -> TradeSignal | None:
        signal, _, _ = cls.evaluate_diagnostic(
            state, q, risk_per_share, target_multiple, learner, as_of=as_of
        )
        return signal

    @classmethod
    def best_signal(cls, state: MarketState, min_net_ev: float, learner=None,
                    audit: SignalAudit | None = None,
                    as_of: datetime | None = None) -> TradeSignal | None:
        as_of = cls._normalize_as_of(as_of or state.timestamp)
        candidates = []
        risk_per_share = 0.0  # retained only for evaluate_diagnostic API compatibility; ATR owns risk distance
        if audit is not None:
            audit.total_options = 0
            audit.calls = audit.puts = 0
            audit.candidate_events.clear()
            audit.rejected.clear()
            audit.best_rejected_reason = ""
            audit.best_rejected_symbol = ""
            audit.best_rejected_net_ev = float("-inf")
            if state.market_regime != "UNKNOWN":
                phase, direction, confidence = (
                    state.market_regime, state.market_regime_direction,
                    state.market_regime_confidence,
                )
            else:
                phase, direction, confidence = cls.market_phase(state)
            audit.phase, audit.phase_direction, audit.phase_confidence = phase, direction, confidence
            pm = cls.phase_metrics(state)
            audit.spot_points = int(pm["spot_points"])
            audit.fast_move_pct = float(pm["fast_move_pct"])
            audit.regime_move_pct = float(pm["regime_move_pct"])
            audit.regime_range_pct = float(pm["regime_range_pct"])
            audit.fast_range_pct = float(pm.get("fast_range_pct", 0.0))
            audit.fast_points = int(pm.get("fast_points", 0))
            audit.regime_points = int(pm.get("spot_points", 0))
            audit.directional_efficiency = float(pm.get("directional_efficiency", 0.0))
            audit.sign_changes = int(pm.get("sign_changes", 0))
            audit.early_threshold_pct = float(pm.get("early_threshold_pct", CONFIG.phase_early_move_pct))
            audit.breakout_threshold_pct = float(pm.get("breakout_threshold_pct", CONFIG.phase_breakout_move_pct))

        for q in state.options.values():
            if q.option_type not in {"CE", "PE"}:
                continue
            if audit is not None:
                audit.total_options += 1
                if q.option_type == "CE":
                    audit.calls += 1
                else:
                    audit.puts += 1
            signal, reason, metrics = cls.evaluate_diagnostic(
                state, q, risk_per_share, target_multiple=CONFIG.reward_risk, learner=learner, as_of=as_of
            )
            if audit is not None:
                quote_ts = q.observed_at
                if quote_ts is not None and quote_ts.tzinfo is None:
                    quote_ts = quote_ts.replace(tzinfo=IST)
                quote_ts = cls._normalize_as_of(quote_ts) if quote_ts is not None else None
                quote_age = (
                    max(0.0, (as_of - quote_ts).total_seconds())
                    if quote_ts is not None else None
                )
                eligible = bool(signal and signal.net_expected_value >= min_net_ev)
                audit.candidate_events.append({
                    "security_id": q.security_id,
                    "symbol": q.symbol,
                    "option_type": q.option_type,
                    "strike": q.strike,
                    "expiry": state.expiry,
                    "spot": state.spot,
                    "futures": state.futures if state.futures > 0 else None,
                    "vix": state.vix if state.vix > 0 else None,
                    "option_quote_timestamp": quote_ts.isoformat() if quote_ts else None,
                    "option_quote_age_seconds": quote_age,
                    "ltp": q.ltp,
                    "bid": q.bid,
                    "ask": q.ask,
                    "spread": q.spread,
                    "spread_pct": q.spread_pct,
                    "volume": q.volume,
                    "oi": q.oi,
                    "previous_oi": q.previous_oi,
                    "oi_change": q.oi_change,
                    "iv": q.iv,
                    "delta": q.delta,
                    "gamma": q.gamma,
                    "theta": q.theta,
                    "vega": q.vega,
                    "evaluation_reason": reason,
                    "blocking_reason": (
                        reason if signal is None else
                        "PASS" if eligible else "MIN_NET_EV_NOT_MET"
                    ),
                    "explanation": (
                        f"{q.symbol or f'{q.strike:g}{q.option_type}'}: "
                        f"{reason if signal is None else ('eligible' if eligible else 'net EV below minimum')}; "
                        f"phase={metrics.get('phase', 'UNKNOWN')}, "
                        f"direction={metrics.get('direction', 'NEUTRAL')}, "
                        f"probability={signal.probability if signal else metrics.get('probability')}, "
                        f"netEV={signal.net_expected_value if signal else metrics.get('net_expected_value')}, "
                        f"spread_pct={q.spread_pct}"
                    ),
                    "metrics": dict(metrics),
                    "gate_results": {
                        **dict(metrics.get("gate_results", {})),
                        **({"min_net_ev": eligible} if signal is not None else {}),
                    },
                    "signal_ready": signal is not None,
                    "eligible_for_execution": eligible,
                    "probability": signal.probability if signal else metrics.get("probability"),
                    "fair_value": signal.fair_value if signal else metrics.get("fair"),
                    "expected_value": signal.expected_value if signal else metrics.get("expected_value"),
                    "net_expected_value": signal.net_expected_value if signal else metrics.get("net_expected_value"),
                    "score": signal.score if signal else None,
                    "score_components": dict(signal.score_components) if signal else None,
                    "checks": dict(signal.checks) if signal else None,
                    "market_phase": signal.market_phase if signal else metrics.get("phase"),
                    "direction_bias": signal.direction_bias if signal else metrics.get("direction"),
                    "selected_for_execution": False,
                })
                audit.evaluated += 1
                audit.reject(reason)
                candidate_ev = float(metrics.get("net_expected_value", float("-inf")))
                if candidate_ev > audit.best_rejected_net_ev:
                    audit.best_rejected_net_ev = candidate_ev
                    audit.best_rejected_reason = reason
                    audit.best_rejected_symbol = q.symbol or f"{q.strike:g}{q.option_type}"
                    audit.best_rejected_probability = float(metrics.get("probability", 0.0))
                    audit.best_rejected_phase = str(metrics.get("phase", "UNKNOWN"))
                    audit.best_rejected_direction = str(metrics.get("direction", "NEUTRAL"))
            if signal:
                if audit is not None:
                    audit.eligible_before_min_ev += 1
                if signal.net_expected_value >= min_net_ev:
                    candidates.append(signal)

        if audit is not None:
            audit.final_candidates = len(candidates)
            if candidates:
                audit.rejected.pop("SIGNAL_READY", None)
            if audit.total_options == 0:
                audit.reject("NO_OPTION_CONTRACTS")
            elif (audit.phase in {"EARLY_CONFIRMATION", "BREAKOUT", "BULLISH_TREND", "BEARISH_TREND", "BULLISH_BREAKOUT", "BEARISH_BREAKDOWN"}
                  and audit.eligible_before_min_ev > 0
                  and not candidates):
                audit.reject("MIN_NET_EV_NOT_MET")
        return max(candidates, key=lambda x: (x.net_expected_value, x.score), default=None)
