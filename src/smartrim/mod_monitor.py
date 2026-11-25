"""Mod-aware monitor: polls the RimWorld mod instead of MCP.

Replaces the MCP dependency with direct mod API calls. The mod runs
inside the game and exposes colony state, mode, and UI endpoints.
"""

import time
from typing import Any

from smartrim import config
from smartrim.in_game_ui import InGameUI
from smartrim.mod_client import ModClient, ModError
from smartrim.task_list import TaskList


class ModMonitor:
    def __init__(self, mod_url: str | None = None) -> None:
        self.mod = ModClient(url=mod_url)
        self.ui = InGameUI(self.mod)
        self.task_list = TaskList()
        self._running = False
        self._poll_count = 0
        self._last_mode = "off"

    def is_mod_available(self) -> bool:
        """Check if the mod server is reachable."""
        ok, _ = self.mod.ping()
        return ok

    def poll_once(self) -> dict[str, Any] | None:
        """Single poll cycle: read state, sync mode, push advice."""
        self._poll_count += 1

        # Check mod availability
        if not self.is_mod_available():
            return None

        # Read colony summary
        summary = self.mod.get_summary()
        if summary is None:
            return None

        # Sync counselor mode
        mode = self.mod.get_mode()
        if mode != self._last_mode:
            self._last_mode = mode
            print(f"[ModMonitor] Mode changed to: {mode}")

        # Read colonists
        pawns = self.mod.get_pawns()

        result = {
            "poll": self._poll_count,
            "mode": mode,
            "summary": summary,
            "pawns": pawns,
            "time": self.mod.get_time(),
        }

        # If mode is counselor or full_auto, generate advice
        if mode in ("counselor", "full_auto"):
            self._generate_advice(summary, pawns, mode)

        return result

    def _generate_advice(self, summary: dict[str, Any], pawns: list[dict[str, Any]], mode: str) -> None:
        """Generate and push advice based on colony state."""
        tasks = TaskList()

        # Basic heuristic advice
        colonists = summary.get("colonists", {})
        total = colonists.get("total", 0)
        downed = colonists.get("downed", 0)
        avg_mood = colonists.get("avgMood", 0.5)
        food = summary.get("resources", {}).get("food", 0)
        medicine = summary.get("resources", {}).get("medicine", 0)
        threats = summary.get("threats", 0)

        if downed > 0:
            tasks.add(f"Emergency: {downed} colonist(s) downed — assign doctor", "high", "reflex")
        if avg_mood < 0.3:
            tasks.add("Colonist mood critical — check needs and recreation", "high", "counselor")
        if food < total * 3:
            tasks.add(f"Food low ({food} meals for {total} colonists) — cook more", "high", "counselor")
        if medicine < 15:
            tasks.add(f"Medicine low ({medicine}) — craft or buy more", "medium", "counselor")
        if threats > 0:
            tasks.add(f"{threats} hostile(s) detected — prepare defenses", "high", "reflex")

        for p in pawns:
            if p.get("mood", 1.0) < 0.2:
                tasks.add(f"{p['name']} mood critical ({p['mood']:.0%}) — check needs", "high", "counselor")
            if p.get("hunger", 1.0) < 0.3:
                tasks.add(f"{p['name']} hungry — ensure food available", "medium", "counselor")

        if tasks.tasks:
            task_dicts = tasks.to_list()
            self.ui.push_task_list(task_dicts)
            self.task_list = tasks

            # Push advice summary to mod
            advice_msg = "; ".join(t["label"] for t in task_dicts[:3])
            self.ui.push_advice(advice_msg, mode, summary.get("tick"))

            if mode == "full_auto":
                # In full_auto, also push individual high-priority alerts
                for t in task_dicts:
                    if t["priority"] == "high":
                        self.ui.push_alert(t["label"], "warning")

    def run(self, poll_interval: float = 30.0) -> None:
        """Main polling loop."""
        self._running = True
        print(f"[ModMonitor] Starting mod-aware monitor (poll every {poll_interval}s)")
        print(f"[ModMonitor] Mod URL: {self.mod.url}")

        while self._running:
            try:
                result = self.poll_once()
                if result:
                    mode = result["mode"]
                    summary = result["summary"]
                    colonists = summary.get("colonists", {})
                    print(f"[ModMonitor] Poll {result['poll']}: mode={mode}, "
                          f"colonists={colonists.get('total', 0)}, "
                          f"food={summary.get('resources', {}).get('food', 0)}, "
                          f"threats={summary.get('threats', 0)}")
            except ModError as e:
                print(f"[ModMonitor] Mod error: {e}")
            except Exception as e:
                print(f"[ModMonitor] Unexpected error: {e}")

            time.sleep(poll_interval)

    def stop(self) -> None:
        """Stop the polling loop."""
        self._running = False
        print("[ModMonitor] Stopped")