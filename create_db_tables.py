"""Create the app's tables and statistics views.

Usage:
    python create_db_tables.py           # create anything missing, then refresh the views
    python create_db_tables.py --reset   # drop the tables and views first, then recreate
"""

import sys

from query import _refresh_statistics_views, get_connection

# In dependency order: a table only references tables above it.
TABLES = {
    "users": [
        """CREATE TABLE users (
            username  VARCHAR(30)  PRIMARY KEY CHECK (username <> ''),
            password  VARCHAR(128) NOT NULL
        )""",
    ],
    "friend_requests": [
        """CREATE TABLE friend_requests (
            sender        VARCHAR(30) NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            receiver      VARCHAR(30) NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            status        VARCHAR(10) NOT NULL
                          CHECK (status = 'requesting' OR status = 'accepted'
                                 OR status = 'rejected' OR status = 'removed'),
            changed_date  DATE        NOT NULL,
            changed_time  TIME        NOT NULL,
            PRIMARY KEY (sender, receiver),
            CHECK (sender <> receiver)
        )""",
        "CREATE INDEX friend_requests_receiver_idx ON friend_requests (receiver, status)",
    ],
    "portfolios": [
        """CREATE TABLE portfolios (
            portfolio_id  INT         PRIMARY KEY,
            username      VARCHAR(30) NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            name          VARCHAR(50) NOT NULL CHECK (name <> ''),
            cash          INT         NOT NULL DEFAULT 0 CHECK (cash >= 0),
            UNIQUE (username, name)
        )""",
    ],
    "holdings": [
        """CREATE TABLE holdings (
            holding_id  INT         PRIMARY KEY,
            name        VARCHAR(50),
            is_public   BOOLEAN     NOT NULL DEFAULT FALSE
        )""",
    ],
    "holding_access": [
        """CREATE TABLE holding_access (
            username      VARCHAR(30) NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            holding_id    INT         NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            portfolio_id  INT         REFERENCES portfolios (portfolio_id) ON DELETE CASCADE,
            character     VARCHAR(6)  NOT NULL
                          CHECK (character = 'holder' OR character = 'owner' OR character = 'viewer'),
            PRIMARY KEY (username, holding_id)
        )""",
        "CREATE INDEX holding_access_holding_idx ON holding_access (holding_id)",
    ],
    "holding_stocks": [
        """CREATE TABLE holding_stocks (
            holding_id  INT        NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            symbol      VARCHAR(5) NOT NULL,
            shares      INT        NOT NULL CHECK (shares > 0),
            PRIMARY KEY (holding_id, symbol)
        )""",
    ],
    "transactions": [
        """CREATE TABLE transactions (
            transaction_id  INT         PRIMARY KEY,
            holding_id      INT         NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            symbol          VARCHAR(5),
            shares          INT         CHECK (shares > 0),
            made_date       DATE        NOT NULL,
            made_time       TIME        NOT NULL,
            type            VARCHAR(8)  NOT NULL
                            CHECK (type = 'buy' OR type = 'sell' OR type = 'deposit'
                                   OR type = 'withdraw' OR type = 'transfer'),
            amount          INT         NOT NULL
        )""",
        "CREATE INDEX transactions_holding_idx ON transactions (holding_id, made_date, made_time)",
    ],
    "reviews": [
        """CREATE TABLE reviews (
            review_id     INT           PRIMARY KEY,
            author        VARCHAR(30)   NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            holding_id    INT           NOT NULL REFERENCES holdings (holding_id) ON DELETE CASCADE,
            content       VARCHAR(4000) NOT NULL CHECK (content <> ''),
            created_date  DATE          NOT NULL,
            created_time  TIME          NOT NULL,
            updated_date  DATE,
            updated_time  TIME,
            UNIQUE (author, holding_id)
        )""",
    ],
}

# Statistics cache, in dependency order.
MATERIALIZED_VIEWS = {
    # Each stock's daily return: close / previous close - 1.
    "stock_daily_returns": [
        """CREATE MATERIALIZED VIEW stock_daily_returns AS
        SELECT s.symbol, s.timestamp, s.close * 1.0 AS close, p.timestamp AS prev_timestamp,
               s.close * 1.0 / p.close - 1 AS r
        FROM stocks s, stocks p
        WHERE s.close > 0
          AND p.symbol = s.symbol
          AND p.timestamp = (SELECT MAX(x.timestamp) FROM stocks x
                             WHERE x.symbol = s.symbol AND x.timestamp < s.timestamp
                               AND x.close > 0)""",
        "CREATE UNIQUE INDEX stock_daily_returns_idx ON stock_daily_returns (symbol, timestamp)",
        "CREATE INDEX stock_daily_returns_day_idx ON stock_daily_returns (timestamp)",
    ],
    # The market's daily return: the average return of every stock that day.
    "market_daily_returns": [
        """CREATE MATERIALIZED VIEW market_daily_returns AS
        SELECT timestamp, AVG(r) AS m
        FROM stock_daily_returns
        GROUP BY timestamp""",
        "CREATE UNIQUE INDEX market_daily_returns_idx ON market_daily_returns (timestamp)",
    ],
}

EXISTING_TABLES = "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"

EXISTING_VIEWS = "SELECT matviewname FROM pg_matviews WHERE schemaname = 'public'"

# Dropped on --reset.
OLD_VIEWS = ["stock_statistics_sums"]


def existing_tables(conn):
    return {r["table_name"] for r in conn.execute(EXISTING_TABLES)}


def existing_views(conn):
    return {r["matviewname"] for r in conn.execute(EXISTING_VIEWS)}


def drop_tables(conn):
    views = existing_views(conn)
    for name in OLD_VIEWS + list(reversed(MATERIALIZED_VIEWS)):  # views that use others go first
        if name in views:
            conn.execute(f"DROP MATERIALIZED VIEW {name}")
            print(f"  dropped {name}")
    existing = existing_tables(conn)
    for name in reversed(TABLES):  # tables that reference others go first
        if name in existing:
            conn.execute(f"DROP TABLE {name}")
            print(f"  dropped {name}")


def create_tables(conn):
    existing = existing_tables(conn)
    for name, statements in TABLES.items():
        if name in existing:
            print(f"  exists  {name}")
            continue
        for statement in statements:
            conn.execute(statement)
        print(f"  created {name}")
    views = existing_views(conn)
    for name, statements in MATERIALIZED_VIEWS.items():
        if name in views:
            print(f"  exists  {name}")
            continue
        for statement in statements:
            conn.execute(statement)
        print(f"  created {name} (materialized view)")
    print("Refreshing the statistics cache...")
    _refresh_statistics_views(conn)


def main():
    reset = "--reset" in sys.argv[1:]
    if reset:
        answer = input(f"This deletes ALL data in: {', '.join(TABLES)} (and the statistics views). "
                       "Type 'yes' to continue: ")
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
