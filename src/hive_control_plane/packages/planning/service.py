from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from hive_control_plane.packages.changesets.models import ArtifactMetadataDelta, ChangeDelta, ChangeSet, CompilationBatchDelta, LockDelta, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import (
    ArtifactStatus,
    ArtifactType,
    CompilationBatchStatus,
    EventType,
    PointerScope,
    RuntimeObjectType,
)
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class PlanningHandler(CommandSupport):
    TERMINAL_TASK_STATUSES = {"accepted", "cancelled", "archived", "superseded"}

    def _plan_tasks(self, plan_revision_id: str) -> List[Dict[str, Any]]:
        return [
            item
            for item in self.store.list_runtime_objects(RuntimeObjectType.TASK.value)
            if item.get("plan_revision_id") == plan_revision_id
        ]

    def _plan_phases(self, plan_revision_id: str) -> List[Dict[str, Any]]:
        return [
            item
            for item in self.store.list_runtime_objects(RuntimeObjectType.PHASE.value)
            if item.get("plan_revision_id") == plan_revision_id
        ]

    def _requirement_entry(
        self,
        *,
        directive: Dict[str, Any],
        task: Dict[str, Any],
        previous_requirement_ids: Iterable[str] = (),
    ) -> Dict[str, Any]:
        return {
            "requirement_id": make_id("requirement"),
            "description": directive["content"],
            "source": {"type": "directive", "ref": directive["object_id"]},
            "acceptance": list(task.get("done_criteria", [])),
            "validation": list(task.get("validation_method", [])),
            "status": "planned",
            "priority": directive.get("priority", "normal"),
            "scope_tags": list(task.get("scope", [])),
            "derived_from_requirement_ids": list(previous_requirement_ids),
            "planned_task_ids": [task["object_id"]],
            "covered_by_task_ids": [],
            "accepted_by_acceptance_ids": [],
            "coverage_evidence": {
                "artifacts": [],
                "validations": [],
                "acceptances": [],
                "handoffs": [],
            },
            "superseded_by_requirement_id": None,
        }

    def _requirement_ledger(
        self,
        *,
        plan_revision_id: str,
        directive: Dict[str, Any],
        task: Dict[str, Any],
        previous_ledger: Optional[Dict[str, Any]] = None,
        previous_requirement_ids: Iterable[str] = (),
    ) -> Dict[str, Any]:
        return {
            "object_id": make_id("requirement_ledger"),
            "object_type": RuntimeObjectType.REQUIREMENT_LEDGER.value,
            "status": "active",
            "plan_revision_id": plan_revision_id,
            "previous_ledger_id": None if previous_ledger is None else previous_ledger["object_id"],
            "source_directive_ids": [directive["object_id"]],
            "entries": [
                self._requirement_entry(
                    directive=directive,
                    task=task,
                    previous_requirement_ids=previous_requirement_ids,
                )
            ],
            "superseded_by_ref": None,
            "created_at": utc_now(),
        }

    def _runtime_object_delta(self, before: Dict[str, Any], after: Dict[str, Any]) -> ChangeDelta:
        return ChangeDelta(object_type=after["object_type"], object_id=after["object_id"], before=before, after=after)

    def compile_plan(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        directive = self.store.get_runtime_object(command.payload["directive_id"])
        if directive is None:
            raise ValueError(f"directive not found: {command.payload['directive_id']}")

        current_plan_revision_id = command.payload.get("current_plan_revision_id") or directive.get("current_plan_revision_id")
        current_plan = None if current_plan_revision_id is None else self.store.get_runtime_object(current_plan_revision_id)
        plan_revision_id = make_id("plan_revision")
        phase_id = make_id("phase")
        task_id = make_id("task")
        task = {
            "object_id": task_id,
            "object_type": RuntimeObjectType.TASK.value,
            "status": "draft",
            "plan_revision_id": plan_revision_id,
            "phase_id": phase_id,
            "objective": directive["content"],
            "scope": ["src/hive_control_plane", "tests", "docs", "README.md"],
            "constraints": ["single-writer", "single-adapter", "poll-first"],
            "done_criteria": ["compile-dispatch-handoff-acceptance closed"],
            "validation_method": ["conformance tests"],
            "acceptance_policy_ref": "default",
            "allowed_paths": ["src/hive_control_plane", "tests", "docs", "README.md"],
            "forbidden_paths": [],
        }
        previous_ledger = None
        previous_requirement_ids: List[str] = []
        supersession_map: Dict[str, str] = {}
        plan = {
            "object_id": plan_revision_id,
            "object_type": RuntimeObjectType.PLAN_REVISION.value,
            "status": "active",
            "created_at": utc_now(),
            "previous_revision_id": current_plan_revision_id,
            "directive_ids": [directive["object_id"]],
            "active_phase_ids": [phase_id],
            "supersession_map": supersession_map,
            "product_spec_ref": None,
            "execution_package_ref": None,
            "task_graph_ref": None,
            "active_dossier_ref": None,
            "requirement_ledger_id": None,
        }
        phase = {
            "object_id": phase_id,
            "object_type": RuntimeObjectType.PHASE.value,
            "status": "active",
            "title": "Implementation Bootstrap",
            "plan_revision_id": plan_revision_id,
            "task_ids": [task_id],
        }
        if current_plan is not None and current_plan.get("requirement_ledger_id"):
            previous_ledger = self.store.get_runtime_object(current_plan["requirement_ledger_id"])
            if previous_ledger is not None:
                previous_requirement_ids = [
                    entry["requirement_id"]
                    for entry in previous_ledger.get("entries", [])
                    if entry.get("status") not in {"accepted", "cancelled", "archived", "superseded"}
                ]
        requirement_ledger = self._requirement_ledger(
            plan_revision_id=plan_revision_id,
            directive=directive,
            task=task,
            previous_ledger=previous_ledger,
            previous_requirement_ids=previous_requirement_ids,
        )
        plan["requirement_ledger_id"] = requirement_ledger["object_id"]

        object_deltas = [
            ChangeDelta(object_type=plan["object_type"], object_id=plan_revision_id, before=None, after=plan),
            ChangeDelta(object_type=phase["object_type"], object_id=phase_id, before=None, after=phase),
            ChangeDelta(object_type=task["object_type"], object_id=task_id, before=None, after=task),
            ChangeDelta(object_type=requirement_ledger["object_type"], object_id=requirement_ledger["object_id"], before=None, after=requirement_ledger),
        ]
        lock_deltas = []
        outbox_events = [
            OutboxEvent(make_id("event"), EventType.PLAN_COMPILED.value, {"object_type": plan["object_type"], "object_id": plan_revision_id}, command.idempotency_key, {"plan_revision_id": plan_revision_id}),
            OutboxEvent(make_id("event"), EventType.TASK_CREATED.value, {"object_type": task["object_type"], "object_id": task_id}, command.idempotency_key, {"task_id": task_id}),
        ]

        if current_plan is not None:
            previous_plan = dict(current_plan)
            current_plan["status"] = "superseded"
            current_plan["active_phase_ids"] = []
            current_plan["superseded_by_ref"] = plan_revision_id
            object_deltas.append(self._runtime_object_delta(previous_plan, current_plan))

            previous_tasks = self._plan_tasks(current_plan_revision_id)
            for old_task in previous_tasks:
                if old_task["status"] in self.TERMINAL_TASK_STATUSES:
                    continue
                before_task = dict(old_task)
                old_task["status"] = "superseded"
                old_task["superseded_by_task_id"] = task_id
                supersession_map[old_task["object_id"]] = task_id
                object_deltas.append(self._runtime_object_delta(before_task, old_task))
                for run in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value):
                    if run.get("task_id") != old_task["object_id"] or run["status"] not in {"created", "starting", "running"}:
                        continue
                    before_run = dict(run)
                    run["status"] = "recovery_pending"
                    run["live_certainty"] = "unknown"
                    object_deltas.append(self._runtime_object_delta(before_run, run))
                for dispatch in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value):
                    if dispatch.get("task_id") != old_task["object_id"] or dispatch["status"] not in {"prepared", "launch_requested", "acknowledged"}:
                        continue
                    before_dispatch = dict(dispatch)
                    dispatch["status"] = "recovery_pending"
                    object_deltas.append(self._runtime_object_delta(before_dispatch, dispatch))
                for lock in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value):
                    if lock.get("owner_task_id") != old_task["object_id"] or lock["status"] not in {"reserved", "active"}:
                        continue
                    before_lock = dict(lock)
                    lock["status"] = "recovery_hold"
                    lock_deltas.append(LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock))

            for old_phase in self._plan_phases(current_plan_revision_id):
                if old_phase["status"] == "superseded":
                    continue
                before_phase = dict(old_phase)
                old_phase["status"] = "superseded"
                object_deltas.append(self._runtime_object_delta(before_phase, old_phase))

            if previous_ledger is not None:
                before_ledger = dict(previous_ledger)
                updated_entries = []
                next_requirement_id = requirement_ledger["entries"][0]["requirement_id"]
                for entry in previous_ledger.get("entries", []):
                    next_entry = dict(entry)
                    if next_entry.get("status") not in {"accepted", "cancelled", "archived", "superseded"}:
                        next_entry["status"] = "superseded"
                        next_entry["superseded_by_requirement_id"] = next_requirement_id
                    updated_entries.append(next_entry)
                previous_ledger["entries"] = updated_entries
                previous_ledger["status"] = "superseded"
                previous_ledger["superseded_by_ref"] = requirement_ledger["object_id"]
                object_deltas.append(self._runtime_object_delta(before_ledger, previous_ledger))

            outbox_events.append(
                OutboxEvent(
                    make_id("event"),
                    EventType.PLAN_REVISED.value,
                    {"object_type": plan["object_type"], "object_id": plan_revision_id},
                    command.idempotency_key,
                    {
                        "plan_revision_id": plan_revision_id,
                        "previous_revision_id": current_plan_revision_id,
                        "superseded_task_ids": list(supersession_map.keys()),
                    },
                )
            )

        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=object_deltas,
            lock_deltas=lock_deltas,
            outbox_events=outbox_events,
        )
        self.store.apply_changeset(changeset)
        return self._finalize(
            command,
            CommandResult(
                command_name=command.command_name,
                command_id=command.command_id,
                status="committed",
                data={
                    "plan_revision_id": plan_revision_id,
                    "phase_id": phase_id,
                    "task_id": task_id,
                    "requirement_ledger_id": requirement_ledger["object_id"],
                },
            ),
        )

    def qualify_task(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        task = self.store.get_runtime_object(command.payload["task_id"])
        if task is None:
            raise ValueError(f"task not found: {command.payload['task_id']}")

        before = dict(task)
        blocked_reason = command.payload.get("blocked_reason")
        task["status"] = "blocked" if blocked_reason else "ready"
        object_deltas = [ChangeDelta(object_type=task["object_type"], object_id=task["object_id"], before=before, after=task)]
        plan_revision = self.store.get_runtime_object(task["plan_revision_id"])
        if plan_revision is not None and plan_revision.get("requirement_ledger_id"):
            requirement_ledger = self.store.get_runtime_object(plan_revision["requirement_ledger_id"])
            if requirement_ledger is not None:
                before_ledger = dict(requirement_ledger)
                updated_entries = []
                for entry in requirement_ledger.get("entries", []):
                    next_entry = dict(entry)
                    if task["object_id"] in next_entry.get("planned_task_ids", []):
                        next_entry["status"] = "blocked" if blocked_reason else "planned"
                    updated_entries.append(next_entry)
                requirement_ledger["entries"] = updated_entries
                object_deltas.append(
                    ChangeDelta(
                        object_type=requirement_ledger["object_type"],
                        object_id=requirement_ledger["object_id"],
                        before=before_ledger,
                        after=requirement_ledger,
                    )
                )
        outbox_type = EventType.TASK_BLOCKED if blocked_reason else EventType.TASK_QUALIFIED
        if blocked_reason:
            issue_id = make_id("issue")
            issue = {
                "object_id": issue_id,
                "object_type": RuntimeObjectType.ISSUE.value,
                "status": "open",
                "task_id": task["object_id"],
                "reason": blocked_reason,
                "created_at": utc_now(),
            }
            object_deltas.append(ChangeDelta(object_type=issue["object_type"], object_id=issue_id, before=None, after=issue))
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=object_deltas,
            outbox_events=[
                OutboxEvent(make_id("event"), outbox_type.value, {"object_type": task["object_type"], "object_id": task["object_id"]}, command.idempotency_key, {"task_id": task["object_id"]})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"task_id": task["object_id"], "status": task["status"]}))

    def prepare_compilation_batch(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        changeset_id = make_id("changeset")
        compilation_batch_id = make_id("compilation_batch")
        batch = {
            "compilation_batch_id": compilation_batch_id,
            "trigger_ref": command.payload["trigger_ref"],
            "target_plan_revision_id": command.payload.get("target_plan_revision_id"),
            "status": CompilationBatchStatus.PREPARING.value,
            "compiled_at": utc_now(),
            "input_refs": command.payload.get("input_refs", []),
            "output_refs": [],
            "prepare_changeset_id": changeset_id,
            "activate_changeset_id": None,
            "pending_pointer_updates": command.payload.get("pending_pointer_updates", []),
        }
        self.store.apply_changeset(
            ChangeSet(
                changeset_id=changeset_id,
                command_name=command.command_name,
                command_id=command.command_id,
                idempotency_key=command.idempotency_key,
                issued_at=command.issued_at,
                actor_ref=command.issuer_ref,
                correlation_id=command.correlation_id,
                compilation_batch_deltas=[
                    CompilationBatchDelta(compilation_batch_id=compilation_batch_id, before=None, after=batch)
                ],
            )
        )
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"compilation_batch_id": compilation_batch_id}))

    def _compile_artifact(self, command: CommandEnvelope, artifact_type: ArtifactType, pointer_scope: PointerScope, payload: Dict[str, Any]) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        batch = self.store.get_compilation_batch(command.payload["compilation_batch_id"])
        if batch is None:
            raise ValueError(f"compilation batch missing: {command.payload['compilation_batch_id']}")

        artifact_id = f"{artifact_type.value}_{make_id('artifact')}"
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
            "directive_id": command.payload.get("directive_id"),
            "checkpoint_id": command.payload.get("checkpoint_id"),
            "superseded_by_ref": None,
            "activation_changeset_id": None,
            "is_embedded_payload": False,
            "payload_inline_json": None,
        }
        outputs = list(batch["output_refs"])
        outputs.append(artifact_id)
        updated_batch = dict(batch)
        updated_batch["output_refs"] = outputs
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            artifact_metadata_deltas=[ArtifactMetadataDelta(artifact_id=artifact_id, before=None, after=metadata)],
            compilation_batch_deltas=[
                CompilationBatchDelta(compilation_batch_id=batch["compilation_batch_id"], before=batch, after=updated_batch)
            ],
            outbox_events=[
                OutboxEvent(
                    make_id("event"),
                    EventType.COMPILED_ARTIFACT_PREPARED.value,
                    {"object_type": "CompilationBatch", "object_id": batch["compilation_batch_id"]},
                    command.idempotency_key,
                    {"artifact_id": artifact_id, "artifact_type": artifact_type.value},
                )
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"artifact_id": artifact_id}))

    def _default_run_contract(self, command: CommandEnvelope) -> Dict[str, Any]:
        task = self.store.get_runtime_object(command.payload["task_id"])
        if task is None:
            raise ValueError(f"task not found: {command.payload['task_id']}")
        plan_revision = self.store.get_runtime_object(task["plan_revision_id"])
        product_spec_ref = command.payload.get("product_spec_ref")
        return {
            "run_contract_id": f"rc_{make_id('artifact')}",
            "role": command.payload.get("role", "execution_agent"),
            "objective": task["objective"],
            "inputs": {
                "directive_refs": command.payload.get("directive_refs", []),
                "task_refs": [task["object_id"]],
                "spec_refs": [product_spec_ref] if product_spec_ref else [],
                "requirement_ledger_ref": None if plan_revision is None else plan_revision.get("requirement_ledger_id"),
            },
            "evidence_to_read": command.payload.get("evidence_to_read", []),
            "file_path_scope": {
                "allowed_paths": task.get("allowed_paths", task.get("scope", [])),
                "forbidden_paths": command.payload.get("forbidden_paths", []),
            },
            "constraints": task.get("constraints", []),
            "done_criteria": task.get("done_criteria", []),
            "validation_method": task.get("validation_method", []),
            "escalation_rule": [
                "遇到 spec 冲突或超出路径范围时立即升级",
                "缺失输入时提交 blocker handoff，不自行扩范围",
            ],
            "timeout_heartbeat_expectation": {
                "start_sla_minutes": 5,
                "heartbeat_minutes": 10,
                "hard_timeout_minutes": 60,
            },
            "handoff_requirements": [
                "modified_files",
                "validation_results",
                "assumptions",
                "risks",
                "next_steps",
                "partial_progress_if_incomplete",
            ],
            "run_prompt": "\n".join(
                [
                    "你在执行 Hive 派发的单次受限工作单元。",
                    f"目标：{task['objective']}",
                    "约束：",
                    *[f"- {item}" for item in task.get("constraints", [])],
                    "完成标准：",
                    *[f"- {item}" for item in task.get("done_criteria", [])],
                    "请在结束时输出符合 handoff schema 的 JSON，总结改动、验证、风险和后续步骤。",
                ]
            ),
        }

    def _default_session_scaffold(self, command: CommandEnvelope) -> Dict[str, Any]:
        task = self.store.get_runtime_object(command.payload["task_id"])
        plan_revision = None if task is None else self.store.get_runtime_object(task["plan_revision_id"])
        requirement_ledger = None
        if plan_revision is not None and plan_revision.get("requirement_ledger_id"):
            requirement_ledger = self.store.get_runtime_object(plan_revision["requirement_ledger_id"])
        latest_checkpoint = self.store.get_latest_checkpoint()
        task_handoffs = [item for item in self.store.list_runtime_objects(RuntimeObjectType.HANDOFF.value) if item.get("task_id") == command.payload["task_id"]]
        task_acceptances = [item for item in self.store.list_runtime_objects(RuntimeObjectType.ACCEPTANCE.value) if item.get("task_id") == command.payload["task_id"]]
        coverage_entries = []
        if requirement_ledger is not None:
            for entry in requirement_ledger.get("entries", []):
                if command.payload["task_id"] in entry.get("planned_task_ids", []) or command.payload["task_id"] in entry.get("covered_by_task_ids", []):
                    coverage_entries.append(entry)
        latest_handoff_id = task_handoffs[-1]["object_id"] if task_handoffs else None
        latest_acceptance_id = task_acceptances[-1]["object_id"] if task_acceptances else None
        return {
            "requirement_feature_coverage_view": {
                "requirement_ledger_id": None if requirement_ledger is None else requirement_ledger["object_id"],
                "entries": coverage_entries,
            },
            "recent_progress_digest": {
                "latest_checkpoint_id": latest_checkpoint["checkpoint_id"] if latest_checkpoint else None,
                "recent_handoff_ids": [item["object_id"] for item in task_handoffs[-3:]],
                "recent_acceptance_ids": [item["object_id"] for item in task_acceptances[-3:]],
                "recommended_next_step": "先读取 ledger、最近 handoff 与 acceptance，再做 smoke-check。",
            },
            "workspace_bootstrap_entry": {
                "workspace_root": str(self.context.paths.workspace_root),
                "repo_root": str(self.context.paths.workspace_root.parent.parent),
                "log_root": str(self.context.paths.log_root),
                "allowed_paths": task.get("allowed_paths", []) if task else [],
                "writable_boundary": "task_allowed_paths",
            },
            "baseline_smoke_check_contract": {
                "checks": ["workspace accessible", "repo readable", "command entry present"],
            },
            "read_first_manifest": {
                "refs": [
                    {"kind": "task", "ref": command.payload["task_id"]},
                    {"kind": "plan_revision", "ref": command.payload.get("plan_revision_id")},
                    {"kind": "requirement_ledger", "ref": None if requirement_ledger is None else requirement_ledger["object_id"]},
                    {"kind": "checkpoint", "ref": latest_checkpoint["checkpoint_id"] if latest_checkpoint else None},
                    {"kind": "handoff", "ref": latest_handoff_id},
                    {"kind": "acceptance", "ref": latest_acceptance_id},
                ]
            },
            "source_refs": {
                "checkpoint_id": latest_checkpoint["checkpoint_id"] if latest_checkpoint else None,
                "plan_revision_id": None if plan_revision is None else plan_revision["object_id"],
                "requirement_ledger_id": None if requirement_ledger is None else requirement_ledger["object_id"],
                "latest_handoff_id": latest_handoff_id,
                "latest_acceptance_id": latest_acceptance_id,
            },
        }

    def compile_product_spec(self, command: CommandEnvelope) -> CommandResult:
        payload = command.payload.get("artifact_payload") or {"objective": "unspecified", "success_criteria": []}
        return self._compile_artifact(command, ArtifactType.PRODUCT_SPEC, PointerScope.PLAN_REVISION, payload)

    def compile_task_graph(self, command: CommandEnvelope) -> CommandResult:
        payload = command.payload.get("artifact_payload") or {"task_nodes": [], "edges": []}
        return self._compile_artifact(command, ArtifactType.TASK_GRAPH, PointerScope.PLAN_REVISION, payload)

    def compile_run_contract(self, command: CommandEnvelope) -> CommandResult:
        payload = command.payload.get("artifact_payload") or self._default_run_contract(command)
        return self._compile_artifact(command, ArtifactType.RUN_CONTRACT, PointerScope.DISPATCH_INTENT, payload)

    def compile_session_scaffold(self, command: CommandEnvelope) -> CommandResult:
        payload = command.payload.get("artifact_payload") or self._default_session_scaffold(command)
        return self._compile_artifact(command, ArtifactType.SESSION_SCAFFOLD, PointerScope.DISPATCH_INTENT, payload)

    def activate_compiled_artifacts(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        batch = self.store.get_compilation_batch(command.payload["compilation_batch_id"])
        if batch is None:
            raise ValueError(f"compilation batch missing: {command.payload['compilation_batch_id']}")

        activation_changeset_id = make_id("changeset")
        carrier_updates: Dict[str, Dict[str, Any]] = {}
        carrier_originals: Dict[str, Dict[str, Any]] = {}
        metadata_deltas: List[ArtifactMetadataDelta] = []
        superseded_events: List[OutboxEvent] = []
        previous_refs: List[str] = []

        for update in command.payload["pointer_updates"]:
            metadata = self.store.get_artifact_metadata(update["artifact_id"])
            if metadata is None:
                raise ValueError(f"artifact metadata missing: {update['artifact_id']}")
            if not self.artifact_store.payload_exists(metadata["artifact_type"], metadata["artifact_id"]):
                raise RuntimeError(f"payload missing for artifact {metadata['artifact_id']}")

            carrier = carrier_updates.get(update["carrier_id"])
            if carrier is None:
                carrier = self.store.get_runtime_object(update["carrier_id"])
                if carrier is None:
                    raise ValueError(f"carrier missing: {update['carrier_id']}")
                carrier_originals[update["carrier_id"]] = dict(carrier)
                carrier_updates[update["carrier_id"]] = carrier
            previous_ref = carrier.get(update["pointer_field"])
            carrier[update["pointer_field"]] = metadata["artifact_id"]
            next_metadata = dict(metadata)
            next_metadata["status"] = ArtifactStatus.ACTIVE.value
            next_metadata["activation_changeset_id"] = activation_changeset_id
            metadata_deltas.append(
                ArtifactMetadataDelta(artifact_id=metadata["artifact_id"], before=metadata, after=next_metadata)
            )
            if previous_ref:
                previous_metadata = self.store.get_artifact_metadata(previous_ref)
                if previous_metadata:
                    previous_refs.append(previous_ref)
                    superseded_metadata = dict(previous_metadata)
                    superseded_metadata["status"] = ArtifactStatus.SUPERSEDED.value
                    superseded_metadata["superseded_by_ref"] = metadata["artifact_id"]
                    metadata_deltas.append(
                        ArtifactMetadataDelta(
                            artifact_id=previous_metadata["artifact_id"],
                            before=previous_metadata,
                            after=superseded_metadata,
                        )
                    )
                    superseded_events.append(
                        OutboxEvent(
                            make_id("event"),
                            EventType.COMPILED_ARTIFACT_SUPERSEDED.value,
                            {"object_type": "CompiledArtifactMetadata", "object_id": previous_metadata["artifact_id"]},
                            command.idempotency_key,
                            {"artifact_id": previous_metadata["artifact_id"], "superseded_by_ref": metadata["artifact_id"]},
                        )
                    )

        deltas = [
            ChangeDelta(
                object_type=carrier["object_type"],
                object_id=carrier_id,
                before=carrier_originals[carrier_id],
                after=carrier,
            )
            for carrier_id, carrier in carrier_updates.items()
        ]
        updated_batch = dict(batch)
        updated_batch["status"] = CompilationBatchStatus.COMPILED.value
        updated_batch["activate_changeset_id"] = activation_changeset_id
        changeset = ChangeSet(
            changeset_id=activation_changeset_id,
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=deltas,
            artifact_metadata_deltas=metadata_deltas,
            compilation_batch_deltas=[
                CompilationBatchDelta(
                    compilation_batch_id=batch["compilation_batch_id"],
                    before=batch,
                    after=updated_batch,
                )
            ],
            outbox_events=[
                OutboxEvent(
                    make_id("event"),
                    EventType.COMPILED_ARTIFACT_ACTIVATED.value,
                    {"object_type": "CompilationBatch", "object_id": command.payload["compilation_batch_id"]},
                    command.idempotency_key,
                    {
                        "artifact_ids": [u["artifact_id"] for u in command.payload["pointer_updates"]],
                        "previous_refs": previous_refs,
                    },
                ),
                *superseded_events,
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"activated": [u["artifact_id"] for u in command.payload["pointer_updates"]]}))
