import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hive_control_plane.packages.adapters.codex.adapter import CodexAdapter

from tests.support import REPO_ROOT


@unittest.skipUnless(os.environ.get("HIVE_RUN_CODEX_SMOKE") == "1", "set HIVE_RUN_CODEX_SMOKE=1 to enable real Codex smoke")
class CodexSmokeTests(unittest.TestCase):
    def test_launch_poll_collect_cycle(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter = CodexAdapter(
                binary="codex",
                workspace_root=root / "workspaces",
                log_root=root / "logs",
                artifact_root=root / "artifacts",
                schema_root=REPO_ROOT / "schemas" / "canonical",
            )
            result = adapter.launch_run(
                "run_smoke",
                {
                    "run_prompt": "请输出一个符合 schema 的 handoff JSON，result_claim 使用 completed。",
                },
            )
            self.assertEqual("launch_requested", result.status)
            poll = adapter.poll_run("run_smoke")
            self.assertIn(poll.state, {"running", "completed", "failed"})
            adapter.collect_logs("run_smoke")
            adapter.collect_artifacts("run_smoke")


if __name__ == "__main__":
    unittest.main()
