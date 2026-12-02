import pytest

from app.fees import estimate_nse_option_charges


def test_indmoney_nse_option_charge_estimate_uses_published_tariff():
    result = estimate_nse_option_charges(100.0, 110.0, 65)

    assert result["broker"] == "INDmoney"
    assert result["exchange"] == "NSE"
    assert result["charge_breakdown"] == {
        "brokerage": 40.00,
        "stt": 10.73,
        "exchange_transaction_charges": 4.85,
        "sebi_charges": 0.01,
        "ipft_charges": 0.00,
        "stamp_duty": 0.20,
        "gst": 8.08,
    }
    assert result["gross_pnl"] == 650.00
    assert result["total_estimated_charges"] == 63.87
    assert result["net_pnl_estimate"] == 586.13
    assert result["status"] == "ESTIMATE"


def test_brokerage_counts_executed_orders_not_partial_fills():
    one_order_per_side = estimate_nse_option_charges(100, 110, 65)
    two_sell_orders = estimate_nse_option_charges(100, 110, 65, sell_orders=2)

    assert one_order_per_side["charge_breakdown"]["brokerage"] == 40.00
    assert two_sell_orders["charge_breakdown"]["brokerage"] == 60.00
    assert two_sell_orders["assumptions"]["sell_orders"] == 2


@pytest.mark.parametrize(
    "args",
    [
        (0, 110, 65),
        (100, float("nan"), 65),
        (100, 110, 0),
        (100, 110, -1),
        (100, 110, 65.5),
    ],
)
def test_invalid_trade_inputs_are_rejected(args):
    with pytest.raises(ValueError):
        estimate_nse_option_charges(*args)


def test_invalid_order_count_is_rejected():
    with pytest.raises(ValueError):
        estimate_nse_option_charges(100, 110, 65, sell_orders=0)
