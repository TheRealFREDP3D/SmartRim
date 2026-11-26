"""Resources opened by CLI/helper entry points close on success and failure."""

import pytest

from smartrim import lesson_store, situation


def test_situation_reindex_closes_store_when_rebuild_fails(monkeypatch):
    instances = []

    class BrokenStore:
        def __init__(self):
            self.closed = False
            instances.append(self)

        def reindex(self):
            raise OSError("rebuild failed")

        def close(self):
            self.closed = True

    monkeypatch.setattr(lesson_store, "SqliteLessonStore", BrokenStore)
    with pytest.raises(OSError, match="rebuild failed"):
        situation.main(["situation", "reindex"])
    assert len(instances) == 1
    assert instances[0].closed is True
