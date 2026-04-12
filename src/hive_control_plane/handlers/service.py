from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from hive_control_plane.adapters.base import ExecutorAdapter
from hive_control_plane.foundation.enums import (
    ArtifactStatus,
    ArtifactType,
    CompilationBatchStatus,
    EventType,
    PointerScope,
    RuntimeObjectType,
)
from hive_control_plane.foundation.ids import make_id, utc_now
from hive_control_plane.foundation.models import ChangeDelta, ChangeSet, CommandEnvelope, CommandResult, LockDelta, OutboxEvent, SideEffectToken
from hive_control_plane.storage.artifact_store import ArtifactStore
from hive_control_plane.storage.db import StateStore


class HiveService:
    def __init__(self, store: StateStore, artifact_store: ArtifactStore, adapter: ExecutorAdapter) -> None:
        self.store = store
        self.artifact_store = artifact_store
        self.adapter = adapter

    def _cached(self, command: CommandEnvelope) -> Optional[CommandResult]:
        return self.store.fetch_idempotent_result(command.idempotency_key)

    def _finalize(self, command: CommandEnvelope, result: CommandResult) -> CommandResult:
        self.store.record_idempotent_result(command.idempotency_key, command.command_name, command.command_id, result)
        return result

    def submit_user_input(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        raw_input_id = make_id("raw_input")
        payload = {
            "raw_input_id": raw_input_id,
            "source": command.payload["source"],
            "content": command.payload["content"],
            "conversation_ref": command.payload.get("conversation_ref"),
            "received_at": command.payload.get("received_at", utc_now()),
            "content_hash": self.store.raw_input_hash(command.payload["source"], command.payload["content"]),
        }
        self.store.insert_raw_input(payload)
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            outbox_events=[
                OutboxEvent(
                    event_id=make_id("event"),
                    event_type=EventType.USER_INPUT_RECEIVED.value,
                    object_ref={"object_type": "RawInput", "object_id": raw_input_id},
                    idempotency_key=command.idempotency_key,
                    payload={"raw_input_id": raw_input_id},
                )
            ],
        )
        self.store.apply_changeset(changeset)
        result = CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"raw_input_id": raw_input_id})
        return self._finalize(command, result)

    def compile_directive(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        raw_input = self.store.get_raw_input(command.payload["raw_input_ref"])
        directive_id = make_id("directive")
        directive = {
            "object_id": directive_id,
            "object_type": RuntimeObjectType.DIRECTIVE.value,
            "status": "applied",
            "source": raw_input["source"],
            "content": raw_input["content"],
            "created_at": utc_now(),
            "correlation_id": command.correlation_id,
            "research_artifact_refs": [],
            "evidence_pack_refs": [],
        }
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[ChangeDelta(object_type=directive["object_type"], object_id=directive_id, before=None, after=directive)],
            outbox_events=[
                OutboxEvent(
                    event_id=make_id("event"),
                    event_type=EventType.RUNTIME_DIRECTIVE_CREATED.value,
                    object_ref={"object_type": directive["object_type"], "object_id": directive_id},
                    idempotency_key=command.idempotency_key,
                    payload={"directive_id": directive_id},
                )
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"directive_id": directive_id}))

    def compile_plan(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        plan_revision_id = make_id("plan_revision")
        phase_id = make_id("phase")
        task_id = make_id("task")
        plan = {
            "object_id": plan_revision_id,
            "object_type": RuntimeObjectType.PLAN_REVISION.value,
            "status": "active",
            "created_at": utc_now(),
            "previous_revision_id": command.payload.get("current_plan_revision_id"),
            "directive_ids": [command.payload["directive_id"]],
            "active_phase_ids": [phase_id],
            "supersession_map": {},
            "product_spec_ref": None,
            "execution_package_ref": None,
            "task_graph_ref": None,
            "active_dossier_ref": None,
        }
        phase = {
            "object_id": phase_id,
            "object_type": RuntimeObjectType.PHASE.value,
            "status": "active",
            "title": "Implementation Bootstrap",
            "plan_revision_id": plan_revision_id,
            "task_ids": [task_id],
        }
        task = {
            "object_id": task_id,
            "object_type": RuntimeObjectType.TASK.value,
            "status": "draft",
            "plan_revision_id": plan_revision_id,
            "phase_id": phase_id,
            "objective": "Map directive to executable control-plane baseline.",
            "scope": ["control-plane", "storage", "commands", "tests"],
            "constraints": ["single-writer", "single-adapter", "poll-first"],
            "done_criteria": ["compile-dispatch-handoff-acceptance closed"],
            "validation_method": ["conformance tests"],
            "acceptance_policy_ref": "default",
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
                ChangeDelta(object_type=plan["object_type"], object_id=plan_revision_id, before=None, after=plan),
                ChangeDelta(object_type=phase["object_type"], object_id=phase_id, before=None, after=phase),
                ChangeDelta(object_type=task["object_type"], object_id=task_id, before=None, after=task),
            ],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.PLAN_COMPILED.value, {"object_type": plan["object_type"], "object_id": plan_revision_id}, command.idempotency_key, {"plan_revision_id": plan_revision_id}),
                OutboxEvent(make_id("event"), EventType.TASK_CREATED.value, {"object_type": task["object_type"], "object_id": task_id}, command.idempotency_key, {"task_id": task_id}),
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"plan_revision_id": plan_revision_id, "phase_id": phase_id, "task_id": task_id}))

    def qualify_task(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        task = self.store.get_runtime_object(command.payload["task_id"])
        before = dict(task)
        task["status"] = "ready"
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[ChangeDelta(object_type=task["object_type"], object_id=task["object_id"], before=before, after=task)],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.TASK_QUALIFIED.value, {"object_type": task["object_type"], "object_id": task["object_id"]}, command.idempotency_key, {"task_id": task["object_id"]})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"task_id": task["object_id"]}))

    def prepare_compilation_batch(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        compilation_batch_id = make_id("compilation_batch")
        batch = {
            "compilation_batch_id": compilation_batch_id,
            "trigger_ref": command.payload["trigger_ref"],
            "target_plan_revision_id": command.payload.get("target_plan_revision_id"),
            "status": CompilationBatchStatus.PREPARING.value,
            "compiled_at": utc_now(),
            "input_refs": command.payload.get("input_refs", []),
            "output_refs": [],
            "prepare_changeset_id": make_id("changeset"),
            "pending_pointer_updates": command.payload.get("pending_pointer_updates", []),
        }
        self.store.insert_compilation_batch(batch)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"compilation_batch_id": compilation_batch_id}))

    def _compile_artifact(self, command: CommandEnvelope, artifact_type: ArtifactType, pointer_scope: PointerScope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        artifact_id = f"{artifact_type.value}_{make_id('artifact')}"
        payload = command.payload["artifact_payload"]
        payload_info = self.artifact_store.write_payload(artifact_type.value, artifact_id, payload)
        metadata = {
            "artifact_id": artifact_id,
            "artifact_type": artifact_type.value,
            "status": ArtifactStatus.COMPILED_PENDING_ACTIVATION.value,
            "compilation_batch_id": command.payload["compilation_batch_id"],
            "compiled_at": utc_now(),
            "compiled_from_refs": command.payload.get("compiled_from_refs", []),
            "payload_root_uri": payload_info["payload_root_uri"],
            "payload_entry_uri": payload_info["payload_entry_uri"],
            "payload_format": payload_info["payload_format"],
            "payload_digest": payload_info["payload_digest"],
            "canonical_pointer_scope": pointer_scope.value,
            "plan_revision_id": command.payload.get("plan_revision_id"),
            "dispatch_intent_id": command.payload.get("dispatch_intent_id"),
        }
        self.store.insert_artifact_metadata(metadata)
        batch = self.store.get_compilation_batch(command.payload["compilation_batch_id"])
        outputs = list(batch["output_refs"])
        outputs.append(artifact_id)
        self.store.update_compilation_batch(command.payload["compilation_batch_id"], output_refs=outputs)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"artifact_id": artifact_id}))

    def compile_product_spec(self, command: CommandEnvelope) -> CommandResult:
        return self._compile_artifact(command, ArtifactType.PRODUCT_SPEC, PointerScope.PLAN_REVISION)

    def compile_task_graph(self, command: CommandEnvelope) -> CommandResult:
        return self._compile_artifact(command, ArtifactType.TASK_GRAPH, PointerScope.PLAN_REVISION)

    def compile_run_contract(self, command: CommandEnvelope) -> CommandResult:
        return self._compile_artifact(command, ArtifactType.RUN_CONTRACT, PointerScope.DISPATCH_INTENT)

    def compile_session_scaffold(self, command: CommandEnvelope) -> CommandResult:
        return self._compile_artifact(command, ArtifactType.SESSION_SCAFFOLD, PointerScope.DISPATCH_INTENT)

    def activate_compiled_artifacts(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        deltas: List[ChangeDelta] = []
        carrier_updates: Dict[str, Dict[str, Any]] = {}
        for update in command.payload["pointer_updates"]:
            metadata = self.store.get_artifact_metadata(update["artifact_id"])
            if not self.artifact_store.payload_exists(metadata["artifact_type"], metadata["artifact_id"]):
                raise RuntimeError(f"payload missing for artifact {metadata['artifact_id']}")
            carrier = carrier_updates.get(update["carrier_id"])
            if carrier is None:
                carrier = self.store.get_runtime_object(update["carrier_id"])
                carrier_updates[update["carrier_id"]] = carrier
            before = dict(carrier)
            previous_ref = carrier.get(update["pointer_field"])
            carrier[update["pointer_field"]] = metadata["artifact_id"]
            deltas.append(ChangeDelta(object_type=carrier["object_type"], object_id=carrier["object_id"], before=before, after=carrier))
            self.store.update_artifact_metadata(metadata["artifact_id"], status=ArtifactStatus.ACTIVE.value)
            if previous_ref:
                previous_metadata = self.store.get_artifact_metadata(previous_ref)
                if previous_metadata:
                    self.store.update_artifact_metadata(previous_ref, status=ArtifactStatus.SUPERSEDED.value, superseded_by_ref=metadata["artifact_id"])
        self.store.update_compilation_batch(
            command.payload["compilation_batch_id"],
            status=CompilationBatchStatus.COMPILED.value,
            activate_changeset_id=make_id("changeset"),
        )
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=deltas,
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.COMPILED_ARTIFACT_ACTIVATED.value, {"object_type": "CompilationBatch", "object_id": command.payload["compilation_batch_id"]}, command.idempotency_key, {"artifact_ids": [u["artifact_id"] for u in command.payload["pointer_updates"]]})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"activated": [u["artifact_id"] for u in command.payload["pointer_updates"]]}))

    def prepare_dispatch(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        task = self.store.get_runtime_object(command.payload["task_id"])
        active_dispatches = [
            item for item in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value)
            if item.get("task_id") == task["object_id"] and item["status"] in {"prepared", "launch_requested", "acknowledged"}
        ]
        active_runs = [
            item for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)
            if item.get("task_id") == task["object_id"] and item["status"] in {"created", "starting", "running"}
        ]
        if active_dispatches or active_runs:
            return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="noop", data={"reason": "dispatch_already_active"}))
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
                OutboxEvent(make_id("event"), EventType.DISPATCH_PREPARED.value, {"object_type": task["object_type"], "object_id": task["object_id"]}, command.idempotency_key, {"dispatch_intent_id": dispatch_id, "run_id": run_id})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"dispatch_intent_id": dispatch_id, "run_id": run_id, "lock_id": lock_id}))

    def launch_run(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        dispatch = self.store.get_runtime_object(command.payload["dispatch_intent_id"])
        run = self.store.get_runtime_object(dispatch["run_id"])
        before_dispatch = dict(dispatch)
        before_run = dict(run)
        dispatch["status"] = "launch_requested"
        run["status"] = "starting"
        launch_result = self.adapter.launch_run(run["object_id"], dispatch)
        run["adapter_run_ref"] = launch_result.adapter_run_ref
        side_effect_token = SideEffectToken(
            token_id=make_id("side_effect"),
            side_effect_type="launch_run",
            status=launch_result.status,
            executor_name=self.adapter.name,
            object_refs=[dispatch["object_id"], run["object_id"]],
        )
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
            external_side_effects=[side_effect_token],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"run_id": run["object_id"], "adapter_run_ref": launch_result.adapter_run_ref, "launch_status": launch_result.status}))

    def acknowledge_run_started(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        run = self.store.get_runtime_object(command.payload["run_id"])
        task = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.TASK.value) if item["object_id"] == run["task_id"])
        dispatch = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value) if item["run_id"] == run["object_id"])
        lock = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value) if item.get("owner_run_id") == run["object_id"])
        before_run, before_task, before_dispatch, before_lock = dict(run), dict(task), dict(dispatch), dict(lock)
        run["status"] = "running"
        run["adapter_run_ref"] = command.payload["adapter_run_ref"]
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
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"run_id": run["object_id"]}))

    def confirm_run_started(self, command: CommandEnvelope) -> CommandResult:
        return self.acknowledge_run_started(command)

    def poll_run(self, run_id: str) -> Dict[str, Any]:
        return self.adapter.poll_run(run_id).__dict__

    def collect_logs(self, run_id: str) -> List[str]:
        return self.adapter.collect_logs(run_id)

    def collect_artifacts(self, run_id: str) -> List[str]:
        return self.adapter.collect_artifacts(run_id)

    def submit_handoff(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        run = self.store.get_runtime_object(command.payload["run_id"])
        task = self.store.get_runtime_object(command.payload["task_id"])
        handoff_id = make_id("handoff")
        handoff = {
            "object_id": handoff_id,
            "object_type": RuntimeObjectType.HANDOFF.value,
            "status": "submitted",
            "task_id": task["object_id"],
            "run_id": run["object_id"],
            "result_claim": command.payload["result_claim"],
            "artifact_refs": command.payload.get("artifact_refs", []),
            "validation_results": command.payload.get("validation_results", []),
            "submitted_at": utc_now(),
        }
        before_task = dict(task)
        before_run = dict(run)
        task["status"] = "awaiting_acceptance"
        run["handoff_ref"] = handoff_id
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[
                ChangeDelta(handoff["object_type"], handoff_id, None, handoff),
                ChangeDelta(task["object_type"], task["object_id"], before_task, task),
                ChangeDelta(run["object_type"], run["object_id"], before_run, run),
            ],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.HANDOFF_SUBMITTED.value, {"object_type": handoff["object_type"], "object_id": handoff_id}, command.idempotency_key, {"handoff_id": handoff_id})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"handoff_id": handoff_id}))

    def run_acceptance(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        handoff = self.store.get_runtime_object(command.payload["handoff_id"])
        task = self.store.get_runtime_object(command.payload["task_id"])
        acceptance_id = make_id("acceptance")
        acceptance = {
            "object_id": acceptance_id,
            "object_type": RuntimeObjectType.ACCEPTANCE.value,
            "status": "accepted",
            "task_id": task["object_id"],
            "handoff_id": handoff["object_id"],
            "run_id": handoff["run_id"],
            "reason": "golden_path",
            "evaluated_at": utc_now(),
        }
        before_task = dict(task)
        task["status"] = "accepted"
        lock = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value) if item.get("owner_task_id") == task["object_id"])
        before_lock = dict(lock)
        lock["status"] = "released"
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[
                ChangeDelta(acceptance["object_type"], acceptance_id, None, acceptance),
                ChangeDelta(task["object_type"], task["object_id"], before_task, task),
            ],
            lock_deltas=[LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock)],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.ACCEPTANCE_PASSED.value, {"object_type": acceptance["object_type"], "object_id": acceptance_id}, command.idempotency_key, {"acceptance_id": acceptance_id})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"acceptance_id": acceptance_id}))

    def write_checkpoint(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached
        checkpoint_id = make_id("checkpoint")
        summary = {
            "open_tasks": [item["object_id"] for item in self.store.list_runtime_objects(RuntimeObjectType.TASK.value) if item["status"] != "accepted"],
            "active_runs": [item["object_id"] for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value) if item["status"] in {"created", "starting", "running"}],
            "active_artifact_refs": command.payload.get("active_artifact_refs", []),
        }
        self.store.write_checkpoint(
            {
                "checkpoint_id": checkpoint_id,
                "plan_revision_id": command.payload.get("plan_revision_id"),
                "event_log_cursor": self.store.event_log_cursor(),
                "summary": summary,
                "created_at": utc_now(),
            }
        )
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.CHECKPOINT_WRITTEN.value, {"object_type": "Checkpoint", "object_id": checkpoint_id}, command.idempotency_key, {"checkpoint_id": checkpoint_id})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"checkpoint_id": checkpoint_id}))
