from datetime import date, datetime

from app import daily_reports, session_state
from app.fees import estimate_nse_option_charges
from app.models import TradeRecord


def test_daily_report_separates_gross_charges_and_estimated_net(tmp_path, monkeypatch):
    day = date(2026, 12, 2)
    monkeypatch.setattr(daily_reports, "AUDIT_ROOT", tmp_path / "audit")
    monkeypatch.setattr(daily_reports, "RAW_ROOT", tmp_path / "raw")
    monkeypatch.setattr(session_state, "STATE_PATH", tmp_path / "session_state.json")

    fees = estimate_nse_option_charges(100, 110, 65)
    trade = TradeRecord(
        symbol="NIFTY25000CE",
        option_type="CE",
        strike=25000,
        entry_price=100,
        stop_price=90,
        exit_price=110,
        quantity=65,
        opened_at=datetime(2026, 12, 2, 10, 0),
        closed_at=datetime(2026, 12, 2, 10, 5),
        pnl=650,
        exit_reason="TARGET",
        charges_estimate=fees,
        net_pnl_estimate=fees["net_pnl_estimate"],
    )
    session_state.save_today([], day, [trade])

    report = daily_reports.build_daily_report(day)

    assert report["summary"]["gross_pnl"] == 650
    assert report["summary"]["total_estimated_charges"] == 63.87
    assert report["summary"]["net_pnl_estimate"] == 586.13
    assert report["summary"]["net_pnl_estimate_status"] == "ESTIMATE"
    assert report["trades"][0]["gross_pnl"] == 650
    assert report["trades"][0]["estimated_charges"] == 63.87
    assert report["trades"][0]["net_pnl_estimate"] == 586.13


def test_daily_report_withholds_net_when_legacy_trade_has_no_fee_estimate(tmp_path, monkeypatch):
    day = date(2026, 12, 2)
    monkeypatch.setattr(daily_reports, "AUDIT_ROOT", tmp_path / "audit")
    monkeypatch.setattr(daily_reports, "RAW_ROOT", tmp_path / "raw")
    monkeypatch.setattr(session_state, "STATE_PATH", tmp_path / "session_state.json")

    trade = TradeRecord(
        "NIFTY25000CE", "CE", 25000, 100, 90, 110, 65,
        datetime(2026, 12, 2, 10, 0),
        datetime(2026, 12, 2, 10, 5),
        650, "TARGET",
    )
    session_state.save_today([], day, [trade])

    report = daily_reports.build_daily_report(day)

    assert report["summary"]["gross_pnl"] == 650
    assert report["summary"]["total_estimated_charges"] is None
    assert report["summary"]["net_pnl_estimate"] is None
    assert any("charge estimate" in warning for warning in report["warnings"])
