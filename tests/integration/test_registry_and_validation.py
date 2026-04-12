import json
import unittest
from pathlib import Path

from hive_control_plane.packages.ids_and_enums.registry import CANONICAL_COMMANDS, CANONICAL_EVENTS, canonical_command_name, is_valid_idempotency_key
from hive_control_plane.packages.schema_validation.commands import make_command, validate_registry

from tests.support import REPO_ROOT


class RegistryAndValidationTests(unittest.TestCase):
    def test_command_registry_matches_canonical_order(self) -> None:
        validate_registry(CANONICAL_COMMANDS)
        self.assertIn("request_context_reset", CANONICAL_COMMANDS)
        self.assertIn("RecoveryStarted", CANONICAL_EVENTS)

    def test_idempotency_key_rule(self) -> None:
        self.assertTrue(is_valid_idempotency_key("dispatch:task_1:plan_1"))
        self.assertFalse(is_valid_idempotency_key("bad-key"))

    def test_alias_command_normalizes_to_canonical_name(self) -> None:
        command = make_command(
            "report_heartbeat",
            {
                "run_id": "run_1",
                "observed_at": "2026-04-12T10:00:00+00:00",
                "heartbeat_state": "live_confirmed",
                "live_certainty": "confirmed_live",
            },
            idempotency_key="heartbeat:alias:test",
        )
        self.assertEqual("record_heartbeat_observation", command.command_name)
        self.assertEqual("acknowledge_run_started", canonical_command_name("confirm_run_started"))

    def test_canonical_schema_files_exist(self) -> None:
        for name in ("handoff.json", "run_contract.json", "session_scaffold.json"):
            payload = json.loads((REPO_ROOT / "schemas" / "canonical" / name).read_text())
            self.assertEqual("object", payload["type"])


if __name__ == "__main__":
    unittest.main()
