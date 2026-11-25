"""In-game UI bridge: pushes advice and tasks to the mod via ui.* methods.

The mod's MainTabWindow displays the latest advice and task list.
This module formats and pushes content to the mod.
"""

from typing import Any

from smartrim import config
from smartrim.mod_client import ModClient, ModError


class InGameUI:
    def __init__(self, mod_client: ModClient) -> None:
        self.mod = mod_client

    def push_advice(self, message: str, source: str = "counselor", tick: int | None = None) -> bool:
        """Push a single advice message to the mod's MainTab."""
        try:
            return self.mod.push_advice(message, source, tick)
        except ModError:
            return False

    def push_task_list(self, tasks: list[dict[str, Any]]) -> bool:
        """Push a structured task list to the mod.

        Each task: {"id": str, "label": str, "priority": str, "done": bool}
        """
        if not tasks:
            return True
        lines = []
        for t in tasks[:10]:  # Limit to 10 for UI space
            status = "[x]" if t.get("done") else "[ ]"
            priority = t.get("priority", "medium").upper()
            lines.append(f"{status} ({priority}) {t.get('label', '')}")
        message = "TASKS:\n" + "\n".join(lines)
        try:
            return self.mod.show_message(message, "info")
        except ModError:
            return False

    def push_alert(self, message: str, alert_type: str = "warning", correlation_id: str | None = None) -> bool:
        """Push an urgent alert to the mod via reflex.alert endpoint."""
        try:
            return self.mod.push_alert(message, alert_type, correlation_id)
        except ModError:
            return False

    def select_pawn(self, pawn_name: str) -> bool:
        """Select a pawn in-game."""
        try:
            return self.mod.select_pawn(pawn_name)
        except ModError:
            return False

    def highlight(self, x: int, z: int) -> bool:
        """Highlight a cell in-game."""
        try:
            return self.mod.highlight_thing(x, z)
        except ModError:
            return False