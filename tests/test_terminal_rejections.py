from types import SimpleNamespace

from app.terminal import Terminal


def test_waiting_audit_prints_compact_rejection_with_measured_value(monkeypatch, capsys):
    monkeypatch.setattr(Terminal, "_header", lambda spot=0.0: None)
    audit = SimpleNamespace(
        candidate_events=[
            {
                "symbol": "NIFTY-25800-PE",
                "blocking_reason": "PROBABILITY_BELOW_55",
                "evaluation_reason": "PROBABILITY_BELOW_55",
                "eligible_for_execution": False,
                "probability": 0.523,
                "net_expected_value": -8.5,
                "metrics": {"probability": 0.523},
            },
            {
                "symbol": "NIFTY-25900-PE",
                "blocking_reason": "MARKET_PHASE_WAIT",
                "evaluation_reason": "MARKET_PHASE_WAIT",
                "eligible_for_execution": False,
                "net_expected_value": None,
                "metrics": {"phase": "RANGE"},
            },
        ],
        best_rejected_symbol="NIFTY-25800-PE",
    )

    Terminal.waiting_audit(25800.0, audit, 10.0)

    output = capsys.readouterr().out
    assert "evaluated 2 | ready 0 | rejected 2" in output
    assert "Top blocker:" in output
    assert "Failed: Probability | Actual: 52.3% | Required: ≥ 55.0%" in output
    assert "REJECTION COUNTS" not in output
    assert "CHECKLIST" not in output


def test_waiting_prints_only_failed_gate_summary(monkeypatch, capsys):
    monkeypatch.setattr(Terminal, "_header", lambda spot=0.0: None)

    Terminal.waiting(
        25000.0,
        "Candidate rejected.",
        {"Spread": True, "Quote freshness": False, "Risk / session": True},
    )

    output = capsys.readouterr().out
    assert "blocked: Quote freshness" in output
    assert "Spread" not in output
    assert "Risk / session" not in output
    assert "CHECKLIST" not in output


def test_rejected_renderer_shows_one_measured_gate(monkeypatch, capsys):
    monkeypatch.setattr(Terminal, "_header", lambda spot=0.0: None)

    Terminal.rejected(
        25000.0, "NIFTY-25000-CE", "Bid-ask spread",
        "5.20%", "≤ 4.00%",
    )

    output = capsys.readouterr().out
    assert "REJECTED" in output
    assert "Bid-ask spread | Actual: 5.20% | Required: ≤ 4.00%" in output
    assert "NO ORDER" in output
