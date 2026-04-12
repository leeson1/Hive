CREATE TABLE IF NOT EXISTS runtime_objects (
    object_id TEXT PRIMARY KEY,
    object_type TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runtime_objects_type_status
    ON runtime_objects(object_type, status);

CREATE TABLE IF NOT EXISTS raw_inputs (
    raw_input_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    content TEXT NOT NULL,
    conversation_ref TEXT,
    received_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    time_bucket TEXT NOT NULL,
    dedupe_key TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS changesets (
    changeset_id TEXT PRIMARY KEY,
    command_name TEXT NOT NULL,
    command_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    issued_at TEXT NOT NULL,
    actor_ref TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    committed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outbox_events (
    event_id TEXT PRIMARY KEY,
    changeset_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    object_ref_json TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    published_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_outbox_status_created
    ON outbox_events(status, created_at);

CREATE TABLE IF NOT EXISTS event_log (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    object_ref_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    published_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    plan_revision_id TEXT,
    event_log_cursor INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    status TEXT NOT NULL,
    superseded_by_ref TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_plan_status_created
    ON checkpoints(plan_revision_id, status, created_at);

CREATE TABLE IF NOT EXISTS compiled_artifact_metadata (
    artifact_id TEXT PRIMARY KEY,
    artifact_type TEXT NOT NULL,
    status TEXT NOT NULL,
    compilation_batch_id TEXT NOT NULL,
    compiled_at TEXT NOT NULL,
    compiled_from_refs_json TEXT NOT NULL,
    payload_root_uri TEXT NOT NULL,
    payload_entry_uri TEXT NOT NULL,
    payload_format TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    canonical_pointer_scope TEXT NOT NULL,
    plan_revision_id TEXT,
    dispatch_intent_id TEXT,
    directive_id TEXT,
    checkpoint_id TEXT,
    superseded_by_ref TEXT,
    activation_changeset_id TEXT,
    is_embedded_payload INTEGER NOT NULL DEFAULT 0,
    payload_inline_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_artifacts_batch_status
    ON compiled_artifact_metadata(compilation_batch_id, status);

CREATE TABLE IF NOT EXISTS compilation_batches (
    compilation_batch_id TEXT PRIMARY KEY,
    trigger_ref TEXT NOT NULL,
    target_plan_revision_id TEXT,
    status TEXT NOT NULL,
    compiled_at TEXT NOT NULL,
    input_refs_json TEXT NOT NULL,
    output_refs_json TEXT NOT NULL,
    failure_reason TEXT,
    prepare_changeset_id TEXT,
    activate_changeset_id TEXT,
    pending_pointer_updates_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    idempotency_key TEXT PRIMARY KEY,
    command_name TEXT NOT NULL,
    command_id TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
