from __future__ import annotations

from enum import Enum


class RuntimeObjectType(str, Enum):
    DIRECTIVE = "Directive"
    PLAN_REVISION = "PlanRevision"
    REQUIREMENT_LEDGER = "RequirementLedger"
    PHASE = "Phase"
    TASK = "Task"
    DISPATCH_INTENT = "DispatchIntent"
    AGENT_RUN = "AgentRun"
    HANDOFF = "Handoff"
    ACCEPTANCE = "Acceptance"
    ISSUE = "Issue"
    LOCK = "Lock"
    RECOVERY_ACTION = "RecoveryAction"
    CONTEXT_RESET_REQUEST = "ContextResetRequest"


class ArtifactType(str, Enum):
    EVIDENCE_PACK = "evidence_pack"
    PRODUCT_SPEC = "product_spec"
    EXECUTION_PACKAGE = "execution_package"
    TASK_GRAPH = "task_graph"
    RUN_CONTRACT = "run_contract"
    SESSION_SCAFFOLD = "session_scaffold"
    PROJECT_DOSSIER = "project_dossier"


class ArtifactStatus(str, Enum):
    COMPILED_PENDING_ACTIVATION = "compiled_pending_activation"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    FAILED = "failed"
    PARTIAL = "partial"


class CompilationBatchStatus(str, Enum):
    PREPARING = "preparing"
    COMPILED = "compiled"
    PARTIAL = "partial"
    FAILED = "failed"


class PointerScope(str, Enum):
    DIRECTIVE = "directive"
    PLAN_REVISION = "plan_revision"
    DISPATCH_INTENT = "dispatch_intent"
    CHECKPOINT_SUMMARY = "checkpoint_summary"


class EventType(str, Enum):
    USER_INPUT_RECEIVED = "UserInputReceived"
    RUNTIME_DIRECTIVE_CREATED = "RuntimeDirectiveCreated"
    PLAN_COMPILED = "PlanCompiled"
    PLAN_REVISED = "PlanRevised"
    TASK_CREATED = "TaskCreated"
    TASK_QUALIFIED = "TaskQualified"
    TASK_BLOCKED = "TaskBlocked"
    TASK_REQUEUED = "TaskRequeued"
    DISPATCH_PREPARED = "DispatchPrepared"
    LOCK_ACQUIRED = "LockAcquired"
    LOCK_CONFLICT_DETECTED = "LockConflictDetected"
    LOCK_RELEASED = "LockReleased"
    LOCK_RECOVERY_HELD = "LockRecoveryHeld"
    AGENT_RUN_STARTED = "AgentRunStarted"
    AGENT_RUN_EXITED = "AgentRunExited"
    AGENT_RUN_START_FAILED = "AgentRunStartFailed"
    AGENT_RUN_HEARTBEAT_REPORTED = "AgentRunHeartbeatReported"
    SOFT_CANCEL_REQUESTED = "SoftCancelRequested"
    HARD_KILL_REQUESTED = "HardKillRequested"
    RUN_REHYDRATED_AND_REASSIGNED = "RunRehydratedAndReassigned"
    TASK_DISPATCHED = "TaskDispatched"
    HANDOFF_SUBMITTED = "HandoffSubmitted"
    ACCEPTANCE_PASSED = "AcceptancePassed"
    ACCEPTANCE_REJECTED = "AcceptanceRejected"
    ACCEPTANCE_NEEDS_FOLLOWUP = "AcceptanceNeedsFollowup"
    ACCEPTANCE_PARTIALLY_ACCEPTED = "AcceptancePartiallyAccepted"
    CHECKPOINT_WRITTEN = "CheckpointWritten"
    RECOVERY_STARTED = "RecoveryStarted"
    CONTEXT_RESET_REQUESTED = "ContextResetRequested"
    COMPILED_ARTIFACT_PREPARED = "CompiledArtifactPrepared"
    COMPILED_ARTIFACT_ACTIVATED = "CompiledArtifactActivated"
    COMPILED_ARTIFACT_SUPERSEDED = "CompiledArtifactSuperseded"
