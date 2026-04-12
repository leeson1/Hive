# Hive

Hive 是 `Hive-Design` 的 Python 实现仓，当前版本已按蓝图重组为 `MVP + vNext Phase 1` 控制平面原型：

- 单 writer、单 repo、单 adapter profile
- `SQLite + filesystem` durable boundary
- `runtime_objects` 作为 authoritative truth
- compiled artifact metadata + payload root + pointer activation
- `Codex-first` real adapter + `fake adapter` conformance 闭环
- runtime reconcile / recovery / context reset 基线

当前版本明确不进入：

- multi-writer / multi-repo
- rich UI / dashboard
- complex policy engine
- 完整人工审批流
- 将 dossier / scaffold / artifact 升级为 authoritative truth
- `restore` / `soft_cancel` / `hard_kill` fidelity 的 hard dependency

## 目录

关键目录：

- `config/default.yaml`: 本地 profile
- `migrations/sqlite/`: SQLite schema
- `schemas/canonical/`: run contract / handoff / scaffold schema
- `apps/control_plane/`: bootstrap 入口
- `src/hive_control_plane/packages/`: 语义分层模块
- `tests/`: conformance / integration / e2e
- `docs/01-implementation-bootstrap.md`: 中文实现说明

`src/hive_control_plane/packages/` 当前分为：

- `ids_and_enums`
- `schema_validation`
- `persistence`
- `changesets`
- `intake`
- `directives`
- `planning`
- `runs`
- `acceptance`
- `recovery`
- `checkpointing`
- `eventing`
- `runtime`
- `adapters`
- `conformance`

## 快速开始

```bash
python3 -m pip install -e .
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

若要手动跑真实 Codex smoke：

```bash
HIVE_RUN_CODEX_SMOKE=1 PYTHONPATH=src python3 -m unittest tests.integration.test_codex_smoke -v
```

## 当前主链

已打通：

`submit_user_input -> compile_directive -> compile_plan -> qualify_task -> prepare_compilation_batch -> compile_product_spec/task_graph/run_contract/session_scaffold -> activate_compiled_artifacts -> prepare_dispatch -> launch_run -> acknowledge_run_started -> report_run_exit -> submit_handoff -> run_acceptance -> write_checkpoint`

runtime 默认坚持：

- `poll-first, callback-optional`
- heartbeat 由 host-side observation 推导
- `launch_run` 只提交 durable marker 后再触发 side effect
- recovery 默认走保守 fallback，而不是假设 adapter 已具备 live restore / cancel / kill fidelity
