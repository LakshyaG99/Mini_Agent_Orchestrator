from __future__ import annotations

import asyncio
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.models import ExecutionStatus, StepLifecycleState, StepName
from app.orchestrator import AgentOrchestrator
from app.planner import GeminiPlanner, MockPlanner, _validate_plan
from exception.exception_codes import ExceptionCode


def test_process_request_uses_database_email_lookup(client: TestClient) -> None:
    payload = {"request": "Cancel my order #9921"}

    with patch("app.tools.random.random", return_value=0.5):
        response = client.post("/process", json=payload)

    assert response.status_code == 200
    data = response.json()
    assert data["workflow_id"]
    assert data["planner_used"] == "mock"
    assert data["status"] == ExecutionStatus.SUCCESS.value
    assert data["dry_run"] is False
    assert data["duration_ms"] >= 0
    assert data["results"][0]["state"] == StepLifecycleState.SUCCESS.value
    assert data["results"][1]["tool"] == StepName.SEND_EMAIL.value
    assert data["results"][1]["output"]["email"] == "rohan.mehta@example.com"
    assert data["results"][1]["output"]["user_id"] == 2
    assert data["events"][0]["workflow_id"] == data["workflow_id"]
    assert data["events"][0]["detail"] == "Planner created an executable workflow using mock."
    assert data["events"][1]["detail"] == "Executing cancel_order."
    assert data["events"][2]["detail"] == "Order #9921 cancelled successfully."
    assert data["events"][3]["detail"] == "Executing send_email."
    assert data["events"][4]["type"] == "db_lookup_started"
    assert data["events"][5]["type"] == "db_lookup_completed"
    assert data["events"][6]["detail"] == "Your order #9921 has been cancelled successfully."
    assert data["events"][7]["type"] == "workflow_completed"


def test_process_request_prioritizes_user_provided_email(client: TestClient) -> None:
    payload = {"request": "Cancel my order #9921 and email me the confirmation at override@example.com"}

    with patch("app.tools.random.random", return_value=0.5):
        response = client.post("/process", json=payload)

    assert response.status_code == 200
    data = response.json()
    assert data["planner_used"] == "mock"
    assert data["status"] == ExecutionStatus.SUCCESS.value
    assert data["results"][1]["output"]["email"] == "override@example.com"
    assert "user_id" not in data["results"][1]["output"]
    assert "user_name" not in data["results"][1]["output"]
    assert any(event["type"] == "request_email_selected" for event in data["events"])


def test_process_request_supports_dry_run(client: TestClient) -> None:
    payload = {"request": "Cancel my order #9921 and email me the confirmation at user@example.com", "dry_run": True}

    response = client.post("/process", json=payload)

    assert response.status_code == 200
    data = response.json()
    assert data["planner_used"] == "mock"
    assert data["status"] == ExecutionStatus.SUCCESS.value
    assert data["dry_run"] is True
    assert data["user_message"] == "Dry run completed. Plan generated without executing tools."
    assert data["results"][0]["state"] == StepLifecycleState.PENDING.value
    assert data["results"][1]["state"] == StepLifecycleState.PENDING.value
    assert any(event["type"] == "workflow_dry_run" for event in data["events"])


def test_process_request_skips_email_when_cancel_fails(client: TestClient) -> None:
    payload = {"request": "Cancel my order #9921"}

    with patch("app.tools.random.random", return_value=0.0):
        response = client.post("/process", json=payload)

    assert response.status_code == 200
    data = response.json()
    assert data["planner_used"] == "mock"
    assert data["status"] == ExecutionStatus.FAILED.value
    assert len(data["results"]) == 2
    assert data["results"][0]["error_code"] == ExceptionCode.CANCEL_ORDER_FAILURE.value
    assert data["results"][0]["state"] == StepLifecycleState.FAILED.value
    assert data["results"][1]["state"] == StepLifecycleState.PENDING.value
    assert data["results"][0]["traceback"] is None


def test_missing_order_email_returns_wrapped_exception() -> None:
    orchestrator = AgentOrchestrator(planner=MockPlanner())

    with patch("app.tools.random.random", return_value=0.5):
        response = asyncio.run(orchestrator.process("Cancel my order #5555"))

    assert response.status == ExecutionStatus.FAILED
    assert response.results[1].error_code == ExceptionCode.ORDER_LOOKUP_ERROR.value
    assert response.results[1].error == "No user email found for order #5555."
    assert response.results[1].state == StepLifecycleState.FAILED


def test_database_lookup_exception_is_wrapped_with_traceback() -> None:
    orchestrator = AgentOrchestrator(planner=MockPlanner())

    with patch("app.tools.random.random", return_value=0.5):
        with patch("app.orchestrator.get_user_contact_for_order", side_effect=RuntimeError("db down")):
            response = asyncio.run(orchestrator.process("Cancel my order #9921"))

    assert response.status == ExecutionStatus.FAILED
    assert response.results[1].error_code == ExceptionCode.UNKNOWN_ERROR.value
    assert "Unexpected failure while executing tool" in response.results[1].error
    assert "RuntimeError: db down" in response.results[1].traceback


def test_gemini_planner_parses_valid_response() -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"intent":"cancel_order","steps":[{"id":"step_cancel_order",'
                                        '"tool":"cancel_order","arguments":{"order_id":"9921"},'
                                        '"depends_on":[]},{"id":"step_send_email","tool":"send_email",'
                                        '"arguments":{"order_id":"9921","email":"user@example.com",'
                                        '"message":"Your order #9921 has been cancelled successfully."},'
                                        '"depends_on":["step_cancel_order"]}]}'
                                    )
                                }
                            ]
                        }
                    }
                ]
            }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self) -> "FakeAsyncClient":
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        async def post(self, *args, **kwargs) -> FakeResponse:
            return FakeResponse()

    with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}, clear=False):
        with patch("app.planner.httpx.AsyncClient", FakeAsyncClient):
            plan = asyncio.run(GeminiPlanner().create_plan("Cancel my order #9921 at user@example.com"))

    assert plan.intent == "cancel_order"
    assert plan.steps[1].arguments["email"] == "user@example.com"


def test_validate_plan_rejects_unsupported_tool() -> None:
    bad_plan = {
        "intent": "cancel_order",
        "steps": [
            {
                "id": "step_bad",
                "tool": "refund_order",
                "arguments": {"order_id": "9921"},
                "depends_on": [],
            }
        ],
    }

    try:
        _validate_plan(bad_plan)
    except Exception as exc:
        assert "refund_order" in str(exc)
    else:
        raise AssertionError("Expected _validate_plan to reject unsupported tools.")


def test_validate_plan_rejects_missing_required_args() -> None:
    bad_plan = {
        "intent": "cancel_order",
        "steps": [
            {
                "id": "step_cancel_order",
                "tool": "cancel_order",
                "arguments": {},
                "depends_on": [],
            }
        ],
    }

    orchestrator = AgentOrchestrator(planner=MockPlanner())
    response = asyncio.run(orchestrator._execute_step(StepName.CANCEL_ORDER, bad_plan["steps"][0]["arguments"], "wf", []))
    assert response.error_code == ExceptionCode.TOOL_VALIDATION_ERROR.value
    assert response.state == StepLifecycleState.FAILED
