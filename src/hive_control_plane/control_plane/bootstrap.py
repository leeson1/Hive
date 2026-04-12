from __future__ import annotations

import json
from pathlib import Path
from shutil import which

from hive_control_plane.packages.adapters.codex.adapter import CodexAdapter
from hive_control_plane.packages.persistence.artifact_store import ArtifactStore
from hive_control_plane.packages.persistence.state_store import StateStore
from hive_control_plane.packages.runtime.context import ControlPlaneContext, RuntimePaths
from hive_control_plane.packages.runtime.control_plane import HiveControlPlane


def _load_config(root: Path) -> dict:
    config_path = root / "config" / "default.yaml"
    return json.loads(config_path.read_text())


def bootstrap_control_plane(root: Path) -> HiveControlPlane:
    config = _load_config(root)
    binary = config["codex"]["binary"]
    if which(binary) is None:
        raise RuntimeError(f"codex binary not found: {binary}")

    paths = RuntimePaths(
        state_root=root / config["state_root"],
        artifact_root=root / config["artifact_root"],
        log_root=root / config["log_root"],
        workspace_root=root / config["workspace_root"],
        export_root=root / config["export_root"],
        schema_root=root / "schemas" / "canonical",
    )
    store = StateStore(root / config["sqlite_path"])
    store.migrate(root / config["migrations_root"])
    artifact_store = ArtifactStore(paths.artifact_root)
    adapter = CodexAdapter(
        binary=binary,
        workspace_root=paths.workspace_root,
        log_root=paths.log_root,
        artifact_root=paths.artifact_root,
        schema_root=paths.schema_root,
        model=config["codex"].get("model"),
    )
    context = ControlPlaneContext(store=store, artifact_store=artifact_store, adapter=adapter, paths=paths, config=config)
    return HiveControlPlane(context=context)
