"""In-game UI bridge: pushes advice and tasks to the mod via ui.* methods.

The mod's MainTabWindow displays the latest advice and task list.
This module formats and pushes content to the mod.
"""

from typing import Any

from smartrim.mod_client import ModClient, ModError


class InGameUI:
    def __init__(self, mod_client: ModClient) -> None:
        self.mod = mod_client

    def push_advice(self, message: str, source: str = "counselor", tick: int | None = None,
                    advice_id: str | None = None) -> bool:
        """Push a single advice message to the mod's MainTab/Advice Window."""
        try:
            return self.mod.push_advice(message, source, tick, advice_id=advice_id)
        except ModError:
            return False

    def push_task_list(self, tasks: list[dict[str, Any]], plan: str = "") -> bool:
        """Push a structured task list to the mod's Tasks tab.

        Each task can be a rich planner task (id/title/category/tier/status/...)
        or a simple task ({id,label,priority,done}).
        """
        if not tasks:
            try:
                return self.mod.push_tasks([], plan)
            except ModError:
                return False
        # Normalize simple tasks to the richer shape the mod expects
        normalized = []
        for t in tasks[:50]:
            normalized.append({
                "id": t.get("id", ""),
                "title": t.get("title") or t.get("label", ""),
                "category": t.get("category", "other"),
                "tier": t.get("tier") or t.get("priority", "normal"),
                "status": t.get("status") or ("resolved" if t.get("done") else "open"),
                "evidence": t.get("evidence", ""),
                "action": t.get("action", ""),
                "rationale": t.get("rationale", ""),
                "done": bool(t.get("done")),
                "source": t.get("source", "planner"),
            })
        try:
            return self.mod.push_tasks(normalized, plan)
        except ModError:
            # Fallback: show as message
            lines = []
            for t in normalized[:10]:
                status = "[x]" if t.get("done") else "[ ]"
                tier = str(t.get("tier", "normal")).upper()
                lines.append(f"{status} ({tier}) {t.get('title', '')}")
            try:
                return self.mod.show_message("TASKS:\n" + "\n".join(lines), "info")
            except ModError:
                return False

    def add_player_task(self, task: dict[str, Any]) -> dict[str, Any] | None:
        """Add a player/counselor task to the mod."""
        try:
            return self.mod.add_player_task(task)
        except ModError as e:
            if "unsupported" in str(e).lower():
                raise
            return None

    def update_player_task(self, task_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        """Update a player/counselor task in the mod."""
        try:
            return self.mod.update_player_task(task_id, patch)
        except ModError as e:
            if "unsupported" in str(e).lower():
                raise
            return None

    def list_player_tasks(self, state: str | None = None) -> dict[str, Any] | None:
        """List player/counselor tasks from the mod."""
        try:
            return self.mod.list_player_tasks(state)
        except ModError as e:
            if "unsupported" in str(e).lower():
                raise
            return None

    def accept_player_task(self, task_id: str) -> dict[str, Any] | None:
        try:
            return self.mod.accept_player_task(task_id)
        except ModError as e:
            if "unsupported" in str(e).lower():
                raise
            return None

    def reject_player_task(self, task_id: str) -> dict[str, Any] | None:
        try:
            return self.mod.reject_player_task(task_id)
        except ModError as e:
            if "unsupported" in str(e).lower():
                raise
            return None

    def dismiss_player_task(self, task_id: str) -> dict[str, Any] | None:
        try:
            return self.mod.dismiss_player_task(task_id)
        except ModError as e:
            if "unsupported" in str(e).lower():
                raise
            return None

    def drain_task_events(self, max_events: int = 100) -> dict[str, Any] | None:
        try:
            return self.mod.drain_task_events(max_events)
        except ModError as e:
            if "unsupported" in str(e).lower():
                raise
            return None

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