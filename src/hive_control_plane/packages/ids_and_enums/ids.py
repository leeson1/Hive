from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4


PREFIXES = {
    "command": "cmd",
    "directive": "dir",
    "plan_revision": "plan_rev",
    "requirement_ledger": "req_ledger",
    "requirement": "req",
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


def utc_in_minutes(minutes: int, *, base: Optional[str] = None) -> str:
    if base is None:
        current = datetime.now(timezone.utc)
    else:
        current = _parse_iso(base)
    return (current + timedelta(minutes=minutes)).isoformat()


def iso_hour_bucket(timestamp: str) -> str:
    return _parse_iso(timestamp).strftime("%Y%m%d%H")


def _parse_iso(timestamp: str) -> datetime:
    normalized = timestamp.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def make_id(kind: str) -> str:
    return f"{PREFIXES[kind]}_{uuid4().hex[:12]}"
