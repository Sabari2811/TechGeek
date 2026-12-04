import asyncio
import math
import uuid
from datetime import datetime

from .config import CONFIG, IST
from .models import Position, TradeRecord, TradeSignal
from .market import IndstocksClient
from .kill_switch import (
    status as kill_switch_status,
    set_enabled as set_kill_switch,
    is_paper_valuation_hold,
)
from .raw_data import record_audit_event
from .order_journal import record_order_event, unresolved_orders
from .paper_journal import record_paper_trade_event
from .session_state import save_open_position, clear_open_position, load_today, save_today


class ExecutionEngine:
    def __init__(self, client: IndstocksClient):
        self.client = client
        self.position: Position | None = None
        self.closed_trades: list[TradeRecord] = []
        self.runtime_hold_reason = ""

    def _trip_runtime_hold(self, reason: str) -> None:
        """Block subsequent entries even if persisting the kill switch also fails."""
        self.runtime_hold_reason = str(reason).strip()[:300] or "PAPER execution persistence failure"
        try:
            set_kill_switch(True, self.runtime_hold_reason)
        except Exception:
            pass
        try:
            record_audit_event("paper_execution_safety_hold", {
                "reason": self.runtime_hold_reason,
                "runtime_hold": True,
            })
        except Exception:
            pass

    @staticmethod
    def _order_status(order: dict) -> str:
        return str(order.get("status") or order.get("order_status") or "").strip().upper()

    @staticmethod
    def _traded_quantity(order: dict) -> int:
        try:
            value = int(order.get("traded_qty", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            return 0
        return max(0, value)

    async def _find_order(self, order_id: str) -> dict | None:
        # Order IDs are the authoritative correlation key. Matching on a
        # reusable remark/tag can accidentally reconcile a different order.
        orders = await self.client.order_book()
        matches = [o for o in orders if str(o.get("id") or "") == order_id]
        return matches[-1] if matches else None

    async def _live_order(self, txn_type: str, security_id: str, qty: int, price: float, tag: str):
        if qty <= 0:
            raise ValueError("Order quantity must be positive")
        # Persist intent before the network request. If the process crashes or
        # the request times out after the broker accepted it, startup recovery
        # will see an unresolved intent and block entries pending reconciliation.
        record_order_event(tag, "intent", {
            "transaction": txn_type, "security_id": str(security_id),
            "requested_quantity": qty, "limit_price": price,
        })
        try:
            response = await self.client.place_order(txn_type, security_id, qty, price, tag)
        except Exception as exc:
            record_order_event(tag, "submission_uncertain", {"error": str(exc)})
            set_kill_switch(True, f"uncertain broker submission for {tag}")
            raise RuntimeError(
                f"Broker submission outcome uncertain for {tag}; entry kill switch enabled"
            ) from exc
        data = response.get("data", {}) if isinstance(response, dict) else {}
        status = str(data.get("order_status") or "").strip().upper()
        accepted = {"SUCCESS", "INITIATED", "PENDING", "PROCESSING", "QUEUED", "PARTIALLY FILLED"}
        if status not in accepted:
            record_order_event(tag, "terminal_no_fill", {"response_status": status})
            raise RuntimeError(f"Order rejected: {response}")
        order_id = data.get("order_id")
        if not order_id:
            set_kill_switch(True, "broker accepted an order without returning an order ID")
            raise RuntimeError("Broker accepted order but returned no order_id; entry kill switch enabled")
        order_id = str(order_id)
        record_order_event(tag, "broker_order_id_received", {"order_id": order_id, "response_status": status})

        terminal = {
            "SUCCESS", "CANCELLED", "FAILED", "ABORTED", "EXPIRED",
            "PARTIALLY FILLED - CANCELLED", "PARTIALLY FILLED - EXPIRED",
        }
        latest = None
        for attempt in range(10):
            try:
                latest = await self._find_order(order_id)
            except Exception as exc:
                record_order_event(tag, "reconciliation_error", {
                    "order_id": order_id, "error": str(exc), "attempt": attempt + 1,
                })
                set_kill_switch(True, f"order-book reconciliation failed for {order_id}")
                raise RuntimeError(
                    f"Cannot reconcile broker order {order_id}; entry kill switch enabled"
                ) from exc
            if latest:
                latest_status = self._order_status(latest)
                traded_qty = self._traded_quantity(latest)
                if latest_status in terminal:
                    if traded_qty > 0:
                        event = "terminal_filled" if traded_qty >= qty else "terminal_partial_fill"
                        record_order_event(tag, event, {
                            "order_id": order_id, "status": latest_status,
                            "traded_quantity": traded_qty,
                            "traded_price": latest.get("traded_price"),
                        })
                        return latest
                    record_order_event(tag, "terminal_no_fill", {"order_id": order_id, "status": latest_status})
                    raise RuntimeError(f"Order finished without a fill: {latest_status}")
                # SUCCESS is terminal in some provider responses, but only
                # the order-book record is trusted for traded quantity.
            await asyncio.sleep(0.5)

        # Cancel the unfilled remainder, then reconcile again. A cancel request
        # is not itself proof that the order is terminal or that no more fills
        # can arrive.
        try:
            latest = await self._find_order(order_id)
        except Exception as exc:
            record_order_event(tag, "reconciliation_error", {"order_id": order_id, "error": str(exc)})
            set_kill_switch(True, f"order-book reconciliation failed for {order_id}")
            raise RuntimeError(
                f"Cannot reconcile broker order {order_id} before cancellation; entry kill switch enabled"
            ) from exc
        if latest and self._order_status(latest) not in terminal:
            try:
                await self.client.cancel_order(order_id)
            except Exception as exc:
                set_kill_switch(True, f"unresolved order {order_id}; cancellation failed")
                raise RuntimeError(
                    f"Order state unresolved after reconciliation timeout; cancellation failed "
                    f"(order_id={order_id}): {exc}"
                ) from exc

        for attempt in range(4):
            try:
                latest = await self._find_order(order_id)
            except Exception as exc:
                record_order_event(tag, "reconciliation_error", {
                    "order_id": order_id, "error": str(exc), "after_cancel_attempt": attempt + 1,
                })
                set_kill_switch(True, f"order-book reconciliation failed for {order_id} after cancel")
                raise RuntimeError(
                    f"Cannot confirm order {order_id} after cancellation; entry kill switch enabled"
                ) from exc
            if latest and self._order_status(latest) in terminal:
                traded_qty = self._traded_quantity(latest)
                if traded_qty > 0:
                    event = "terminal_filled" if traded_qty >= qty else "terminal_partial_fill"
                    record_order_event(tag, event, {
                        "order_id": order_id, "status": self._order_status(latest),
                        "traded_quantity": traded_qty,
                        "traded_price": latest.get("traded_price"),
                    })
                    return latest
                record_order_event(tag, "terminal_no_fill", {"order_id": order_id, "status": self._order_status(latest)})
                raise RuntimeError(f"Order finished without a fill: {self._order_status(latest)}")
            await asyncio.sleep(0.25)

        traded_qty = self._traded_quantity(latest or {})
        set_kill_switch(True, f"unresolved order {order_id}; manual reconciliation required")
        raise RuntimeError(
            f"Order state unresolved after cancellation; refusing to assume it is closed "
            f"(order_id={order_id}, observed_traded_qty={traded_qty})"
        )

    @staticmethod
    def _validate_mandatory_checks(signal: TradeSignal) -> None:
        if not isinstance(signal, TradeSignal):
            raise TypeError("Entry blocked: signal must be a TradeSignal")

        numeric_fields = (
            "strike", "entry", "stop", "target", "probability",
            "fair_value", "expected_value", "net_expected_value",
            "score", "reward_risk",
        )
        invalid_numeric = []
        for name in numeric_fields:
            value = getattr(signal, name, None)
            if (not isinstance(value, (int, float)) or isinstance(value, bool)
                    or not math.isfinite(value)):
                invalid_numeric.append(name)
        if invalid_numeric:
            raise RuntimeError(
                "Entry blocked: signal contains non-finite or non-numeric values: "
                + ", ".join(invalid_numeric)
            )
        if str(signal.action or "").strip().upper() != "BUY":
            raise RuntimeError("Entry blocked: only BUY option signals are supported")
        if str(signal.option_type or "").strip().upper() not in {"CE", "PE"}:
            raise RuntimeError("Entry blocked: option type must be CE or PE")
        if not str(signal.security_id or "").strip() or not str(signal.symbol or "").strip():
            raise RuntimeError("Entry blocked: exact option contract identity is missing")
        if signal.strike <= 0 or signal.fair_value <= 0:
            raise RuntimeError("Entry blocked: strike and fair value must be positive")
        if not (0 < signal.stop < signal.entry < signal.target):
            raise RuntimeError("Entry blocked: price levels must satisfy 0 < stop < entry < target")
        if not 0 <= signal.probability <= 1:
            raise RuntimeError("Entry blocked: probability must be between 0 and 1")
        if signal.net_expected_value <= 0:
            raise RuntimeError("Entry blocked: net expected value must be positive")
        if signal.reward_risk <= 0:
            raise RuntimeError("Entry blocked: reward/risk must be positive")
        if not isinstance(signal.checks, dict):
            raise RuntimeError("Entry blocked: mandatory checklist is malformed")

        required = (
            "Mathematical valuation",
            "Probability evidence",
            "IV / RV data",
            "OI activity",
            "Volume activity",
            "Greeks available",
            "Positive net EV",
            "Spread within limit",
            "Entry phase",
            "Direction aligned",
            "Liquidity / spread",
            "Option quote freshness",
            "Quote source consistency",
            "Microstructure confirmation",
            "Risk / session",
        )
        checks = signal.checks or {}
        if signal.stop_model == "OPTION_PREMIUM_ATR":
            required = required + ("Option premium ATR",)
            if (not isinstance(signal.atr_value, (int, float))
                    or not math.isfinite(signal.atr_value) or signal.atr_value <= 0
                    or signal.atr_period != getattr(CONFIG, "option_atr_period", 14)
                    or signal.atr_interval != "5minute"
                    or not (0 < signal.stop < signal.entry < signal.target)):
                raise RuntimeError("Entry blocked: invalid option-premium ATR stop model")
        failed = [name for name in required if checks.get(name) is not True]
        if failed:
            raise RuntimeError(
                "Entry blocked: mandatory checklist failed or missing: "
                + ", ".join(failed)
            )

    async def enter(self, signal: TradeSignal, quantity: int) -> Position:
        if CONFIG.mode != "PAPER" or CONFIG.live_enabled():
            raise RuntimeError("Entry blocked: this application permits PAPER simulation only; broker routing is disabled")
        if self.runtime_hold_reason:
            raise RuntimeError(f"Entry blocked by in-process PAPER safety hold: {self.runtime_hold_reason}")
        kill_enabled, kill_reason = kill_switch_status()
        paper_valuation_override = (
            kill_enabled
            and CONFIG.mode == "PAPER"
            and not CONFIG.live_enabled()
            and is_paper_valuation_hold(kill_reason)
        )
        if kill_enabled and not paper_valuation_override:
            raise RuntimeError(f"Entry blocked by persistent kill switch: {kill_reason}")
        if paper_valuation_override:
            # The override is deliberately narrow: unresolved broker-order
            # intents still block PAPER entries, and no broker order is sent.
            unresolved = unresolved_orders()
            if unresolved:
                raise RuntimeError(
                    "Entry blocked: unresolved order journal remains under PAPER valuation-hold override"
                )
        if self.position is not None:
            raise RuntimeError("Cannot enter: a position is already open")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("Entry quantity must be a positive integer")
        # Defense in depth: no caller may bypass the mathematical/strategy checklist.
        self._validate_mandatory_checks(signal)
        signal.quantity = quantity
        entry, qty = signal.entry, quantity
        if CONFIG.live_enabled():
            tag = f"quantnifty/entry-{uuid.uuid4().hex[:12]}"
            order = await self._live_order("BUY", signal.security_id, quantity, signal.entry, tag)
            traded_qty = self._traded_quantity(order)
            if traded_qty <= 0:
                raise RuntimeError("Entry order accepted but not filled")
            if traded_qty > quantity:
                raise RuntimeError("Broker-reported entry fill exceeds requested quantity")
            entry = float(order.get("traded_price") or signal.entry)
            qty = traded_qty
        signal.quantity = qty
        self.position = Position(
            signal=signal,
            entry_price=entry,
            quantity=qty,
            opened_at=datetime.now(IST),
            current_price=entry,
        )
        if CONFIG.mode == "PAPER" and not CONFIG.live_enabled():
            try:
                save_open_position(self.position, self.position.opened_at.date())
            except Exception as exc:
                self._trip_runtime_hold("failed to persist open PAPER position")
                raise RuntimeError(
                    "Open PAPER position could not be durably persisted; entry kill switch enabled"
                ) from exc
        try:
            if CONFIG.mode == "PAPER" and not CONFIG.live_enabled():
                trade_id = f"{signal.security_id}:{self.position.opened_at.isoformat()}"
                record_paper_trade_event(trade_id, "paper_entry_filled", {
                    "side": "BUY", "symbol": signal.symbol, "security_id": signal.security_id,
                    "option_type": signal.option_type, "strike": signal.strike,
                    "quantity": qty, "fill_price": entry, "price_basis": "ASK",
                    "stop_price": signal.stop, "target_price": signal.target,
                    "probability": signal.probability, "fair_value": signal.fair_value,
                    "expected_value": signal.expected_value, "net_expected_value": signal.net_expected_value,
                    "score": signal.score, "score_components": signal.score_components,
                    "checks": signal.checks, "signal_reason": signal.reason,
                    "market_phase": signal.market_phase, "direction_bias": signal.direction_bias,
                    "stop_model": signal.stop_model, "option_atr": signal.atr_value,
                    "atr_period": signal.atr_period, "atr_interval": signal.atr_interval,
                    "reward_risk": signal.reward_risk,
                    "position_opened_at": self.position.opened_at.isoformat(),
                })
                record_audit_event("paper_order_simulated", {
                    "side": "BUY",
                    "simulated": True,
                    "broker_order_submitted": False,
                    "fill_model": "BUY_AT_OPTION_ASK",
                    "price_basis": "ASK",
                    "symbol": signal.symbol,
                    "security_id": signal.security_id,
                    "option_type": signal.option_type,
                    "strike": signal.strike,
                    "quantity": qty,
                    "fill_price": entry,
                    "notional": entry * qty,
                    "position_opened_at": self.position.opened_at.isoformat(),
                    "stop_price": signal.stop,
                    "target_price": signal.target,
                    "stop_model": signal.stop_model,
                    "option_atr": signal.atr_value,
                    "atr_period": signal.atr_period,
                    "atr_interval": signal.atr_interval,
                    "reward_risk": signal.reward_risk,
                    "probability": signal.probability,
                    "fair_value": signal.fair_value,
                    "expected_value": signal.expected_value,
                    "net_expected_value": signal.net_expected_value,
                    "score": signal.score,
                    "score_components": signal.score_components,
                    "market_phase": signal.market_phase,
                    "direction_bias": signal.direction_bias,
                    "signal_reason": signal.reason,
                    "checks": signal.checks,
                    "charges_status": "NOT_ESTIMATED",
                })
            record_audit_event("entry_filled", {
                "symbol": signal.symbol,
                "security_id": signal.security_id,
                "option_type": signal.option_type,
                "strike": signal.strike,
                "entry_price": entry,
                "requested_quantity": quantity,
                "filled_quantity": qty,
                "position_opened_at": self.position.opened_at.isoformat(),
                "stop_price": signal.stop,
                "target_price": signal.target,
                "stop_model": signal.stop_model,
                "option_atr": signal.atr_value,
                "atr_period": signal.atr_period,
                "atr_interval": signal.atr_interval,
                "reward_risk": signal.reward_risk,
                "mode": CONFIG.mode,
            })
        except Exception as exc:
            self._trip_runtime_hold(f"PAPER entry journal/audit persistence failed: {type(exc).__name__}")
            # The position was already durably persisted. Return it as open and
            # keep managing exits; the safety hold prevents subsequent entries.
            return self.position

        return self.position

    def _record_exit_events(self, p, traded_qty, fill_price, reason, price_basis) -> None:
        try:
            if CONFIG.mode == "PAPER" and not CONFIG.live_enabled():
                trade_id = f"{p.signal.security_id}:{p.opened_at.isoformat()}"
                record_paper_trade_event(trade_id, "paper_exit_filled", {
                    "side": "SELL", "symbol": p.signal.symbol, "security_id": p.signal.security_id,
                    "option_type": p.signal.option_type, "strike": p.signal.strike,
                    "quantity": traded_qty, "fill_price": fill_price, "price_basis": price_basis,
                    "exit_reason": reason, "entry_price": p.entry_price,
                    "gross_pnl_for_fill": (fill_price - p.entry_price) * traded_qty,
                    "remaining_quantity": p.quantity, "stop_price": p.signal.stop,
                    "target_price": p.signal.target, "position_opened_at": p.opened_at.isoformat(),
                })
                record_audit_event("paper_order_simulated", {
                    "side": "SELL",
                    "simulated": True,
                    "broker_order_submitted": False,
                    "fill_model": "SELL_AT_FRESH_BID" if price_basis == "BID" else "SELL_AT_LTP_ESTIMATE",
                    "price_basis": price_basis,
                    "symbol": p.signal.symbol,
                    "security_id": p.signal.security_id,
                    "option_type": p.signal.option_type,
                    "strike": p.signal.strike,
                    "quantity": traded_qty,
                    "fill_price": fill_price,
                    "notional": fill_price * traded_qty,
                    "exit_reason": reason,
                    "position_opened_at": p.opened_at.isoformat(),
                    "gross_pnl_for_fill": (fill_price - p.entry_price) * traded_qty,
                    "charges_status": "NOT_ESTIMATED",
                })
            record_audit_event("exit_fill", {
                "symbol": p.signal.symbol,
                "security_id": p.signal.security_id,
                "reason": reason,
                "fill_price": fill_price,
                "filled_quantity": traded_qty,
                "remaining_quantity": p.quantity,
                "cumulative_exit_quantity": p.exit_filled_quantity,
                "cumulative_exit_proceeds": p.exit_proceeds,
                "position_opened_at": p.opened_at.isoformat(),
                "entry_price": p.entry_price,
                "initial_quantity": p.initial_quantity,
                "gross_pnl_for_fill": (fill_price - p.entry_price) * traded_qty,
                "cumulative_gross_pnl": p.exit_proceeds - p.entry_price * p.exit_filled_quantity,
                "estimated_charges": None,
                "net_pnl": None,
                "charges_status": "NOT_ESTIMATED",
                "stop_price": p.signal.stop,
                "target_price": p.signal.target,
                "mode": CONFIG.mode,
                "price_basis": price_basis,
                "pnl_quality": "ESTIMATED" if price_basis == "LTP_ESTIMATE" else ("BROKER_REPORTED" if CONFIG.live_enabled() else "PAPER_SIMULATED"),
            })
        except Exception as exc:
            self._trip_runtime_hold(
                f"PAPER exit journal/audit persistence failed: {type(exc).__name__}"
            )

    async def exit(self, price: float, reason: str, price_basis: str = "UNSPECIFIED") -> Position | None:
        if not self.position:
            return None
        try:
            price = float(price)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Exit price must be a positive finite number") from exc
        if not math.isfinite(price) or price <= 0:
            raise ValueError("Exit price must be a positive finite number")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Exit reason is required")
        if not isinstance(price_basis, str) or price_basis not in {"BID", "LTP_ESTIMATE", "UNSPECIFIED"}:
            raise ValueError("Exit price basis must be BID, LTP_ESTIMATE, or UNSPECIFIED")
        p = self.position
        requested_qty = p.quantity
        old_position_state = (
            p.quantity, p.exit_filled_quantity, p.exit_proceeds,
            p.exit_order_count, p.exit_reason, p.exit_price,
        )
        if requested_qty <= 0:
            raise RuntimeError("Cannot exit a position with no remaining quantity")

        if CONFIG.live_enabled():
            tag = f"quantnifty/exit-{uuid.uuid4().hex[:12]}"
            order = await self._live_order("SELL", p.signal.security_id, requested_qty, price, tag)
            traded_qty = self._traded_quantity(order)
            if traded_qty <= 0:
                raise RuntimeError("Exit order accepted but not filled")
            if traded_qty > requested_qty:
                raise RuntimeError("Broker-reported exit fill exceeds remaining position quantity")
            fill_price = float(order.get("traded_price") or price)
        else:
            traded_qty = requested_qty
            fill_price = price

        # Track each confirmed fill separately. If only part of the position
        # exits, keep the remaining quantity open and do not record a closed
        # trade or train the learner on a partial outcome.
        p.exit_order_count += 1
        p.exit_filled_quantity += traded_qty
        p.exit_proceeds += fill_price * traded_qty
        p.quantity -= traded_qty
        p.exit_reason = reason
        if p.quantity > 0:
            if CONFIG.mode == "PAPER" and not CONFIG.live_enabled():
                try:
                    save_open_position(p, p.opened_at.date())
                except Exception as exc:
                    (
                        p.quantity, p.exit_filled_quantity, p.exit_proceeds,
                        p.exit_order_count, p.exit_reason, p.exit_price,
                    ) = old_position_state
                    self.position = p
                    self._trip_runtime_hold("failed to persist partially open PAPER position")
                    raise RuntimeError(
                        "Remaining PAPER position could not be durably persisted; entry kill switch enabled"
                    ) from exc
            self._record_exit_events(p, traded_qty, fill_price, reason, price_basis)
            return None

        p.exit_price = p.exit_proceeds / p.exit_filled_quantity
        closed = p
        trade_record = TradeRecord.from_position(closed)
        new_closed_trades = [*self.closed_trades, trade_record]
        if CONFIG.mode == "PAPER" and not CONFIG.live_enabled():
            try:
                current_prices = load_today(p.opened_at.date())
                save_today(current_prices, p.opened_at.date(), new_closed_trades)
            except Exception as exc:
                (
                    p.quantity, p.exit_filled_quantity, p.exit_proceeds,
                    p.exit_order_count, p.exit_reason, p.exit_price,
                ) = old_position_state
                self.position = p
                self._trip_runtime_hold("failed to persist closed PAPER trade ledger")
                raise RuntimeError(
                    "Closed PAPER trade ledger could not be durably persisted; entry kill switch enabled"
                ) from exc
        self.closed_trades = new_closed_trades
        # The durable trade ledger is written before the append-only fill/audit
        # events and before clearing the open-position file.
        self._record_exit_events(p, traded_qty, fill_price, reason, price_basis)
        try:
            record_audit_event("trade_cost_estimate", {
                "symbol": trade_record.symbol,
                "quantity": trade_record.quantity,
                "gross_pnl": trade_record.pnl,
                "broker": (trade_record.charges_estimate or {}).get("broker"),
                "charges_estimate": trade_record.charges_estimate,
                "net_pnl_estimate": trade_record.net_pnl_estimate,
                "pnl_quality": "ESTIMATE; reconcile with broker contract note",
                "position_opened_at": closed.opened_at.isoformat(),
            })
        except Exception as exc:
            self._trip_runtime_hold(
                f"PAPER trade-cost audit persistence failed: {type(exc).__name__}"
            )
        self.position = None
        if CONFIG.mode == "PAPER" and not CONFIG.live_enabled():
            try:
                clear_open_position()
            except Exception as exc:
                self._trip_runtime_hold("failed to clear closed PAPER position state")
                raise RuntimeError(
                    "Closed PAPER position state could not be cleared; entry kill switch enabled"
                ) from exc
        return closed
