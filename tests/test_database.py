from __future__ import annotations

import sqlite3

from db.database import DB_PATH, get_user_contact_for_order


def test_database_is_seeded_with_expected_users_and_orders() -> None:
    with sqlite3.connect(DB_PATH) as connection:
        users = connection.execute(
            "SELECT user_id, user_name, email_address FROM users ORDER BY user_id"
        ).fetchall()
        orders = connection.execute(
            "SELECT order_number, user_id, item FROM orders ORDER BY order_number"
        ).fetchall()

    assert users == [
        (1, "Asha Verma", "asha.verma@example.com"),
        (2, "Rohan Mehta", "rohan.mehta@example.com"),
    ]
    assert orders == [
        ("1", 1, "Wireless Mouse"),
        ("2", 1, "Mechanical Keyboard"),
        ("3", 2, "USB-C Hub"),
        ("9921", 2, "Noise Cancelling Headphones"),
    ]


def test_get_user_contact_for_order_returns_joined_user_data() -> None:
    user_contact = get_user_contact_for_order("9921")

    assert user_contact == {
        "user_id": 2,
        "user_name": "Rohan Mehta",
        "email_address": "rohan.mehta@example.com",
    }
