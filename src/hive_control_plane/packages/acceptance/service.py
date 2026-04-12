from __future__ import annotations

from typing import Dict, List, Tuple

from hive_control_plane.packages.changesets.models import ChangeDelta, ChangeSet, LockDelta, OutboxEvent
from hive_control_plane.packages.ids_and_enums.enums import EventType, RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.runtime.command_support import CommandSupport
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult


class AcceptanceHandler(CommandSupport):
    def _requirement_ledger_for_task(self, task: Dict[str, object]) -> Dict[str, object] | None:
        plan_revision = self.store.get_runtime_object(task["plan_revision_id"])  # type: ignore[index]
        if plan_revision is None or not plan_revision.get("requirement_ledger_id"):
            return None
        return self.store.get_runtime_object(plan_revision["requirement_ledger_id"])

    def submit_handoff(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        run = self.store.get_runtime_object(command.payload["run_id"])
        task = self.store.get_runtime_object(command.payload["task_id"])
        if run is None or task is None:
            raise ValueError("run or task missing for handoff")

        handoff_id = make_id("handoff")
        handoff = {
            "object_id": handoff_id,
            "object_type": RuntimeObjectType.HANDOFF.value,
            "status": "submitted",
            "task_id": task["object_id"],
            "run_id": run["object_id"],
            "result_claim": command.payload["result_claim"],
            "artifact_refs": command.payload.get("artifact_refs", []),
            "validation_results": command.payload.get("validation_results", []),
            "summary": command.payload.get("summary"),
            "submitted_at": utc_now(),
        }
        before_task = dict(task)
        before_run = dict(run)
        task["status"] = "awaiting_acceptance"
        run["handoff_ref"] = handoff_id
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=[
                ChangeDelta(handoff["object_type"], handoff_id, None, handoff),
                ChangeDelta(task["object_type"], task["object_id"], before_task, task),
                ChangeDelta(run["object_type"], run["object_id"], before_run, run),
            ],
            outbox_events=[
                OutboxEvent(make_id("event"), EventType.HANDOFF_SUBMITTED.value, {"object_type": handoff["object_type"], "object_id": handoff_id}, command.idempotency_key, {"handoff_id": handoff_id}),
            ],
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"handoff_id": handoff_id}))

    def _decision(self, handoff: Dict[str, object], command: CommandEnvelope) -> Tuple[str, str]:
        forced = command.payload.get("decision")
        if forced:
            return forced, forced
        validations = handoff.get("validation_results", [])
        if any(item.get("status") in {"failed", "error"} for item in validations):  # type: ignore[union-attr]
            return "rejected", EventType.ACCEPTANCE_REJECTED.value
        if handoff.get("result_claim") == "partial":
            return "partial_accepted", EventType.ACCEPTANCE_PARTIALLY_ACCEPTED.value
        if handoff.get("result_claim") == "blocked":
            return "needs_followup", EventType.ACCEPTANCE_NEEDS_FOLLOWUP.value
        return "accepted", EventType.ACCEPTANCE_PASSED.value

    def run_acceptance(self, command: CommandEnvelope) -> CommandResult:
        cached = self._cached(command)
        if cached:
            return cached

        handoff = self.store.get_runtime_object(command.payload["handoff_id"])
        task = self.store.get_runtime_object(command.payload["task_id"])
        if handoff is None or task is None:
            raise ValueError("handoff or task missing for acceptance")

        decision, event_type = self._decision(handoff, command)
        acceptance_id = make_id("acceptance")
        acceptance = {
            "object_id": acceptance_id,
            "object_type": RuntimeObjectType.ACCEPTANCE.value,
            "status": decision,
            "task_id": task["object_id"],
            "handoff_id": handoff["object_id"],
            "run_id": handoff["run_id"],
            "reason": command.payload.get("reason", decision),
            "evaluated_at": utc_now(),
        }
        before_task = dict(task)
        lock = next(item for item in self.store.list_runtime_objects(RuntimeObjectType.LOCK.value) if item.get("owner_task_id") == task["object_id"])
        before_lock = dict(lock)
        requirement_ledger = self._requirement_ledger_for_task(task)
        object_deltas: List[ChangeDelta] = [
            ChangeDelta(acceptance["object_type"], acceptance_id, None, acceptance),
        ]
        if decision == "accepted":
            task["status"] = "accepted"
            lock["status"] = "released"
        elif decision == "rejected":
            task["status"] = "blocked"
            lock["status"] = "recovery_hold"
            issue_id = make_id("issue")
            issue = {
                "object_id": issue_id,
                "object_type": RuntimeObjectType.ISSUE.value,
                "status": "open",
                "task_id": task["object_id"],
                "reason": "acceptance_rejected",
                "created_at": utc_now(),
            }
            object_deltas.append(ChangeDelta(issue["object_type"], issue_id, None, issue))
        elif decision in {"needs_followup", "partial_accepted"}:
            task["status"] = decision
            lock["status"] = "released"
            followup_task_id = make_id("task")
            followup_task = {
                "object_id": followup_task_id,
                "object_type": RuntimeObjectType.TASK.value,
                "status": "ready",
                "plan_revision_id": task["plan_revision_id"],
                "phase_id": task["phase_id"],
                "objective": f"Follow up: {task['objective']}",
                "scope": task.get("scope", []),
                "constraints": task.get("constraints", []),
                "done_criteria": ["close follow-up from acceptance"],
                "validation_method": task.get("validation_method", []),
                "acceptance_policy_ref": task.get("acceptance_policy_ref", "default"),
            }
            object_deltas.append(ChangeDelta(followup_task["object_type"], followup_task_id, None, followup_task))
        if requirement_ledger is not None:
            before_ledger = dict(requirement_ledger)
            updated_entries = []
            for entry in requirement_ledger.get("entries", []):
                next_entry = dict(entry)
                if task["object_id"] in next_entry.get("planned_task_ids", []):
                    coverage_evidence = dict(next_entry.get("coverage_evidence", {}))
                    coverage_evidence["artifacts"] = sorted(set(list(coverage_evidence.get("artifacts", [])) + list(handoff.get("artifact_refs", []))))
                    coverage_evidence["validations"] = sorted(
                        set(list(coverage_evidence.get("validations", [])) + [item.get("name", item.get("status", "validation")) for item in handoff.get("validation_results", [])])
                    )
                    coverage_evidence["acceptances"] = sorted(set(list(coverage_evidence.get("acceptances", [])) + [acceptance_id]))
                    coverage_evidence["handoffs"] = sorted(set(list(coverage_evidence.get("handoffs", [])) + [handoff["object_id"]]))
                    next_entry["coverage_evidence"] = coverage_evidence
                    next_entry["covered_by_task_ids"] = sorted(set(list(next_entry.get("covered_by_task_ids", [])) + [task["object_id"]]))
                    if decision == "accepted":
                        next_entry["status"] = "accepted"
                        next_entry["accepted_by_acceptance_ids"] = sorted(set(list(next_entry.get("accepted_by_acceptance_ids", [])) + [acceptance_id]))
                    elif decision == "rejected":
                        next_entry["status"] = "blocked"
                    elif decision == "partial_accepted":
                        next_entry["status"] = "validated"
                    else:
                        next_entry["status"] = "covered"
                    if decision in {"needs_followup", "partial_accepted"}:
                        next_entry["planned_task_ids"] = sorted(set(list(next_entry.get("planned_task_ids", [])) + [followup_task_id]))
                updated_entries.append(next_entry)
            requirement_ledger["entries"] = updated_entries
            object_deltas.append(
                ChangeDelta(
                    requirement_ledger["object_type"],
                    requirement_ledger["object_id"],
                    before_ledger,
                    requirement_ledger,
                )
            )
        object_deltas.append(ChangeDelta(task["object_type"], task["object_id"], before_task, task))
        outbox_events = [OutboxEvent(make_id("event"), event_type, {"object_type": acceptance["object_type"], "object_id": acceptance_id}, command.idempotency_key, {"acceptance_id": acceptance_id})]
        if lock["status"] == "released":
            outbox_events.append(OutboxEvent(make_id("event"), EventType.LOCK_RELEASED.value, {"object_type": lock["object_type"], "object_id": lock["object_id"]}, command.idempotency_key, {"lock_id": lock["object_id"]}))
        changeset = ChangeSet(
            changeset_id=make_id("changeset"),
            command_name=command.command_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            issued_at=command.issued_at,
            actor_ref=command.issuer_ref,
            correlation_id=command.correlation_id,
            object_deltas=object_deltas,
            lock_deltas=[LockDelta(lock_id=lock["object_id"], before=before_lock, after=lock)],
            outbox_events=outbox_events,
        )
        self.store.apply_changeset(changeset)
        return self._finalize(command, CommandResult(command_name=command.command_name, command_id=command.command_id, status="committed", data={"acceptance_id": acceptance_id, "decision": decision}))
