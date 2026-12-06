from __future__ import annotations

from app import db
from app.rag import index_cli


class FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class FakeProvider:
    instances: list[FakeProvider] = []

    def __init__(self, *args, **kwargs) -> None:
        self.closed = False
        self.__class__.instances.append(self)

    async def close(self) -> None:
        self.closed = True


def test_cli_indexes_each_version_and_commits(monkeypatch, capsys):
    sessions = [FakeSession(), FakeSession()]
    remaining_sessions = iter(sessions)
    indexed: list[tuple[int, object, object]] = []

    async def fake_index_version(db_session, version_id, provider):
        indexed.append((version_id, db_session, provider))
        return 3

    monkeypatch.setattr(db, "SessionLocal", lambda: next(remaining_sessions))
    monkeypatch.setattr(index_cli, "OllamaEmbeddingProvider", FakeProvider)
    monkeypatch.setattr(index_cli, "index_version", fake_index_version)
    FakeProvider.instances.clear()

    assert index_cli.main(["41", "42"]) == 0
    assert [version_id for version_id, _, _ in indexed] == [41, 42]
    assert [session.commits for session in sessions] == [1, 1]
    assert [session.rollbacks for session in sessions] == [0, 0]
    assert FakeProvider.instances[0].closed
    assert capsys.readouterr().out.splitlines() == [
        "version 41: 3 passages indexed",
        "version 42: 3 passages indexed",
    ]


def test_cli_rolls_back_failed_version_and_returns_nonzero(monkeypatch, capsys):
    session = FakeSession()

    async def fail_index_version(db_session, version_id, provider):
        raise LookupError("missing version")

    monkeypatch.setattr(db, "SessionLocal", lambda: session)
    monkeypatch.setattr(index_cli, "OllamaEmbeddingProvider", FakeProvider)
    monkeypatch.setattr(index_cli, "index_version", fail_index_version)
    FakeProvider.instances.clear()

    assert index_cli.main(["404"]) == 1
    assert session.commits == 0
    assert session.rollbacks == 1
    assert FakeProvider.instances[0].closed
    assert "version 404: failed (LookupError)" in capsys.readouterr().err
