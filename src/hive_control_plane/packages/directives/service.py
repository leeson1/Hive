from __future__ import annotations

from typing import Dict, List, Optional

from hive_control_plane.packages.changesets.models import ChangeDelta, ChangeSet, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class DirectiveHandler(CommandSupport):
    def _active_plan_revision(self) -> Optional[Dict[str, object]]:
        plans = sorted(
            self.store.list_runtime_objects(RuntimeObjectType.PLAN_REVISION.value, status="active"),
            key=lambda item: item.get("created_at", ""),
        )
        return plans[-1] if plans else None

    def _open_tasks(self) -> List[Dict[str, object]]:
        return [
            item
            for item in self.store.list_runtime_objects(RuntimeObjectType.TASK.value)
            if item["status"] not in {"accepted", "cancelled", "archived", "superseded"}
        ]

    def compile_directive(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        raw_input = self.store.get_raw_input(command.payload["raw_input_ref"])
        if raw_input is None:
            raise ValueError(f"raw input not found: {command.payload['raw_input_ref']}")

        active_plan = self._active_plan_revision()
        open_tasks = self._open_tasks()
        active_runs = [
            item["object_id"]
            for item in self.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value)
            if item["status"] in {"created", "starting", "running"}
        ]
        affected_task_ids = [item["object_id"] for item in open_tasks]
        decision = "replan" if active_plan else "continue"
        required_actions = ["create_plan_revision"]
        if affected_task_ids:
            required_actions.append("supersede_task")
        if active_runs:
            required_actions.append("request_soft_cancel")

        directive_id = make_id("directive")
        directive = {
            "object_id": directive_id,
            "object_type": RuntimeObjectType.DIRECTIVE.value,
            "status": "applied",
            "source": raw_input["source"],
            "content": raw_input["content"],
            "created_at": utc_now(),
            "correlation_id": command.correlation_id,
            "priority": "high" if active_plan else "normal",
            "decision": decision,
            "required_actions": required_actions,
            "current_plan_revision_id": active_plan["object_id"] if active_plan else None,
            "affected_task_ids": affected_task_ids,
            "affected_run_ids": active_runs,
            "impact_scope": {
                "charter": False,
                "execution_plan": True,
                "phases": list(active_plan.get("active_phase_ids", [])) if active_plan else [],
                "tasks": affected_task_ids,
                "active_runs": active_runs,
            },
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
