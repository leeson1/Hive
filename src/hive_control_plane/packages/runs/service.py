from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from hive_control_plane.packages.adapters.base.adapter import PollResult
from hive_control_plane.packages.changesets.models import ChangeDelta, ChangeSet, LockDelta, OutboxEvent, SideEffectToken
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class RunsHandler(CommandSupport):
    ACTIVE_DISPATCH_STATUSES = {"prepared", "launch_requested", "acknowledged"}
    ACTIVE_RUN_STATUSES = {"created", "starting", "running"}

    def prepare_dispatch(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        task = self.store.get_runtime_object(command.payload["task_id"])
        if task is None:
            raise ValueError(f"task not found: {command.payload['task_id']}")

        active_dispatches = [
            item
            for item in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value)
            if item.get("task_id") == task["object_id"] and item["status"] in self.ACTIVE_DISPATCH_STATUSES
        ]
        active_runs = [
            item
            for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)
            if item.get("task_id") == task["object_id"] and item["status"] in self.ACTIVE_RUN_STATUSES
        ]
        if active_dispatches or active_runs:
            return self._finalize(
                command,
                CommandResult(command_name=command.command_name, command_id=command.command_id, status="noop", data={"reason": "dispatch_already_active"}),
            )

        dispatch_id = make_id("dispatch_intent")
        run_id = make_id("agent_run")
        lock_id = make_id("lock")
        before_task = dict(task)
        task["status"] = "dispatching"
        dispatch = {
            "object_id": dispatch_id,
            "object_type": RuntimeObjectType.DISPATCH_INTENT.value,
            "status": "prepared",
            "task_id": task["object_id"],
            "run_id": run_id,
            "executor_profile_ref": command.payload["executor_profile_ref"],
            "workspace_plan": command.payload.get("workspace_plan", {}),
            "lock_request_set": command.payload.get("lock_request_set", []),
            "run_contract_ref": command.payload.get("run_contract_ref"),
            "session_scaffold_ref": command.payload.get("session_scaffold_ref"),
        }
        run = {
            "object_id": run_id,
            "object_type": RuntimeObjectType.AGENT_RUN.value,
            "status": "created",
            "task_id": task["object_id"],
            "executor_name": self.adapter.name,
            "workspace_ref": command.payload.get("workspace_ref", f"var/workspaces/{run_id}"),
            "lease_expires_at": command.payload.get("lease_expires_at", utc_now()),
            "start_sla_expires_at": command.payload.get("start_sla_expires_at", utc_now()),
            "created_at": utc_now(),
            "adapter_run_ref": None,
            "handoff_ref": None,
            "launch_attempt": 0,
            "started_at": None,
            "exited_at": None,
            "exit_status": None,
            "last_poll_at": None,
            "last_log_at": None,
            "last_artifact_at": None,
        }
        lock = {
            "object_id": lock_id,
            "object_type": RuntimeObjectType.LOCK.value,
            "status": "reserved",
            "resource_refs": command.payload.get("lock_request_set", []),
            "owner_task_id": task["object_id"],
            "owner_run_id": run_id,
        }
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[
                ChangeDelta(task["object_type"], task["object_id"], before_task, task),
                ChangeDelta(dispatch["object_type"], dispatch_id, None, dispatch),
                ChangeDelta(run["object_type"], run_id, None, run),
            ],
            lock_deltas=[LockDelta(lock_id=lock_id, before=None, after=lock)],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.DISPATCH_PREPARED.value, {"object_type": task["object_type"], "object_id": task["object_id"]}, command.idempotency_key, {"dispatch_intent_id": dispatch_id, "run_id": run_id}),
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"dispatch_intent_id": dispatch_id, "run_id": run_id, "lock_id": lock_id}))

    def _artifact_payload(self, artifact_id: Optional[str]) -> Dict[str, object]:
        if artifact_id is None:
            return {}
        metadata = self.store.get_artifact_metadata(artifact_id)
        if metadata is None:
            return {}
        return self.artifact_store.read_payload(metadata["artifact_type"], metadata["artifact_id"])

    def _build_dispatch_payload(self, dispatch: Dict[str, object], run: Dict[str, object]) -> Dict[str, object]:
        run_contract = self._artifact_payload(dispatch.get("run_contract_ref"))  # type: ignore[arg-type]
        session_scaffold = self._artifact_payload(dispatch.get("session_scaffold_ref"))  # type: ignore[arg-type]
        artifact_dir = self.context.paths.artifact_root / "runs" / str(run["object_id"])
        return {
            "run_id": run["object_id"],
            "workspace_ref": run["workspace_ref"],
            "run_contract_ref": dispatch.get("run_contract_ref"),
            "session_scaffold_ref": dispatch.get("session_scaffold_ref"),
            "run_prompt": run_contract.get("run_prompt", "完成当前 Hive 工作单元并输出结构化 handoff JSON。"),
            "run_contract": run_contract,
            "session_scaffold": session_scaffold,
            "artifact_export_dir": str(artifact_dir),
        }

    def launch_run(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        dispatch = self.store.get_runtime_object(command.payload["dispatch_intent_id"])
        if dispatch is None:
            raise ValueError(f"dispatch intent missing: {command.payload['dispatch_intent_id']}")
        run = self.store.get_runtime_object(dispatch["run_id"])
        if run is None:
            raise ValueError(f"run missing for dispatch: {dispatch['run_id']}")

        before_dispatch = dict(dispatch)
        before_run = dict(run)
        dispatch["status"] = "launch_requested"
        run["status"] = "starting"
        run["launch_attempt"] = int(run.get("launch_attempt", 0)) + 1
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[
                ChangeDelta(dispatch["object_type"], dispatch["object_id"], before_dispatch, dispatch),
                ChangeDelta(run["object_type"], run["object_id"], before_run, run),
            ],
            external_side_effects=[
                SideEffectToken(
                    token_id=make_id("side_effect"),
                    side_effect_type="launch_run",
                    status="requested",
                    executor_name=self.adapter.name,
                    object_refs=[dispatch["object_id"], run["object_id"]],
                    payload={"launch_attempt": run["launch_attempt"]},
                )
            ],
            reconciliation_markers=[{"type": "launch_run", "run_id": run["object_id"], "dispatch_intent_id": dispatch["object_id"]}],
        )
        self.store.apply_changeset(changeset)

        launch_result = self.adapter.launch_run(run["object_id"], self._build_dispatch_payload(dispatch, run))
        return self._finalize(
            command,
            CommandResult(
                command_name=command.command_name,
                command_id=command.command_id,
                status="committed",
                data={"run_id": run["object_id"], "adapter_run_ref": launch_result.adapter_run_ref, "launch_status": launch_result.status},
            ),
        )

    def acknowledge_run_started(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        run = self.store.get_runtime_object(command.payload["run_id"])
        if run is None:
            raise ValueError(f"run missing: {command.payload['run_id']}")
        if run["status"] == "running":
            return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="noop", data={"run_id": run["object_id"]}))

        task = self.store.get_runtime_object(run["task_id"])
        dispatch = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value) if item["run_id"] == run["object_id"])
        lock = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value) if item.get("owner_run_id") == run["object_id"])
        before_run, before_task, before_dispatch, before_lock = dict(run), dict(task), dict(dispatch), dict(lock)
        run["status"] = "running"
        run["adapter_run_ref"] = command.payload["adapter_run_ref"]
        run["started_at"] = command.payload.get("started_at", utc_now())
        task["status"] = "dispatched"
        dispatch["status"] = "acknowledged"
        lock["status"] = "active"
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[
                ChangeDelta(run["object_type"], run["object_id"], before_run, run),
                ChangeDelta(task["object_type"], task["object_id"], before_task, task),
                ChangeDelta(dispatch["object_type"], dispatch["object_id"], before_dispatch, dispatch),
            ],
            lock_deltas=[LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock)],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.AGENT_RUN_STARTED.value, {"object_type": run["object_type"], "object_id": run["object_id"]}, command.idempotency_key, {"run_id": run["object_id"]}),
                OutboxEvent(make_id("event"), EventType.TASK_DISPATCHED.value, {"object_type": task["object_type"], "object_id": task["object_id"]}, command.idempotency_key, {"task_id": task["object_id"]}),
                OutboxEvent(make_id("event"), EventType.LOCK_ACQUIRED.value, {"object_type": lock["object_type"], "object_id": lock["object_id"]}, command.idempotency_key, {"lock_id": lock["object_id"]}),
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"run_id": run["object_id"]}))

    def _run_related_objects(self, run_id: str):  # type: ignore[no-untyped-def]
        run = self.store.get_runtime_object(run_id)
        task = self.store.get_runtime_object(run["task_id"]) if run else None
        dispatch = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value) if item["run_id"] == run_id)
        lock = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value) if item.get("owner_run_id") == run_id)
        return run, task, dispatch, lock

    def report_run_exit(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        run, task, dispatch, lock = self._run_related_objects(command.payload["run_id"])
        if run is None or task is None:
            raise ValueError(f"run or task missing: {command.payload['run_id']}")
        before_run, before_task, before_dispatch, before_lock = dict(run), dict(task), dict(dispatch), dict(lock)
        exit_status = command.payload["exit_status"]
        run["status"] = "start_failed" if run["status"] == "starting" and exit_status in {"failed", "start_failed"} else "exited"
        run["exit_status"] = exit_status
        run["exited_at"] = command.payload.get("exited_at", utc_now())
        run["last_poll_at"] = command.payload.get("observed_at", utc_now())
        if exit_status in {"completed", "success", "succeeded"}:
            task["status"] = "dispatched"
            lock["status"] = "active"
        else:
            task["status"] = "awaiting_recovery"
            lock["status"] = "recovery_hold"
            dispatch["status"] = "recovery_pending"
        event_type = EventType.AGENT_RUN_EXITED if run["status"] == "exited" else EventType.AGENT_RUN_START_FAILED
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[
                ChangeDelta(run["object_type"], run["object_id"], before_run, run),
                ChangeDelta(task["object_type"], task["object_id"], before_task, task),
                ChangeDelta(dispatch["object_type"], dispatch["object_id"], before_dispatch, dispatch),
            ],
            lock_deltas=[LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock)],
            outbox_events=[
                OutboxEvent(make_id("event"), event_type.value, {"object_type": run["object_type"], "object_id": run["object_id"]}, command.idempotency_key, {"run_id": run["object_id"], "exit_status": exit_status}),
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"run_id": run["object_id"], "exit_status": exit_status}))

    def record_host_observation(self, run_id: str, poll: PollResult) -> None:
        run = self.store.get_runtime_object(run_id)
        if run is None:
            return
        before = dict(run)
        run["last_poll_at"] = utc_now()
        run["adapter_run_ref"] = poll.adapter_run_ref or run.get("adapter_run_ref")
        logs = self.collect_logs(run_id)
        artifacts = self.collect_artifacts(run_id)
        if logs:
            run["last_log_at"] = utc_now()
        if artifacts:
            run["last_artifact_at"] = utc_now()
        if before == run:
            return
        self.store.apply_changeset(
            ChangeSet(
                changeset_id=make_id("changeset"),
                command_name="reconcile_once",
                command_id=make_id("command"),
                idempotency_key=f"reconcile_observation:{run_id}:{self.store.event_log_cursor()}:{run['last_poll_at']}",
                issued_at=utc_now(),
                actor_ref="orchestrator/runtime",
                correlation_id="corr_runtime_observation",
                object_deltas=[ChangeDelta(run["object_type"], run["object_id"], before, run)],
            )
        )

    def poll_run(self, run_id: str) -> Dict[str, object]:
        return self.adapter.poll_run(run_id).__dict__

    def collect_logs(self, run_id: str) -> List[str]:
        return self.adapter.collect_logs(run_id)

    def collect_artifacts(self, run_id: str) -> List[str]:
        return self.adapter.collect_artifacts(run_id)
