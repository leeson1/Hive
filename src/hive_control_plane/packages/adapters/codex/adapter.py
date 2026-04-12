from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from hive_control_plane.packages.adapters.base.adapter import CapabilityProfile, ExecutorAdapter, LaunchResult, PollResult


@dataclass
class CodexRunHandle:
    process: subprocess.Popen[str]
    workspace_dir: Path
    log_path: Path
    stderr_path: Path
    handoff_path: Path
    artifact_dir: Path
    adapter_run_ref: str


class CodexAdapter(ExecutorAdapter):
    name = "codex"

    def __init__(self, *, binary: str, workspace_root: Path, log_root: Path, artifact_root: Path, schema_root: Path, model: Optional[str] = None) -> None:
        self.binary = binary
        self.workspace_root = workspace_root
        self.log_root = log_root
        self.artifact_root = artifact_root
        self.schema_root = schema_root
        self.model = model
        self._runs: Dict[str, CodexRunHandle] = {}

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

    def _require_binary(self) -> str:
        resolved = shutil.which(self.binary)
        if resolved is None:
            raise RuntimeError(f"codex binary not found: {self.binary}")
        return resolved

    def launch_run(self, run_id: str, dispatch_payload: Dict[str, str]) -> LaunchResult:
        binary = self._require_binary()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.log_root.mkdir(parents=True, exist_ok=True)
        self.artifact_root.mkdir(parents=True, exist_ok=True)

        workspace_dir = self.workspace_root / run_id
        log_dir = self.log_root / run_id
        artifact_dir = self.artifact_root / "runs" / run_id
        workspace_dir.mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        log_path = log_dir / "events.jsonl"
        stderr_path = log_dir / "stderr.log"
        handoff_path = artifact_dir / "handoff.json"
        prompt = dispatch_payload["run_prompt"]
        schema_path = self.schema_root / "handoff.json"
        cmd = [
            binary,
            "exec",
            "--json",
            "--dangerously-bypass-approvals-and-sandbox",
            "-C",
            str(workspace_dir),
            "--output-schema",
            str(schema_path),
            "-o",
            str(handoff_path),
        ]
        if self.model:
            cmd.extend(["-m", self.model])
        cmd.append(prompt)

        env = dict(os.environ)
        env.setdefault("CODEX_RUN_ID", run_id)
        stdout_handle = log_path.open("w", encoding="utf-8")
        stderr_handle = stderr_path.open("w", encoding="utf-8")
        process = subprocess.Popen(
            cmd,
            cwd=str(workspace_dir),
            stdout=stdout_handle,
            stderr=stderr_handle,
            text=True,
            env=env,
        )
        stdout_handle.close()
        stderr_handle.close()
        adapter_run_ref = f"codex://pid/{process.pid}"
        self._runs[run_id] = CodexRunHandle(
            process=process,
            workspace_dir=workspace_dir,
            log_path=log_path,
            stderr_path=stderr_path,
            handoff_path=handoff_path,
            artifact_dir=artifact_dir,
            adapter_run_ref=adapter_run_ref,
        )
        return LaunchResult(
            side_effect_token=f"codex-launch:{run_id}",
            adapter_run_ref=adapter_run_ref,
            status="launch_requested",
            metadata={"pid": process.pid},
        )

    def poll_run(self, run_id: str) -> PollResult:
        handle = self._runs[run_id]
        exit_code = handle.process.poll()
        state = "running" if exit_code is None else ("completed" if exit_code == 0 else "failed")
        return PollResult(
            run_id=run_id,
            state=state,
            adapter_run_ref=handle.adapter_run_ref,
            exit_code=exit_code,
            raw={"pid": handle.process.pid},
        )

    def collect_logs(self, run_id: str) -> List[str]:
        handle = self._runs[run_id]
        logs: List[str] = []
        if handle.log_path.exists():
            logs.extend(handle.log_path.read_text().splitlines())
        if handle.stderr_path.exists():
            logs.extend(handle.stderr_path.read_text().splitlines())
        return logs

    def collect_artifacts(self, run_id: str) -> List[str]:
        handle = self._runs[run_id]
        artifacts = sorted(str(path) for path in handle.artifact_dir.rglob("*") if path.is_file())
        if handle.log_path.exists():
            artifacts.append(str(handle.log_path))
        if handle.stderr_path.exists():
            artifacts.append(str(handle.stderr_path))
        return sorted(set(artifacts))

    def restore_run(self, run_id: str) -> Optional[PollResult]:
        if run_id not in self._runs:
            return None
        return self.poll_run(run_id)

    def soft_cancel(self, run_id: str) -> bool:
        handle = self._runs.get(run_id)
        if handle is None or handle.process.poll() is not None:
            return False
        handle.process.terminate()
        return True

    def hard_kill(self, run_id: str) -> bool:
        handle = self._runs.get(run_id)
        if handle is None or handle.process.poll() is not None:
            return False
        handle.process.kill()
        return True
