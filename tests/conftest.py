"""Shared pytest isolation for filesystem-backed PAPER execution journals."""
import pytest


@pytest.fixture(autouse=True)
def isolate_execution_paper_journal(monkeypatch, tmp_path):
    """Keep ExecutionEngine tests from appending synthetic trades to user data."""
    from app import execution, paper_journal

    isolated_root = tmp_path / "paper_trades"
    monkeypatch.setattr(paper_journal, "PAPER_TRADE_ROOT", isolated_root)
    # execution imports this function by name, so redirect that alias too.
    monkeypatch.setattr(
        execution,
        "record_paper_trade_event",
        paper_journal.record_paper_trade_event,
    )
