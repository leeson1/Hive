from __future__ import annotations

from hive_control_plane.packages.runtime.context import ControlPlaneContext
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class CommandSupport:
    def __init__(self, context: ControlPlaneContext) -> None:
        self.context = context

    @property
    def store(self):  # type: ignore[no-untyped-def]
        return self.context.store

    @property
    def artifact_store(self):  # type: ignore[no-untyped-def]
        return self.context.artifact_store

    @property
    def adapter(self):  # type: ignore[no-untyped-def]
        return self.context.adapter

    def _cached(self, command: CommandEnvelope):  # type: ignore[no-untyped-def]
        return self.store.fetch_idempotent_result(command.idempotency_key)

    def _finalize(self, command: CommandEnvelope, result: CommandResult) -> CommandResult:
        self.store.record_idempotent_result(command.idempotency_key, command.command_name, command.command_id, result)
        return result
