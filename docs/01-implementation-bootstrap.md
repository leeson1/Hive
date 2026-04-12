# Hive 实现仓说明

## 当前实现范围

本仓当前实现 `Hive-Design` 中已收口的 `MVP + vNext Phase 1`，并补入 `Phase 2 Recovery` 的最小 host-side fallback 闭环：

- 仓库目录按蓝图重组到 `config/`、`migrations/sqlite/`、`schemas/canonical/`、`src/hive_control_plane/packages/*`
- `runtime_objects`、`compiled_artifact_metadata`、`compilation_batches`、`checkpoints` 形成 durable baseline
- command surface 覆盖 `submit_user_input` 到 `request_context_reset`
- `RequirementLedger` 已作为独立 runtime object 落地，并通过 `PlanRevision.requirement_ledger_id` 挂接
- raw input 去重已从单 `content_hash` 升级为 `source + content hash + hour bucket`
- 已补齐 `report_run_exit`、`record_heartbeat_observation`、`request_soft_cancel`、`request_hard_kill`、`start_recovery`、`rehydrate_and_reassign`、`reconcile_once`、`request_context_reset`
- `run_contract` 与 `session_scaffold` 已进入 compile -> pointer -> dispatch 主链
- `Codex-first` adapter 改为真实最小集成；`fake adapter` 保持确定性回归
- `activate_compiled_artifacts` 已收口为单一 activate transaction，不再在 `ChangeSet` 外先改 metadata / batch 状态
- path lock 冲突检测、directive backlog replan、context reset 恢复输入已进入 runtime 主链

明确未做：

- richer `ExecutionPackageArtifact`
- `EvidencePackArtifact` 自动编译链
- `restore / soft_cancel / hard_kill` fidelity hard dependency
- rich UI / dashboard
- multi-writer / multi-repo

## 目录结构

```text
config/
migrations/sqlite/
schemas/canonical/
apps/control_plane/
docs/
src/hive_control_plane/
  control_plane/
  packages/
    ids_and_enums/
    schema_validation/
    persistence/
    changesets/
    intake/
    directives/
    planning/
    runs/
    acceptance/
    recovery/
    checkpointing/
    eventing/
    runtime/
    adapters/
    conformance/
tests/
var/
```

模块边界：

- `ids_and_enums`: canonical IDs、状态、事件、命令 registry
- `schema_validation`: command envelope 与 payload 校验
- `persistence`: SQLite + artifact store
- `changesets`: authoritative mutation primitives
- `planning`: plan/task/artifact compile 与 pointer activation
- `runs`: dispatch、launch、ack、exit、host-side observation
- `acceptance`: handoff ingest 与 acceptance decision
- `recovery`: launch ambiguity / timeout / stale lock recovery baseline
- `runtime`: `reconcile_once` 与 context reset
- `adapters/codex`: 基于 `codex exec --json` 的真实最小集成

## 已落地对象

统一落在 `runtime_objects`、`compiled_artifact_metadata`、`compilation_batches` 与 `checkpoints` 中：

- `Directive`
- `PlanRevision`
- `RequirementLedger`
- `Phase`
- `Task`
- `DispatchIntent`
- `AgentRun`
- `Handoff`
- `Acceptance`
- `Issue`
- `Lock`
- `RecoveryAction`
- `ContextResetRequest`
- `CompilationBatch`
- `CompiledArtifactMetadata`
- `Checkpoint`

authoritative truth 仍然是 `runtime_objects`；artifact / scaffold / dossier 仍然只是 derived durable state。

`RequirementLedger` 当前以独立 object 存在，但仍然服从既有 truth hierarchy：

- `PlanRevision / Task / AgentRun` 仍是运行时事实主链
- ledger 负责回答“还有哪些能力未完成、哪些已 accepted / blocked”
- `SessionScaffold.requirement_feature_coverage_view` 只从 ledger 派生，不反向主导 runtime truth

## 已落地命令

- `submit_user_input`
- `compile_directive`
- `compile_plan`
- `qualify_task`
- `prepare_compilation_batch`
- `compile_product_spec`
- `compile_task_graph`
- `compile_run_contract`
- `compile_session_scaffold`
- `activate_compiled_artifacts`
- `prepare_dispatch`
- `launch_run`
- `acknowledge_run_started`
- `record_heartbeat_observation`
- `report_heartbeat`（兼容别名，内部归一到 `record_heartbeat_observation`）
- `report_run_exit`
- `confirm_run_started`（兼容别名，内部归一到 `acknowledge_run_started`）
- `request_soft_cancel`
- `request_hard_kill`
- `submit_handoff`
- `run_acceptance`
- `start_recovery`
- `start_run_recovery`（兼容别名，内部归一到 `start_recovery`）
- `rehydrate_and_reassign`
- `write_checkpoint`
- `reconcile_once`
- `request_context_reset`

## Durable 机制

严格区分两个边界：

1. `prepare_compilation_batch` / `compile_*`
   - 写 batch row
   - 写 metadata row
   - payload 落到 filesystem
   - metadata 状态为 `compiled_pending_activation`
2. `activate_compiled_artifacts`
   - 校验 payload 已 durable
   - 在同一 activate change-set 内切换 `PlanRevision` / `DispatchIntent` pointers
   - 在同一 activate change-set 内 supersede 旧 artifact
   - 在同一 activate change-set 内写 batch 最终状态与 outbox

不允许在 payload 未落盘前切 active pointer。

## Codex First Fallback 口径

当前 `Codex` adapter 只把以下能力当作 hard dependency：

- `launch_run`
- `poll_run`
- `collect_logs`
- `collect_artifacts`
- workspace isolation baseline

当前明确不是 hard dependency：

- callback delivery fidelity
- built-in heartbeat fidelity
- `restore_run` fidelity
- `soft_cancel` fidelity
- `hard_kill` fidelity

因此实现默认坚持：

- `poll-first, callback-optional`
- heartbeat 由 host-side observation 推导，并推进 `last_heartbeat_at / lease_expires_at`
- `launch_run` 先 durable marker，再触发 side effect
- `request_soft_cancel` / `request_hard_kill` 只表示停止请求已发出，后续仍由 poll 与证据回收判定 live/dead
- `restore_run` 继续只作为 probe；主恢复路径默认走 `rehydrate + reassign`

## 当前对齐点

当前实现已明确补齐以下设计收口点：

- `Directive` 已带最小 impact analysis：`impact_scope`、`decision`、`required_actions`、`affected_task_ids`
- `compile_plan` 在 replan 路径会 supersede 旧 `PlanRevision / Task / RequirementLedger`
- `run_acceptance` 会把 evidence、acceptance 结果回写到 ledger entry
- `prepare_dispatch` 会基于 path lock 做最小冲突检测，并发出 `LockConflictDetected`
- `reconcile_once` 固定按 `outbox -> lease/timeout -> acceptance -> recovery -> directive backlog -> checkpoint` 推进
- `request_context_reset` 会记录 `requirement_ledger_id`、open tasks、active runs、latest handoffs

## 测试覆盖

当前测试门包含：

- `conformance`: artifact compile gate、dispatch gate、launch ambiguity recovery、raw input dedupe、directive impact analysis、ledger 回写、lock conflict、heartbeat alias、context reset / scaffold refs
- `integration`: registry / schema gate、手动 gated Codex smoke
- `e2e`: 场景 A 新项目启动、场景 B runtime directive supersession + active run disposition、场景 C timeout recovery、场景 D runtime directive backlog replan

运行：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
