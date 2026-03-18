PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    user_name TEXT NOT NULL,
    email_address TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS orders (
    order_number TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    item TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);
