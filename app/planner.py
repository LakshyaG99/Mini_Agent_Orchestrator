from __future__ import annotations

import json
import logging
import os
import re
from textwrap import dedent

import httpx

from app.models import Plan, PlannedStep, StepName
from exception.exception_codes import ExceptionCode
from exception.orch_exception import OrchException


logger = logging.getLogger(__name__)


class PlannerError(OrchException):
    """Raised when a planner cannot produce a valid workflow plan."""


class BasePlanner:
    planner_name = "unknown"

    async def create_plan(self, user_request: str) -> Plan:
        raise NotImplementedError

    def get_name(self) -> str:
        return self.planner_name


class MockPlanner(BasePlanner):
    """Deterministic planner used when no external LLM is configured."""

    planner_name = "mock"
    ORDER_PATTERN = re.compile(r"#?(\d+)")
    EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

    async def create_plan(self, user_request: str) -> Plan:
        normalized = user_request.strip()
        order_id = self._extract_order_id(normalized)
        email = self._extract_email(normalized)
        logger.info("Mock planner received request: %s", normalized)

        if "cancel" not in normalized.lower():
            raise PlannerError(
                code=ExceptionCode.PLANNER_FAILURE,
                message="The planner only supports order cancellation requests.",
            )
        if not order_id:
            raise PlannerError(
                code=ExceptionCode.PLANNER_FAILURE,
                message="Could not find an order ID in the request.",
            )

        cancel_step = PlannedStep(
            id="step_cancel_order",
            tool=StepName.CANCEL_ORDER,
            arguments={"order_id": order_id},
        )
        email_step = PlannedStep(
            id="step_send_email",
            tool=StepName.SEND_EMAIL,
            arguments={
                "order_id": order_id,
                "email": email,
                "message": f"Your order #{order_id} has been cancelled successfully.",
            },
            depends_on=[cancel_step.id],
        )
        logger.info("Mock planner created plan for order_id=%s", order_id)
        return Plan(intent="cancel_order", steps=[cancel_step, email_step])

    def _extract_order_id(self, user_request: str) -> str | None:
        match = self.ORDER_PATTERN.search(user_request)
        return match.group(1) if match else None

    def _extract_email(self, user_request: str) -> str | None:
        match = self.EMAIL_PATTERN.search(user_request)
        return match.group(0) if match else None


class OpenAIPlanner(BasePlanner):
    planner_name = "openai"

    def __init__(self) -> None:
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise PlannerError.from_exception(
                ExceptionCode.PLANNER_FAILURE,
                "OpenAI planner requested but the openai package is not installed.",
                exc,
            ) from exc

        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise PlannerError(
                code=ExceptionCode.PLANNER_FAILURE,
                message="OpenAI planner requested but OPENAI_API_KEY is missing.",
            )

        self._client = AsyncOpenAI(api_key=api_key)
        self._model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

    async def create_plan(self, user_request: str) -> Plan:
        logger.info("OpenAI planner received request")
        prompt = dedent(
            """
            Convert the user request into a JSON object with this exact shape:
            {
              "intent": "cancel_order",
              "steps": [
                {
                  "id": "step_cancel_order",
                  "tool": "cancel_order",
                  "arguments": {"order_id": "9921"},
                  "depends_on": []
                },
                {
                  "id": "step_send_email",
                  "tool": "send_email",
                  "arguments": {
                    "order_id": "9921",
                    "email": "user@example.com",
                    "message": "Your order #9921 has been cancelled successfully."
                  },
                  "depends_on": ["step_cancel_order"]
                }
              ]
            }

            If the user provides an email address in the request, put it into the send_email arguments and use that.
            If the user does not provide an email address, set "email" to null and it will be looked up later from
            the database after the order cancellation succeeds. Only plan supported cancellation workflows. If
            information is missing, respond with JSON:
            {"error": "reason"}.
            """
        ).strip()

        response = await self._client.responses.create(
            model=self._model,
            input=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_request},
            ],
        )
        payload = response.output_text.strip()
        logger.info("OpenAI planner returned payload")

        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise PlannerError.from_exception(
                ExceptionCode.PLANNER_FAILURE,
                "OpenAI planner returned invalid JSON.",
                exc,
            ) from exc

        if "error" in data:
            raise PlannerError(code=ExceptionCode.PLANNER_FAILURE, message=data["error"])

        try:
            return _validate_plan(data)
        except Exception as exc:
            raise PlannerError.from_exception(
                ExceptionCode.PLANNER_FAILURE,
                "OpenAI planner returned an unexpected plan structure.",
                exc,
            ) from exc


class GeminiPlanner(BasePlanner):
    planner_name = "gemini"

    def __init__(self) -> None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise PlannerError(
                code=ExceptionCode.PLANNER_FAILURE,
                message="Gemini planner requested but GEMINI_API_KEY is missing.",
            )

        self._api_key = api_key
        self._model = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        self._endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent"
        )

    async def create_plan(self, user_request: str) -> Plan:
        logger.info("Gemini planner received request")
        prompt = dedent(
            """
            Convert the user request into a JSON object with this exact shape:
            {
              "intent": "cancel_order",
              "steps": [
                {
                  "id": "step_cancel_order",
                  "tool": "cancel_order",
                  "arguments": {"order_id": "9921"},
                  "depends_on": []
                },
                {
                  "id": "step_send_email",
                  "tool": "send_email",
                  "arguments": {
                    "order_id": "9921",
                    "email": "user@example.com",
                    "message": "Your order #9921 has been cancelled successfully."
                  },
                  "depends_on": ["step_cancel_order"]
                }
              ]
            }

            If the user provides an email address in the request, put it into the send_email arguments and use that.
            If the user does not provide an email address, set "email" to null and it will be looked up later from
            the database after the order cancellation succeeds. Only plan supported cancellation workflows. If
            information is missing, respond with JSON:
            {"error": "reason"}.
            """
        ).strip()

        payload = {
            "contents": [
                {
                    "parts": [
                        {
                            "text": f"{prompt}\n\nUser request: {user_request}",
                        }
                    ]
                }
            ]
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    self._endpoint,
                    params={"key": self._api_key},
                    json=payload,
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise PlannerError.from_exception(
                ExceptionCode.PLANNER_FAILURE,
                "Gemini planner request failed.",
                exc,
            ) from exc

        logger.info("Gemini planner returned payload")

        try:
            data = response.json()
            payload_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            parsed = json.loads(payload_text)
        except (KeyError, IndexError, json.JSONDecodeError, TypeError) as exc:
            raise PlannerError.from_exception(
                ExceptionCode.PLANNER_FAILURE,
                "Gemini planner returned an invalid response payload.",
                exc,
            ) from exc

        if "error" in parsed:
            raise PlannerError(code=ExceptionCode.PLANNER_FAILURE, message=parsed["error"])

        try:
            return _validate_plan(parsed)
        except Exception as exc:
            raise PlannerError.from_exception(
                ExceptionCode.PLANNER_FAILURE,
                "Gemini planner returned an unexpected plan structure.",
                exc,
            ) from exc


def _validate_plan(data: dict) -> Plan:
    return Plan.model_validate(data)


def build_planner() -> BasePlanner:
    backend = os.getenv("PLANNER_BACKEND", "mock").lower()
    if backend == "openai":
        return OpenAIPlanner()
    if backend == "gemini":
        return GeminiPlanner()
    return MockPlanner()
