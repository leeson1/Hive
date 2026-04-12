import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hive_control_plane.adapters.fake import FakeCodexAdapter
from hive_control_plane.foundation.commands import make_command
from hive_control_plane.foundation.enums import RuntimeObjectType
from hive_control_plane.handlers.service import HiveService
from hive_control_plane.storage.artifact_store import ArtifactStore
from hive_control_plane.storage.db import StateStore


class HivePhase1FlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        root = Path(self.tmpdir.name)
        self.store = StateStore(root / "state" / "hive.sqlite3")
        self.store.migrate(Path("/Users/leeson/codes/docker_workspace/Hive/src/hive_control_plane/storage/migrations"))
        self.service = HiveService(
            store=self.store,
            artifact_store=ArtifactStore(root / "artifacts"),
            adapter=FakeCodexAdapter(),
        )

    def tearDown(self) -> None:
        self.store.close()
        self.tmpdir.cleanup()

    def test_compile_dispatch_handoff_acceptance_golden_path(self) -> None:
        submit = self.service.submit_user_input(
            make_command(
                "submit_user_input",
                {"source": "user", "content": "bootstrap hive implementation"},
                idempotency_key="input:test:1",
            )
        )
        directive = self.service.compile_directive(
            make_command(
                "compile_directive",
                {"raw_input_ref": submit.data["raw_input_id"]},
                idempotency_key="directive:test:1",
            )
        )
        plan = self.service.compile_plan(
            make_command(
                "compile_plan",
                {"directive_id": directive.data["directive_id"]},
                idempotency_key="plan:test:1",
            )
        )
        task_id = plan.data["task_id"]
        plan_revision_id = plan.data["plan_revision_id"]
        self.service.qualify_task(
            make_command(
                "qualify_task",
                {"task_id": task_id, "plan_revision_id": plan_revision_id, "phase_id": plan.data["phase_id"]},
                idempotency_key=f"qualify:{task_id}",
            )
        )
        batch = self.service.prepare_compilation_batch(
            make_command(
                "prepare_compilation_batch",
                {"trigger_ref": directive.data["directive_id"], "target_plan_revision_id": plan_revision_id},
                idempotency_key="compile-batch:test:1",
            )
        )
        product_spec = self.service.compile_product_spec(
            make_command(
                "compile_product_spec",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "plan_revision_id": plan_revision_id,
                    "compiled_from_refs": [directive.data["directive_id"]],
                    "artifact_payload": {"objective": "bootstrap", "success_criteria": ["stable skeleton"]},
                },
                idempotency_key="compile-product-spec:test:1",
            )
        )
        task_graph = self.service.compile_task_graph(
            make_command(
                "compile_task_graph",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "plan_revision_id": plan_revision_id,
                    "compiled_from_refs": [plan_revision_id],
                    "artifact_payload": {"task_nodes": [task_id], "edges": []},
                },
                idempotency_key="compile-task-graph:test:1",
            )
        )
        self.service.activate_compiled_artifacts(
            make_command(
                "activate_compiled_artifacts",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "pointer_updates": [
                        {"carrier_id": plan_revision_id, "pointer_field": "product_spec_ref", "artifact_id": product_spec.data["artifact_id"]},
                        {"carrier_id": plan_revision_id, "pointer_field": "task_graph_ref", "artifact_id": task_graph.data["artifact_id"]},
                    ],
                },
                idempotency_key="activate-artifacts:test:1",
            )
        )
        dispatch = self.service.prepare_dispatch(
            make_command(
                "prepare_dispatch",
                {
                    "task_id": task_id,
                    "executor_profile_ref": "fake_codex",
                    "workspace_plan": {"root": "var/workspaces"},
                    "lock_request_set": ["repo:/"],
                },
                idempotency_key=f"dispatch:{task_id}",
            )
        )
        run_id = dispatch.data["run_id"]
        self.service.adapter.seed_run(run_id, launch_result="launched", poll_state="running", logs=["started"], artifacts=["artifact://run/output"])
        self.service.launch_run(
            make_command(
                "launch_run",
                {"dispatch_intent_id": dispatch.data["dispatch_intent_id"]},
                idempotency_key=f"launch:{dispatch.data['dispatch_intent_id']}",
            )
        )
        self.service.confirm_run_started(
            make_command(
                "confirm_run_started",
                {"run_id": run_id, "adapter_run_ref": f"fake://{run_id}"},
                idempotency_key=f"confirm:{run_id}",
            )
        )
        handoff = self.service.submit_handoff(
            make_command(
                "submit_handoff",
                {
                    "run_id": run_id,
                    "task_id": task_id,
                    "result_claim": "completed",
                    "artifact_refs": self.service.collect_artifacts(run_id),
                    "validation_results": [{"name": "tests", "status": "passed"}],
                },
                idempotency_key=f"handoff:{run_id}",
            )
        )
        acceptance = self.service.run_acceptance(
            make_command(
                "run_acceptance",
                {"task_id": task_id, "handoff_id": handoff.data["handoff_id"]},
                idempotency_key=f"acceptance:{handoff.data['handoff_id']}",
            )
        )
        checkpoint = self.service.write_checkpoint(
            make_command(
                "write_checkpoint",
                {"plan_revision_id": plan_revision_id, "active_artifact_refs": [product_spec.data["artifact_id"], task_graph.data["artifact_id"]]},
                idempotency_key=f"checkpoint:{plan_revision_id}",
            )
        )

        self.service.store.publish_pending_outbox()

        task = self.service.store.get_runtime_object(task_id)
        plan_revision = self.service.store.get_runtime_object(plan_revision_id)
        self.assertEqual("committed", acceptance.status)
        self.assertEqual("committed", checkpoint.status)
        self.assertEqual("accepted", task["status"])
        self.assertEqual(product_spec.data["artifact_id"], plan_revision["product_spec_ref"])
        self.assertEqual(task_graph.data["artifact_id"], plan_revision["task_graph_ref"])

    def test_launch_ambiguity_does_not_duplicate_dispatch(self) -> None:
        submit = self.service.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "one"}, idempotency_key="input:dup"))
        directive = self.service.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:dup"))
        plan = self.service.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:dup"))
        task_id = plan.data["task_id"]
        self.service.qualify_task(make_command("qualify_task", {"task_id": task_id, "plan_revision_id": plan.data["plan_revision_id"], "phase_id": plan.data["phase_id"]}, idempotency_key="qualify:dup"))
        dispatch_1 = self.service.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex"}, idempotency_key=f"dispatch:{task_id}"))
        self.service.adapter.seed_run(dispatch_1.data["run_id"], launch_result="launched", poll_state="unknown")
        self.service.launch_run(make_command("launch_run", {"dispatch_intent_id": dispatch_1.data["dispatch_intent_id"]}, idempotency_key=f"launch:{dispatch_1.data['dispatch_intent_id']}"))

        dispatch_2 = self.service.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex"}, idempotency_key=f"dispatch-second:{task_id}"))

        self.assertEqual("noop", dispatch_2.status)
        active_runs = [item for item in self.service.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value) if item["task_id"] == task_id]
        self.assertEqual(1, len(active_runs))

    def test_artifact_pointer_not_switched_before_payload_durable(self) -> None:
        submit = self.service.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "compile only"}, idempotency_key="input:pointer"))
        directive = self.service.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:pointer"))
        plan = self.service.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:pointer"))
        batch = self.service.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": directive.data["directive_id"], "target_plan_revision_id": plan.data["plan_revision_id"]}, idempotency_key="batch:pointer"))
        product_spec = self.service.compile_product_spec(
            make_command(
                "compile_product_spec",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "plan_revision_id": plan.data["plan_revision_id"],
                    "artifact_payload": {"x": 1},
                },
                idempotency_key="product-spec:pointer",
            )
        )
        metadata = self.service.store.get_artifact_metadata(product_spec.data["artifact_id"])
        artifact_dir = self.service.artifact_store.artifact_dir(metadata["artifact_type"], metadata["artifact_id"])
        for child in artifact_dir.iterdir():
            child.unlink()

        with self.assertRaises(RuntimeError):
            self.service.activate_compiled_artifacts(
                make_command(
                    "activate_compiled_artifacts",
                    {
                        "compilation_batch_id": batch.data["compilation_batch_id"],
                        "pointer_updates": [
                            {"carrier_id": plan.data["plan_revision_id"], "pointer_field": "product_spec_ref", "artifact_id": product_spec.data["artifact_id"]}
                        ],
                    },
                    idempotency_key="activate:pointer",
                )
            )

        plan_revision = self.service.store.get_runtime_object(plan.data["plan_revision_id"])
        self.assertIsNone(plan_revision["product_spec_ref"])


if __name__ == "__main__":
    unittest.main()
