from __future__ import annotations

from hive_control_plane.packages.changesets.models import ChangeSet, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import EventType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class IntakeHandler(CommandSupport):
    def submit_user_input(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        received_at = command.payload.get("received_at", utc_now())
        dedupe_info = self.store.raw_input_dedupe_key(command.payload["source"], command.payload["content"], received_at)
        existing = self.store.get_raw_input_by_dedupe_key(dedupe_info["dedupe_key"])
        if existing is not None:
            return self._finalize(
                command,
                CommandResult(
                    command_name=command.command_name,
                    command_id=command.command_id,
                    status="committed",
                    data={"raw_input_id": existing["raw_input_id"], "reused": True},
                ),
            )

        raw_input_id = make_id("raw_input")
        payload = {
            "raw_input_id": raw_input_id,
            "source": command.payload["source"],
            "content": command.payload["content"],
            "conversation_ref": command.payload.get("conversation_ref"),
            "received_at": received_at,
            "content_hash": dedupe_info["content_hash"],
            "time_bucket": dedupe_info["time_bucket"],
            "dedupe_key": dedupe_info["dedupe_key"],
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
        return self._finalize(
            command,
            CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"raw_input_id": raw_input_id}),
        )
