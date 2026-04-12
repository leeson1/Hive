# Hive

Hive 是 `Hive-Design` 的实现仓第一阶段骨架。当前版本只落地 Phase 1 所需的最小控制平面实现：

- 单 writer、单 repo、单 adapter baseline
- `SQLite + filesystem` durable boundary
- runtime truth objects、change set、outbox、event log、checkpoint
- compiled artifact metadata + payload root + pointer activate
- `Codex-first` adapter contract 与 `fake adapter` 最小闭环

当前实现不扩展 multi-writer、multi-repo、rich UI、复杂 policy engine，也不把 dossier、scaffold、artifact 升级为 authoritative state。

## 目录

关键目录：

- `apps/control_plane/`: 启动入口
- `src/hive_control_plane/foundation/`: IDs、枚举、对象与命令类型
- `src/hive_control_plane/storage/`: SQLite、migration、artifact durable store
- `src/hive_control_plane/handlers/`: Phase 1 command handlers
- `src/hive_control_plane/adapters/`: adapter contract、codex fallback stub、fake adapter
- `src/hive_control_plane/conformance/`: test helpers
- `tests/`: conformance / integration / e2e skeleton
- `docs/01-implementation-bootstrap.md`: 中文实现说明

## 快速开始

```bash
python3 -m pip install -e .
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## 当前最小闭环

已打通：

`submit_user_input -> compile_directive -> compile_plan -> qualify_task -> prepare_compilation_batch -> compile_* -> activate_compiled_artifacts -> prepare_dispatch -> launch_run -> confirm_run_started -> submit_handoff -> run_acceptance -> write_checkpoint`

其中真实外部 adapter 仍保持 Phase 1 fallback：`poll-first, callback-optional`。
