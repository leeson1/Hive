from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from hive_control_plane.packages.adapters.base.adapter import PollResult
from hive_control_plane.packages.changesets.models import ChangeDelta, ChangeSet, LockDelta, OutboxEvent, SideEffectToken
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_in_minutes, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class RunsHandler(CommandSupport):
    ACTIVE_DISPATCH_STATUSES = {"prepared", "launch_requested", "acknowledged"}
    ACTIVE_RUN_STATUSES = {"created", "starting", "running"}
    REQUIRED_PHASE1_CAPABILITIES = ("launch_run", "poll_run", "collect_logs", "collect_artifacts", "workspace_isolation")

    def _task_requirement_ledger(self, task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        plan_revision = self.store.get_runtime_object(task["plan_revision_id"])
        if plan_revision is None or not plan_revision.get("requirement_ledger_id"):
            return None
        return self.store.get_runtime_object(plan_revision["requirement_ledger_id"])

    def _update_requirement_entry_status(
        self,
        *,
        task: Dict[str, Any],
        next_status: str,
    ) -> Optional[ChangeDelta]:
        requirement_ledger = self._task_requirement_ledger(task)
        if requirement_ledger is None:
            return None
        before_ledger = dict(requirement_ledger)
        updated_entries = []
        changed = False
        for entry in requirement_ledger.get("entries", []):
            next_entry = dict(entry)
            if task["object_id"] in next_entry.get("planned_task_ids", []):
                next_entry["status"] = next_status
                changed = True
            updated_entries.append(next_entry)
        if not changed:
            return None
        requirement_ledger["entries"] = updated_entries
        return ChangeDelta(requirement_ledger["object_type"], requirement_ledger["object_id"], before_ledger, requirement_ledger)

    def _lock_resource_mode(self, resource: Any) -> str:
        if isinstance(resource, dict):
            return str(resource.get("mode", "write"))
        return "write"

    def _lock_resource_path(self, resource: Any) -> str:
        if isinstance(resource, dict):
            return str(resource.get("path", ""))
        return str(resource)

    def _paths_conflict(self, left: str, right: str) -> bool:
        if not left or not right:
            return False
        if left == right:
            return True
        left_prefix = left if left.endswith("/") else f"{left}/"
        right_prefix = right if right.endswith("/") else f"{right}/"
        return left_prefix.startswith(right_prefix) or right_prefix.startswith(left_prefix)

    def _find_lock_conflicts(self, task_id: str, requested: List[Any]) -> List[Dict[str, Any]]:
        conflicts: List[Dict[str, Any]] = []
        requested_write_paths = [
            self._lock_resource_path(resource)
            for resource in requested
            if self._lock_resource_mode(resource) == "write"
        ]
        if not requested_write_paths:
            return conflicts
        for lock in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value):
            if lock.get("owner_task_id") == task_id or lock["status"] not in {"reserved", "active", "recovery_hold"}:
                continue
            existing_resources = lock.get("resource_refs", [])
            existing_write_paths = [
                self._lock_resource_path(resource)
                for resource in existing_resources
                if self._lock_resource_mode(resource) == "write"
            ]
            for requested_path in requested_write_paths:
                if any(self._paths_conflict(requested_path, existing_path) for existing_path in existing_write_paths):
                    conflicts.append(lock)
                    break
        return conflicts

    def _require_phase1_capabilities(self) -> None:
        capability = self.adapter.get_capability_profile()
        missing = [name for name in self.REQUIRED_PHASE1_CAPABILITIES if getattr(capability, name) != "yes"]
        if missing:
            raise ValueError(f"executor capability mismatch: missing {', '.join(missing)}")

    def _require_dispatch_artifact(self, artifact_id: str, expected_type: str) -> Dict[str, object]:
        metadata = self.store.get_artifact_metadata(artifact_id)
        if metadata is None:
            raise ValueError(f"artifact metadata missing: {artifact_id}")
        if metadata["artifact_type"] != expected_type:
            raise ValueError(f"artifact type mismatch for {artifact_id}: expected {expected_type}")
        if not self.artifact_store.payload_exists(metadata["artifact_type"], metadata["artifact_id"]):
            raise ValueError(f"artifact payload missing: {artifact_id}")
        return self.artifact_store.read_payload(metadata["artifact_type"], metadata["artifact_id"])

    def _has_other_active_run(self, task_id: str, run_id: str) -> bool:
        return any(
            item["object_id"] != run_id and item.get("task_id") == task_id and item["status"] in self.ACTIVE_RUN_STATUSES
            for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)
        )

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

        if task["status"] != "ready":
            raise ValueError(f"task not dispatchable from status {task['status']}")

        self._require_phase1_capabilities()
        self._require_dispatch_artifact(command.payload["run_contract_ref"], "run_contract")
        self._require_dispatch_artifact(command.payload["session_scaffold_ref"], "session_scaffold")
        conflicts = self._find_lock_conflicts(task["object_id"], command.payload.get("lock_request_set", []))
        if conflicts:
            issue_id = make_id("issue")
            issue = {
                "object_id": issue_id,
                "object_type": RuntimeObjectType.ISSUE.value,
                "status": "open",
                "task_id": task["object_id"],
                "reason": "lock_conflict",
                "conflicting_lock_ids": [item["object_id"] for item in conflicts],
                "created_at": utc_now(),
            }
            self.store.apply_changeset(
                ChangeSet(
                    changeset_id=make_id("changeset"),
                    command_name=command.command_name,
                    command_id=command.command_id,
                    idempotency_key=command.idempotency_key,
                    issued_at=command.issued_at,
                    actor_ref=command.issuer_ref,
                    correlation_id=command.correlation_id,
                    object_deltas=[ChangeDelta(issue["object_type"], issue_id, None, issue)],
                    outbox_events=[
                        OutboxEvent(
                            make_id("event"),
                            EventType.LOCK_CONFLICT_DETECTED.value,
                            {"object_type": issue["object_type"], "object_id": issue_id},
                            command.idempotency_key,
                            {"task_id": task["object_id"], "conflicting_lock_ids": issue["conflicting_lock_ids"]},
                        )
                    ],
                )
            )
            return self._finalize(
                command,
                CommandResult(
                    command_name=command.command_name,
                    command_id=command.command_id,
                    status="blocked",
                    data={"reason": "lock_conflict", "issue_id": issue_id, "conflicting_lock_ids": issue["conflicting_lock_ids"]},
                ),
            )

        dispatch_id = make_id("dispatch_intent")
        run_id = make_id("agent_run")
        lock_id = make_id("lock")
        before_task = dict(task)
        task["status"] = "dispatching"
        ledger_delta = self._update_requirement_entry_status(task=task, next_status="in_progress")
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
            "replacement_for_run_id": command.payload.get("replacement_for_run_id"),
            "recovery_context": command.payload.get("recovery_context", {}),
        }
        run = {
            "object_id": run_id,
            "object_type": RuntimeObjectType.AGENT_RUN.value,
            "status": "created",
            "task_id": task["object_id"],
            "executor_name": self.adapter.name,
            "workspace_ref": command.payload.get("workspace_ref", f"var/workspaces/{run_id}"),
            "lease_expires_at": command.payload.get("lease_expires_at", utc_in_minutes(10)),
            "start_sla_expires_at": command.payload.get("start_sla_expires_at", utc_in_minutes(5)),
            "created_at": utc_now(),
            "adapter_run_ref": None,
            "handoff_ref": None,
            "launch_attempt": 0,
            "started_at": None,
            "exited_at": None,
            "exit_status": None,
            "last_heartbeat_at": None,
            "last_poll_at": None,
            "last_log_at": None,
            "last_artifact_at": None,
            "heartbeat_state": "unknown",
            "live_certainty": "unknown",
            "soft_cancel_requested_at": None,
            "hard_kill_requested_at": None,
            "replacement_for_run_id": command.payload.get("replacement_for_run_id"),
            "superseded_by_run_id": None,
            "evidence_gap": command.payload.get("evidence_gap", False),
            "latest_recovery_action_id": command.payload.get("recovery_action_id"),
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
                *([] if ledger_delta is None else [ledger_delta]),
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
        run["last_heartbeat_at"] = run["started_at"]
        run["lease_expires_at"] = utc_in_minutes(10, base=run["started_at"])
        run["heartbeat_state"] = "live_confirmed"
        run["live_certainty"] = "confirmed_live"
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

    def record_heartbeat_observation(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        run = self.store.get_runtime_object(command.payload["run_id"])
        if run is None:
            raise ValueError(f"run missing: {command.payload['run_id']}")

        before_run = dict(run)
        last_heartbeat_at = run.get("last_heartbeat_at")
        if last_heartbeat_at and command.payload["observed_at"] < last_heartbeat_at:
            raise ValueError("heartbeat observation moved backwards")
        run["last_poll_at"] = command.payload["observed_at"]
        run["last_heartbeat_at"] = command.payload["observed_at"]
        run["last_log_at"] = command.payload.get("last_log_at", run.get("last_log_at"))
        run["last_artifact_at"] = command.payload.get("last_artifact_at", run.get("last_artifact_at"))
        run["adapter_run_ref"] = command.payload.get("adapter_run_ref") or run.get("adapter_run_ref")
        run["heartbeat_state"] = command.payload["heartbeat_state"]
        run["live_certainty"] = command.payload["live_certainty"]
        run["lease_expires_at"] = command.payload.get("lease_expires_at", utc_in_minutes(10, base=command.payload["observed_at"]))
        if before_run == run:
            return self._finalize(
                command,
                CommandResult(command_name=command.command_name, command_id=command.command_id, status="noop", data={"run_id": run["object_id"]}),
            )

        self.store.apply_changeset(
            ChangeSet(
                changeset_id=make_id("changeset"),
                command_name=command.command_name,
                command_id=command.command_id,
                idempotency_key=command.idempotency_key,
                issued_at=command.issued_at,
                actor_ref=command.issuer_ref,
                correlation_id=command.correlation_id,
                object_deltas=[ChangeDelta(run["object_type"], run["object_id"], before_run, run)],
                outbox_events=[
                    OutboxEvent(
                        make_id("event"),
                        EventType.AGENT_RUN_HEARTBEAT_REPORTED.value,
                        {"object_type": run["object_type"], "object_id": run["object_id"]},
                        command.idempotency_key,
                        {"run_id": run["object_id"], "heartbeat_state": run["heartbeat_state"], "live_certainty": run["live_certainty"]},
                    )
                ],
            )
        )
        return self._finalize(
            command,
            CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"run_id": run["object_id"]}),
        )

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
        run["last_heartbeat_at"] = run["last_poll_at"]
        run["heartbeat_state"] = "terminated"
        run["live_certainty"] = "confirmed_dead"
        stale_exit = self._has_other_active_run(task["object_id"], run["object_id"])
        if stale_exit:
            dispatch["status"] = "closed"
            lock["status"] = "released"
        elif exit_status in {"completed", "success", "succeeded"}:
            task["status"] = "dispatched"
            lock["status"] = "active"
        else:
            task["status"] = "awaiting_recovery"
            lock["status"] = "recovery_hold"
            dispatch["status"] = "recovery_pending"
        event_type = EventType.AGENT_RUN_EXITED if run["status"] == "exited" else EventType.AGENT_RUN_START_FAILED
        object_deltas = [
            ChangeDelta(run["object_type"], run["object_id"], before_run, run),
            ChangeDelta(dispatch["object_type"], dispatch["object_id"], before_dispatch, dispatch),
        ]
        if not stale_exit:
            object_deltas.insert(1, ChangeDelta(task["object_type"], task["object_id"], before_task, task))
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=object_deltas,
            lock_deltas=[LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock)],
            outbox_events=[
                OutboxEvent(
                    make_id("event"),
                    event_type.value,
                    {"object_type": run["object_type"], "object_id": run["object_id"]},
                    command.idempotency_key,
                    {"run_id": run["object_id"], "exit_status": exit_status, "stale_exit": stale_exit},
                ),
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"run_id": run["object_id"], "exit_status": exit_status}))

    def request_soft_cancel(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        run, task, dispatch, lock = self._run_related_objects(command.payload["run_id"])
        if run is None or task is None:
            raise ValueError(f"run or task missing: {command.payload['run_id']}")

        before_run, before_dispatch, before_lock = dict(run), dict(dispatch), dict(lock)
        run["soft_cancel_requested_at"] = command.payload.get("requested_at", utc_now())
        dispatch["status"] = "recovery_pending"
        lock["status"] = "recovery_hold"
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
                ChangeDelta(dispatch["object_type"], dispatch["object_id"], before_dispatch, dispatch),
            ],
            lock_deltas=[LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock)],
            external_side_effects=[
                SideEffectToken(
                    token_id=make_id("side_effect"),
                    side_effect_type="soft_cancel",
                    status="requested",
                    executor_name=self.adapter.name,
                    object_refs=[run["object_id"]],
                    payload={"reason": command.payload.get("reason")},
                )
            ],
            outbox_events=[
                OutboxEvent(
                    make_id("event"),
                    EventType.SOFT_CANCEL_REQUESTED.value,
                    {"object_type": run["object_type"], "object_id": run["object_id"]},
                    command.idempotency_key,
                    {"run_id": run["object_id"]},
                )
            ],
        )
        self.store.apply_changeset(changeset)
        stop_supported = self.adapter.soft_cancel(run["object_id"])
        return self._finalize(
            command,
            CommandResult(
                command_name=command.command_name,
                command_id=command.command_id,
                status="committed",
                data={"run_id": run["object_id"], "stop_supported": stop_supported},
            ),
        )

    def request_hard_kill(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        run, task, dispatch, lock = self._run_related_objects(command.payload["run_id"])
        if run is None or task is None:
            raise ValueError(f"run or task missing: {command.payload['run_id']}")

        before_run, before_dispatch, before_lock = dict(run), dict(dispatch), dict(lock)
        run["hard_kill_requested_at"] = command.payload.get("requested_at", utc_now())
        dispatch["status"] = "recovery_pending"
        lock["status"] = "recovery_hold"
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
                ChangeDelta(dispatch["object_type"], dispatch["object_id"], before_dispatch, dispatch),
            ],
            lock_deltas=[LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock)],
            external_side_effects=[
                SideEffectToken(
                    token_id=make_id("side_effect"),
                    side_effect_type="hard_kill",
                    status="requested",
                    executor_name=self.adapter.name,
                    object_refs=[run["object_id"]],
                    payload={"reason": command.payload.get("reason")},
                )
            ],
            outbox_events=[
                OutboxEvent(
                    make_id("event"),
                    EventType.HARD_KILL_REQUESTED.value,
                    {"object_type": run["object_type"], "object_id": run["object_id"]},
                    command.idempotency_key,
                    {"run_id": run["object_id"]},
                )
            ],
        )
        self.store.apply_changeset(changeset)
        kill_supported = self.adapter.hard_kill(run["object_id"])
        return self._finalize(
            command,
            CommandResult(
                command_name=command.command_name,
                command_id=command.command_id,
                status="committed",
                data={"run_id": run["object_id"], "kill_supported": kill_supported},
            ),
        )

    def record_host_observation(self, run_id: str, poll: PollResult) -> None:
        run = self.store.get_runtime_object(run_id)
        if run is None:
            return
        observed_at = utc_now()
        logs = self.collect_logs(run_id)
        artifacts = self.collect_artifacts(run_id)
        last_log_at = observed_at if logs else run.get("last_log_at")
        last_artifact_at = observed_at if artifacts else run.get("last_artifact_at")
        if poll.state == "running":
            heartbeat_state = "live_confirmed"
            live_certainty = "confirmed_live"
        elif logs or artifacts:
            heartbeat_state = "possibly_live"
            live_certainty = "possible_live"
        elif run.get("soft_cancel_requested_at") or run.get("hard_kill_requested_at"):
            heartbeat_state = "stale_observed"
            live_certainty = "unknown"
        else:
            heartbeat_state = "unknown"
            live_certainty = "unknown"
        self.record_heartbeat_observation(
            CommandEnvelope(
                command_name="record_heartbeat_observation",
                command_id=make_id("command"),
                idempotency_key=f"heartbeat:{run_id}:{self.store.event_log_cursor()}:{observed_at}",
                issued_at=observed_at,
                issuer_ref="orchestrator/runtime",
                correlation_id="corr_runtime_observation",
                payload={
                    "run_id": run_id,
                    "observed_at": observed_at,
                    "last_log_at": last_log_at,
                    "last_artifact_at": last_artifact_at,
                    "adapter_run_ref": poll.adapter_run_ref,
                    "heartbeat_state": heartbeat_state,
                    "live_certainty": live_certainty,
                },
            )
        )

    def poll_run(self, run_id: str) -> Dict[str, object]:
        return self.adapter.poll_run(run_id).__dict__

    def collect_logs(self, run_id: str) -> List[str]:
        return self.adapter.collect_logs(run_id)

    def collect_artifacts(self, run_id: str) -> List[str]:
        return self.adapter.collect_artifacts(run_id)
