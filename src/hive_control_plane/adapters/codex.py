from __future__ import annotations

from typing import Dict, List, Optional

from hive_control_plane.adapters.base import ExecutorAdapter, LaunchResult, PollResult


class CodexAdapter(ExecutorAdapter):
    name = "codex"

    def launch_run(self, run_id: str, dispatch_payload: Dict[str, str]) -> LaunchResult:
        return LaunchResult(
            side_effect_token=f"codex-launch:{run_id}",
            adapter_run_ref=None,
            status="launch_requested",
        )

    def poll_run(self, run_id: str) -> PollResult:
        return PollResult(run_id=run_id, state="unknown")

    def collect_logs(self, run_id: str) -> List[str]:
        return []

    def collect_artifacts(self, run_id: str) -> List[str]:
        return []

    def restore_run(self, run_id: str) -> Optional[PollResult]:
        return None

    def soft_cancel(self, run_id: str) -> bool:
        return False

    def hard_kill(self, run_id: str) -> bool:
        return False
