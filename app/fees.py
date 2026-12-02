"""INDmoney NSE index-option transaction charge estimates.

Rates are transcribed from INDmoney's published Indian-stocks pricing schedule
(reviewed 2026-12-02). Estimates assume NSE index options, regular client
orders, no broker auto-square-off, and one BUY plus one SELL executed order.
They are estimates, not contract-note reconciliation.
"""
from decimal import Decimal, ROUND_HALF_UP
import math

BROKER = "INDmoney"
EXCHANGE = "NSE"
SCHEDULE_AS_OF = "2026-12-02"
MODEL_VERSION = "indmoney-nse-options-2026-12-02"

BROKERAGE_PER_EXECUTED_ORDER = Decimal("20")
STT_SELL_RATE = Decimal("0.0015")       # 0.15% of sell-side option premium
EXCHANGE_RATE = Decimal("0.0003553")    # 0.03553% of premium turnover
SEBI_RATE = Decimal("0.000001")         # 0.0001% of turnover
IPFT_RATE = Decimal("0.000000001")      # 0.0000001% of turnover
STAMP_BUY_RATE = Decimal("0.00003")     # 0.003% of buy-side premium
GST_RATE = Decimal("0.18")


def _money(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def estimate_nse_option_charges(
    buy_price: float,
    sell_price: float,
    quantity: int,
    *,
    buy_orders: int = 1,
    sell_orders: int = 1,
) -> dict:
    """Estimate charges for a completed long NSE option trade.

    Order counts mean executed exchange orders, not number of partial fills.
    If a broker splits a side into multiple executed orders, pass that count.
    """
    values = (buy_price, sell_price)
    if not all(math.isfinite(float(v)) and float(v) > 0 for v in values):
        raise ValueError("buy_price and sell_price must be finite and positive")
    if isinstance(quantity, bool) or int(quantity) != quantity or quantity <= 0:
        raise ValueError("quantity must be a positive integer")
    if isinstance(buy_orders, bool) or int(buy_orders) != buy_orders or buy_orders < 1:
        raise ValueError("buy_orders must be a positive integer")
    if isinstance(sell_orders, bool) or int(sell_orders) != sell_orders or sell_orders < 1:
        raise ValueError("sell_orders must be a positive integer")

    qty = Decimal(int(quantity))
    buy_turnover = Decimal(str(buy_price)) * qty
    sell_turnover = Decimal(str(sell_price)) * qty
    turnover = buy_turnover + sell_turnover

    brokerage = BROKERAGE_PER_EXECUTED_ORDER * (int(buy_orders) + int(sell_orders))
    exchange = turnover * EXCHANGE_RATE
    sebi = turnover * SEBI_RATE
    ipft = turnover * IPFT_RATE
    stt = sell_turnover * STT_SELL_RATE
    stamp = buy_turnover * STAMP_BUY_RATE
    gst = (brokerage + exchange + sebi) * GST_RATE

    # Round individual contract-note charge lines to paise before summing.
    lines = {
        "brokerage": _money(brokerage),
        "stt": _money(stt),
        "exchange_transaction_charges": _money(exchange),
        "sebi_charges": _money(sebi),
        "ipft_charges": _money(ipft),
        "stamp_duty": _money(stamp),
        "gst": _money(gst),
    }
    total = round(sum(lines.values()), 2)
    gross = _money((Decimal(str(sell_price)) - Decimal(str(buy_price))) * qty)
    net = round(gross - total, 2)
    return {
        "broker": BROKER,
        "exchange": EXCHANGE,
        "segment": "NSE_INDEX_OPTIONS",
        "schedule_as_of": SCHEDULE_AS_OF,
        "model_version": MODEL_VERSION,
        "status": "ESTIMATE",
        "assumptions": {
            "buy_orders": int(buy_orders),
            "sell_orders": int(sell_orders),
            "partial_fills_within_one_order_count_as_one_order": True,
            "broker_auto_squareoff_included": False,
            "dp_charges_included": False,
        },
        "quantity": int(quantity),
        "buy_price": _money(Decimal(str(buy_price))),
        "sell_price": _money(Decimal(str(sell_price))),
        "buy_turnover": _money(buy_turnover),
        "sell_turnover": _money(sell_turnover),
        "total_turnover": _money(turnover),
        "gross_pnl": gross,
        "charge_breakdown": lines,
        "total_estimated_charges": total,
        "net_pnl_estimate": net,
        "disclaimer": "Estimate only; reconcile against the INDmoney contract note. Actual order count, rounding and tariff changes may alter charges.",
    }
