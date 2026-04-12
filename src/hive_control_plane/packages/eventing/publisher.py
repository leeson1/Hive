from __future__ import annotations

from hive_control_plane.packages.persistence.state_store import StateStore


class OutboxPublisher:
    def __init__(self, store: StateStore) -> None:
        self.store = store

    def publish_pending(self) -> int:
        return self.store.publish_pending_outbox()
