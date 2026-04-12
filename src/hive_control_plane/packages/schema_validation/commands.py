from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable

from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.ids_and_enums.registry import CANONICAL_COMMANDS, canonical_command_name, is_valid_idempotency_key


JsonDict = Dict[str, Any]


@dataclass
class CommandEnvelope:
    command_name: str
    command_id: str
    idempotency_key: str
    issued_at: str
    issuer_ref: str
    correlation_id: str
    payload: JsonDict


@dataclass
class CommandResult:
    command_name: str
    command_id: str
    status: str
    data: JsonDict = field(default_factory=dict)


COMMAND_REQUIRED_FIELDS = {
    "submit_user_input": ("source", "content"),
    "compile_directive": ("raw_input_ref",),
    "compile_plan": ("directive_id",),
    "qualify_task": ("task_id", "plan_revision_id", "phase_id"),
    "prepare_compilation_batch": ("trigger_ref",),
    "compile_product_spec": ("compilation_batch_id", "artifact_payload"),
    "compile_task_graph": ("compilation_batch_id", "artifact_payload"),
    "compile_run_contract": ("compilation_batch_id", "task_id"),
    "compile_session_scaffold": ("compilation_batch_id", "task_id"),
    "activate_compiled_artifacts": ("compilation_batch_id", "pointer_updates"),
    "prepare_dispatch": ("task_id", "executor_profile_ref", "run_contract_ref", "session_scaffold_ref"),
    "launch_run": ("dispatch_intent_id",),
    "acknowledge_run_started": ("run_id", "adapter_run_ref"),
    "record_heartbeat_observation": ("run_id", "observed_at", "heartbeat_state", "live_certainty"),
    "report_run_exit": ("run_id", "exit_status"),
    "request_soft_cancel": ("run_id",),
    "request_hard_kill": ("run_id",),
    "submit_handoff": ("run_id", "task_id", "result_claim"),
    "run_acceptance": ("task_id", "handoff_id"),
    "write_checkpoint": tuple(),
    "start_recovery": ("recovery_reason", "related_object_refs"),
    "rehydrate_and_reassign": ("task_id", "failed_run_id"),
    "reconcile_once": tuple(),
    "request_context_reset": ("reason",),
}


def ensure_known_command(command_name: str) -> None:
    if canonical_command_name(command_name) not in CANONICAL_COMMANDS:
        raise ValueError(f"unknown command: {command_name}")


def validate_idempotency_key(idempotency_key: str) -> None:
    if not is_valid_idempotency_key(idempotency_key):
        raise ValueError(f"invalid idempotency key: {idempotency_key}")


def validate_payload(command_name: str, payload: JsonDict) -> None:
    required = COMMAND_REQUIRED_FIELDS.get(canonical_command_name(command_name), ())
    missing = [field for field in required if field not in payload]
    if missing:
        raise ValueError(f"command {command_name} missing fields: {', '.join(missing)}")


def validate_command(command: CommandEnvelope) -> None:
    ensure_known_command(command.command_name)
    validate_idempotency_key(command.idempotency_key)
    validate_payload(command.command_name, command.payload)


def normalize_command(command: CommandEnvelope) -> CommandEnvelope:
    command.command_name = canonical_command_name(command.command_name)
    return command


def make_command(
    command_name: str,
    payload: JsonDict,
    *,
    idempotency_key: str,
    issuer_ref: str = "orchestrator/main",
    correlation_id: str = "corr_default",
) -> CommandEnvelope:
    command = CommandEnvelope(
        command_name=canonical_command_name(command_name),
        command_id=make_id("command"),
        idempotency_key=idempotency_key,
        issued_at=utc_now(),
        issuer_ref=issuer_ref,
        correlation_id=correlation_id,
        payload=payload,
    )
    validate_command(command)
    return command


def validate_registry(expected_commands: Iterable[str]) -> None:
    expected = tuple(expected_commands)
    if expected != CANONICAL_COMMANDS:
        raise AssertionError("command registry diverged from canonical list")
