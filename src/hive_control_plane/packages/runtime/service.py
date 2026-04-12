from __future__ import annotations

from typing import Dict, List

from hive_control_plane.packages.changesets.models import ChangeDelta, ChangeSet, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.recovery.service import RecoveryHandler
from hive_control_plane.packages.runs.service import RunsHandler
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult, make_command


class RuntimeHandler(CommandSupport):
    def __init__(self, context, *, runs: RunsHandler, recovery: RecoveryHandler, checkpointing, planning, acceptance):  # type: ignore[no-untyped-def]
        super().__init__(context)
        self.runs = runs
        self.recovery = recovery
        self.checkpointing = checkpointing
        self.planning = planning
        self.acceptance = acceptance

    def _related_recovery_refs(self, run: Dict[str, str]) -> List[str]:
        related_refs = [run["object_id"], run["task_id"]]
        related_refs.extend(
            item["object_id"]
            for item in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value)
            if item.get("run_id") == run["object_id"]
        )
        related_refs.extend(
            item["object_id"]
            for item in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value)
            if item.get("owner_run_id") == run["object_id"]
        )
        return related_refs

    def _directive_backlog(self) -> List[Dict[str, str]]:
        planned_directive_ids = {
            directive_id
            for plan in self.store.list_runtime_objects(RuntimeObjectType.PLAN_REVISION.value)
            for directive_id in plan.get("directive_ids", [])
        }
        directives = [
            item
            for item in self.store.list_runtime_objects(RuntimeObjectType.DIRECTIVE.value)
            if item["status"] == "applied" and item["object_id"] not in planned_directive_ids
        ]
        return sorted(directives, key=lambda item: item.get("created_at", ""))

    def _acceptance_backlog(self) -> List[Dict[str, str]]:
        accepted_handoffs = {
            item.get("handoff_id")
            for item in self.store.list_runtime_objects(RuntimeObjectType.ACCEPTANCE.value)
        }
        return [
            item
            for item in self.store.list_runtime_objects(RuntimeObjectType.HANDOFF.value)
            if item["object_id"] not in accepted_handoffs
        ]

    def _reassignable_runs(self) -> List[Dict[str, str]]:
        candidates: List[Dict[str, str]] = []
        for run in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value):
            if run["status"] != "recovery_pending":
                continue
            task = self.store.get_runtime_object(run["task_id"])
            if task is None or task["status"] != "ready":
                continue
            if any(
                item["object_id"] != run["object_id"] and item.get("task_id") == task["object_id"] and item["status"] in {"created", "starting", "running"}
                for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)
            ):
                continue
            candidates.append(run)
        return candidates

    def _open_tasks(self) -> List[str]:
        return [
            item["object_id"]
            for item in self.store.list_runtime_objects(RuntimeObjectType.TASK.value)
            if item["status"] not in {"accepted", "cancelled", "archived", "superseded"}
        ]

    def _active_runs(self) -> List[str]:
        return [
            item["object_id"]
            for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)
            if item["status"] in {"created", "starting", "running", "recovery_pending"}
        ]

    def _latest_handoff_ids(self, limit: int = 3) -> List[str]:
        handoffs = sorted(
            self.store.list_runtime_objects(RuntimeObjectType.HANDOFF.value),
            key=lambda item: item.get("submitted_at", ""),
        )
        return [item["object_id"] for item in handoffs[-limit:]]

    def rehydrate_and_reassign(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        failed_run = self.store.get_runtime_object(command.payload["failed_run_id"])
        task = self.store.get_runtime_object(command.payload["task_id"])
        if failed_run is None or task is None:
            raise ValueError("failed run or task missing for rehydrate_and_reassign")
        if task["status"] != "ready":
            return self._finalize(
                command,
                CommandResult(command_name=command.command_name, command_id=command.command_id, status="noop", data={"reason": "task_not_ready"}),
            )

        restore_probe = self.context.adapter.restore_run(failed_run["object_id"])
        if restore_probe is not None and restore_probe.state == "running":
            return self._finalize(
                command,
                CommandResult(command_name=command.command_name, command_id=command.command_id, status="noop", data={"reason": "restore_probe_live"}),
            )

        dispatch = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value) if item["run_id"] == failed_run["object_id"])
        latest_checkpoint = self.store.get_latest_checkpoint(task.get("plan_revision_id"))
        handoffs = [
            item for item in self.store.list_runtime_objects(RuntimeObjectType.HANDOFF.value) if item.get("task_id") == task["object_id"]
        ]
        artifacts = self.runs.collect_artifacts(failed_run["object_id"])
        logs = self.runs.collect_logs(failed_run["object_id"])
        evidence_gap = not bool(handoffs or artifacts or logs)
        recovery_context = {
            "failed_run_id": failed_run["object_id"],
            "failed_dispatch_intent_id": dispatch["object_id"],
            "checkpoint_id": latest_checkpoint["checkpoint_id"] if latest_checkpoint else None,
            "handoff_ids": [item["object_id"] for item in handoffs[-3:]],
            "artifact_refs": artifacts,
            "log_excerpt_count": len(logs),
            "evidence_gap": evidence_gap,
            "restore_probe_state": None if restore_probe is None else restore_probe.state,
        }

        batch = self.planning.prepare_compilation_batch(
            make_command(
                "prepare_compilation_batch",
                {"trigger_ref": failed_run["object_id"], "target_plan_revision_id": task.get("plan_revision_id")},
                idempotency_key=f"rehydrate_batch:{failed_run['object_id']}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )
        run_contract_payload = self.planning._default_run_contract(  # type: ignore[attr-defined]
            make_command(
                "compile_run_contract",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "task_id": task["object_id"],
                    "plan_revision_id": task.get("plan_revision_id"),
                },
                idempotency_key=f"rehydrate_contract_seed:{failed_run['object_id']}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )
        run_contract_payload["recovery_context"] = recovery_context
        run_contract_payload["inputs"]["recovered_handoff_refs"] = recovery_context["handoff_ids"]
        run_contract = self.planning.compile_run_contract(
            make_command(
                "compile_run_contract",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "task_id": task["object_id"],
                    "plan_revision_id": task.get("plan_revision_id"),
                    "artifact_payload": run_contract_payload,
                },
                idempotency_key=f"rehydrate_contract:{failed_run['object_id']}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )
        scaffold_payload = self.planning._default_session_scaffold(  # type: ignore[attr-defined]
            make_command(
                "compile_session_scaffold",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "task_id": task["object_id"],
                    "plan_revision_id": task.get("plan_revision_id"),
                },
                idempotency_key=f"rehydrate_scaffold_seed:{failed_run['object_id']}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )
        scaffold_payload["recovery_resume_manifest"] = recovery_context
        session_scaffold = self.planning.compile_session_scaffold(
            make_command(
                "compile_session_scaffold",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "task_id": task["object_id"],
                    "plan_revision_id": task.get("plan_revision_id"),
                    "artifact_payload": scaffold_payload,
                },
                idempotency_key=f"rehydrate_scaffold:{failed_run['object_id']}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )
        replacement_dispatch = self.runs.prepare_dispatch(
            make_command(
                "prepare_dispatch",
                {
                    "task_id": task["object_id"],
                    "executor_profile_ref": dispatch["executor_profile_ref"],
                    "workspace_plan": dispatch.get("workspace_plan", {}),
                    "lock_request_set": dispatch.get("lock_request_set", []),
                    "run_contract_ref": run_contract.data["artifact_id"],
                    "session_scaffold_ref": session_scaffold.data["artifact_id"],
                    "replacement_for_run_id": failed_run["object_id"],
                    "recovery_context": recovery_context,
                    "evidence_gap": evidence_gap,
                },
                idempotency_key=f"rehydrate_dispatch:{failed_run['object_id']}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )
        self.planning.activate_compiled_artifacts(
            make_command(
                "activate_compiled_artifacts",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "pointer_updates": [
                        {"carrier_id": replacement_dispatch.data["dispatch_intent_id"], "pointer_field": "run_contract_ref", "artifact_id": run_contract.data["artifact_id"]},
                        {"carrier_id": replacement_dispatch.data["dispatch_intent_id"], "pointer_field": "session_scaffold_ref", "artifact_id": session_scaffold.data["artifact_id"]},
                    ],
                },
                idempotency_key=f"rehydrate_activate:{failed_run['object_id']}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )

        updated_failed_run = dict(failed_run)
        updated_failed_run["superseded_by_run_id"] = replacement_dispatch.data["run_id"]
        updated_dispatch = dict(dispatch)
        updated_dispatch["status"] = "superseded"
        self.store.apply_changeset(
            ChangeSet(
                changeset_id=make_id("changeset"),
                command_name=command.command_name,
                command_id=command.command_id,
                idempotency_key=f"{command.idempotency_key}:lineage",
                issued_at=command.issued_at,
                actor_ref=command.issuer_ref,
                correlation_id=command.correlation_id,
                object_deltas=[
                    ChangeDelta(updated_failed_run["object_type"], updated_failed_run["object_id"], failed_run, updated_failed_run),
                    ChangeDelta(updated_dispatch["object_type"], updated_dispatch["object_id"], dispatch, updated_dispatch),
                ],
                outbox_events=[
                    OutboxEvent(
                        make_id("event"),
                        EventType.RUN_REHYDRATED_AND_REASSIGNED.value,
                        {"object_type": updated_failed_run["object_type"], "object_id": updated_failed_run["object_id"]},
                        command.idempotency_key,
                        {
                            "failed_run_id": failed_run["object_id"],
                            "replacement_run_id": replacement_dispatch.data["run_id"],
                            "replacement_dispatch_intent_id": replacement_dispatch.data["dispatch_intent_id"],
                            "evidence_gap": evidence_gap,
                        },
                    )
                ],
            )
        )
        return self._finalize(
            command,
            CommandResult(
                command_name=command.command_name,
                command_id=command.command_id,
                status="committed",
                data={
                    "replacement_run_id": replacement_dispatch.data["run_id"],
                    "replacement_dispatch_intent_id": replacement_dispatch.data["dispatch_intent_id"],
                    "run_contract_ref": run_contract.data["artifact_id"],
                    "session_scaffold_ref": session_scaffold.data["artifact_id"],
                    "evidence_gap": evidence_gap,
                },
            ),
        )

    def reconcile_once(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        published_events = self.store.publish_pending_outbox()
        observed_runs: List[Dict[str, str]] = []
        processed_directives = 0
        processed_acceptance = 0
        acknowledged_runs = 0
        exited_runs = 0
        recovery_actions = 0
        reassigned_runs = 0

        for run in list(self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)):
            if run["status"] not in {"starting", "running"}:
                continue
            poll = self.context.adapter.poll_run(run["object_id"])
            self.runs.record_host_observation(run["object_id"], poll)
            observed_runs.append({"run_id": run["object_id"], "state": poll.state})
            if run["status"] == "starting" and poll.state == "running":
                self.runs.acknowledge_run_started(
                    make_command(
                        "acknowledge_run_started",
                        {"run_id": run["object_id"], "adapter_run_ref": poll.adapter_run_ref or f"{self.context.adapter.name}://unknown"},
                        idempotency_key=f"start_ack:{run['object_id']}:{self.store.event_log_cursor() + acknowledged_runs + 1}",
                        issuer_ref="orchestrator/runtime",
                        correlation_id=command.correlation_id,
                    )
                )
                acknowledged_runs += 1
            elif poll.state in {"completed", "failed"}:
                exit_status = "completed" if poll.state == "completed" else "failed"
                self.runs.report_run_exit(
                    make_command(
                        "report_run_exit",
                        {"run_id": run["object_id"], "exit_status": exit_status, "observed_at": utc_now()},
                        idempotency_key=f"run_exit:{run['object_id']}:{self.store.event_log_cursor() + exited_runs + 1}",
                        issuer_ref="orchestrator/runtime",
                        correlation_id=command.correlation_id,
                    )
                )
                exited_runs += 1

        for run in list(self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)):
            if run["status"] == "starting" and run.get("start_sla_expires_at") and run["start_sla_expires_at"] <= utc_now():
                self.recovery.start_recovery(
                    make_command(
                        "start_recovery",
                        {"recovery_reason": "start_sla_timeout", "related_object_refs": self._related_recovery_refs(run), "latest_checkpoint_id": command.payload.get("checkpoint_id")},
                        idempotency_key=f"recovery:{run['object_id']}:{self.store.event_log_cursor() + recovery_actions + 1}",
                        issuer_ref="orchestrator/runtime",
                        correlation_id=command.correlation_id,
                    )
                )
                recovery_actions += 1

        for handoff in self._acceptance_backlog():
            self.acceptance.run_acceptance(
                make_command(
                    "run_acceptance",
                    {"task_id": handoff["task_id"], "handoff_id": handoff["object_id"]},
                    idempotency_key=f"auto_acceptance:{handoff['object_id']}:runtime",
                    issuer_ref="orchestrator/runtime",
                    correlation_id=command.correlation_id,
                )
            )
            processed_acceptance += 1

        for directive in self._directive_backlog():
            result = self.planning.compile_plan(
                make_command(
                    "compile_plan",
                    {
                        "directive_id": directive["object_id"],
                        "current_plan_revision_id": directive.get("current_plan_revision_id"),
                    },
                    idempotency_key=f"auto_plan:{directive['object_id']}:runtime",
                    issuer_ref="orchestrator/runtime",
                    correlation_id=command.correlation_id,
                )
            )
            self.planning.qualify_task(
                make_command(
                    "qualify_task",
                    {
                        "task_id": result.data["task_id"],
                        "plan_revision_id": result.data["plan_revision_id"],
                        "phase_id": result.data["phase_id"],
                    },
                    idempotency_key=f"auto_qualify:{result.data['task_id']}:runtime",
                    issuer_ref="orchestrator/runtime",
                    correlation_id=command.correlation_id,
                )
            )
            processed_directives += 1

        for run in self._reassignable_runs():
            result = self.rehydrate_and_reassign(
                make_command(
                    "rehydrate_and_reassign",
                    {"task_id": run["task_id"], "failed_run_id": run["object_id"]},
                    idempotency_key=f"rehydrate:{run['object_id']}:{self.store.event_log_cursor()}:{command.command_id}",
                    issuer_ref="orchestrator/runtime",
                    correlation_id=command.correlation_id,
                )
            )
            if result.status == "committed":
                reassigned_runs += 1

        checkpoint_result = self.checkpointing.write_checkpoint(
            make_command(
                "write_checkpoint",
                {"plan_revision_id": command.payload.get("plan_revision_id")},
                idempotency_key=f"checkpoint:{self.store.event_log_cursor()}:{command.command_id}",
                issuer_ref="orchestrator/runtime",
                correlation_id=command.correlation_id,
            )
        )
        return self._finalize(
            command,
            CommandResult(
                command_name=command.command_name,
                command_id=command.command_id,
                status="committed",
                data={
                    "published_events": published_events,
                    "processed_directives": processed_directives,
                    "processed_acceptance": processed_acceptance,
                    "observed_runs": observed_runs,
                    "acknowledged_runs": acknowledged_runs,
                    "exited_runs": exited_runs,
                    "recovery_actions": recovery_actions,
                    "reassigned_runs": reassigned_runs,
                    "ready_task_ids": [
                        item["object_id"]
                        for item in self.store.list_runtime_objects(RuntimeObjectType.TASK.value)
                        if item["status"] == "ready"
                    ],
                    "checkpoint_id": checkpoint_result.data["checkpoint_id"],
                },
            ),
        )

    def request_context_reset(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        latest_checkpoint = self.store.get_latest_checkpoint()
        active_plan_revisions = sorted(
            self.store.list_runtime_objects(RuntimeObjectType.PLAN_REVISION.value, status="active"),
            key=lambda item: item.get("created_at", ""),
        )
        active_plan_revision = active_plan_revisions[-1] if active_plan_revisions else None
        requirement_ledger_id = None if active_plan_revision is None else active_plan_revision.get("requirement_ledger_id")
        active_directive_ids = [
            item["object_id"]
            for item in self.store.list_runtime_objects(RuntimeObjectType.DIRECTIVE.value)
            if item["status"] == "applied"
        ]
        reset_id = make_id("context_reset_request")
        marker = {
            "object_id": reset_id,
            "object_type": RuntimeObjectType.CONTEXT_RESET_REQUEST.value,
            "status": "requested",
            "reason": command.payload["reason"],
            "checkpoint_id": command.payload.get("checkpoint_id") or (latest_checkpoint["checkpoint_id"] if latest_checkpoint else None),
            "next_event_cursor": command.payload.get("next_event_cursor", self.store.event_log_cursor()),
            "active_directive_ids": active_directive_ids,
            "active_plan_revision_id": None if active_plan_revision is None else active_plan_revision["object_id"],
            "requirement_ledger_id": requirement_ledger_id,
            "open_task_ids": self._open_tasks(),
            "active_run_ids": self._active_runs(),
            "latest_handoff_ids": self._latest_handoff_ids(),
            "created_at": utc_now(),
        }
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[ChangeDelta(marker["object_type"], marker["object_id"], None, marker)],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.CONTEXT_RESET_REQUESTED.value, {"object_type": marker["object_type"], "object_id": marker["object_id"]}, command.idempotency_key, {"context_reset_request_id": reset_id})
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"context_reset_request_id": reset_id}))
