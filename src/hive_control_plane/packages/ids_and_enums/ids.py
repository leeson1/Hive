from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4


PREFIXES = {
    "command": "cmd",
    "directive": "dir",
    "plan_revision": "plan_rev",
    "phase": "phase",
    "task": "task",
    "dispatch_intent": "dispatch",
    "agent_run": "run",
    "handoff": "handoff",
    "acceptance": "acceptance",
    "issue": "issue",
    "lock": "lock",
    "recovery_action": "recovery",
    "context_reset_request": "reset",
    "changeset": "cs",
    "event": "evt",
    "checkpoint": "checkpoint",
    "compilation_batch": "compile",
    "artifact": "artifact",
    "side_effect": "sidefx",
    "raw_input": "input",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_id(kind: str) -> str:
    return f"{PREFIXES[kind]}_{uuid4().hex[:12]}"
