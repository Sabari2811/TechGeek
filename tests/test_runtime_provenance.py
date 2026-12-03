from types import SimpleNamespace

from app import trader


def test_runtime_git_revision_prefers_explicit_build_sha(monkeypatch):
    monkeypatch.setenv("APP_GIT_SHA", "abc123")
    monkeypatch.setattr(
        trader.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("git should not run")),
    )

    assert trader._runtime_git_revision() == "abc123"


def test_runtime_git_revision_reads_local_head(monkeypatch):
    monkeypatch.delenv("APP_GIT_SHA", raising=False)
    monkeypatch.setattr(
        trader.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout="0fbda9370d8c2ad3ad638ab69a2ada9b553d116b\n"
        ),
    )

    assert trader._runtime_git_revision() == "0fbda9370d8c2ad3ad638ab69a2ada9b553d116b"


def test_runtime_git_revision_is_optional_when_git_is_unavailable(monkeypatch):
    monkeypatch.delenv("APP_GIT_SHA", raising=False)
    monkeypatch.setattr(
        trader.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=128, stdout=""),
    )

    assert trader._runtime_git_revision() is None
