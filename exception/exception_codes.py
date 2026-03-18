from __future__ import annotations

from enum import Enum


class ExceptionCode(str, Enum):
    API_ERROR = "api_error"
    PLANNER_FAILURE = "planner_failure"
    WORKFLOW_DEPENDENCY_ERROR = "workflow_dependency_error"
    TOOL_VALIDATION_ERROR = "tool_validation_error"
    UNSUPPORTED_TOOL_ERROR = "unsupported_tool_error"
    CANCEL_ORDER_FAILURE = "cancel_order_failure"
    SEND_EMAIL_FAILURE = "send_email_failure"
    ORDER_LOOKUP_ERROR = "order_lookup_error"
    DATABASE_ERROR = "database_error"
    DATABASE_INITIALIZATION_ERROR = "database_initialization_error"
    UNKNOWN_ERROR = "unknown_error"
