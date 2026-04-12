from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from hive_control_plane.packages.adapters.fake.adapter import FakeCodexAdapter
from hive_control_plane.packages.persistence.artifact_store import ArtifactStore
from hive_control_plane.packages.persistence.state_store import StateStore
from hive_control_plane.packages.runtime.context import ControlPlaneContext, RuntimePaths
from hive_control_plane.packages.runtime.control_plane import HiveControlPlane


REPO_ROOT = Path(__file__).resolve().parents[1]


def build_fake_control_plane(tmpdir: TemporaryDirectory, *, adapter=None) -> HiveControlPlane:
    root = Path(tmpdir.name)
    paths = RuntimePaths(
        state_root=root / "state",
        artifact_root=root / "artifacts",
        log_root=root / "logs",
        workspace_root=root / "workspaces",
        export_root=root / "exports",
        schema_root=REPO_ROOT / "schemas" / "canonical",
    )
    store = StateStore(paths.state_root / "hive.sqlite3")
    store.migrate(REPO_ROOT / "migrations" / "sqlite")
    context = ControlPlaneContext(
        store=store,
        artifact_store=ArtifactStore(paths.artifact_root),
        adapter=adapter or FakeCodexAdapter(),
        paths=paths,
        config={"codex": {"binary": "codex", "model": None}},
    )
    return HiveControlPlane(context)
