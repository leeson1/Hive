from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from hive_control_plane.packages.adapters.base.adapter import CapabilityProfile, ExecutorAdapter, LaunchResult, PollResult


@dataclass
class FakeRunState:
    launch_result: str = "launched"
    poll_state: str = "running"
    logs: List[str] = field(default_factory=list)
    artifacts: List[str] = field(default_factory=list)
    adapter_run_ref: Optional[str] = None
    exit_code: int = 0
    soft_cancel_requested: bool = False
    hard_kill_requested: bool = False


class FakeCodexAdapter(ExecutorAdapter):
    name = "fake_codex"

    def __init__(self) -> None:
        self.runs: Dict[str, FakeRunState] = {}

    def get_capability_profile(self) -> CapabilityProfile:
        return CapabilityProfile(
            name=self.name,
            launch_run="yes",
            poll_run="yes",
            collect_logs="yes",
            collect_artifacts="yes",
            workspace_isolation="yes",
            restore_run="best_effort",
            soft_cancel="best_effort",
            hard_kill="best_effort",
            heartbeat="host_side",
        )

    def seed_run(
        self,
        run_id: str,
        *,
        launch_result: str = "launched",
        poll_state: str = "running",
        logs: Optional[List[str]] = None,
        artifacts: Optional[List[str]] = None,
        exit_code: int = 0,
    ) -> None:
        self.runs[run_id] = FakeRunState(
            launch_result=launch_result,
            poll_state=poll_state,
            logs=logs or [],
            artifacts=artifacts or [],
            adapter_run_ref=f"fake://{run_id}",
            exit_code=exit_code,
        )

    def launch_run(self, run_id: str, dispatch_payload):  # type: ignore[no-untyped-def]
        state = self.runs.setdefault(run_id, FakeRunState(adapter_run_ref=f"fake://{run_id}"))
        return LaunchResult(
            side_effect_token=f"fake-sidefx:{run_id}",
            adapter_run_ref=state.adapter_run_ref if state.launch_result == "launched" else None,
            status=state.launch_result,
        )

    def poll_run(self, run_id: str) -> PollResult:
        state = self.runs[run_id]
        return PollResult(
            run_id=run_id,
            state=state.poll_state,
            adapter_run_ref=state.adapter_run_ref,
            exit_code=state.exit_code,
        )

    def collect_logs(self, run_id: str) -> List[str]:
        return list(self.runs[run_id].logs)

    def collect_artifacts(self, run_id: str) -> List[str]:
        return list(self.runs[run_id].artifacts)

    def restore_run(self, run_id: str) -> Optional[PollResult]:
        if run_id not in self.runs:
            return None
        state = self.runs[run_id]
        return PollResult(run_id=run_id, state=state.poll_state, adapter_run_ref=state.adapter_run_ref, exit_code=state.exit_code)

    def soft_cancel(self, run_id: str) -> bool:
        if run_id not in self.runs:
            return False
        self.runs[run_id].soft_cancel_requested = True
        self.runs[run_id].logs.append("soft_cancel_requested")
        return True

    def hard_kill(self, run_id: str) -> bool:
        if run_id not in self.runs:
            return False
        self.runs[run_id].hard_kill_requested = True
        self.runs[run_id].logs.append("hard_kill_requested")
        return True
