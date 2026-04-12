from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol


@dataclass
class LaunchResult:
    side_effect_token: str
    adapter_run_ref: Optional[str]
    status: str


@dataclass
class PollResult:
    run_id: str
    state: str
    adapter_run_ref: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)


class ExecutorAdapter(Protocol):
    name: str

    def launch_run(self, run_id: str, dispatch_payload: Dict[str, Any]) -> LaunchResult:
        ...

    def poll_run(self, run_id: str) -> PollResult:
        ...

    def collect_logs(self, run_id: str) -> List[str]:
        ...

    def collect_artifacts(self, run_id: str) -> List[str]:
        ...

    def restore_run(self, run_id: str) -> Optional[PollResult]:
        ...

    def soft_cancel(self, run_id: str) -> bool:
        ...

    def hard_kill(self, run_id: str) -> bool:
        ...
