import unittest
from tempfile import TemporaryDirectory

from hive_control_plane.packages.schema_validation.commands import make_command

from tests.support import build_fake_control_plane


class HiveE2ESequenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.control_plane = build_fake_control_plane(self.tmpdir)

    def tearDown(self) -> None:
        self.control_plane.store.close()
        self.tmpdir.cleanup()

    def test_scenario_a_new_project_bootstrap(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "bootstrap project"}, idempotency_key="input:scenario_a:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:scenario_a:1"))
        plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:scenario_a:1"))
        self.control_plane.qualify_task(make_command("qualify_task", {"task_id": plan.data["task_id"], "plan_revision_id": plan.data["plan_revision_id"], "phase_id": plan.data["phase_id"]}, idempotency_key="qualify:scenario_a:1"))
        task = self.control_plane.store.get_runtime_object(plan.data["task_id"])
        self.assertEqual("ready", task["status"])

    def test_scenario_b_runtime_directive_supersession_path(self) -> None:
        first = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "first plan"}, idempotency_key="input:scenario_b:1"))
        first_dir = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": first.data["raw_input_id"]}, idempotency_key="directive:scenario_b:1"))
        first_plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": first_dir.data["directive_id"]}, idempotency_key="plan:scenario_b:1"))
        self.control_plane.qualify_task(make_command("qualify_task", {"task_id": first_plan.data["task_id"], "plan_revision_id": first_plan.data["plan_revision_id"], "phase_id": first_plan.data["phase_id"]}, idempotency_key="qualify:scenario_b:1"))
        batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": first_plan.data["task_id"]}, idempotency_key="batch:scenario_b:1"))
        run_contract = self.control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": first_plan.data["task_id"]}, idempotency_key="run_contract:scenario_b:1"))
        session_scaffold = self.control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": first_plan.data["task_id"]}, idempotency_key="session_scaffold:scenario_b:1"))
        dispatch = self.control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": first_plan.data["task_id"], "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"]}, idempotency_key="dispatch:scenario_b:1"))
        self.control_plane.adapter.seed_run(dispatch.data["run_id"], launch_result="launched", poll_state="running")
        self.control_plane.launch_run(make_command("launch_run", {"dispatch_intent_id": dispatch.data["dispatch_intent_id"]}, idempotency_key="launch:scenario_b:1"))
        self.control_plane.reconcile_once(make_command("reconcile_once", {"plan_revision_id": first_plan.data["plan_revision_id"]}, idempotency_key="reconcile:scenario_b:1"))

        second = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "replan now"}, idempotency_key="input:scenario_b:2"))
        second_dir = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": second.data["raw_input_id"]}, idempotency_key="directive:scenario_b:2"))
        second_plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": second_dir.data["directive_id"], "current_plan_revision_id": first_plan.data["plan_revision_id"]}, idempotency_key="plan:scenario_b:2"))
        plan_revision = self.control_plane.store.get_runtime_object(second_plan.data["plan_revision_id"])
        old_task = self.control_plane.store.get_runtime_object(first_plan.data["task_id"])
        old_run = self.control_plane.store.get_runtime_object(dispatch.data["run_id"])
        old_dispatch = self.control_plane.store.get_runtime_object(dispatch.data["dispatch_intent_id"])
        old_ledger = self.control_plane.store.get_runtime_object(first_plan.data["requirement_ledger_id"])
        self.assertEqual(first_plan.data["plan_revision_id"], plan_revision["previous_revision_id"])
        self.assertEqual("superseded", old_task["status"])
        self.assertEqual("recovery_pending", old_run["status"])
        self.assertEqual("recovery_pending", old_dispatch["status"])
        self.assertEqual("superseded", old_ledger["status"])

    def test_scenario_c_timeout_recovery(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "timeout path"}, idempotency_key="input:scenario_c:1"))
        directive = self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:scenario_c:1"))
        plan = self.control_plane.compile_plan(make_command("compile_plan", {"directive_id": directive.data["directive_id"]}, idempotency_key="plan:scenario_c:1"))
        task_id = plan.data["task_id"]
        self.control_plane.qualify_task(make_command("qualify_task", {"task_id": task_id, "plan_revision_id": plan.data["plan_revision_id"], "phase_id": plan.data["phase_id"]}, idempotency_key="qualify:scenario_c:1"))
        batch = self.control_plane.prepare_compilation_batch(make_command("prepare_compilation_batch", {"trigger_ref": task_id}, idempotency_key="compile_batch:scenario_c:1"))
        run_contract = self.control_plane.compile_run_contract(make_command("compile_run_contract", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="compile_run_contract:scenario_c:1"))
        session_scaffold = self.control_plane.compile_session_scaffold(make_command("compile_session_scaffold", {"compilation_batch_id": batch.data["compilation_batch_id"], "task_id": task_id}, idempotency_key="compile_session_scaffold:scenario_c:1"))
        dispatch = self.control_plane.prepare_dispatch(make_command("prepare_dispatch", {"task_id": task_id, "executor_profile_ref": "fake_codex", "run_contract_ref": run_contract.data["artifact_id"], "session_scaffold_ref": session_scaffold.data["artifact_id"], "start_sla_expires_at": "0000-00-00T00:00:00+00:00"}, idempotency_key="dispatch:scenario_c:1"))
        self.control_plane.adapter.seed_run(dispatch.data["run_id"], launch_result="launched", poll_state="unknown")
        self.control_plane.launch_run(make_command("launch_run", {"dispatch_intent_id": dispatch.data["dispatch_intent_id"]}, idempotency_key="launch:scenario_c:1"))
        reconcile = self.control_plane.reconcile_once(make_command("reconcile_once", {}, idempotency_key="reconcile:scenario_c:1"))
        self.assertEqual(1, reconcile.data["recovery_actions"])

    def test_scenario_d_user_interrupt_backlog_replans_via_reconcile(self) -> None:
        submit = self.control_plane.submit_user_input(make_command("submit_user_input", {"source": "user", "content": "bootstrap via reconcile"}, idempotency_key="input:scenario_d:1"))
        self.control_plane.compile_directive(make_command("compile_directive", {"raw_input_ref": submit.data["raw_input_id"]}, idempotency_key="directive:scenario_d:1"))
        reconcile = self.control_plane.reconcile_once(make_command("reconcile_once", {}, idempotency_key="reconcile:scenario_d:1"))
        self.assertEqual(1, reconcile.data["processed_directives"])
        self.assertTrue(reconcile.data["ready_task_ids"])


if __name__ == "__main__":
    unittest.main()
