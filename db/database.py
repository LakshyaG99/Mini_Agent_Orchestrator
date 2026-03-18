from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import TypedDict

from exception.exception_codes import ExceptionCode
from exception.orch_exception import OrchException


logger = logging.getLogger(__name__)

DB_DIR = Path(__file__).resolve().parent
DB_PATH = DB_DIR / "orchestrator.db"
SCHEMA_PATH = DB_DIR / "schema.sql"


class UserContact(TypedDict):
    user_id: int
    user_name: str
    email_address: str


SEED_USERS = [
    (1, "Asha Verma", "asha.verma@example.com"),
    (2, "Rohan Mehta", "rohan.mehta@example.com"),
]

SEED_ORDERS = [
    ("1", 1, "Wireless Mouse"),
    ("2", 1, "Mechanical Keyboard"),
    ("3", 2, "USB-C Hub"),
    ("9921", 2, "Noise Cancelling Headphones"),
]


def get_connection() -> sqlite3.Connection:
    try:
        connection = sqlite3.connect(DB_PATH)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON;")
        return connection
    except sqlite3.Error as exc:
        raise OrchException.from_exception(
            ExceptionCode.DATABASE_ERROR,
            f"Failed to connect to database at {DB_PATH}.",
            exc,
        ) from exc


def initialize_database() -> Path:
    try:
        logger.info("Initializing database at %s", DB_PATH)
        DB_DIR.mkdir(parents=True, exist_ok=True)
        schema = SCHEMA_PATH.read_text(encoding="utf-8")

        with get_connection() as connection:
            connection.executescript(schema)
            connection.execute("DELETE FROM orders")
            connection.execute("DELETE FROM users")
            connection.executemany(
                "INSERT INTO users (user_id, user_name, email_address) VALUES (?, ?, ?)",
                SEED_USERS,
            )
            connection.executemany(
                "INSERT INTO orders (order_number, user_id, item) VALUES (?, ?, ?)",
                SEED_ORDERS,
            )

        logger.info("Database initialized with %s users and %s orders", len(SEED_USERS), len(SEED_ORDERS))
        return DB_PATH
    except OrchException:
        raise
    except Exception as exc:
        raise OrchException.from_exception(
            ExceptionCode.DATABASE_INITIALIZATION_ERROR,
            "Failed to initialize and seed the database.",
            exc,
        ) from exc


def get_user_contact_for_order(order_number: str) -> UserContact | None:
    query = """
        SELECT users.user_id, users.user_name, users.email_address
        FROM orders
        INNER JOIN users ON users.user_id = orders.user_id
        WHERE orders.order_number = ?
    """

    try:
        logger.info("Looking up user contact for order_number=%s", order_number)
        with get_connection() as connection:
            row = connection.execute(query, (order_number,)).fetchone()
    except OrchException:
        raise
    except Exception as exc:
        raise OrchException.from_exception(
            ExceptionCode.ORDER_LOOKUP_ERROR,
            f"Failed to fetch user contact for order #{order_number}.",
            exc,
        ) from exc

    if row is None:
        logger.warning("No user contact found for order_number=%s", order_number)
        return None

    logger.info("Resolved order_number=%s to user_id=%s", order_number, row["user_id"])
    return UserContact(
        user_id=row["user_id"],
        user_name=row["user_name"],
        email_address=row["email_address"],
    )
