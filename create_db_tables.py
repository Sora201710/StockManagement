"""Create the app's tables (everything in skills/SCHEMA.md except `stocks`, which already exists).

Usage (with the tunnel open: gcon, then gcdb in another shell):
    python create_db_tables.py           # create any missing tables; safe to run again
    python create_db_tables.py --reset   # DROP these tables (and their data) first, then recreate

`stocks` is never created, changed or dropped by this script.
"""

import sys

from query import get_connection

# In dependency order: a table only references tables above it.
TABLES = {
    # U.1
    "users": """
        CREATE TABLE IF NOT EXISTS users (
            username  VARCHAR(30)  PRIMARY KEY
                      CHECK (username ~ '^[A-Za-z0-9_]{3,30}$'),
            password  VARCHAR(128) NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_key ON users (lower(username));
    """,
    # U.2
    "friend_requests": """
        CREATE TABLE IF NOT EXISTS friend_requests (
            sender     VARCHAR(30) NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            receiver   VARCHAR(30) NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            status     VARCHAR(10) NOT NULL
                       CHECK (status IN ('requesting', 'accepted', 'rejected', 'removed')),
            timestamp  TIMESTAMP   NOT NULL DEFAULT now(),
            PRIMARY KEY (sender, receiver),
            CHECK (sender <> receiver)
        );
        CREATE INDEX IF NOT EXISTS friend_requests_receiver_idx ON friend_requests (receiver, status);
    """,
    # P.1
    "portfolios": """
        CREATE TABLE IF NOT EXISTS portfolios (
            portfolio_id  SERIAL        PRIMARY KEY,
            username      VARCHAR(30)   NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            name          VARCHAR(50)   NOT NULL CHECK (length(name) >= 1),
            cash          NUMERIC(14,2) NOT NULL DEFAULT 0 CHECK (cash >= 0),
            UNIQUE (username, name)
        );
    """,
    # P.5
    "holdings": """
        CREATE TABLE IF NOT EXISTS holdings (
            holding_id  SERIAL      PRIMARY KEY,
            name        VARCHAR(50),
            is_public   BOOLEAN     NOT NULL DEFAULT FALSE
        );
    """,
    # P.2
    "holding_access": """
        CREATE TABLE IF NOT EXISTS holding_access (
            username      VARCHAR(30) NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            holding_id    INTEGER     NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            portfolio_id  INTEGER     REFERENCES portfolios (portfolio_id) ON DELETE CASCADE,
            character     VARCHAR(6)  NOT NULL CHECK (character IN ('holder', 'owner', 'viewer')),
            PRIMARY KEY (username, holding_id),
            CHECK ((character = 'holder') = (portfolio_id IS NOT NULL))
        );
        CREATE INDEX IF NOT EXISTS holding_access_holding_idx ON holding_access (holding_id);
    """,
    # P.3
    "holding_stocks": """
        CREATE TABLE IF NOT EXISTS holding_stocks (
            holding_id  INTEGER    NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            symbol      VARCHAR(5) NOT NULL,
            shares      INTEGER    NOT NULL CHECK (shares > 0),
            PRIMARY KEY (holding_id, symbol)
        );
    """,
    # P.4
    "transactions": """
        CREATE TABLE IF NOT EXISTS transactions (
            transaction_id  SERIAL        PRIMARY KEY,
            holding_id      INTEGER       NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            symbol          VARCHAR(5),
            shares          INTEGER       CHECK (shares > 0),
            timestamp       TIMESTAMP     NOT NULL DEFAULT now(),
            type            VARCHAR(8)    NOT NULL
                            CHECK (type IN ('buy', 'sell', 'deposit', 'withdraw', 'transfer')),
            amount          NUMERIC(14,2) NOT NULL,
            CHECK ((type IN ('buy', 'sell')) = (symbol IS NOT NULL AND shares IS NOT NULL))
        );
        CREATE INDEX IF NOT EXISTS transactions_holding_idx ON transactions (holding_id, timestamp);
    """,
    "reviews": """
        CREATE TABLE IF NOT EXISTS reviews (
            review_id   SERIAL        PRIMARY KEY,
            author      VARCHAR(30)   NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            holding_id  INTEGER       NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            content     VARCHAR(4000) NOT NULL CHECK (length(content) >= 1),
            created_at  TIMESTAMP     NOT NULL DEFAULT now(),
            updated_at  TIMESTAMP,
            UNIQUE (author, holding_id)
        );
    """,
    "statistics_cache": """
        CREATE TABLE IF NOT EXISTS statistics_cache (
            holding_id   INTEGER   NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            start_date   DATE      NOT NULL,
            end_date     DATE      NOT NULL,
            statistics   JSONB     NOT NULL,
            computed_at  TIMESTAMP NOT NULL DEFAULT now(),
            PRIMARY KEY (holding_id, start_date, end_date),
            CHECK (start_date < end_date)
        );
    """,
}


def drop_tables(conn):
    for name in reversed(TABLES):
        conn.execute(f"DROP TABLE IF EXISTS {name} CASCADE")
        print(f"  dropped {name}")


def create_tables(conn):
    for name, ddl in TABLES.items():
        conn.execute(ddl)
        print(f"  ok      {name}")


def main():
    reset = "--reset" in sys.argv[1:]
    if reset:
        answer = input(f"This deletes ALL data in: {', '.join(TABLES)}. Type 'yes' to continue: ")
        if answer.strip().lower() != "yes":
            print("Cancelled.")
            return

    conn = get_connection()
    with conn.transaction():  # all or nothing
        if reset:
            print("Dropping tables:")
            drop_tables(conn)
        print("Creating tables:")
        create_tables(conn)
    print("Done.")


if __name__ == "__main__":
    main()
