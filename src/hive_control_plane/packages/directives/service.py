from __future__ import annotations

from hive_control_plane.packages.changesets.models import ChangeDelta, ChangeSet, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class DirectiveHandler(CommandSupport):
    def compile_directive(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        raw_input = self.store.get_raw_input(command.payload["raw_input_ref"])
        if raw_input is None:
            raise ValueError(f"raw input not found: {command.payload['raw_input_ref']}")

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
        return self._finalize(
            command,
            CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"directive_id": directive_id}),
        )
