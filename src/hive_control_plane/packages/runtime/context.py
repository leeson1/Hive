from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

from hive_control_plane.packages.persistence.artifact_store import ArtifactStore
from hive_control_plane.packages.persistence.state_store import StateStore


@dataclass
class RuntimePaths:
    state_root: Path
    artifact_root: Path
    log_root: Path
    workspace_root: Path
    export_root: Path
    schema_root: Path


@dataclass
class ControlPlaneContext:
    store: StateStore
    artifact_store: ArtifactStore
    adapter: Any
    paths: RuntimePaths
    config: Dict[str, Any]
