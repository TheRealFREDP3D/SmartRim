"""In-game task-list merging, ordering, and clearing behavior."""

from smartrim.task_list import TaskList


def test_task_list_merges_sources_sorts_and_limits_lessons():
    tasks = TaskList()
    low = tasks.add("Routine work", priority="low", evidence="routine")
    tasks.add_from_reflex({"kind": "fire", "message": "Fire broke out"})
    reflex = tasks.tasks[-1]
    tasks.add_from_lessons([
        {"id": "L-0001", "lesson": "stock food"},
        {"id": "L-0002", "lesson": "build beds"},
        {"id": "L-0003", "lesson": "prepare defense"},
        {"id": "L-0004", "lesson": "ignored beyond the first three"},
    ])

    rows = tasks.to_list()
    assert [row["priority"] for row in rows] == ["high", "low", "low", "low", "low"]
    assert rows[0]["source"] == "reflex"
    assert "Fire broke out" in rows[0]["label"]
    assert low.id == "task-1"
    assert reflex.id == "task-2"
    assert [row["evidence"] for row in rows[1:]] == ["routine", "L-0001", "L-0002", "L-0003"]
    assert all(row["done"] is False for row in rows)

    rows[0]["done"] = True
    assert tasks.tasks[0].done is False  # serialization returns copies
    tasks.clear()
    assert tasks.to_list() == []
