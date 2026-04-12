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
    def __init__(self, context, *, runs: RunsHandler, recovery: RecoveryHandler, checkpointing):  # type: ignore[no-untyped-def]
        super().__init__(context)
        self.runs = runs
        self.recovery = recovery
        self.checkpointing = checkpointing

    def reconcile_once(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        published_events = self.store.publish_pending_outbox()
        observed_runs: List[Dict[str, str]] = []
        acknowledged_runs = 0
        exited_runs = 0
        recovery_actions = 0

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
                self.recovery.start_recovery(
                    make_command(
                        "start_recovery",
                        {"recovery_reason": "start_sla_timeout", "related_object_refs": related_refs, "latest_checkpoint_id": command.payload.get("checkpoint_id")},
                        idempotency_key=f"recovery:{run['object_id']}:{self.store.event_log_cursor() + recovery_actions + 1}",
                        issuer_ref="orchestrator/runtime",
                        correlation_id=command.correlation_id,
                    )
                )
                recovery_actions += 1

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
                    "observed_runs": observed_runs,
                    "acknowledged_runs": acknowledged_runs,
                    "exited_runs": exited_runs,
                    "recovery_actions": recovery_actions,
                    "checkpoint_id": checkpoint_result.data["checkpoint_id"],
                },
            ),
        )

    def request_context_reset(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        latest_checkpoint = self.store.get_latest_checkpoint()
        reset_id = make_id("context_reset_request")
        marker = {
            "object_id": reset_id,
            "object_type": RuntimeObjectType.CONTEXT_RESET_REQUEST.value,
            "status": "requested",
            "reason": command.payload["reason"],
            "checkpoint_id": command.payload.get("checkpoint_id") or (latest_checkpoint["checkpoint_id"] if latest_checkpoint else None),
            "next_event_cursor": command.payload.get("next_event_cursor", self.store.event_log_cursor()),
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
