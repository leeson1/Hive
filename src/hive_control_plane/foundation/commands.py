from __future__ import annotations

from typing import Any, Dict

from hive_control_plane.foundation.ids import make_id, utc_now
from hive_control_plane.foundation.models import CommandEnvelope


def make_command(
    command_name: str,
    payload: Dict[str, Any],
    *,
    idempotency_key: str,
    issuer_ref: str = "orchestrator/main",
    correlation_id: str = "corr_default",
) -> CommandEnvelope:
    return CommandEnvelope(
        command_name=command_name,
        command_id=make_id("command"),
        idempotency_key=idempotency_key,
        issued_at=utc_now(),
        issuer_ref=issuer_ref,
        correlation_id=correlation_id,
        payload=payload,
    )
