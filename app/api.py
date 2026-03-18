from __future__ import annotations

import logging

from fastapi import FastAPI

from app.models import ProcessResponse, UserRequest
from app.orchestrator import AgentOrchestrator
from app.planner import build_planner
from db.database import initialize_database
from exception.orch_exception import OrchException


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Mini Agent Orchestrator",
    version="1.0.0",
    description="A lightweight event-driven order processing agent.",
)

try:
    initialize_database()
except OrchException:
    logger.exception("Application startup failed during database initialization")
    raise

orchestrator = AgentOrchestrator(planner=build_planner())


@app.get("/health")
async def healthcheck() -> dict[str, str]:
    logger.info("Healthcheck requested")
    return {"status": "ok"}


@app.post("/process", response_model=ProcessResponse)
async def process_request(payload: UserRequest) -> ProcessResponse:
    logger.info("Received process request")
    return await orchestrator.process(payload.request, dry_run=payload.dry_run)
