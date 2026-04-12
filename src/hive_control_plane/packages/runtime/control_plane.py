from __future__ import annotations

from hive_control_plane.packages.acceptance.service import AcceptanceHandler
from hive_control_plane.packages.checkpointing.service import CheckpointHandler
from hive_control_plane.packages.directives.service import DirectiveHandler
from hive_control_plane.packages.eventing.publisher import OutboxPublisher
from hive_control_plane.packages.intake.service import IntakeHandler
from hive_control_plane.packages.planning.service import PlanningHandler
from hive_control_plane.packages.recovery.service import RecoveryHandler
from hive_control_plane.packages.runs.service import RunsHandler
from hive_control_plane.packages.runtime.context import ControlPlaneContext
from hive_control_plane.packages.runtime.service import RuntimeHandler
from hive_control_plane.packages.schema_validation.commands import CommandEnvelope, CommandResult, normalize_command


class HiveControlPlane:
    def __init__(self, context: ControlPlaneContext) -> None:
        self.context = context
        self.store = context.store
        self.artifact_store = context.artifact_store
        self.adapter = context.adapter
        self.publisher = OutboxPublisher(context.store)

        self.intake = IntakeHandler(context)
        self.directives = DirectiveHandler(context)
        self.planning = PlanningHandler(context)
        self.runs = RunsHandler(context)
        self.acceptance = AcceptanceHandler(context)
        self.recovery = RecoveryHandler(context)
        self.checkpointing = CheckpointHandler(context)
        self.runtime = RuntimeHandler(
            context,
            runs=self.runs,
            recovery=self.recovery,
            checkpointing=self.checkpointing,
            planning=self.planning,
            acceptance=self.acceptance,
        )

    def _normalize(self, command: CommandEnvelope) -> CommandEnvelope:
        return normalize_command(command)

    def submit_user_input(self, command: CommandEnvelope) -> CommandResult:
        return self.intake.submit_user_input(self._normalize(command))

    def compile_directive(self, command: CommandEnvelope) -> CommandResult:
        return self.directives.compile_directive(self._normalize(command))

    def compile_plan(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.compile_plan(self._normalize(command))

    def qualify_task(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.qualify_task(self._normalize(command))

    def prepare_compilation_batch(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.prepare_compilation_batch(self._normalize(command))

    def compile_product_spec(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.compile_product_spec(self._normalize(command))

    def compile_task_graph(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.compile_task_graph(self._normalize(command))

    def compile_run_contract(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.compile_run_contract(self._normalize(command))

    def compile_session_scaffold(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.compile_session_scaffold(self._normalize(command))

    def activate_compiled_artifacts(self, command: CommandEnvelope) -> CommandResult:
        return self.planning.activate_compiled_artifacts(self._normalize(command))

    def prepare_dispatch(self, command: CommandEnvelope) -> CommandResult:
        return self.runs.prepare_dispatch(self._normalize(command))

    def launch_run(self, command: CommandEnvelope) -> CommandResult:
        return self.runs.launch_run(self._normalize(command))

    def acknowledge_run_started(self, command: CommandEnvelope) -> CommandResult:
        return self.runs.acknowledge_run_started(self._normalize(command))

    def record_heartbeat_observation(self, command: CommandEnvelope) -> CommandResult:
        return self.runs.record_heartbeat_observation(self._normalize(command))

    def report_run_exit(self, command: CommandEnvelope) -> CommandResult:
        return self.runs.report_run_exit(self._normalize(command))

    def request_soft_cancel(self, command: CommandEnvelope) -> CommandResult:
        return self.runs.request_soft_cancel(self._normalize(command))

    def request_hard_kill(self, command: CommandEnvelope) -> CommandResult:
        return self.runs.request_hard_kill(self._normalize(command))

    def submit_handoff(self, command: CommandEnvelope) -> CommandResult:
        return self.acceptance.submit_handoff(self._normalize(command))

    def run_acceptance(self, command: CommandEnvelope) -> CommandResult:
        return self.acceptance.run_acceptance(self._normalize(command))

    def start_recovery(self, command: CommandEnvelope) -> CommandResult:
        return self.recovery.start_recovery(self._normalize(command))

    def rehydrate_and_reassign(self, command: CommandEnvelope) -> CommandResult:
        return self.runtime.rehydrate_and_reassign(self._normalize(command))

    def write_checkpoint(self, command: CommandEnvelope) -> CommandResult:
        return self.checkpointing.write_checkpoint(self._normalize(command))

    def reconcile_once(self, command: CommandEnvelope) -> CommandResult:
        return self.runtime.reconcile_once(self._normalize(command))

    def request_context_reset(self, command: CommandEnvelope) -> CommandResult:
        return self.runtime.request_context_reset(self._normalize(command))

    def report_heartbeat(self, command: CommandEnvelope) -> CommandResult:
        return self.record_heartbeat_observation(command)

    def confirm_run_started(self, command: CommandEnvelope) -> CommandResult:
        return self.acknowledge_run_started(command)

    def start_run_recovery(self, command: CommandEnvelope) -> CommandResult:
        return self.start_recovery(command)

    def poll_run(self, run_id: str):  # type: ignore[no-untyped-def]
        return self.runs.poll_run(run_id)

    def collect_logs(self, run_id: str):  # type: ignore[no-untyped-def]
        return self.runs.collect_logs(run_id)

    def collect_artifacts(self, run_id: str):  # type: ignore[no-untyped-def]
        return self.runs.collect_artifacts(run_id)
