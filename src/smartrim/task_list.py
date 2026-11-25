"""Structured task list generation for in-game display.

Merges LLM advice, reflex alerts, and lessons into a prioritized
task list that the player can check off in the mod UI.
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Task:
    id: str
    label: str
    priority: str = "medium"  # high, medium, low
    source: str = "counselor"  # counselor, reflex, lesson
    done: bool = False
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "priority": self.priority,
            "source": self.source,
            "done": self.done,
            "evidence": self.evidence,
        }


class TaskList:
    def __init__(self) -> None:
        self.tasks: list[Task] = []

    def add(self, label: str, priority: str = "medium", source: str = "counselor", evidence: str = "") -> Task:
        task = Task(
            id=f"task-{len(self.tasks) + 1}",
            label=label,
            priority=priority,
            source=source,
            evidence=evidence,
        )
        self.tasks.append(task)
        return task

    def add_from_reflex(self, alert: dict[str, Any]) -> None:
        """Add tasks from a reflex alert."""
        kind = alert.get("kind", "unknown")
        self.add(
            label=f"Address {kind}: {alert.get('message', '')}",
            priority="high",
            source="reflex",
            evidence=str(alert),
        )

    def add_from_lessons(self, lessons: list[dict[str, Any]]) -> None:
        """Add preventive tasks from retrieved lessons."""
        for lesson in lessons[:3]:
            self.add(
                label=f"Prevent: {lesson.get('lesson', '')}",
                priority="low",
                source="lesson",
                evidence=lesson.get("id", ""),
            )

    def sort_by_priority(self) -> None:
        priority_order = {"high": 0, "medium": 1, "low": 2}
        self.tasks.sort(key=lambda t: priority_order.get(t.priority, 1))

    def to_list(self) -> list[dict[str, Any]]:
        self.sort_by_priority()
        return [t.to_dict() for t in self.tasks]

    def clear(self) -> None:
        self.tasks.clear()