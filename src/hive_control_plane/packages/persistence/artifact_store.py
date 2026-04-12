from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List


class ArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def artifact_dir(self, artifact_type: str, artifact_id: str) -> Path:
        return self.root / "compiled" / artifact_type / artifact_id

    def write_payload(self, artifact_type: str, artifact_id: str, payload: Dict[str, Any], fmt: str = "json") -> Dict[str, str]:
        artifact_dir = self.artifact_dir(artifact_type, artifact_id)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        entry_name = "artifact.json" if fmt == "json" else "artifact.yaml"
        entry_path = artifact_dir / entry_name
        manifest_path = artifact_dir / "manifest.json"
        metadata_snapshot_path = artifact_dir / "metadata.snapshot.json"
        content = json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True)
        entry_path.write_text(content)
        manifest_path.write_text(json.dumps({"entries": [entry_name]}, indent=2, sort_keys=True))
        metadata_snapshot_path.write_text(json.dumps({"artifact_id": artifact_id, "artifact_type": artifact_type}, indent=2, sort_keys=True))
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        return {
            "payload_root_uri": f"artifact://{artifact_type}/{artifact_id}",
            "payload_entry_uri": f"artifact://{artifact_type}/{artifact_id}#{entry_name}",
            "payload_digest": f"sha256:{digest}",
            "payload_format": fmt,
            "entry_path": str(entry_path),
        }

    def payload_exists(self, artifact_type: str, artifact_id: str) -> bool:
        artifact_dir = self.artifact_dir(artifact_type, artifact_id)
        return artifact_dir.exists() and any(artifact_dir.iterdir())

    def read_payload(self, artifact_type: str, artifact_id: str) -> Dict[str, Any]:
        entry_path = self.artifact_dir(artifact_type, artifact_id) / "artifact.json"
        return json.loads(entry_path.read_text())

    def list_files(self, root: Path) -> List[str]:
        if not root.exists():
            return []
        return sorted(str(path) for path in root.rglob("*") if path.is_file())
