from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from hive_control_plane.packages.changesets.models import ChangeSet
from hive_control_plane.packages.ids_and_enums.ids import iso_hour_bucket, utc_now
from hive_control_plane.packages.schema_validation.commands import CommandResult


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=True, sort_keys=True)


class StateStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row

    def migrate(self, migrations_dir: Path) -> None:
        for migration in sorted(migrations_dir.glob("*.sql")):
            self.conn.executescript(migration.read_text())
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def raw_input_hash(self, source: str, content: str) -> str:
        return hashlib.sha256(f"{source}:{content}".encode("utf-8")).hexdigest()

    def raw_input_dedupe_key(self, source: str, content: str, received_at: str) -> Dict[str, str]:
        content_hash = self.raw_input_hash(source, content)
        time_bucket = iso_hour_bucket(received_at)
        dedupe_key = hashlib.sha256(f"{source}:{content_hash}:{time_bucket}".encode("utf-8")).hexdigest()
        return {
            "content_hash": content_hash,
            "time_bucket": time_bucket,
            "dedupe_key": dedupe_key,
        }

    def fetch_idempotent_result(self, key: str) -> Optional[CommandResult]:
        row = self.conn.execute(
            "SELECT result_json FROM idempotency_keys WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if not row:
            return None
        return CommandResult(**json.loads(row["result_json"]))

    def record_idempotent_result(self, key: str, command_name: str, command_id: str, result: CommandResult) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO idempotency_keys
            (idempotency_key, command_name, command_id, result_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (key, command_name, command_id, _json(result.__dict__), utc_now()),
        )
        self.conn.commit()

    def get_runtime_object(self, object_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM runtime_objects WHERE object_id = ?",
            (object_id,),
        ).fetchone()
        if not row:
            return None
        payload = json.loads(row["payload_json"])
        payload["object_id"] = row["object_id"]
        payload["object_type"] = row["object_type"]
        payload["status"] = row["status"]
        return payload

    def list_runtime_objects(self, object_type: Optional[str] = None, status: Optional[str] = None) -> Iterable[Dict[str, Any]]:
        query = "SELECT * FROM runtime_objects WHERE 1 = 1"
        params: List[Any] = []
        if object_type:
            query += " AND object_type = ?"
            params.append(object_type)
        if status:
            query += " AND status = ?"
            params.append(status)
        rows = self.conn.execute(query, params).fetchall()
        for row in rows:
            payload = json.loads(row["payload_json"])
            payload["object_id"] = row["object_id"]
            payload["object_type"] = row["object_type"]
            payload["status"] = row["status"]
            yield payload

    def _put_runtime_object(self, payload: Dict[str, Any]) -> None:
        now = utc_now()
        object_id = payload["object_id"]
        current = self.conn.execute(
            "SELECT version, created_at FROM runtime_objects WHERE object_id = ?",
            (object_id,),
        ).fetchone()
        version = 1 if not current else current["version"] + 1
        created_at = now if not current else current["created_at"]
        self.conn.execute(
            """
            INSERT OR REPLACE INTO runtime_objects
            (object_id, object_type, status, payload_json, version, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (object_id, payload["object_type"], payload["status"], _json(payload), version, created_at, now),
        )

    def put_runtime_object(self, payload: Dict[str, Any]) -> None:
        self._put_runtime_object(payload)
        self.conn.commit()

    def _delete_runtime_object(self, object_id: str) -> None:
        self.conn.execute("DELETE FROM runtime_objects WHERE object_id = ?", (object_id,))

    def delete_runtime_object(self, object_id: str) -> None:
        self._delete_runtime_object(object_id)
        self.conn.commit()

    def apply_changeset(self, changeset: ChangeSet) -> None:
        payload = {
            "object_deltas": [delta.__dict__ for delta in changeset.object_deltas],
            "lock_deltas": [delta.__dict__ for delta in changeset.lock_deltas],
            "artifact_metadata_deltas": [delta.__dict__ for delta in changeset.artifact_metadata_deltas],
            "compilation_batch_deltas": [delta.__dict__ for delta in changeset.compilation_batch_deltas],
            "checkpoint_deltas": [delta.__dict__ for delta in changeset.checkpoint_deltas],
            "outbox_events": [event.__dict__ for event in changeset.outbox_events],
            "external_side_effects": [token.__dict__ for token in changeset.external_side_effects],
            "reconciliation_markers": changeset.reconciliation_markers,
            "retry_markers": changeset.retry_markers,
            "compensation_markers": changeset.compensation_markers,
        }
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO changesets
                (changeset_id, command_name, command_id, idempotency_key, issued_at, actor_ref, correlation_id, payload_json, committed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    changeset.changeset_id,
                    changeset.command_name,
                    changeset.command_id,
                    changeset.idempotency_key,
                    changeset.issued_at,
                    changeset.actor_ref,
                    changeset.correlation_id,
                    _json(payload),
                    utc_now(),
                ),
            )
            for delta in changeset.object_deltas:
                if delta.after is None:
                    self._delete_runtime_object(delta.object_id)
                else:
                    self._put_runtime_object(delta.after)
            for delta in changeset.lock_deltas:
                if delta.after is None:
                    self._delete_runtime_object(delta.lock_id)
                else:
                    self._put_runtime_object(delta.after)
            for delta in changeset.artifact_metadata_deltas:
                if delta.after is None:
                    self._delete_artifact_metadata(delta.artifact_id)
                else:
                    self._put_artifact_metadata(delta.after)
            for delta in changeset.compilation_batch_deltas:
                if delta.after is None:
                    self._delete_compilation_batch(delta.compilation_batch_id)
                else:
                    self._put_compilation_batch(delta.after)
            for delta in changeset.checkpoint_deltas:
                if delta.after is None:
                    self._delete_checkpoint(delta.checkpoint_id)
                else:
                    self._put_checkpoint(delta.after)
            for event in changeset.outbox_events:
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO outbox_events
                    (event_id, changeset_id, event_type, object_ref_json, idempotency_key, payload_json, status, created_at, published_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, NULL)
                    """,
                    (
                        event.event_id,
                        changeset.changeset_id,
                        event.event_type,
                        _json(event.object_ref),
                        event.idempotency_key,
                        _json(event.payload),
                        utc_now(),
                    ),
                )

    def publish_pending_outbox(self) -> int:
        rows = self.conn.execute(
            "SELECT * FROM outbox_events WHERE status = 'pending' ORDER BY created_at ASC"
        ).fetchall()
        count = 0
        with self.conn:
            for row in rows:
                published_at = utc_now()
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO event_log
                    (event_id, event_type, object_ref_json, payload_json, idempotency_key, published_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["event_id"],
                        row["event_type"],
                        row["object_ref_json"],
                        row["payload_json"],
                        row["idempotency_key"],
                        published_at,
                    ),
                )
                self.conn.execute(
                    "UPDATE outbox_events SET status = 'published', published_at = ? WHERE event_id = ?",
                    (published_at, row["event_id"]),
                )
                count += 1
        return count

    def list_event_log(self, cursor: int = 0) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT rowid, * FROM event_log WHERE rowid > ? ORDER BY rowid ASC",
            (cursor,),
        ).fetchall()
        events = []
        for row in rows:
            item = dict(row)
            item["object_ref"] = json.loads(item.pop("object_ref_json"))
            item["payload"] = json.loads(item.pop("payload_json"))
            events.append(item)
        return events

    def insert_raw_input(self, raw_input: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO raw_inputs(raw_input_id, source, content, conversation_ref, received_at, content_hash, time_bucket, dedupe_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raw_input["raw_input_id"],
                raw_input["source"],
                raw_input["content"],
                raw_input.get("conversation_ref"),
                raw_input["received_at"],
                raw_input["content_hash"],
                raw_input["time_bucket"],
                raw_input["dedupe_key"],
            ),
        )
        self.conn.commit()

    def get_raw_input(self, raw_input_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM raw_inputs WHERE raw_input_id = ?", (raw_input_id,)).fetchone()
        return dict(row) if row else None

    def get_raw_input_by_dedupe_key(self, dedupe_key: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM raw_inputs WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
        return dict(row) if row else None

    def _put_compilation_batch(self, batch: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO compilation_batches
            (compilation_batch_id, trigger_ref, target_plan_revision_id, status, compiled_at, input_refs_json, output_refs_json, failure_reason, prepare_changeset_id, activate_changeset_id, pending_pointer_updates_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch["compilation_batch_id"],
                batch["trigger_ref"],
                batch.get("target_plan_revision_id"),
                batch["status"],
                batch["compiled_at"],
                _json(batch.get("input_refs", [])),
                _json(batch.get("output_refs", [])),
                batch.get("failure_reason"),
                batch.get("prepare_changeset_id"),
                batch.get("activate_changeset_id"),
                _json(batch.get("pending_pointer_updates", [])),
            ),
        )

    def _delete_compilation_batch(self, compilation_batch_id: str) -> None:
        self.conn.execute("DELETE FROM compilation_batches WHERE compilation_batch_id = ?", (compilation_batch_id,))

    def insert_compilation_batch(self, batch: Dict[str, Any], *, commit: bool = True) -> None:
        self._put_compilation_batch(batch)
        if commit:
            self.conn.commit()

    def update_compilation_batch(self, compilation_batch_id: str, *, commit: bool = True, **fields: Any) -> None:
        assignments = []
        values = []
        for key, value in fields.items():
            column = f"{key}_json" if key in {"input_refs", "output_refs", "pending_pointer_updates"} else key
            assignments.append(f"{column} = ?")
            if key in {"input_refs", "output_refs", "pending_pointer_updates"}:
                values.append(_json(value))
            else:
                values.append(value)
        values.append(compilation_batch_id)
        self.conn.execute(
            f"UPDATE compilation_batches SET {', '.join(assignments)} WHERE compilation_batch_id = ?",
            values,
        )
        if commit:
            self.conn.commit()

    def get_compilation_batch(self, compilation_batch_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM compilation_batches WHERE compilation_batch_id = ?",
            (compilation_batch_id,),
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["input_refs"] = json.loads(data.pop("input_refs_json"))
        data["output_refs"] = json.loads(data.pop("output_refs_json"))
        data["pending_pointer_updates"] = json.loads(data.pop("pending_pointer_updates_json"))
        return data

    def _put_artifact_metadata(self, metadata: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO compiled_artifact_metadata
            (artifact_id, artifact_type, status, compilation_batch_id, compiled_at, compiled_from_refs_json, payload_root_uri, payload_entry_uri, payload_format, payload_digest, canonical_pointer_scope, plan_revision_id, dispatch_intent_id, directive_id, checkpoint_id, superseded_by_ref, activation_changeset_id, is_embedded_payload, payload_inline_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                metadata["artifact_id"],
                metadata["artifact_type"],
                metadata["status"],
                metadata["compilation_batch_id"],
                metadata["compiled_at"],
                _json(metadata.get("compiled_from_refs", [])),
                metadata["payload_root_uri"],
                metadata["payload_entry_uri"],
                metadata["payload_format"],
                metadata["payload_digest"],
                metadata["canonical_pointer_scope"],
                metadata.get("plan_revision_id"),
                metadata.get("dispatch_intent_id"),
                metadata.get("directive_id"),
                metadata.get("checkpoint_id"),
                metadata.get("superseded_by_ref"),
                metadata.get("activation_changeset_id"),
                1 if metadata.get("is_embedded_payload", False) else 0,
                _json(metadata.get("payload_inline_json")) if metadata.get("payload_inline_json") is not None else None,
            ),
        )

    def _delete_artifact_metadata(self, artifact_id: str) -> None:
        self.conn.execute("DELETE FROM compiled_artifact_metadata WHERE artifact_id = ?", (artifact_id,))

    def insert_artifact_metadata(self, metadata: Dict[str, Any], *, commit: bool = True) -> None:
        self._put_artifact_metadata(metadata)
        if commit:
            self.conn.commit()

    def get_artifact_metadata(self, artifact_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM compiled_artifact_metadata WHERE artifact_id = ?",
            (artifact_id,),
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["compiled_from_refs"] = json.loads(data.pop("compiled_from_refs_json"))
        data["is_embedded_payload"] = bool(data["is_embedded_payload"])
        if data["payload_inline_json"]:
            data["payload_inline_json"] = json.loads(data["payload_inline_json"])
        return data

    def list_artifact_metadata(self, *, compilation_batch_id: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT artifact_id FROM compiled_artifact_metadata WHERE 1 = 1"
        params: List[Any] = []
        if compilation_batch_id:
            query += " AND compilation_batch_id = ?"
            params.append(compilation_batch_id)
        if status:
            query += " AND status = ?"
            params.append(status)
        rows = self.conn.execute(query, params).fetchall()
        return [self.get_artifact_metadata(row["artifact_id"]) for row in rows]

    def update_artifact_metadata(self, artifact_id: str, *, commit: bool = True, **fields: Any) -> None:
        assignments = []
        values = []
        for key, value in fields.items():
            column = "compiled_from_refs_json" if key == "compiled_from_refs" else key
            assignments.append(f"{column} = ?")
            values.append(_json(value) if key == "compiled_from_refs" else value)
        values.append(artifact_id)
        self.conn.execute(
            f"UPDATE compiled_artifact_metadata SET {', '.join(assignments)} WHERE artifact_id = ?",
            values,
        )
        if commit:
            self.conn.commit()

    def _put_checkpoint(self, checkpoint: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO checkpoints(checkpoint_id, plan_revision_id, event_log_cursor, summary_json, status, superseded_by_ref, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                checkpoint["checkpoint_id"],
                checkpoint.get("plan_revision_id"),
                checkpoint["event_log_cursor"],
                _json(checkpoint["summary"]),
                checkpoint["status"],
                checkpoint.get("superseded_by_ref"),
                checkpoint["created_at"],
            ),
        )

    def _delete_checkpoint(self, checkpoint_id: str) -> None:
        self.conn.execute("DELETE FROM checkpoints WHERE checkpoint_id = ?", (checkpoint_id,))

    def write_checkpoint(self, checkpoint: Dict[str, Any], *, commit: bool = True) -> None:
        self._put_checkpoint(checkpoint)
        if commit:
            self.conn.commit()

    def get_checkpoint(self, checkpoint_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM checkpoints WHERE checkpoint_id = ?", (checkpoint_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["summary"] = json.loads(data.pop("summary_json"))
        return data

    def list_checkpoints(self, *, plan_revision_id: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT checkpoint_id FROM checkpoints WHERE 1 = 1"
        params: List[Any] = []
        if plan_revision_id is not None:
            query += " AND plan_revision_id = ?"
            params.append(plan_revision_id)
        if status is not None:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY created_at ASC"
        rows = self.conn.execute(query, params).fetchall()
        return [self.get_checkpoint(row["checkpoint_id"]) for row in rows]

    def find_checkpoint(self, *, plan_revision_id: Optional[str], event_log_cursor: int) -> Optional[Dict[str, Any]]:
        if plan_revision_id is None:
            row = self.conn.execute(
                """
                SELECT checkpoint_id
                FROM checkpoints
                WHERE plan_revision_id IS NULL AND event_log_cursor = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (event_log_cursor,),
            ).fetchone()
        else:
            row = self.conn.execute(
                """
                SELECT checkpoint_id
                FROM checkpoints
                WHERE plan_revision_id = ? AND event_log_cursor = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (plan_revision_id, event_log_cursor),
            ).fetchone()
        if not row:
            return None
        return self.get_checkpoint(row["checkpoint_id"])

    def get_latest_checkpoint(self, plan_revision_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        query = "SELECT checkpoint_id FROM checkpoints WHERE status = 'active'"
        params: List[Any] = []
        if plan_revision_id is not None:
            query += " AND plan_revision_id = ?"
            params.append(plan_revision_id)
        query += " ORDER BY created_at DESC LIMIT 1"
        row = self.conn.execute(query, params).fetchone()
        if row:
            return self.get_checkpoint(row["checkpoint_id"])
        fallback = self.conn.execute("SELECT checkpoint_id FROM checkpoints ORDER BY created_at DESC LIMIT 1").fetchone()
        if not fallback:
            return None
        return self.get_checkpoint(fallback["checkpoint_id"])

    def event_log_cursor(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS count FROM event_log").fetchone()
        return int(row["count"])
