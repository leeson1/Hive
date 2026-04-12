from __future__ import annotations

import re

from hive_control_plane.packages.ids_and_enums.enums import EventType


CANONICAL_COMMANDS = (
    "submit_user_input",
    "compile_directive",
    "compile_plan",
    "qualify_task",
    "prepare_compilation_batch",
    "compile_product_spec",
    "compile_task_graph",
    "compile_run_contract",
    "compile_session_scaffold",
    "activate_compiled_artifacts",
    "prepare_dispatch",
    "launch_run",
    "acknowledge_run_started",
    "record_heartbeat_observation",
    "report_run_exit",
    "request_soft_cancel",
    "request_hard_kill",
    "submit_handoff",
    "run_acceptance",
    "write_checkpoint",
    "start_recovery",
    "rehydrate_and_reassign",
    "reconcile_once",
    "request_context_reset",
)

COMMAND_ALIASES = {
    "report_heartbeat": "record_heartbeat_observation",
    "confirm_run_started": "acknowledge_run_started",
    "start_run_recovery": "start_recovery",
}

CANONICAL_EVENTS = tuple(event.value for event in EventType)

IDEMPOTENCY_KEY_RE = re.compile(r"^[a-z0-9_]+:[^:\s]+(?::[^:\s]+)+$")


def is_valid_idempotency_key(key: str) -> bool:
    return bool(IDEMPOTENCY_KEY_RE.match(key))


def canonical_command_name(command_name: str) -> str:
    return COMMAND_ALIASES.get(command_name, command_name)
