# Hive 实现仓第一阶段说明

## 当前实现范围

本仓当前只实现 `Hive-Design` 中 Phase 1 的最小落地包，目标是把设计协议映射成稳定、可持续扩展的代码骨架，而不是继续扩展概念。

已覆盖：

- 仓库基础结构与清晰模块边界
- MVP 主链 runtime objects 的统一持久化
- vNext Phase 1 所需最小 compiled artifact metadata / compilation batch / pointer carrier
- Phase 1 命令与 handler skeleton
- `metadata row + payload root` durable 机制
- `Codex-first` adapter contract 与 `fake adapter` 闭环
- conformance tests 最小骨架

明确未做：

- multi-writer / multi-repo
- rich UI / dashboard
- 复杂 policy engine
- 完整人工审批流
- 把 artifact / scaffold / dossier 变成 authoritative truth
- 把 callback / restore / soft_cancel / hard_kill 升级成 hard dependency

## 目录结构

```text
apps/control_plane/
docs/
src/hive_control_plane/
  foundation/
  storage/
  commands/
  handlers/
  adapters/
  conformance/
  fixtures/
tests/
var/
```

模块边界：

- `foundation`: IDs、枚举、对象模型、命令 envelope
- `storage`: SQLite migration、change set apply、outbox/event log、artifact store
- `handlers`: 命令 owning handler
- `adapters`: executor adapter contract、codex fallback stub、fake adapter
- `conformance`: fixture 与 gate helper

## 已落地对象

统一落在 `runtime_objects`、`compiled_artifact_metadata`、`compilation_batches` 与 `checkpoints` 中：

- `Directive`
- `PlanRevision`
- `Phase`
- `Task`
- `DispatchIntent`
- `AgentRun`
- `Handoff`
- `Acceptance`
- `Issue`
- `Lock`
- `RecoveryAction`
- `CompilationBatch`
- `CompiledArtifactMetadata`
- `Checkpoint`

其中 authoritative truth 仍然是 runtime object rows；compiled artifacts 只作为 derived durable state，并由 pointer carrier 引用。

## 已落地命令

已实现或提供清晰 skeleton：

- `submit_user_input`
- `compile_directive`
- `compile_plan`
- `qualify_task`
- `prepare_dispatch`
- `launch_run`
- `acknowledge_run_started`
- `confirm_run_started`
- `submit_handoff`
- `run_acceptance`
- `write_checkpoint`
- `prepare_compilation_batch`
- `compile_product_spec`
- `compile_task_graph`
- `compile_run_contract`
- `compile_session_scaffold`
- `activate_compiled_artifacts`

## Durable 机制

已严格区分两个边界：

1. `prepare_compilation_batch` / `compile_*`
   - 写 batch row
   - 写 metadata row
   - payload 落到 filesystem
   - metadata 状态为 `compiled_pending_activation`
2. `activate_compiled_artifacts`
   - 校验 payload 已 durable
   - 切换 `PlanRevision` / `DispatchIntent` pointers
   - supersede 旧 artifact
   - 写 outbox

不允许在 payload 未落盘前切换 pointer。

## 当前最小闭环

已能通过 fake adapter 跑通：

- compile -> dispatch -> handoff -> acceptance

已覆盖关键约束：

- launch ambiguity 不重复派发
- compiled artifact pointer 不会早于 payload durable 切换

## 尚未实现内容

- `ExecutionPackageArtifact` richer structure
- `EvidencePackArtifact` 真实编译链
- host-side timeout / recovery worker 完整闭环
- restore / soft_cancel / hard_kill 真实能力验证
- richer acceptance engine
- scenario B/C 全量 e2e

## 下一阶段计划

下一阶段优先级：

1. 补全 recovery / reconcile path
2. 扩展 `ExecutionPackageArtifact` 与 evidence/spec pipeline
3. 增加更多 conformance fixtures 与 stale lock / timeout tests
4. 开始真实 adapter experiments，并将结果回写 capability profile
