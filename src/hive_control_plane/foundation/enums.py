from enum import Enum


class RuntimeObjectType(str, Enum):
    DIRECTIVE = "Directive"
    PLAN_REVISION = "PlanRevision"
    PHASE = "Phase"
    TASK = "Task"
    DISPATCH_INTENT = "DispatchIntent"
    AGENT_RUN = "AgentRun"
    HANDOFF = "Handoff"
    ACCEPTANCE = "Acceptance"
    ISSUE = "Issue"
    LOCK = "Lock"
    RECOVERY_ACTION = "RecoveryAction"


class ArtifactType(str, Enum):
    EVIDENCE_PACK = "evidence_pack"
    PRODUCT_SPEC = "product_spec"
    TASK_GRAPH = "task_graph"
    RUN_CONTRACT = "run_contract"
    SESSION_SCAFFOLD = "session_scaffold"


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
    TASK_CREATED = "TaskCreated"
    TASK_QUALIFIED = "TaskQualified"
    DISPATCH_PREPARED = "DispatchPrepared"
    AGENT_RUN_STARTED = "AgentRunStarted"
    TASK_DISPATCHED = "TaskDispatched"
    HANDOFF_SUBMITTED = "HandoffSubmitted"
    ACCEPTANCE_PASSED = "AcceptancePassed"
    CHECKPOINT_WRITTEN = "CheckpointWritten"
    COMPILED_ARTIFACT_PREPARED = "CompiledArtifactPrepared"
    COMPILED_ARTIFACT_ACTIVATED = "CompiledArtifactActivated"

