from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from hive_control_plane.adapters.base import ExecutorAdapter, LaunchResult, PollResult


@dataclass
class FakeRunState:
    launch_result: str = "launched"
    poll_state: str = "running"
    logs: List[str] = field(default_factory=list)
    artifacts: List[str] = field(default_factory=list)
    adapter_run_ref: Optional[str] = None


class FakeCodexAdapter(ExecutorAdapter):
    name = "fake_codex"

    def __init__(self) -> None:
        self.runs: Dict[str, FakeRunState] = {}

    def seed_run(self, run_id: str, *, launch_result: str = "launched", poll_state: str = "running", logs: Optional[List[str]] = None, artifacts: Optional[List[str]] = None) -> None:
        self.runs[run_id] = FakeRunState(
            launch_result=launch_result,
            poll_state=poll_state,
            logs=logs or [],
            artifacts=artifacts or [],
            adapter_run_ref=f"fake://{run_id}",
        )

    def launch_run(self, run_id: str, dispatch_payload: Dict[str, str]) -> LaunchResult:
        state = self.runs.setdefault(run_id, FakeRunState(adapter_run_ref=f"fake://{run_id}"))
        return LaunchResult(
            side_effect_token=f"fake-sidefx:{run_id}",
            adapter_run_ref=state.adapter_run_ref if state.launch_result == "launched" else None,
            status=state.launch_result,
        )

    def poll_run(self, run_id: str) -> PollResult:
        state = self.runs[run_id]
        return PollResult(run_id=run_id, state=state.poll_state, adapter_run_ref=state.adapter_run_ref)

    def collect_logs(self, run_id: str) -> List[str]:
        return list(self.runs[run_id].logs)

    def collect_artifacts(self, run_id: str) -> List[str]:
        return list(self.runs[run_id].artifacts)

    def restore_run(self, run_id: str) -> Optional[PollResult]:
        if run_id not in self.runs:
            return None
        state = self.runs[run_id]
        return PollResult(run_id=run_id, state=state.poll_state, adapter_run_ref=state.adapter_run_ref)

    def soft_cancel(self, run_id: str) -> bool:
        return False

    def hard_kill(self, run_id: str) -> bool:
        return False
