from __future__ import annotations

from pathlib import Path

from hive_control_plane.adapters.codex import CodexAdapter
from hive_control_plane.handlers.service import HiveService
from hive_control_plane.storage.artifact_store import ArtifactStore
from hive_control_plane.storage.db import StateStore


def bootstrap_control_plane(root: Path) -> HiveService:
    state_dir = root / "var" / "state"
    artifact_dir = root / "var" / "artifacts"
    store = StateStore(state_dir / "hive.sqlite3")
    store.migrate(root / "src" / "hive_control_plane" / "storage" / "migrations")
    artifact_store = ArtifactStore(artifact_dir)
    return HiveService(store=store, artifact_store=artifact_store, adapter=CodexAdapter())
