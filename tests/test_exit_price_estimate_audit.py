from app.trader import _exit_price_estimate_transition


def test_missing_bid_starts_one_estimate_audit_episode():
    event, key = _exit_price_estimate_transition("SEC123:opened-at", 0.0, None)
    assert event == "exit_price_estimated"
    assert key == "SEC123:opened-at"


def test_repeated_missing_bid_does_not_repeat_estimate_audit_event():
    event, key = _exit_price_estimate_transition(
        "SEC123:opened-at", 0.0, "SEC123:opened-at"
    )
    assert event is None
    assert key == "SEC123:opened-at"


def test_positive_bid_ends_the_estimate_episode():
    event, key = _exit_price_estimate_transition(
        "SEC123:opened-at", 12.5, "SEC123:opened-at"
    )
    assert event == "exit_price_estimate_ended"
    assert key is None


def test_missing_bid_after_bid_recovery_starts_a_new_episode():
    event, key = _exit_price_estimate_transition("SEC123:opened-at", 0.0, None)
    assert event == "exit_price_estimated"
    assert key == "SEC123:opened-at"


def test_new_position_gets_its_own_missing_bid_episode():
    event, key = _exit_price_estimate_transition(
        "SEC456:new-position", 0.0, "SEC123:old-position"
    )
    assert event == "exit_price_estimated"
    assert key == "SEC456:new-position"


def test_positive_bid_without_prior_estimate_emits_no_transition():
    event, key = _exit_price_estimate_transition("SEC123:opened-at", 15.0, None)
    assert event is None
    assert key is None


def test_non_finite_bid_is_treated_as_missing():
    event, key = _exit_price_estimate_transition(
        "SEC123:opened-at", float("nan"), None
    )
    assert event == "exit_price_estimated"
    assert key == "SEC123:opened-at"
