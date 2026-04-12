from __future__ import annotations

from hive_control_plane.packages.changesets.models import ChangeSet, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class CheckpointHandler(CommandSupport):
    def write_checkpoint(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        checkpoint_id = make_id("checkpoint")
        summary = {
            "open_tasks": [item["object_id"] for item in self.store.list_runtime_objects(RuntimeObjectType.TASK.value) if item["status"] not in {"accepted"}],
            "active_runs": [item["object_id"] for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value) if item["status"] in {"created", "starting", "running"}],
            "active_artifact_refs": command.payload.get("active_artifact_refs", []),
            "open_recoveries": [item["object_id"] for item in self.store.list_runtime_objects(RuntimeObjectType.RECOVERY_ACTION.value) if item["status"] == "started"],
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
