from app.trader import _entry_audit_policy


def test_startup_reconciliation_hold_is_audited_as_monitoring():
    event, reason = _entry_audit_policy(True, False, "")
    assert event == "signal_accepted_for_monitoring"
    assert reason == "startup reconciliation safety hold"


def test_persistent_entry_kill_switch_is_audited_as_monitoring():
    event, reason = _entry_audit_policy(
        False, True, "mandatory mathematical valuation gate bypass detected"
    )
    assert event == "signal_accepted_for_monitoring"
    assert reason == (
        "persistent entry kill switch: "
        "mandatory mathematical valuation gate bypass detected"
    )


def test_candidate_is_audited_for_execution_only_without_entry_holds():
    event, reason = _entry_audit_policy(False, False, "")
    assert event == "signal_accepted_for_execution"
    assert reason == ""
