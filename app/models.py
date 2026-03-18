from __future__ import annotations

from enum import Enum
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ExecutionStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"


class StepName(str, Enum):
    CANCEL_ORDER = "cancel_order"
    SEND_EMAIL = "send_email"


class StepLifecycleState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class UserRequest(BaseModel):
    request: str = Field(..., min_length=1, description="Natural language request from the user.")
    dry_run: bool = False


class PlannedStep(BaseModel):
    id: str
    tool: StepName
    arguments: dict[str, Any]
    depends_on: list[str] = Field(default_factory=list)


class Plan(BaseModel):
    intent: str
    steps: list[PlannedStep]


class StepExecutionResult(BaseModel):
    step_id: str
    tool: StepName
    state: StepLifecycleState
    status: ExecutionStatus | None = None
    output: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    error_code: str | None = None
    traceback: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None


class WorkflowEvent(BaseModel):
    workflow_id: str
    type: str
    step_id: str | None = None
    detail: str
    state: StepLifecycleState | None = None
    timestamp: datetime


class ProcessResponse(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    workflow_id: str
    planner_used: str
    status: ExecutionStatus
    user_message: str
    dry_run: bool = False
    plan: Plan
    results: list[StepExecutionResult]
    events: list[WorkflowEvent]
    started_at: datetime
    completed_at: datetime
    duration_ms: int


class CancelOrderInput(BaseModel):
    order_id: str = Field(..., min_length=1)


class SendEmailInput(BaseModel):
    order_id: str = Field(..., min_length=1)
    email: EmailStr | None = None
    message: str = Field(..., min_length=1)
