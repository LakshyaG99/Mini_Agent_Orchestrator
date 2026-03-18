from __future__ import annotations

import asyncio
import logging
import os
import random

logger = logging.getLogger(__name__)


async def cancel_order(order_id: str) -> dict[str, str | bool]:
    logger.info("Running cancel_order for order_id=%s", order_id)
    await asyncio.sleep(0.2)

    force_failure = os.getenv("FORCE_CANCEL_FAILURE", "").lower() in {"1", "true", "yes"}
    failed = force_failure or random.random() < 0.2
    if failed:
        logger.warning("cancel_order failed for order_id=%s", order_id)
        return {
            "ok": False,
            "order_id": order_id,
            "message": f"Cancellation failed for order #{order_id}.",
        }

    logger.info("cancel_order succeeded for order_id=%s", order_id)
    return {
        "ok": True,
        "order_id": order_id,
        "message": f"Order #{order_id} cancelled successfully.",
    }


async def send_email(email: str, message: str) -> dict[str, str | bool]:
    logger.info("Running send_email for email=%s", email)
    await asyncio.sleep(1)
    logger.info("send_email succeeded for email=%s", email)
    return {
        "ok": True,
        "email": email,
        "message": message,
    }
