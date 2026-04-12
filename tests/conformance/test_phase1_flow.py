import unittest
from tempfile import TemporaryDirectory

from hive_control_plane.packages.ids_and_enums.enums import RuntimeObjectType
from hive_control_plane.packages.schema_validation.commands import make_command

from tests.support import build_fake_control_plane


class HivePhase1FlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.control_plane = build_fake_control_plane(self.tmpdir)

    def tearDown(self) -> None:
        self.control_plane.store.close()
        self.tmpdir.cleanup()

    def test_compile_dispatch_handoff_acceptance_golden_path(self) -> None:
        submit = self.control_plane.submit_user_input(
            make_command(
                "submit_user_input",
                {"source": "user", "content": "bootstrap hive implementation"},
                idempotency_key="input:test:1",
            )
        )
        directive = self.control_plane.compile_directive(
            make_command(
                "compile_directive",
                {"raw_input_ref": submit.data["raw_input_id"]},
                idempotency_key="directive:test:1",
            )
        )
        plan = self.control_plane.compile_plan(
            make_command(
                "compile_plan",
                {"directive_id": directive.data["directive_id"]},
                idempotency_key="plan:test:1",
            )
        )
        task_id = plan.data["task_id"]
        plan_revision_id = plan.data["plan_revision_id"]
        self.control_plane.qualify_task(
            make_command(
                "qualify_task",
                {"task_id": task_id, "plan_revision_id": plan_revision_id, "phase_id": plan.data["phase_id"]},
                idempotency_key=f"qualify:{task_id}:1",
            )
        )

        batch_plan = self.control_plane.prepare_compilation_batch(
            make_command(
                "prepare_compilation_batch",
                {"trigger_ref": directive.data["directive_id"], "target_plan_revision_id": plan_revision_id},
                idempotency_key="compile_batch:plan:1",
            )
        )
        product_spec = self.control_plane.compile_product_spec(
            make_command(
                "compile_product_spec",
                {
                    "compilation_batch_id": batch_plan.data["compilation_batch_id"],
                    "plan_revision_id": plan_revision_id,
                    "compiled_from_refs": [directive.data["directive_id"]],
                    "artifact_payload": {"objective": "bootstrap", "success_criteria": ["stable skeleton"]},
                },
                idempotency_key="compile_product_spec:test:1",
            )
        )
        task_graph = self.control_plane.compile_task_graph(
            make_command(
                "compile_task_graph",
                {
                    "compilation_batch_id": batch_plan.data["compilation_batch_id"],
                    "plan_revision_id": plan_revision_id,
                    "compiled_from_refs": [plan_revision_id],
                    "artifact_payload": {"task_nodes": [task_id], "edges": []},
                },
                idempotency_key="compile_task_graph:test:1",
            )
        )
        self.control_plane.activate_compiled_artifacts(
            make_command(
                "activate_compiled_artifacts",
                {
                    "compilation_batch_id": batch_plan.data["compilation_batch_id"],
                    "pointer_updates": [
                        {"carrier_id": plan_revision_id, "pointer_field": "product_spec_ref", "artifact_id": product_spec.data["artifact_id"]},
                        {"carrier_id": plan_revision_id, "pointer_field": "task_graph_ref", "artifact_id": task_graph.data["artifact_id"]},
                    ],
                },
                idempotency_key="activate_plan_artifacts:test:1",
            )
        )

        batch_dispatch = self.control_plane.prepare_compilation_batch(
            make_command(
                "prepare_compilation_batch",
                {"trigger_ref": task_id, "target_plan_revision_id": plan_revision_id},
                idempotency_key="compile_batch:dispatch:1",
            )
        )
        run_contract = self.control_plane.compile_run_contract(
            make_command(
                "compile_run_contract",
                {
                    "compilation_batch_id": batch_dispatch.data["compilation_batch_id"],
                    "task_id": task_id,
                    "plan_revision_id": plan_revision_id,
                    "product_spec_ref": product_spec.data["artifact_id"],
                },
                idempotency_key="compile_run_contract:test:1",
            )
        )
        session_scaffold = self.control_plane.compile_session_scaffold(
            make_command(
                "compile_session_scaffold",
                {
                    "compilation_batch_id": batch_dispatch.data["compilation_batch_id"],
                    "task_id": task_id,
                    "plan_revision_id": plan_revision_id,
                },
                idempotency_key="compile_session_scaffold:test:1",
            )
        )
        dispatch = self.control_plane.prepare_dispatch(
            make_command(
                "prepare_dispatch",
                {
                    "task_id": task_id,
                    "executor_profile_ref": "fake_codex",
                    "workspace_plan": {"root": "var/workspaces"},
                    "lock_request_set": ["repo:/"],
                    "run_contract_ref": run_contract.data["artifact_id"],
                    "session_scaffold_ref": session_scaffold.data["artifact_id"],
                },
                idempotency_key=f"dispatch:{task_id}:1",
            )
        )
        self.control_plane.activate_compiled_artifacts(
            make_command(
                "activate_compiled_artifacts",
                {
                    "compilation_batch_id": batch_dispatch.data["compilation_batch_id"],
                    "pointer_updates": [
                        {"carrier_id": dispatch.data["dispatch_intent_id"], "pointer_field": "run_contract_ref", "artifact_id": run_contract.data["artifact_id"]},
                        {"carrier_id": dispatch.data["dispatch_intent_id"], "pointer_field": "session_scaffold_ref", "artifact_id": session_scaffold.data["artifact_id"]},
                    ],
                },
                idempotency_key="activate_dispatch_artifacts:test:1",
            )
        )

        run_id = dispatch.data["run_id"]
        self.control_plane.adapter.seed_run(run_id, launch_result="launched", poll_state="running", logs=["started"], artifacts=["artifact://run/output"])
        self.control_plane.launch_run(
            make_command(
                "launch_run",
                {"dispatch_intent_id": dispatch.data["dispatch_intent_id"]},
                idempotency_key=f"launch:{dispatch.data['dispatch_intent_id']}:1",
            )
        )

        reconcile_start = self.control_plane.reconcile_once(
            make_command(
                "reconcile_once",
                {"plan_revision_id": plan_revision_id},
                idempotency_key="reconcile:phase1:1",
            )
        )
        self.assertEqual(1, reconcile_start.data["acknowledged_runs"])

        self.control_plane.adapter.runs[run_id].poll_state = "completed"
        reconcile_exit = self.control_plane.reconcile_once(
            make_command(
                "reconcile_once",
                {"plan_revision_id": plan_revision_id},
                idempotency_key="reconcile:phase1:2",
            )
        )
        self.assertEqual(1, reconcile_exit.data["exited_runs"])

        handoff = self.control_plane.submit_handoff(
            make_command(
                "submit_handoff",
                {
                    "run_id": run_id,
                    "task_id": task_id,
                    "result_claim": "completed",
                    "artifact_refs": self.control_plane.collect_artifacts(run_id),
                    "validation_results": [{"name": "tests", "status": "passed"}],
                },
                idempotency_key=f"handoff:{run_id}:1",
            )
        )
        acceptance = self.control_plane.run_acceptance(
            make_command(
                "run_acceptance",
                {"task_id": task_id, "handoff_id": handoff.data["handoff_id"]},
                idempotency_key=f"acceptance:{handoff.data['handoff_id']}:1",
            )
        )
        checkpoint = self.control_plane.write_checkpoint(
            make_command(
                "write_checkpoint",
                {
                    "plan_revision_id": plan_revision_id,
                    "active_artifact_refs": [
                        product_spec.data["artifact_id"],
                        task_graph.data["artifact_id"],
                        run_contract.data["artifact_id"],
                        session_scaffold.data["artifact_id"],
                    ],
                },
                idempotency_key=f"checkpoint:{plan_revision_id}:1",
            )
        )

        task = self.control_plane.store.get_runtime_object(task_id)
        plan_revision = self.control_plane.store.get_runtime_object(plan_revision_id)
        dispatch_intent = self.control_plane.store.get_runtime_object(dispatch.data["dispatch_intent_id"])
        self.assertEqual("committed", acceptance.status)
        self.assertEqual("committed", checkpoint.status)
        self.assertEqual("accepted", task["status"])
        self.assertEqual(product_spec.data["artifact_id"], plan_revision["product_spec_ref"])
        self.assertEqual(task_graph.data["artifact_id"], plan_revision["task_graph_ref"])
        self.assertEqual(run_contract.data["artifact_id"], dispatch_intent["run_contract_ref"])
        self.assertEqual(session_scaffold.data["artifact_id"], dispatch_intent["session_scaffold_ref"])

    def test_launch_ambiguity_recovery_unblocks_redispatch(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "one"}, idempotency_key="input:dup:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:dup:1"))
        plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:dup:1"))
        task_id = plan.data["task_id"]
        self.control_plane.qualify_task(make_command("qualify_task", {"task_id": task_id, "plan_revision_id": plan.data["plan_revision_id"], "phase_id": plan.data["phase_id"]}, idempotency_key=f"qualify:{task_id}:dup"))
        batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": task_id}, idempotency_key="compile_batch:dup:1"))
        run_contract = self.control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="compile_run_contract:dup:1"))
        session_scaffold = self.control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="compile_session_scaffold:dup:1"))
        dispatch_1 = self.control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"]}, idempotency_key=f"dispatch:{task_id}:dup1"))
        self.control_plane.adapter.seed_run(dispatch_1.data["run_id"], launch_result="launched", poll_state="unknown")
        self.control_plane.launch_run(make_command("launch_run", {"dispatch_intent_id": dispatch_1.data["dispatch_intent_id"]}, idempotency_key=f"launch:{dispatch_1.data['dispatch_intent_id']}:dup1"))

        dispatch_2 = self.control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"]}, idempotency_key=f"dispatch:{task_id}:dup2"))
        self.assertEqual("noop", dispatch_2.status)

        related_refs = [dispatch_1.data["run_id"], task_id, dispatch_1.data["dispatch_intent_id"], dispatch_1.data["lock_id"]]
        recovery = self.control_plane.start_recovery(make_command("start_recovery", {"recovery_reason": "launch_ambiguity", "related_object_refs": related_refs}, idempotency_key=f"recovery:{task_id}:dup"))
        self.assertEqual("committed", recovery.status)

        dispatch_3 = self.control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"]}, idempotency_key=f"dispatch:{task_id}:dup3"))
        self.assertEqual("committed", dispatch_3.status)
        active_runs = [item for item in self.control_plane.store.list_runtime_objects(RuntimeObjectType.AGENT_RUN.value) if item["task_id"] == task_id]
        self.assertEqual(2, len(active_runs))

    def test_artifact_pointer_not_switched_before_payload_durable(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "compile only"}, idempotency_key="input:pointer:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:pointer:1"))
        plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:pointer:1"))
        batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": directive.data["directive_id"], "target_plan_revision_id": plan.data["plan_revision_id"]}, idempotency_key="batch:pointer:1"))
        product_spec = self.control_plane.compile_product_spec(
            make_command(
                "compile_product_spec",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "plan_revision_id": plan.data["plan_revision_id"],
                    "artifact_payload": {"x": 1},
                },
                idempotency_key="product_spec:pointer:1",
            )
        )
        metadata = self.control_plane.store.get_artifact_metadata(product_spec.data["artifact_id"])
        artifact_dir = self.control_plane.artifact_store.artifact_dir(metadata["artifact_type"], metadata["artifact_id"])
        for child in artifact_dir.iterdir():
            child.unlink()

        with self.assertRaises(RuntimeError):
            self.control_plane.activate_compiled_artifacts(
                make_command(
                    "activate_compiled_artifacts",
                    {
                        "compilation_batch_id": batch.data["compilation_batch_id"],
                        "pointer_updates": [
                            {"carrier_id": plan.data["plan_revision_id"], "pointer_field": "product_spec_ref", "artifact_id": product_spec.data["artifact_id"]}
                        ],
                    },
                    idempotency_key="activate:pointer:1",
                )
            )

        plan_revision = self.control_plane.store.get_runtime_object(plan.data["plan_revision_id"])
        self.assertIsNone(plan_revision["product_spec_ref"])


if __name__ == "__main__":
    unittest.main()
