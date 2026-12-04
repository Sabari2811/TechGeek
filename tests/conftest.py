"""Shared pytest helpers for isolating filesystem-backed PAPER journals."""
import pytest


@pytest.fixture
def isolated_execution_paper_journal(monkeypatch, tmp_path):
    """Keep ExecutionEngine test events out of the user's campaign directory."""
    from app import execution, paper_journal, session_state

    monkeypatch.setattr(paper_journal, "PAPER_TRADE_ROOT", tmp_path / "paper_trades")
    monkeypatch.setattr(session_state, "STATE_PATH", tmp_path / "session_state.json")
    # execution imports the writer by name, so redirect that alias as well.
    monkeypatch.setattr(
        execution,
        "record_paper_trade_event",
        paper_journal.record_paper_trade_event,
    )
