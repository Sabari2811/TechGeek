"""Shared pytest helpers for isolating filesystem-backed PAPER journals."""
import pytest


@pytest.fixture
def isolated_execution_paper_journal(monkeypatch, tmp_path):
    """Keep ExecutionEngine test events out of the user's campaign directory."""
    from app import execution, paper_journal

    monkeypatch.setattr(paper_journal, "PAPER_TRADE_ROOT", tmp_path / "paper_trades")
    # execution imports the writer by name, so redirect that alias as well.
    monkeypatch.setattr(
        execution,
        "record_paper_trade_event",
        paper_journal.record_paper_trade_event,
    )
