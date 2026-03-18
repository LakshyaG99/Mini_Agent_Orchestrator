from __future__ import annotations

from db.database import initialize_database


if __name__ == "__main__":
    path = initialize_database()
    print(f"Database initialized at {path}")
