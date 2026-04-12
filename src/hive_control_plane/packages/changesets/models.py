from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


JsonDict = Dict[str, Any]


@dataclass
class ChangeDelta:
    object_type: str
    object_id: str
    before: Optional[JsonDict]
    after: Optional[JsonDict]


@dataclass
class LockDelta:
    lock_id: str
    before: Optional[JsonDict]
    after: Optional[JsonDict]


@dataclass
class ArtifactMetadataDelta:
    artifact_id: str
    before: Optional[JsonDict]
    after: Optional[JsonDict]


@dataclass
class CompilationBatchDelta:
    compilation_batch_id: str
    before: Optional[JsonDict]
    after: Optional[JsonDict]


@dataclass
class CheckpointDelta:
    checkpoint_id: str
    before: Optional[JsonDict]
    after: Optional[JsonDict]


@dataclass
class OutboxEvent:
    event_id: str
    event_type: str
    object_ref: JsonDict
    idempotency_key: str
    payload: JsonDict = field(default_factory=dict)


@dataclass
class SideEffectToken:
    token_id: str
    side_effect_type: str
    status: str
    executor_name: Optional[str] = None
    object_refs: List[str] = field(default_factory=list)
    payload: JsonDict = field(default_factory=dict)


@dataclass
class ChangeSet:
    changeset_id: str
    command_name: str
    command_id: str
    idempotency_key: str
    issued_at: str
    actor_ref: str
    correlation_id: str
    object_deltas: List[ChangeDelta] = field(default_factory=list)
    lock_deltas: List[LockDelta] = field(default_factory=list)
    artifact_metadata_deltas: List[ArtifactMetadataDelta] = field(default_factory=list)
    compilation_batch_deltas: List[CompilationBatchDelta] = field(default_factory=list)
    checkpoint_deltas: List[CheckpointDelta] = field(default_factory=list)
    outbox_events: List[OutboxEvent] = field(default_factory=list)
    external_side_effects: List[SideEffectToken] = field(default_factory=list)
    reconciliation_markers: List[JsonDict] = field(default_factory=list)
    retry_markers: List[JsonDict] = field(default_factory=list)
    compensation_markers: List[JsonDict] = field(default_factory=list)
