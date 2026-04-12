from __future__ import annotations

from typing import List

from hive_control_plane.packages.changesets.models import ChangeDelta, ChangeSet, LockDelta, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class RecoveryHandler(CommandSupport):
    def start_recovery(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        recovery_id = make_id("recovery_action")
        recovery = {
            "object_id": recovery_id,
            "object_type": RuntimeObjectType.RECOVERY_ACTION.value,
            "status": "started",
            "recovery_reason": command.payload["recovery_reason"],
            "related_object_refs": command.payload["related_object_refs"],
            "latest_checkpoint_id": command.payload.get("latest_checkpoint_id"),
            "created_at": utc_now(),
        }
        object_deltas: List[ChangeDelta] = [ChangeDelta(recovery["object_type"], recovery_id, None, recovery)]
        lock_deltas: List[LockDelta] = []
        outbox_events = [
            OutboxEvent(make_id("event"), EventType.RECOVERY_STARTED.value, {"object_type": recovery["object_type"], "object_id": recovery_id}, command.idempotency_key, {"recovery_id": recovery_id}),
        ]

        for ref in command.payload["related_object_refs"]:
            related = self.store.get_runtime_object(ref)
            if related is None:
                continue
            before = dict(related)
            if related["object_type"] == RuntimeObjectType.LOCK.value:
                related["status"] = "recovery_hold"
                lock_deltas.append(LockDelta(lock_id=related["object_id"], before=before, after=related))
                outbox_events.append(OutboxEvent(make_id("event"), EventType.LOCK_RECOVERY_HELD.value, {"object_type": related["object_type"], "object_id": related["object_id"]}, command.idempotency_key, {"lock_id": related["object_id"]}))
                continue
            if related["object_type"] == RuntimeObjectType.DISPATCH_INTENT.value:
                related["status"] = "recovery_pending"
            elif related["object_type"] == RuntimeObjectType.AGENT_RUN.value:
                related["status"] = "recovery_pending"
                related["live_certainty"] = "unknown"
                related["latest_recovery_action_id"] = recovery_id
            elif related["object_type"] == RuntimeObjectType.TASK.value:
                if command.payload["recovery_reason"] in {"launch_ambiguity", "start_sla_timeout", "stale_reserved_lock"}:
                    related["status"] = "ready"
                    outbox_events.append(OutboxEvent(make_id("event"), EventType.TASK_REQUEUED.value, {"object_type": related["object_type"], "object_id": related["object_id"]}, command.idempotency_key, {"task_id": related["object_id"]}))
                else:
                    related["status"] = "blocked"
                    outbox_events.append(OutboxEvent(make_id("event"), EventType.TASK_BLOCKED.value, {"object_type": related["object_type"], "object_id": related["object_id"]}, command.idempotency_key, {"task_id": related["object_id"]}))
            object_deltas.append(ChangeDelta(related["object_type"], related["object_id"], before, related))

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
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"recovery_id": recovery_id}))
