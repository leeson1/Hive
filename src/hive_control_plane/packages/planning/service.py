from __future__ import annotations

from typing import Any, Dict, List

from hive_control_plane.packages.changesets.models import ArtifactMetadataDelta, ChangeDelta, ChangeSet, CompilationBatchDelta, OutboxEvent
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
    def compile_plan(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        directive = self.store.get_runtime_object(command.payload["directive_id"])
        if directive is None:
            raise ValueError(f"directive not found: {command.payload['directive_id']}")

        plan_revision_id = make_id("plan_revision")
        phase_id = make_id("phase")
        task_id = make_id("task")
        plan = {
            "object_id": plan_revision_id,
            "object_type": RuntimeObjectType.PLAN_REVISION.value,
            "status": "active",
            "created_at": utc_now(),
            "previous_revision_id": command.payload.get("current_plan_revision_id"),
            "directive_ids": [directive["object_id"]],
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
            "objective": directive["content"],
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
        return self._finalize(
            command,
            CommandResult(
                command_name=command.command_name,
                command_id=command.command_id,
                status="committed",
                data={"plan_revision_id": plan_revision_id, "phase_id": phase_id, "task_id": task_id},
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
        product_spec_ref = command.payload.get("product_spec_ref")
        return {
            "run_contract_id": f"rc_{make_id('artifact')}",
            "role": command.payload.get("role", "execution_agent"),
            "objective": task["objective"],
            "inputs": {
                "directive_refs": command.payload.get("directive_refs", []),
                "task_refs": [task["object_id"]],
                "spec_refs": [product_spec_ref] if product_spec_ref else [],
            },
            "evidence_to_read": command.payload.get("evidence_to_read", []),
            "file_path_scope": {
                "allowed_paths": task.get("scope", []),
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
        latest_checkpoint = self.store.get_latest_checkpoint()
        task_handoffs = [item for item in self.store.list_runtime_objects(RuntimeObjectType.HANDOFF.value) if item.get("task_id") == command.payload["task_id"]]
        return {
            "requirement_feature_coverage_view": {
                "task_id": command.payload["task_id"],
                "task_status": task["status"] if task else "unknown",
                "done_criteria": task.get("done_criteria", []) if task else [],
            },
            "recent_progress_digest": {
                "latest_checkpoint_id": latest_checkpoint["checkpoint_id"] if latest_checkpoint else None,
                "recent_handoff_ids": [item["object_id"] for item in task_handoffs[-3:]],
            },
            "workspace_bootstrap_entry": {
                "workspace_root": str(self.context.paths.workspace_root),
                "repo_root": str(self.context.paths.workspace_root.parent.parent),
                "log_root": str(self.context.paths.log_root),
            },
            "baseline_smoke_check_contract": {
                "checks": ["workspace accessible", "repo readable", "command entry present"],
            },
            "read_first_manifest": {
                "refs": [
                    {"kind": "task", "ref": command.payload["task_id"]},
                    {"kind": "plan_revision", "ref": command.payload.get("plan_revision_id")},
                    {"kind": "checkpoint", "ref": latest_checkpoint["checkpoint_id"] if latest_checkpoint else None},
                ]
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
