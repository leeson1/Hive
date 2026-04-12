import unittest
from tempfile import TemporaryDirectory

from hive_control_plane.packages.adapters.base.adapter import CapabilityProfile
from hive_control_plane.packages.adapters.fake.adapter import FakeCodexAdapter
from hive_control_plane.packages.ids_and_enums.enums import RuntimeObjectType
from hive_control_plane.packages.ids_and_enums.ids import make_id, utc_now
from hive_control_plane.packages.schema_validation.commands import make_command

from tests.support import build_fake_control_plane


class MissingCapabilityAdapter(FakeCodexAdapter):
    def get_capability_profile(self) -> CapabilityProfile:
        return CapabilityProfile(
            name=self.name,
            launch_run="yes",
            poll_run="no",
            collect_logs="yes",
            collect_artifacts="yes",
            workspace_isolation="yes",
            restore_run="best_effort",
            soft_cancel="best_effort",
            hard_kill="best_effort",
            heartbeat="host_side",
        )


class RestoreUnavailableAdapter(FakeCodexAdapter):
    def restore_run(self, run_id: str):  # type: ignore[no-untyped-def]
        return None


class HivePhase1FlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.control_plane = build_fake_control_plane(self.tmpdir)

    def tearDown(self) -> None:
        self.control_plane.store.close()
        self.tmpdir.cleanup()

    def _bootstrap_ready_task(self):  # type: ignore[no-untyped-def]
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "bootstrap"}, idempotency_key="input:helper:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:helper:1"))
        plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:helper:1"))
        task_id = plan.data["task_id"]
        plan_revision_id = plan.data["plan_revision_id"]
        self.control_plane.qualify_task(make_command("qualify_task", {"task_id": task_id, "plan_revision_id": plan_revision_id, "phase_id": plan.data["phase_id"]}, idempotency_key=f"qualify:{task_id}:helper"))
        batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": task_id, "target_plan_revision_id": plan_revision_id}, idempotency_key="compile_batch:helper:1"))
        run_contract = self.control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id, "plan_revision_id": plan_revision_id}, idempotency_key="compile_run_contract:helper:1"))
        session_scaffold = self.control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id, "plan_revision_id": plan_revision_id}, idempotency_key="compile_session_scaffold:helper:1"))
        return plan, task_id, plan_revision_id, batch, run_contract, session_scaffold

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
        requirement_ledger = self.control_plane.store.get_runtime_object(plan.data["requirement_ledger_id"])
        self.assertEqual("committed", acceptance.status)
        self.assertEqual("committed", checkpoint.status)
        self.assertEqual("accepted", task["status"])
        self.assertEqual(product_spec.data["artifact_id"], plan_revision["product_spec_ref"])
        self.assertEqual(task_graph.data["artifact_id"], plan_revision["task_graph_ref"])
        self.assertEqual(run_contract.data["artifact_id"], dispatch_intent["run_contract_ref"])
        self.assertEqual(session_scaffold.data["artifact_id"], dispatch_intent["session_scaffold_ref"])
        self.assertEqual("accepted", requirement_ledger["entries"][0]["status"])
        self.assertEqual([acceptance.data["acceptance_id"]], requirement_ledger["entries"][0]["accepted_by_acceptance_ids"])

    def test_submit_user_input_dedupes_by_time_bucket(self) -> None:
        first = self.control_plane.submit_user_input(
            make_command(
                "submit_user_input",
                {
                    "source": "user",
                    "content": "same content",
                    "received_at": "2026-04-12T10:05:00+00:00",
                },
                idempotency_key="input:dedupe:1",
            )
        )
        same_bucket = self.control_plane.submit_user_input(
            make_command(
                "submit_user_input",
                {
                    "source": "user",
                    "content": "same content",
                    "received_at": "2026-04-12T10:30:00+00:00",
                },
                idempotency_key="input:dedupe:2",
            )
        )
        next_bucket = self.control_plane.submit_user_input(
            make_command(
                "submit_user_input",
                {
                    "source": "user",
                    "content": "same content",
                    "received_at": "2026-04-12T11:00:00+00:00",
                },
                idempotency_key="input:dedupe:3",
            )
        )
        self.assertEqual(first.data["raw_input_id"], same_bucket.data["raw_input_id"])
        self.assertNotEqual(first.data["raw_input_id"], next_bucket.data["raw_input_id"])
        self.assertTrue(same_bucket.data["reused"])

    def test_compile_directive_captures_impact_analysis_and_replan_supersession(self) -> None:
        submit_1 = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "initial plan"}, idempotency_key="input:replan:1"))
        directive_1 = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit_1.data["raw_input_id"]}, idempotency_key="directive:replan:1"))
        plan_1 = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive_1.data["directive_id"]}, idempotency_key="plan:replan:1"))
        self.control_plane.qualify_task(make_command("qualify_task", {"task_id": plan_1.data["task_id"], "plan_revision_id": plan_1.data["plan_revision_id"], "phase_id": plan_1.data["phase_id"]}, idempotency_key="qualify:replan:1"))

        submit_2 = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "interrupt and replan"}, idempotency_key="input:replan:2"))
        directive_2 = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit_2.data["raw_input_id"]}, idempotency_key="directive:replan:2"))
        directive_object = self.control_plane.store.get_runtime_object(directive_2.data["directive_id"])
        self.assertEqual("replan", directive_object["decision"])
        self.assertEqual(plan_1.data["plan_revision_id"], directive_object["current_plan_revision_id"])
        self.assertIn(plan_1.data["task_id"], directive_object["affected_task_ids"])

        plan_2 = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive_2.data["directive_id"], "current_plan_revision_id": plan_1.data["plan_revision_id"]}, idempotency_key="plan:replan:2"))
        old_plan = self.control_plane.store.get_runtime_object(plan_1.data["plan_revision_id"])
        old_task = self.control_plane.store.get_runtime_object(plan_1.data["task_id"])
        old_ledger = self.control_plane.store.get_runtime_object(plan_1.data["requirement_ledger_id"])
        new_plan = self.control_plane.store.get_runtime_object(plan_2.data["plan_revision_id"])
        new_ledger = self.control_plane.store.get_runtime_object(plan_2.data["requirement_ledger_id"])

        self.assertEqual("superseded", old_plan["status"])
        self.assertEqual("superseded", old_task["status"])
        self.assertEqual(plan_2.data["task_id"], old_task["superseded_by_task_id"])
        self.assertEqual("superseded", old_ledger["status"])
        self.assertEqual(new_ledger["object_id"], old_ledger["superseded_by_ref"])
        self.assertEqual(plan_2.data["task_id"], new_plan["supersession_map"][plan_1.data["task_id"]])

    def test_prepare_dispatch_detects_path_lock_conflict(self) -> None:
        plan, task_id, plan_revision_id, batch, run_contract, session_scaffold = self._bootstrap_ready_task()
        first_dispatch = self.control_plane.prepare_dispatch(
            make_command(
                "prepare_dispatch",
                {
                    "task_id": task_id,
                    "executor_profile_ref": "fake_codex",
                    "lock_request_set": ["src/hive_control_plane"],
                    "run_contract_ref": run_contract.data["artifact_id"],
                    "session_scaffold_ref": session_scaffold.data["artifact_id"],
                },
                idempotency_key="dispatch:lock:1",
            )
        )
        self.assertEqual("committed", first_dispatch.status)

        second_task_id = make_id("task")
        self.control_plane.store.put_runtime_object(
            {
                "object_id": second_task_id,
                "object_type": RuntimeObjectType.TASK.value,
                "status": "ready",
                "plan_revision_id": plan_revision_id,
                "phase_id": plan.data["phase_id"],
                "objective": "parallel change",
                "scope": ["src/hive_control_plane"],
                "constraints": ["single-writer"],
                "done_criteria": ["done"],
                "validation_method": ["tests"],
                "acceptance_policy_ref": "default",
                "allowed_paths": ["src/hive_control_plane"],
                "forbidden_paths": [],
                "created_at": utc_now(),
            }
        )
        second_batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": second_task_id}, idempotency_key="batch:lock:2"))
        second_run_contract = self.control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": second_batch.data["compilation_batch_id"], "task_id": second_task_id}, idempotency_key="run_contract:lock:2"))
        second_scaffold = self.control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": second_batch.data["compilation_batch_id"], "task_id": second_task_id}, idempotency_key="session_scaffold:lock:2"))
        conflict = self.control_plane.prepare_dispatch(
            make_command(
                "prepare_dispatch",
                {
                    "task_id": second_task_id,
                    "executor_profile_ref": "fake_codex",
                    "lock_request_set": ["src/hive_control_plane/packages"],
                    "run_contract_ref": second_run_contract.data["artifact_id"],
                    "session_scaffold_ref": second_scaffold.data["artifact_id"],
                },
                idempotency_key="dispatch:lock:2",
            )
        )
        self.assertEqual("blocked", conflict.status)
        issue = self.control_plane.store.get_runtime_object(conflict.data["issue_id"])
        self.assertEqual("lock_conflict", issue["reason"])
        self.assertIn(first_dispatch.data["lock_id"], issue["conflicting_lock_ids"])

    def test_alias_commands_update_heartbeat_state(self) -> None:
        plan, task_id, _, _, run_contract, session_scaffold = self._bootstrap_ready_task()
        dispatch = self.control_plane.prepare_dispatch(
            make_command(
                "prepare_dispatch",
                {
                    "task_id": task_id,
                    "executor_profile_ref": "fake_codex",
                    "run_contract_ref": run_contract.data["artifact_id"],
                    "session_scaffold_ref": session_scaffold.data["artifact_id"],
                },
                idempotency_key="dispatch:alias:1",
            )
        )
        run_id = dispatch.data["run_id"]
        self.control_plane.confirm_run_started(
            make_command(
                "confirm_run_started",
                {"run_id": run_id, "adapter_run_ref": f"fake://{run_id}", "started_at": "2026-04-12T10:00:00+00:00"},
                idempotency_key="confirm_start:alias:1",
            )
        )
        self.control_plane.report_heartbeat(
            make_command(
                "report_heartbeat",
                {
                    "run_id": run_id,
                    "observed_at": "2026-04-12T10:05:00+00:00",
                    "heartbeat_state": "live_confirmed",
                    "live_certainty": "confirmed_live",
                },
                idempotency_key="heartbeat:alias:1",
            )
        )
        run = self.control_plane.store.get_runtime_object(run_id)
        self.assertEqual("2026-04-12T10:05:00+00:00", run["last_heartbeat_at"])
        self.assertGreater(run["lease_expires_at"], run["last_heartbeat_at"])

    def test_reconcile_once_processes_directive_backlog_before_checkpoint(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "auto plan via reconcile"}, idempotency_key="input:auto_reconcile:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:auto_reconcile:1"))
        reconcile = self.control_plane.reconcile_once(make_command("reconcile_once", {}, idempotency_key="reconcile:auto_reconcile:1"))
        self.assertEqual(1, reconcile.data["processed_directives"])
        plans = [item for item in self.control_plane.store.list_runtime_objects(RuntimeObjectType.PLAN_REVISION.value) if directive.data["directive_id"] in item.get("directive_ids", [])]
        self.assertEqual(1, len(plans))
        tasks = [item for item in self.control_plane.store.list_runtime_objects(RuntimeObjectType.TASK.value) if item.get("plan_revision_id") == plans[0]["object_id"]]
        self.assertEqual("ready", tasks[0]["status"])
        self.assertIn(tasks[0]["object_id"], reconcile.data["ready_task_ids"])

    def test_context_reset_and_scaffold_include_requirement_ledger_refs(self) -> None:
        plan, task_id, plan_revision_id, batch, _, _ = self._bootstrap_ready_task()
        session_scaffold = self.control_plane.compile_session_scaffold(
            make_command(
                "compile_session_scaffold",
                {
                    "compilation_batch_id": batch.data["compilation_batch_id"],
                    "task_id": task_id,
                    "plan_revision_id": plan_revision_id,
                },
                idempotency_key="session_scaffold:reset:1",
            )
        )
        scaffold_payload = self.control_plane.artifact_store.read_payload("session_scaffold", session_scaffold.data["artifact_id"])
        self.assertEqual(plan.data["requirement_ledger_id"], scaffold_payload["source_refs"]["requirement_ledger_id"])
        self.assertEqual(plan.data["requirement_ledger_id"], scaffold_payload["read_first_manifest"]["refs"][2]["ref"])

        reset = self.control_plane.request_context_reset(make_command("request_context_reset", {"reason": "checkpoint boundary"}, idempotency_key="reset:test:1"))
        reset_record = self.control_plane.store.get_runtime_object(reset.data["context_reset_request_id"])
        self.assertEqual(plan.data["requirement_ledger_id"], reset_record["requirement_ledger_id"])
        self.assertIn(task_id, reset_record["open_task_ids"])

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

    def test_activate_failure_keeps_metadata_and_batch_pending(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "activate failure"}, idempotency_key="input:activate_fail:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:activate_fail:1"))
        plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:activate_fail:1"))
        batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": directive.data["directive_id"], "target_plan_revision_id": plan.data["plan_revision_id"]}, idempotency_key="batch:activate_fail:1"))
        first = self.control_plane.compile_product_spec(make_command("compile_product_spec", {"compilation_batch_id": batch.data["compilation_batch_id"], "plan_revision_id": plan.data["plan_revision_id"], "artifact_payload": {"name": "first"}}, idempotency_key="product_spec:activate_fail:1"))
        second = self.control_plane.compile_task_graph(make_command("compile_task_graph", {"compilation_batch_id": batch.data["compilation_batch_id"], "plan_revision_id": plan.data["plan_revision_id"], "artifact_payload": {"task_nodes": [], "edges": []}}, idempotency_key="task_graph:activate_fail:1"))

        with self.assertRaises(ValueError):
            self.control_plane.activate_compiled_artifacts(
                make_command(
                    "activate_compiled_artifacts",
                    {
                        "compilation_batch_id": batch.data["compilation_batch_id"],
                        "pointer_updates": [
                            {"carrier_id": plan.data["plan_revision_id"], "pointer_field": "product_spec_ref", "artifact_id": first.data["artifact_id"]},
                            {"carrier_id": "missing_carrier", "pointer_field": "task_graph_ref", "artifact_id": second.data["artifact_id"]},
                        ],
                    },
                    idempotency_key="activate:activate_fail:1",
                )
            )

        self.assertEqual("compiled_pending_activation", self.control_plane.store.get_artifact_metadata(first.data["artifact_id"])["status"])
        self.assertEqual("compiled_pending_activation", self.control_plane.store.get_artifact_metadata(second.data["artifact_id"])["status"])
        self.assertEqual("preparing", self.control_plane.store.get_compilation_batch(batch.data["compilation_batch_id"])["status"])
        self.assertIsNone(self.control_plane.store.get_runtime_object(plan.data["plan_revision_id"])["product_spec_ref"])

    def test_prepare_dispatch_rejects_non_ready_task(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "draft task"}, idempotency_key="input:draft:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:draft:1"))
        plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:draft:1"))
        batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": plan.data["task_id"]}, idempotency_key="batch:draft:1"))
        run_contract = self.control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": plan.data["task_id"]}, idempotency_key="run_contract:draft:1"))
        session_scaffold = self.control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": plan.data["task_id"]}, idempotency_key="session_scaffold:draft:1"))

        with self.assertRaises(ValueError):
            self.control_plane.prepare_dispatch(
                make_command(
                    "prepare_dispatch",
                    {"task_id": plan.data["task_id"], "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"]},
                    idempotency_key="dispatch:draft:1",
                )
            )

    def test_prepare_dispatch_rejects_capability_mismatch(self) -> None:
        bad_tmpdir = TemporaryDirectory()
        control_plane = build_fake_control_plane(bad_tmpdir, adapter=MissingCapabilityAdapter())
        try:
            submit = control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "capability mismatch"}, idempotency_key="input:cap:1"))
            directive = control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:cap:1"))
            plan = control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:cap:1"))
            control_plane.qualify_task(make_command("qualify_task", {"task_id": plan.data["task_id"], "plan_revision_id": plan.data["plan_revision_id"], "phase_id": plan.data["phase_id"]}, idempotency_key="qualify:cap:1"))
            batch = control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": plan.data["task_id"]}, idempotency_key="batch:cap:1"))
            run_contract = control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": plan.data["task_id"]}, idempotency_key="run_contract:cap:1"))
            session_scaffold = control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": plan.data["task_id"]}, idempotency_key="session_scaffold:cap:1"))
            with self.assertRaises(ValueError):
                control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": plan.data["task_id"], "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"]}, idempotency_key="dispatch:cap:1"))
        finally:
            control_plane.store.close()
            bad_tmpdir.cleanup()

    def test_checkpoint_is_idempotent_and_supersedes_previous_baseline(self) -> None:
        plan, _, plan_revision_id, _, _, _ = self._bootstrap_ready_task()
        checkpoint_1 = self.control_plane.write_checkpoint(
            make_command("write_checkpoint", {"plan_revision_id": plan_revision_id, "event_log_cursor": 0}, idempotency_key="checkpoint:idem:1")
        )
        checkpoint_1_repeat = self.control_plane.write_checkpoint(
            make_command("write_checkpoint", {"plan_revision_id": plan_revision_id, "event_log_cursor": 0}, idempotency_key="checkpoint:idem:2")
        )
        self.assertEqual(checkpoint_1.data["checkpoint_id"], checkpoint_1_repeat.data["checkpoint_id"])

        self.control_plane.store.publish_pending_outbox()
        checkpoint_2 = self.control_plane.write_checkpoint(
            make_command("write_checkpoint", {"plan_revision_id": plan_revision_id}, idempotency_key="checkpoint:idem:3")
        )
        first = self.control_plane.store.get_checkpoint(checkpoint_1.data["checkpoint_id"])
        second = self.control_plane.store.get_checkpoint(checkpoint_2.data["checkpoint_id"])
        self.assertEqual("superseded", first["status"])
        self.assertEqual(checkpoint_2.data["checkpoint_id"], first["superseded_by_ref"])
        self.assertEqual("active", second["status"])

    def test_stop_requests_do_not_mark_run_stopped(self) -> None:
        plan, task_id, _, _, run_contract, session_scaffold = self._bootstrap_ready_task()
        dispatch = self.control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"]}, idempotency_key="dispatch:stop:1"))
        run_id = dispatch.data["run_id"]
        self.control_plane.adapter.seed_run(run_id, launch_result="launched", poll_state="running")
        self.control_plane.launch_run(make_command("launch_run", {"dispatch_intent_id": dispatch.data["dispatch_intent_id"]}, idempotency_key="launch:stop:1"))
        self.control_plane.reconcile_once(make_command("reconcile_once", {"plan_revision_id": plan.data["plan_revision_id"]}, idempotency_key="reconcile:stop:1"))

        self.control_plane.request_soft_cancel(make_command("request_soft_cancel", {"run_id": run_id}, idempotency_key=f"soft_cancel:{run_id}:1"))
        run_after_soft = self.control_plane.store.get_runtime_object(run_id)
        self.assertEqual("running", run_after_soft["status"])
        self.assertIsNotNone(run_after_soft["soft_cancel_requested_at"])

        self.control_plane.request_hard_kill(make_command("request_hard_kill", {"run_id": run_id}, idempotency_key=f"hard_kill:{run_id}:1"))
        run_after_hard = self.control_plane.store.get_runtime_object(run_id)
        self.assertEqual("running", run_after_hard["status"])
        self.assertIsNotNone(run_after_hard["hard_kill_requested_at"])

    def test_rehydrate_and_reassign_when_restore_unavailable(self) -> None:
        rehydrate_tmpdir = TemporaryDirectory()
        control_plane = build_fake_control_plane(rehydrate_tmpdir, adapter=RestoreUnavailableAdapter())
        try:
            submit = control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "rehydrate"}, idempotency_key="input:rehydrate:1"))
            directive = control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:rehydrate:1"))
            plan = control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:rehydrate:1"))
            task_id = plan.data["task_id"]
            control_plane.qualify_task(make_command("qualify_task", {"task_id": task_id, "plan_revision_id": plan.data["plan_revision_id"], "phase_id": plan.data["phase_id"]}, idempotency_key="qualify:rehydrate:1"))
            batch = control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": task_id}, idempotency_key="batch:rehydrate:1"))
            run_contract = control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="run_contract:rehydrate:1"))
            session_scaffold = control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="session_scaffold:rehydrate:1"))
            dispatch = control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"], "start_sla_expires_at": "0000-00-00T00:00:00+00:00"}, idempotency_key="dispatch:rehydrate:1"))
            control_plane.adapter.seed_run(dispatch.data["run_id"], launch_result="launched", poll_state="unknown")
            control_plane.launch_run(make_command("launch_run", {"dispatch_intent_id": dispatch.data["dispatch_intent_id"]}, idempotency_key="launch:rehydrate:1"))

            reconcile = control_plane.reconcile_once(make_command("reconcile_once", {"plan_revision_id": plan.data["plan_revision_id"]}, idempotency_key="reconcile:rehydrate:1"))
            self.assertEqual(1, reconcile.data["reassigned_runs"])
            dispatches = [item for item in control_plane.store.list_runtime_objects(RuntimeObjectType.DISPATCH_INTENT.value) if item["task_id"] == task_id]
            replacement = [item for item in dispatches if item["object_id"] != dispatch.data["dispatch_intent_id"]][0]
            scaffold = control_plane.artifact_store.read_payload("session_scaffold", replacement["session_scaffold_ref"])
            self.assertTrue(scaffold["recovery_resume_manifest"]["evidence_gap"])
        finally:
            control_plane.store.close()
            rehydrate_tmpdir.cleanup()

    def test_late_exit_does_not_override_replacement_dispatch_state(self) -> None:
        rehydrate_tmpdir = TemporaryDirectory()
        control_plane = build_fake_control_plane(rehydrate_tmpdir, adapter=RestoreUnavailableAdapter())
        try:
            submit = control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "late exit"}, idempotency_key="input:late:1"))
            directive = control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:late:1"))
            plan = control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:late:1"))
            task_id = plan.data["task_id"]
            control_plane.qualify_task(make_command("qualify_task", {"task_id": task_id, "plan_revision_id": plan.data["plan_revision_id"], "phase_id": plan.data["phase_id"]}, idempotency_key="qualify:late:1"))
            batch = control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": task_id}, idempotency_key="batch:late:1"))
            run_contract = control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="run_contract:late:1"))
            session_scaffold = control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="session_scaffold:late:1"))
            dispatch = control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"], "start_sla_expires_at": "0000-00-00T00:00:00+00:00"}, idempotency_key="dispatch:late:1"))
            control_plane.adapter.seed_run(dispatch.data["run_id"], launch_result="launched", poll_state="unknown")
            control_plane.launch_run(make_command("launch_run", {"dispatch_intent_id": dispatch.data["dispatch_intent_id"]}, idempotency_key="launch:late:1"))
            control_plane.reconcile_once(make_command("reconcile_once", {"plan_revision_id": plan.data["plan_revision_id"]}, idempotency_key="reconcile:late:1"))

            original_run_id = dispatch.data["run_id"]
            control_plane.report_run_exit(make_command("report_run_exit", {"run_id": original_run_id, "exit_status": "failed"}, idempotency_key="run_exit:late:1"))
            task = control_plane.store.get_runtime_object(task_id)
            self.assertEqual("dispatching", task["status"])
        finally:
            control_plane.store.close()
            rehydrate_tmpdir.cleanup()


if __name__ == "__main__":
    unittest.main()
