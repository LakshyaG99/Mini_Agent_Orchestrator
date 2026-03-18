from __future__ import annotations

import logging
from datetime import datetime, timezone
from time import perf_counter
from typing import Awaitable, Callable
from uuid import uuid4

from pydantic import ValidationError

from app.models import (
    CancelOrderInput,
    ExecutionStatus,
    Plan,
    ProcessResponse,
    SendEmailInput,
    StepExecutionResult,
    StepLifecycleState,
    StepName,
    WorkflowEvent,
)
from app.planner import BasePlanner, PlannerError
from app.tools import cancel_order, send_email
from db.database import get_user_contact_for_order
from exception.exception_codes import ExceptionCode
from exception.orch_exception import OrchException


logger = logging.getLogger(__name__)


class AgentOrchestrator:
    def __init__(self, planner: BasePlanner) -> None:
        self._planner = planner
        self._tool_registry: dict[StepName, Callable[[dict, str, list[WorkflowEvent]], Awaitable[StepExecutionResult]]] = {
            StepName.CANCEL_ORDER: self._run_cancel_order,
            StepName.SEND_EMAIL: self._run_send_email,
        }

    async def process(self, user_request: str, dry_run: bool = False) -> ProcessResponse:
        workflow_id = str(uuid4())
        planner_used = self._planner.get_name()
        workflow_started_at = self._utcnow()
        workflow_timer = perf_counter()
        logger.info(
            "Starting workflow_id=%s planner_used=%s dry_run=%s request=%s",
            workflow_id,
            planner_used,
            dry_run,
            user_request,
        )

        try:
            plan = await self._planner.create_plan(user_request)
        except PlannerError as exc:
            logger.exception("Planner failed for workflow_id=%s planner_used=%s", workflow_id, planner_used)
            return self._build_failure_response(
                workflow_id=workflow_id,
                planner_used=planner_used,
                workflow_started_at=workflow_started_at,
                workflow_timer=workflow_timer,
                user_message=exc.message,
                events=[
                    self._event(
                        workflow_id,
                        "planner_failed",
                        exc.message,
                        detail_suffix=f" Planner used: {planner_used}.",
                        state=StepLifecycleState.FAILED,
                    )
                ],
            )
        except Exception as exc:
            wrapped = OrchException.from_exception(
                ExceptionCode.PLANNER_FAILURE,
                "Planner failed unexpectedly.",
                exc,
            )
            logger.exception("Unexpected planner failure for workflow_id=%s planner_used=%s", workflow_id, planner_used)
            return self._build_failure_response(
                workflow_id=workflow_id,
                planner_used=planner_used,
                workflow_started_at=workflow_started_at,
                workflow_timer=workflow_timer,
                user_message=wrapped.message,
                events=[
                    self._event(
                        workflow_id,
                        "planner_failed",
                        wrapped.message,
                        detail_suffix=f" Planner used: {planner_used}.",
                        state=StepLifecycleState.FAILED,
                    )
                ],
            )

        events: list[WorkflowEvent] = [
            self._event(
                workflow_id,
                "workflow_started",
                f"Planner created an executable workflow using {planner_used}.",
                state=StepLifecycleState.RUNNING,
            )
        ]
        results = [
            StepExecutionResult(
                step_id=step.id,
                tool=step.tool,
                state=StepLifecycleState.PENDING,
            )
            for step in plan.steps
        ]

        if dry_run:
            events.append(
                self._event(
                    workflow_id,
                    "workflow_dry_run",
                    "Dry-run mode enabled. No tools were executed.",
                    state=StepLifecycleState.PENDING,
                )
            )
            logger.info("Dry run completed for workflow_id=%s planner_used=%s", workflow_id, planner_used)
            return self._build_success_response(
                workflow_id=workflow_id,
                planner_used=planner_used,
                workflow_started_at=workflow_started_at,
                workflow_timer=workflow_timer,
                user_message="Dry run completed. Plan generated without executing tools.",
                plan=plan,
                results=results,
                events=events,
                dry_run=True,
            )

        completed: set[str] = set()

        for index, step in enumerate(plan.steps):
            logger.info("Evaluating workflow_id=%s step_id=%s tool=%s", workflow_id, step.id, step.tool)
            tool_name = step.tool.value
            if any(dependency not in completed for dependency in step.depends_on):
                orch_exc = OrchException(
                    code=ExceptionCode.WORKFLOW_DEPENDENCY_ERROR,
                    message=f"Skipped {tool_name} because required dependencies were not completed.",
                )
                logger.error(
                    "Dependency failure for workflow_id=%s planner_used=%s step_id=%s",
                    workflow_id,
                    planner_used,
                    step.id,
                )
                results[index] = self._failure_result(step.id, step.tool, orch_exc, state=StepLifecycleState.SKIPPED)
                events.append(
                    self._event(
                        workflow_id,
                        "step_skipped",
                        orch_exc.message,
                        step_id=step.id,
                        state=StepLifecycleState.SKIPPED,
                    )
                )
                return self._build_failure_response(
                    workflow_id=workflow_id,
                    planner_used=planner_used,
                    workflow_started_at=workflow_started_at,
                    workflow_timer=workflow_timer,
                    user_message=orch_exc.message,
                    plan=plan,
                    results=results,
                    events=events,
                )

            events.append(
                self._event(
                    workflow_id,
                    "step_started",
                    f"Executing {tool_name}.",
                    step_id=step.id,
                    state=StepLifecycleState.RUNNING,
                )
            )
            result = await self._execute_step(step.tool, step.arguments, workflow_id, events)
            result.step_id = step.id
            results[index] = result

            if result.state in {StepLifecycleState.FAILED, StepLifecycleState.SKIPPED}:
                logger.error(
                    "Step failed for workflow_id=%s planner_used=%s step_id=%s error=%s",
                    workflow_id,
                    planner_used,
                    step.id,
                    result.error,
                )
                events.append(
                    self._event(
                        workflow_id,
                        "step_failed",
                        result.error or f"{tool_name} failed.",
                        step_id=step.id,
                        state=result.state,
                    )
                )
                return self._build_failure_response(
                    workflow_id=workflow_id,
                    planner_used=planner_used,
                    workflow_started_at=workflow_started_at,
                    workflow_timer=workflow_timer,
                    user_message=result.error or "Workflow failed.",
                    plan=plan,
                    results=results,
                    events=events,
                )

            completed.add(step.id)
            logger.info(
                "Step completed for workflow_id=%s planner_used=%s step_id=%s",
                workflow_id,
                planner_used,
                step.id,
            )
            events.append(
                self._event(
                    workflow_id,
                    "step_completed",
                    result.output.get("message", f"{tool_name} completed successfully."),
                    step_id=step.id,
                    state=StepLifecycleState.SUCCESS,
                )
            )

        events.append(
            self._event(
                workflow_id,
                "workflow_completed",
                "Workflow finished successfully.",
                state=StepLifecycleState.SUCCESS,
            )
        )
        logger.info("Workflow completed successfully for workflow_id=%s planner_used=%s", workflow_id, planner_used)
        return self._build_success_response(
            workflow_id=workflow_id,
            planner_used=planner_used,
            workflow_started_at=workflow_started_at,
            workflow_timer=workflow_timer,
            user_message="Order cancellation workflow completed successfully.",
            plan=plan,
            results=results,
            events=events,
        )

    async def _execute_step(
        self,
        tool: StepName,
        arguments: dict,
        workflow_id: str,
        events: list[WorkflowEvent],
    ) -> StepExecutionResult:
        handler = self._tool_registry.get(tool)
        if handler is None:
            wrapped = OrchException(
                code=ExceptionCode.UNSUPPORTED_TOOL_ERROR,
                message=f"Unsupported tool: {tool}",
            )
            logger.error("Unsupported tool requested for workflow_id=%s tool=%s", workflow_id, tool)
            return self._failure_result("", tool, wrapped)

        try:
            return await handler(arguments, workflow_id, events)
        except OrchException as exc:
            logger.exception("Orchestration error for workflow_id=%s tool=%s", workflow_id, tool)
            return self._failure_result("", tool, exc)
        except ValidationError as exc:
            wrapped = OrchException.from_exception(
                ExceptionCode.TOOL_VALIDATION_ERROR,
                f"Invalid tool arguments: {exc.errors()}",
                exc,
            )
            logger.exception("Tool validation failed for workflow_id=%s tool=%s", workflow_id, tool)
            return self._failure_result("", tool, wrapped)
        except Exception as exc:
            wrapped = OrchException.from_exception(
                ExceptionCode.UNKNOWN_ERROR,
                f"Unexpected failure while executing tool {tool.value}.",
                exc,
            )
            logger.exception("Unexpected tool failure for workflow_id=%s tool=%s", workflow_id, tool)
            return self._failure_result("", tool, wrapped)

    async def _run_cancel_order(
        self,
        arguments: dict,
        workflow_id: str,
        events: list[WorkflowEvent],
    ) -> StepExecutionResult:
        step_started_at = self._utcnow()
        step_timer = perf_counter()
        payload = CancelOrderInput.model_validate(arguments)
        output = await cancel_order(payload.order_id)
        if not output["ok"]:
            orch_exc = OrchException(
                code=ExceptionCode.CANCEL_ORDER_FAILURE,
                message=str(output["message"]),
            )
            logger.warning("Cancellation failed for workflow_id=%s order_id=%s", workflow_id, payload.order_id)
            return self._failure_result(
                "",
                StepName.CANCEL_ORDER,
                orch_exc,
                output=output,
                started_at=step_started_at,
                duration_ms=self._elapsed_ms(step_timer),
            )
        return StepExecutionResult(
            step_id="",
            tool=StepName.CANCEL_ORDER,
            state=StepLifecycleState.SUCCESS,
            status=ExecutionStatus.SUCCESS,
            output=output,
            started_at=step_started_at,
            completed_at=self._utcnow(),
            duration_ms=self._elapsed_ms(step_timer),
        )

    async def _run_send_email(
        self,
        arguments: dict,
        workflow_id: str,
        events: list[WorkflowEvent],
    ) -> StepExecutionResult:
        step_started_at = self._utcnow()
        step_timer = perf_counter()
        payload = SendEmailInput.model_validate(arguments)
        resolved_email = str(payload.email) if payload.email else None
        output_context: dict[str, object] = {"order_id": payload.order_id}

        if resolved_email is None:
            events.append(
                self._event(
                    workflow_id,
                    "db_lookup_started",
                    f"Resolving order owner and email for order #{payload.order_id}.",
                    state=StepLifecycleState.RUNNING,
                )
            )
            user_contact = get_user_contact_for_order(payload.order_id)
            if user_contact is None:
                orch_exc = OrchException(
                    code=ExceptionCode.ORDER_LOOKUP_ERROR,
                    message=f"No user email found for order #{payload.order_id}.",
                )
                logger.error("No user contact found for workflow_id=%s order_id=%s", workflow_id, payload.order_id)
                return self._failure_result(
                    "",
                    StepName.SEND_EMAIL,
                    orch_exc,
                    started_at=step_started_at,
                    duration_ms=self._elapsed_ms(step_timer),
                )

            resolved_email = user_contact["email_address"]
            output_context["user_id"] = user_contact["user_id"]
            output_context["user_name"] = user_contact["user_name"]
            events.append(
                self._event(
                    workflow_id,
                    "db_lookup_completed",
                    f"Resolved {resolved_email} for order #{payload.order_id}.",
                    state=StepLifecycleState.SUCCESS,
                )
            )
            logger.info("Resolved email for workflow_id=%s order_id=%s from database", workflow_id, payload.order_id)
        else:
            events.append(
                self._event(
                    workflow_id,
                    "request_email_selected",
                    f"Using request-provided email {resolved_email} for order #{payload.order_id}.",
                    state=StepLifecycleState.SUCCESS,
                )
            )
            logger.info("Using request-provided email for workflow_id=%s order_id=%s", workflow_id, payload.order_id)

        output = await send_email(resolved_email, payload.message)
        return StepExecutionResult(
            step_id="",
            tool=StepName.SEND_EMAIL,
            state=StepLifecycleState.SUCCESS,
            status=ExecutionStatus.SUCCESS,
            output={**output, **output_context},
            started_at=step_started_at,
            completed_at=self._utcnow(),
            duration_ms=self._elapsed_ms(step_timer),
        )

    def _failure_result(
        self,
        step_id: str,
        tool: StepName,
        exc: OrchException,
        output: dict | None = None,
        *,
        state: StepLifecycleState = StepLifecycleState.FAILED,
        started_at: datetime | None = None,
        duration_ms: int | None = None,
    ) -> StepExecutionResult:
        completed_at = self._utcnow()
        return StepExecutionResult(
            step_id=step_id,
            tool=tool,
            state=state,
            status=ExecutionStatus.FAILED,
            output=output or {},
            error=exc.message,
            error_code=exc.code.value,
            traceback=exc.traceback_text,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
        )

    def _build_success_response(
        self,
        *,
        workflow_id: str,
        planner_used: str,
        workflow_started_at: datetime,
        workflow_timer: float,
        user_message: str,
        plan: Plan,
        results: list[StepExecutionResult],
        events: list[WorkflowEvent],
        dry_run: bool = False,
    ) -> ProcessResponse:
        completed_at = self._utcnow()
        return ProcessResponse(
            workflow_id=workflow_id,
            planner_used=planner_used,
            status=ExecutionStatus.SUCCESS,
            user_message=user_message,
            dry_run=dry_run,
            plan=plan,
            results=results,
            events=events,
            started_at=workflow_started_at,
            completed_at=completed_at,
            duration_ms=self._elapsed_ms(workflow_timer),
        )

    def _build_failure_response(
        self,
        *,
        workflow_id: str,
        planner_used: str,
        workflow_started_at: datetime,
        workflow_timer: float,
        user_message: str,
        plan: Plan | None = None,
        results: list[StepExecutionResult] | None = None,
        events: list[WorkflowEvent] | None = None,
    ) -> ProcessResponse:
        completed_at = self._utcnow()
        return ProcessResponse(
            workflow_id=workflow_id,
            planner_used=planner_used,
            status=ExecutionStatus.FAILED,
            user_message=user_message,
            dry_run=False,
            plan=plan or Plan(intent="unresolved", steps=[]),
            results=results or [],
            events=events or [],
            started_at=workflow_started_at,
            completed_at=completed_at,
            duration_ms=self._elapsed_ms(workflow_timer),
        )

    def _event(
        self,
        workflow_id: str,
        event_type: str,
        detail: str,
        *,
        step_id: str | None = None,
        state: StepLifecycleState | None = None,
        detail_suffix: str = "",
    ) -> WorkflowEvent:
        return WorkflowEvent(
            workflow_id=workflow_id,
            type=event_type,
            step_id=step_id,
            detail=f"{detail}{detail_suffix}",
            state=state,
            timestamp=self._utcnow(),
        )

    def _utcnow(self) -> datetime:
        return datetime.now(timezone.utc)

    def _elapsed_ms(self, start: float) -> int:
        return int((perf_counter() - start) * 1000)
