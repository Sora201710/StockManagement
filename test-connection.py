"""Database connection and schema tests.

Run with the tunnel open (gcon, then gcdb in another shell):
    python test-connection.py                         # every test; add -v for one line per test
    python test-connection.py TestFriendQueries ...   # only the named test classes

Every test that writes data does it inside a transaction that is rolled back,
so running the tests never changes what is stored in the database.
"""

import unittest
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

import query

DB_CONFIG = {
    "host": "localhost",
    "port": 5433,
    "dbname": "postgres",
    "user": "postgres",
    "password": "postgres",
    "connect_timeout": 5,
}

# Expected columns of each table created by create_db_tables.py (see skills/SCHEMA.md).
EXPECTED_COLUMNS = {
    "users": ["username", "password"],
    "friend_requests": ["sender", "receiver", "status", "changed_date", "changed_time"],
    "portfolios": ["portfolio_id", "username", "name", "cash"],
    "holdings": ["holding_id", "name", "is_public"],
    "holding_access": ["username", "holding_id", "portfolio_id", "character"],
    "holding_stocks": ["holding_id", "symbol", "shares"],
    "transactions": ["transaction_id", "holding_id", "symbol", "shares", "made_date", "made_time",
                     "type", "amount"],
    "reviews": ["review_id", "author", "holding_id", "content", "created_date", "created_time",
                "updated_date", "updated_time"],
}

EXPECTED_PRIMARY_KEYS = {
    "users": ["username"],
    "friend_requests": ["sender", "receiver"],
    "portfolios": ["portfolio_id"],
    "holdings": ["holding_id"],
    "holding_access": ["username", "holding_id"],
    "holding_stocks": ["holding_id", "symbol"],
    "transactions": ["transaction_id"],
    "reviews": ["review_id"],
}

# The statistics cache: materialized views and their columns.
EXPECTED_MATERIALIZED_VIEWS = {
    "stock_daily_returns": ["symbol", "timestamp", "close", "prev_timestamp", "r"],
    "market_daily_returns": ["timestamp", "m"],
}

# A date and time for rows the tests insert directly.
DAY, TIME = date(2026, 1, 2), time(12, 0)


def insert_review(conn, author, holding_id, content):
    """Insert a review directly (bypassing query.save_review's access check)."""
    conn.execute(
        "INSERT INTO reviews (review_id, author, holding_id, content, created_date, created_time)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (query._next_id(conn, query.MAX_REVIEW_ID), author, holding_id, content, DAY, TIME),
    )


NOT_CONNECTED = "Database not connected"
_connection_problem = ...  # not checked yet


def connection_problem():
    """None if the database can be reached, otherwise why not. Checked once per run."""
    global _connection_problem
    if _connection_problem is ...:
        try:
            psycopg.connect(**DB_CONFIG).close()
            _connection_problem = None
        except psycopg.OperationalError as e:
            _connection_problem = str(e).strip().splitlines()[0]
    return _connection_problem


def fail_if_not_connected(test):
    """Every database test fails (not skips) when the database can't be reached."""
    if connection_problem():
        test.fail(NOT_CONNECTED)


class DatabaseTestCase(unittest.TestCase):
    """Opens one connection for the whole test class."""

    conn = None

    @classmethod
    def setUpClass(cls):
        if not connection_problem():
            cls.conn = psycopg.connect(**DB_CONFIG, autocommit=True, row_factory=dict_row)

    @classmethod
    def tearDownClass(cls):
        if cls.conn is not None:
            cls.conn.close()

    def setUp(self):
        fail_if_not_connected(self)

    def rollback_only(self):
        """Transaction that is always rolled back: use for tests that write data."""
        return self.conn.transaction(force_rollback=True)

    def assertRejected(self, sql, params=()):
        """The statement must fail with an integrity error (constraint violation)."""
        with self.assertRaises(psycopg.errors.IntegrityError):
            with self.conn.transaction():  # savepoint, so the outer transaction survives the error
                self.conn.execute(sql, params)


class TestConnection(DatabaseTestCase):
    def test_can_query(self):
        self.assertEqual(self.conn.execute("SELECT 1 AS one").fetchone()["one"], 1)


class TestStocksTable(DatabaseTestCase):
    def test_stocks_has_rows(self):
        rows = self.conn.execute("SELECT * FROM stocks LIMIT 10").fetchall()
        self.assertEqual(len(rows), 10)

    def test_stocks_columns(self):
        row = self.conn.execute("SELECT * FROM stocks LIMIT 1").fetchone()
        self.assertEqual(
            set(row), {"symbol", "timestamp", "open", "high", "low", "close", "volume"}
        )


class TestAppTables(DatabaseTestCase):
    """The tables from create_db_tables.py exist, have the right shape, and enforce their rules."""

    def columns_of(self, table):
        rows = self.conn.execute(
            """SELECT column_name FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = %s
               ORDER BY ordinal_position""",
            (table,),
        ).fetchall()
        return [r["column_name"] for r in rows]

    def primary_key_of(self, table):
        rows = self.conn.execute(
            """SELECT k.column_name
               FROM information_schema.table_constraints c
               JOIN information_schema.key_column_usage k
                 ON k.constraint_name = c.constraint_name AND k.table_schema = c.table_schema
                AND k.table_name = c.table_name
               WHERE c.table_schema = 'public' AND c.table_name = %s
                 AND c.constraint_type = 'PRIMARY KEY'
               ORDER BY k.ordinal_position""",
            (table,),
        ).fetchall()
        return [r["column_name"] for r in rows]

    # -- structure ------------------------------------------------------------

    def test_tables_exist(self):
        rows = self.conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchall()
        existing = {r["table_name"] for r in rows}
        missing = set(EXPECTED_COLUMNS) - existing
        self.assertFalse(missing, f"Missing tables (run create_db_tables.py): {sorted(missing)}")

    def test_columns(self):
        for table, expected in EXPECTED_COLUMNS.items():
            with self.subTest(table=table):
                self.assertEqual(self.columns_of(table), expected)

    def test_primary_keys(self):
        for table, expected in EXPECTED_PRIMARY_KEYS.items():
            with self.subTest(table=table):
                self.assertEqual(self.primary_key_of(table), expected)

    def test_materialized_views(self):
        rows = self.conn.execute(
            "SELECT matviewname, ispopulated FROM pg_matviews WHERE schemaname = 'public'"
        ).fetchall()
        existing = {r["matviewname"]: r["ispopulated"] for r in rows}
        for view, columns in EXPECTED_MATERIALIZED_VIEWS.items():
            with self.subTest(view=view):
                self.assertIn(view, existing, "Missing materialized view (run create_db_tables.py)")
                self.assertTrue(existing[view])
                row = self.conn.execute(f"SELECT * FROM {view} LIMIT 1").fetchone()
                self.assertIsNotNone(row, "Empty statistics cache (run create_db_tables.py)")
                self.assertEqual(list(row), columns)

    def test_tables_are_selectable(self):
        for table in EXPECTED_COLUMNS:
            with self.subTest(table=table):
                self.conn.execute(f"SELECT * FROM {table} LIMIT 1").fetchall()

    # -- behaviour (all rolled back) --------------------------------------------

    def new_id(self, statement):
        return query._next_id(self.conn, statement)

    def create_user_with_portfolio(self, username="zz_test_user"):
        """Insert a user, a portfolio and its holding. Returns (portfolio_id, holding_id)."""
        self.conn.execute("INSERT INTO users VALUES (%s, 'hash')", (username,))
        pid = self.new_id(query.MAX_PORTFOLIO_ID)
        self.conn.execute("INSERT INTO portfolios (portfolio_id, username, name, cash) VALUES (%s, %s, 'Main', 10000)",
                          (pid, username))
        hid = self.insert_holding()
        self.conn.execute("INSERT INTO holding_access VALUES (%s, %s, %s, 'holder')", (username, hid, pid))
        return pid, hid

    def insert_holding(self, name=None):
        hid = self.new_id(query.MAX_HOLDING_ID)
        self.conn.execute("INSERT INTO holdings (holding_id, name) VALUES (%s, %s)", (hid, name))
        return hid

    def insert_transaction(self, hid, kind, amount, symbol=None, shares=None):
        self.conn.execute(
            "INSERT INTO transactions VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (self.new_id(query.MAX_TRANSACTION_ID), hid, symbol, shares, DAY, TIME, kind, amount),
        )

    def insert_review(self, author, hid, content):
        insert_review(self.conn, author, hid, content)

    def request(self, sender, receiver, status):
        """INSERT statement and parameters for one friend request."""
        return ("INSERT INTO friend_requests VALUES (%s, %s, %s, %s, %s)",
                (sender, receiver, status, DAY, TIME))

    def test_full_insert_round_trip(self):
        with self.rollback_only():
            pid, hid = self.create_user_with_portfolio()
            self.conn.execute("INSERT INTO users VALUES ('zz_test_friend', 'hash')")
            self.conn.execute(*self.request("zz_test_user", "zz_test_friend", "requesting"))
            self.conn.execute("INSERT INTO holding_stocks VALUES (%s, 'AAPL', 10)", (hid,))
            self.insert_transaction(hid, "buy", -159540, "AAPL", 10)
            self.insert_transaction(hid, "deposit", 50000)
            self.insert_review("zz_test_friend", hid, "Nice list")
            count = self.conn.execute(
                "SELECT COUNT(*) AS n FROM transactions WHERE holding_id = %s", (hid,)
            ).fetchone()["n"]
            self.assertEqual(count, 2)

    def test_usernames_are_case_sensitive(self):
        with self.rollback_only():
            self.conn.execute("INSERT INTO users VALUES ('zz_test_user', 'hash')")
            self.conn.execute("INSERT INTO users VALUES ('ZZ_TEST_USER', 'hash')")  # a different user
            self.assertRejected("INSERT INTO users VALUES ('zz_test_user', 'hash')")
            self.assertRejected("INSERT INTO users VALUES ('', 'hash')")

    def test_friend_request_rules(self):
        with self.rollback_only():
            self.conn.execute("INSERT INTO users VALUES ('zz_test_a', 'h'), ('zz_test_b', 'h')")
            self.assertRejected(*self.request("zz_test_a", "zz_test_a", "requesting"))  # not yourself
            self.assertRejected(*self.request("zz_test_a", "zz_test_b", "maybe"))  # unknown status
            self.conn.execute(*self.request("zz_test_a", "zz_test_b", "requesting"))
            self.assertRejected(*self.request("zz_test_a", "zz_test_b", "requesting"))  # no duplicates

    def test_portfolio_rules(self):
        with self.rollback_only():
            pid, hid = self.create_user_with_portfolio()
            self.assertRejected("UPDATE portfolios SET cash = -1 WHERE portfolio_id = %s", (pid,))
            self.assertRejected(  # names unique per user
                "INSERT INTO portfolios (portfolio_id, username, name) VALUES (%s, 'zz_test_user', 'Main')",
                (pid + 1,),
            )
            self.assertRejected("INSERT INTO holding_stocks VALUES (%s, 'AAPL', 0)", (hid,))

    def test_holding_access_character_rules(self):
        with self.rollback_only():
            pid, _ = self.create_user_with_portfolio()
            hid = self.insert_holding("List")
            self.assertRejected(  # unknown character
                "INSERT INTO holding_access VALUES ('zz_test_user', %s, NULL, 'editor')", (hid,)
            )
            self.conn.execute("INSERT INTO holding_access VALUES ('zz_test_user', %s, NULL, 'owner')", (hid,))

    def test_transaction_rules(self):
        with self.rollback_only():
            _, hid = self.create_user_with_portfolio()
            row = "INSERT INTO transactions VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            tid = self.new_id(query.MAX_TRANSACTION_ID)
            self.assertRejected(row, (tid, hid, None, None, DAY, TIME, "gift", 1000))  # unknown type
            self.assertRejected(row, (tid, hid, "AAPL", 0, DAY, TIME, "buy", -1000))  # shares > 0

    def test_review_rules(self):
        with self.rollback_only():
            _, hid = self.create_user_with_portfolio()
            self.insert_review("zz_test_user", hid, "ok")
            with self.assertRaises(psycopg.errors.IntegrityError):  # one review per user per list
                with self.conn.transaction():
                    self.insert_review("zz_test_user", hid, "again")
            with self.assertRaises(psycopg.errors.StringDataRightTruncation):  # max 4000 characters
                with self.conn.transaction():
                    self.conn.execute(
                        "UPDATE reviews SET content = %s WHERE holding_id = %s", ("x" * 4001, hid)
                    )

    def test_deleting_a_holding_cascades(self):
        with self.rollback_only():
            _, hid = self.create_user_with_portfolio()
            self.conn.execute("INSERT INTO holding_stocks VALUES (%s, 'AAPL', 5)", (hid,))
            self.insert_review("zz_test_user", hid, "ok")
            self.conn.execute("DELETE FROM holdings WHERE holding_id = %s", (hid,))
            for table in ("holding_access", "holding_stocks", "reviews"):
                with self.subTest(table=table):
                    n = self.conn.execute(
                        f"SELECT COUNT(*) AS n FROM {table} WHERE holding_id = %s", (hid,)
                    ).fetchone()["n"]
                    self.assertEqual(n, 0)


class TestPasswordHashing(unittest.TestCase):
    """query.hash_password / verify_password (no database needed)."""

    def test_hash_is_not_the_password(self):
        stored = query.hash_password("secret123")
        self.assertNotIn("secret123", stored)
        self.assertTrue(stored.startswith("scrypt$"))

    def test_hash_fits_the_password_column(self):
        self.assertLessEqual(len(query.hash_password("x" * 200)), 128)  # users.password is VARCHAR(128)

    def test_same_password_gets_a_different_salt_each_time(self):
        a, b = query.hash_password("secret123"), query.hash_password("secret123")
        self.assertNotEqual(a, b)
        self.assertNotEqual(a.split("$")[4], b.split("$")[4])  # the salt part

    def test_verify_accepts_the_right_password(self):
        self.assertTrue(query.verify_password("secret123", query.hash_password("secret123")))

    def test_verify_rejects_a_wrong_password(self):
        stored = query.hash_password("secret123")
        self.assertFalse(query.verify_password("secret124", stored))
        self.assertFalse(query.verify_password("", stored))

    def test_verify_rejects_malformed_values(self):
        for bad in ("", "secret123", "md5$abc", "scrypt$1$2$3$zz$zz"):
            with self.subTest(stored=bad):
                self.assertFalse(query.verify_password("secret123", bad))


class QueryTestCase(unittest.TestCase):
    """Base for tests of query.py functions against the real database.

    Each test runs inside a transaction on query.py's own connection and is rolled back,
    so nothing a test creates (users, portfolios, trades, stock rows) is left behind.
    """

    conn = None

    @classmethod
    def setUpClass(cls):
        if not connection_problem():
            cls.conn = query.get_connection()

    def setUp(self):
        fail_if_not_connected(self)
        self.transaction = self.conn.transaction(force_rollback=True)
        self.transaction.__enter__()

    def tearDown(self):
        self.transaction.__exit__(None, None, None)


class TestAuthQueries(QueryTestCase):
    """query.register_user / authenticate against the real tables."""

    USER, PASSWORD = "zz_test_login", "correct-horse-1"

    def stored_password(self, username):
        row = self.conn.execute("SELECT password FROM users WHERE username = %s", (username,)).fetchone()
        return row and row["password"]

    def test_register_stores_a_salted_hash(self):
        self.assertEqual(query.register_user(self.USER, self.PASSWORD), {"username": self.USER})
        stored = self.stored_password(self.USER)
        self.assertIsNotNone(stored)
        self.assertNotEqual(stored, self.PASSWORD)
        self.assertNotIn(self.PASSWORD, stored)
        self.assertTrue(query.verify_password(self.PASSWORD, stored))

    def test_register_creates_default_portfolio(self):
        query.register_user(self.USER, self.PASSWORD)
        row = self.conn.execute(
            """SELECT p.name, p.cash, a.character
               FROM portfolios p JOIN holding_access a ON a.portfolio_id = p.portfolio_id
               WHERE p.username = %s""",
            (self.USER,),
        ).fetchall()
        self.assertEqual(len(row), 1)
        self.assertEqual((row[0]["name"], row[0]["cash"], row[0]["character"]), ("Main", 0, "holder"))

    def test_register_rejects_duplicate_username(self):
        query.register_user(self.USER, self.PASSWORD)
        with self.assertRaisesRegex(ValueError, "already exists"):
            query.register_user(self.USER, "another-password")
        # Usernames are case-sensitive: only the case differs, so this is a different user.
        self.assertEqual(query.register_user(self.USER.upper(), self.PASSWORD), {"username": self.USER.upper()})

    def test_register_rejects_invalid_username(self):
        for name in ("ab", "has space", "x" * 31, "semi;colon"):
            with self.subTest(username=name):
                with self.assertRaises(ValueError):
                    query.register_user(name, self.PASSWORD)

    def test_failed_register_leaves_nothing_behind(self):
        query.register_user(self.USER, self.PASSWORD)
        with self.assertRaises(ValueError):
            query.register_user(self.USER, "another-password")
        n = self.conn.execute(
            "SELECT COUNT(*) AS n FROM portfolios WHERE username = %s", (self.USER,)
        ).fetchone()["n"]
        self.assertEqual(n, 1)  # the duplicate attempt did not add a second portfolio

    def test_login_with_correct_password(self):
        query.register_user(self.USER, self.PASSWORD)
        self.assertEqual(query.authenticate(self.USER, self.PASSWORD), {"username": self.USER})

    def test_login_username_is_case_sensitive(self):
        query.register_user(self.USER, self.PASSWORD)
        self.assertIsNone(query.authenticate(self.USER.upper(), self.PASSWORD))

    def test_login_with_wrong_password(self):
        query.register_user(self.USER, self.PASSWORD)
        self.assertIsNone(query.authenticate(self.USER, "wrong-password"))
        self.assertIsNone(query.authenticate(self.USER, self.PASSWORD.upper()))

    def test_login_unknown_user(self):
        self.assertIsNone(query.authenticate("zz_nobody_here", self.PASSWORD))


class PortfolioTestCase(QueryTestCase):
    """Starts each test with a registered user who has an empty "Main" portfolio."""

    USER, OTHER = "zz_test_owner", "zz_test_other"

    def setUp(self):
        super().setUp()
        query.register_user(self.USER, "owner-pass-1")
        query.register_user(self.OTHER, "other-pass-1")
        self.pid = query.get_portfolios(self.USER)[0]["portfolio_id"]
        self.other_pid = query.get_portfolios(self.OTHER)[0]["portfolio_id"]

    def cash(self, pid=None):
        return query.get_portfolio(self.USER, pid or self.pid)["cash"]

    def fund(self, amount="10000"):
        query.deposit(self.USER, self.pid, Decimal(amount))


class TestPortfolioQueries(PortfolioTestCase):
    """S3 Portfolios and S4 Portfolio Detail."""

    def test_new_user_has_empty_main_portfolio(self):
        portfolios = query.get_portfolios(self.USER)
        self.assertEqual(len(portfolios), 1)
        p = portfolios[0]
        self.assertEqual((p["name"], p["cash"], p["holdings_value"], p["total_value"], p["stock_count"]),
                         ("Main", 0, 0, 0, 0))
        self.assertIsNone(p["prices_as_of"])
        self.assertEqual(query.get_holdings(self.USER, self.pid), [])

    def test_create_portfolio(self):
        pid = query.create_portfolio(self.USER, "Growth")
        names = [p["name"] for p in query.get_portfolios(self.USER)]
        self.assertEqual(names, ["Main", "Growth"])
        self.assertEqual(query.get_portfolio(self.USER, pid)["cash"], 0)

    def test_create_rejects_duplicate_or_bad_names(self):
        for name in ("Main", "main", "", " ", "x" * 51):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    query.create_portfolio(self.USER, name)

    def test_same_name_allowed_for_different_users(self):
        query.create_portfolio(self.USER, "Growth")
        query.create_portfolio(self.OTHER, "Growth")  # no error

    def test_rename_portfolio(self):
        query.rename_portfolio(self.USER, self.pid, "Savings")
        self.assertEqual(query.get_portfolio(self.USER, self.pid)["name"], "Savings")
        query.rename_portfolio(self.USER, self.pid, "SAVINGS")  # renaming to itself in a new case is fine

    def test_rename_to_taken_name_rejected(self):
        query.create_portfolio(self.USER, "Growth")
        with self.assertRaisesRegex(ValueError, "already have"):
            query.rename_portfolio(self.USER, self.pid, "growth")

    def test_cannot_delete_only_portfolio(self):
        with self.assertRaisesRegex(ValueError, "only portfolio"):
            query.delete_portfolio(self.USER, self.pid)

    def test_cannot_delete_portfolio_with_cash_or_stocks(self):
        query.create_portfolio(self.USER, "Growth")
        self.fund("100")
        with self.assertRaisesRegex(ValueError, "Sell all"):
            query.delete_portfolio(self.USER, self.pid)
        query.buy_stock(self.USER, self.pid, "AAPL", 1, Decimal("100"))  # cash now 0, 1 share held
        with self.assertRaisesRegex(ValueError, "Sell all"):
            query.delete_portfolio(self.USER, self.pid)

    def test_delete_empty_portfolio_removes_its_holding(self):
        pid = query.create_portfolio(self.USER, "Growth")
        holding = self.conn.execute(
            "SELECT holding_id FROM holding_access WHERE portfolio_id = %s", (pid,)
        ).fetchone()["holding_id"]
        query.delete_portfolio(self.USER, pid)
        self.assertIsNone(query.get_portfolio(self.USER, pid))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM holdings WHERE holding_id = %s", (holding,)).fetchone())

    def test_deposit_and_withdraw(self):
        query.deposit(self.USER, self.pid, Decimal("500.25"))
        query.withdraw(self.USER, self.pid, Decimal("100.25"))
        self.assertEqual(self.cash(), Decimal("400.00"))

    def test_withdraw_more_than_cash_rejected(self):
        self.fund("50")
        with self.assertRaisesRegex(ValueError, "Insufficient cash"):
            query.withdraw(self.USER, self.pid, Decimal("50.01"))
        self.assertEqual(self.cash(), Decimal("50.00"))

    def test_bad_amounts_rejected(self):
        for amount in ("0", "-5", "1.234"):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    query.deposit(self.USER, self.pid, Decimal(amount))

    def test_transfer_between_own_portfolios(self):
        self.fund("300")
        pid2 = query.create_portfolio(self.USER, "Growth")
        query.transfer(self.USER, self.pid, pid2, Decimal("120"))
        self.assertEqual((self.cash(), self.cash(pid2)), (Decimal("180.00"), Decimal("120.00")))

    def test_transfer_rules(self):
        self.fund("100")
        pid2 = query.create_portfolio(self.USER, "Growth")
        with self.assertRaisesRegex(ValueError, "Insufficient"):
            query.transfer(self.USER, self.pid, pid2, Decimal("100.01"))
        with self.assertRaisesRegex(ValueError, "differ"):
            query.transfer(self.USER, self.pid, self.pid, Decimal("1"))
        with self.assertRaisesRegex(ValueError, "not found"):  # someone else's portfolio
            query.transfer(self.USER, self.pid, self.other_pid, Decimal("1"))
        self.assertEqual(self.cash(), Decimal("100.00"))

    def test_other_users_portfolio_is_private(self):
        self.assertIsNone(query.get_portfolio(self.USER, self.other_pid))
        self.assertNotIn(self.other_pid, [p["portfolio_id"] for p in query.get_portfolios(self.USER)])
        for action in (
            lambda: query.get_holdings(self.USER, self.other_pid),
            lambda: query.deposit(self.USER, self.other_pid, Decimal("1")),
            lambda: query.rename_portfolio(self.USER, self.other_pid, "Mine"),
            lambda: query.get_transactions(self.USER, self.other_pid),
        ):
            with self.assertRaisesRegex(ValueError, "not found"):
                action()

    def test_holdings_valued_at_latest_close(self):
        self.fund()
        query.buy_stock(self.USER, self.pid, "AAPL", 3, Decimal("100"))
        latest = query.get_latest_price("AAPL")
        [h] = query.get_holdings(self.USER, self.pid)
        expected = Decimal(f"{latest['close']:.2f}")
        self.assertEqual((h["symbol"], h["shares"], h["last_close"], h["close_date"]),
                         ("AAPL", 3, expected, latest["date"]))
        self.assertEqual(h["market_value"], expected * 3)
        p = query.get_portfolio(self.USER, self.pid)
        self.assertEqual(p["holdings_value"], expected * 3)
        self.assertEqual(p["total_value"], p["cash"] + expected * 3)


    def test_home_summary(self):
        self.fund("1000")
        query.create_portfolio(self.USER, "Growth")
        self.conn.execute(
            "INSERT INTO friend_requests VALUES (%s, %s, 'requesting', %s, %s)",
            (self.OTHER, self.USER, DAY, TIME),
        )
        s = query.get_home_summary(self.USER)
        self.assertEqual(s, {"net_worth": Decimal("1000.00"), "portfolio_count": 2,
                             "stock_list_count": 0, "pending_requests": 1})


class TestTradingQueries(PortfolioTestCase):
    """S5 Transactions: buy, sell and transaction history."""

    def setUp(self):
        super().setUp()
        self.fund("10000")

    def test_buy_updates_cash_and_holdings(self):
        query.buy_stock(self.USER, self.pid, "AAPL", 10, Decimal("150.50"))
        self.assertEqual(self.cash(), Decimal("8495.00"))
        self.assertEqual(query.get_shares_held(self.USER, self.pid, "AAPL"), 10)

    def test_buying_more_adds_to_the_holding(self):
        query.buy_stock(self.USER, self.pid, "AAPL", 10, Decimal("100"))
        query.buy_stock(self.USER, self.pid, "AAPL", 5, Decimal("100"))
        self.assertEqual(query.get_shares_held(self.USER, self.pid, "AAPL"), 15)
        self.assertEqual(len(query.get_holdings(self.USER, self.pid)), 1)

    def test_buy_with_insufficient_cash_changes_nothing(self):
        with self.assertRaisesRegex(ValueError, "Insufficient cash: need"):
            query.buy_stock(self.USER, self.pid, "AAPL", 1000, Decimal("100"))
        self.assertEqual(self.cash(), Decimal("10000.00"))
        self.assertEqual(query.get_holdings(self.USER, self.pid), [])

    def test_buy_unknown_symbol_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown stock"):
            query.buy_stock(self.USER, self.pid, "ZZZZZ", 1, Decimal("10"))

    def test_bad_shares_or_price_rejected(self):
        for shares, price in ((0, "10"), (-1, "10"), (1.5, "10"), (1, "0"), (1, "-3"), (1, "1.001")):
            with self.subTest(shares=shares, price=price):
                with self.assertRaises(ValueError):
                    query.buy_stock(self.USER, self.pid, "AAPL", shares, Decimal(price))

    def test_sell_part_of_a_holding(self):
        query.buy_stock(self.USER, self.pid, "MSFT", 20, Decimal("80"))
        query.sell_stock(self.USER, self.pid, "MSFT", 5, Decimal("90"))
        self.assertEqual(query.get_shares_held(self.USER, self.pid, "MSFT"), 15)
        self.assertEqual(self.cash(), Decimal("10000") - 20 * 80 + 5 * 90)

    def test_selling_everything_removes_the_holding(self):
        query.buy_stock(self.USER, self.pid, "MSFT", 20, Decimal("80"))
        query.sell_stock(self.USER, self.pid, "MSFT", 20, Decimal("80"))
        self.assertEqual(query.get_holdings(self.USER, self.pid), [])
        self.assertEqual(self.cash(), Decimal("10000.00"))

    def test_cannot_sell_more_than_held(self):
        query.buy_stock(self.USER, self.pid, "MSFT", 2, Decimal("80"))
        with self.assertRaisesRegex(ValueError, "only hold 2"):
            query.sell_stock(self.USER, self.pid, "MSFT", 3, Decimal("80"))
        with self.assertRaisesRegex(ValueError, "only hold 0"):
            query.sell_stock(self.USER, self.pid, "AAPL", 1, Decimal("80"))

    def test_transaction_history(self):
        pid2 = query.create_portfolio(self.USER, "Growth")
        query.buy_stock(self.USER, self.pid, "AAPL", 10, Decimal("150"))
        query.sell_stock(self.USER, self.pid, "AAPL", 4, Decimal("160"))
        query.withdraw(self.USER, self.pid, Decimal("40"))
        query.transfer(self.USER, self.pid, pid2, Decimal("1000"))

        history = query.get_transactions(self.USER, self.pid)
        summary = [(t["type"], t["symbol"], t["shares"], t["price"], t["amount"]) for t in history]
        self.assertEqual(summary, [  # newest first
            ("TRANSFER", None, None, None, Decimal("-1000.00")),
            ("WITHDRAW", None, None, None, Decimal("-40.00")),
            ("SELL", "AAPL", 4, Decimal("160.00"), Decimal("640.00")),
            ("BUY", "AAPL", 10, Decimal("150.00"), Decimal("-1500.00")),
            ("DEPOSIT", None, None, None, Decimal("10000.00")),
        ])
        # cash_after is the running balance; the newest row equals the cash now
        self.assertEqual([t["cash_after"] for t in history],
                         [Decimal(x) for x in ("8100.00", "9100.00", "9140.00", "8500.00", "10000.00")])
        self.assertEqual(history[0]["cash_after"], self.cash())
        [incoming] = query.get_transactions(self.USER, pid2)
        self.assertEqual((incoming["type"], incoming["amount"]), ("TRANSFER", Decimal("1000.00")))


def returns_from_stocks(conn, start, end):
    """{symbol: {day: daily return}} for every stock, from the `stocks` table, for the days in
    [start, end] whose previous close is also in [start, end]."""
    rows = conn.execute(
        "SELECT symbol, timestamp, close FROM stocks"
        " WHERE timestamp >= %s AND timestamp <= %s AND close > 0 ORDER BY symbol, timestamp",
        (start, end),
    ).fetchall()
    returns = {}
    for prev, row in zip(rows, rows[1:]):
        returns.setdefault(row["symbol"], {})
        if prev["symbol"] == row["symbol"]:
            returns[row["symbol"]][row["timestamp"]] = row["close"] / prev["close"] - 1
    return returns


class TestStatisticsQueries(PortfolioTestCase):
    """S7 Statistics: computed in the database and cached in the app."""

    START, END = date(2017, 2, 7), date(2018, 2, 7)

    def setUp(self):
        super().setUp()
        self.fund("100000")
        query.buy_stock(self.USER, self.pid, "AAPL", 10, Decimal("100"))
        query.buy_stock(self.USER, self.pid, "MSFT", 20, Decimal("100"))

    def stats(self, **kwargs):
        return query.get_statistics(self.USER, "portfolio", self.pid, self.START, self.END, **kwargs)

    def daily_returns(self, symbol):
        rows = query.get_stock_history(symbol, self.START, self.END)
        return {b["date"]: b["close"] / a["close"] - 1 for a, b in zip(rows, rows[1:])}

    def test_per_stock_values_match_the_price_history(self):
        s = self.stats()
        self.assertEqual(s["symbols"], ["AAPL", "MSFT"])
        for row in s["stocks"]:
            with self.subTest(symbol=row["symbol"]):
                closes = [r["close"] for r in query.get_stock_history(row["symbol"], self.START, self.END)]
                mean = sum(closes) / len(closes)
                std = (sum((c - mean) ** 2 for c in closes) / (len(closes) - 1)) ** 0.5
                self.assertEqual(row["observations"], len(closes))
                self.assertAlmostEqual(row["mean_close"], mean, places=3)
                self.assertAlmostEqual(row["cov"], std / mean, places=6)
                self.assertTrue(0 < row["beta"] < 3, row["beta"])

    def test_matrix(self):
        s = self.stats()
        corr, cov = s["correlation"], s["covariance"]
        self.assertAlmostEqual(corr[("AAPL", "AAPL")], 1.0, places=9)
        self.assertAlmostEqual(corr[("AAPL", "MSFT")], corr[("MSFT", "AAPL")], places=12)
        self.assertTrue(-1 <= corr[("AAPL", "MSFT")] <= 1)
        r = list(self.daily_returns("AAPL").values())
        mean = sum(r) / len(r)
        variance = sum((x - mean) ** 2 for x in r) / (len(r) - 1)
        self.assertAlmostEqual(cov[("AAPL", "AAPL")], variance, places=6)

    def test_reads_come_from_the_materialized_views(self):
        printed = []
        original = query._PrintingCursor.execute

        def spy(cursor, sql, params=None, **kwargs):
            printed.append(str(sql))
            return original(cursor, sql, params, **kwargs)

        query._PrintingCursor.execute = spy
        try:
            self.stats()
        finally:
            query._PrintingCursor.execute = original
        reads = [query.CLOSE_STATS, query.MARKET_STATS, query.PAIR_STATS]
        self.assertEqual([q for q in printed if q in reads], reads)
        for q in reads:
            self.assertIn("stock_daily_returns", q)
            self.assertNotRegex(q, r"FROM stocks\b")  # never recomputed from the stocks table
        self.assertIn("market_daily_returns", query.MARKET_STATS)

    def test_same_numbers_as_the_stocks_table(self):
        # The statistics worked out again here, straight from `stocks`: returns from consecutive
        # closes, the market return as the average of every stock's return that day, and Beta and
        # the covariance from the sum formulas.
        for start, end in [(self.START, self.END), (date(2016, 5, 3), date(2016, 5, 4))]:
            with self.subTest(start=start):
                returns = returns_from_stocks(self.conn, start, end)
                market = {}
                for by_day in returns.values():
                    for day, r in by_day.items():
                        market.setdefault(day, []).append(r)
                market = {day: sum(rs) / len(rs) for day, rs in market.items()}
                s = self.stats_between(start, end)
                for row in s["stocks"]:
                    pairs = [(market[d], r) for d, r in returns[row["symbol"]].items() if d in market]
                    n = len(pairs)
                    sm, sr = sum(m for m, _ in pairs), sum(r for _, r in pairs)
                    smm, srm = sum(m * m for m, _ in pairs), sum(m * r for m, r in pairs)
                    expected = (n * srm - sr * sm) / (n * smm - sm * sm) if n >= 2 else None
                    if expected is None:
                        self.assertIsNone(row["beta"])
                    else:
                        self.assertAlmostEqual(row["beta"], expected, delta=1e-6 * max(1, abs(expected)))
                a, b = returns["AAPL"], returns["MSFT"]
                days = [d for d in a if d in b]
                if len(days) >= 2:
                    ma, mb = sum(a[d] for d in days) / len(days), sum(b[d] for d in days) / len(days)
                    cov = sum((a[d] - ma) * (b[d] - mb) for d in days) / (len(days) - 1)
                    self.assertAlmostEqual(s["covariance"][("AAPL", "MSFT")], cov, delta=1e-9)
                else:
                    self.assertIsNone(s["covariance"].get(("AAPL", "MSFT")))

    def stats_between(self, start, end):
        return query.get_statistics(self.USER, "portfolio", self.pid, start, end)

    def test_trading_shows_at_once(self):
        # The views cache prices only; shares come from holding_stocks, so no refresh is needed.
        self.stats()
        query.sell_stock(self.USER, self.pid, "MSFT", 20, Decimal("100"))
        query.buy_stock(self.USER, self.pid, "AAPL", 5, Decimal("100"))
        s = self.stats()
        self.assertEqual(s["symbols"], ["AAPL"])
        self.assertEqual(s["stocks"][0]["shares"], 15)

    def test_new_stock_data_refreshes_the_views(self):
        query.add_stock_data("ZZTST", date(2017, 6, 1), 10, 11, 9, 10, 100)
        query.add_stock_data("ZZTST", date(2017, 6, 2), 10, 13, 9, 12, 100)
        conn = query.get_connection()
        rows = conn.execute(
            "SELECT timestamp, r FROM stock_daily_returns WHERE symbol = 'ZZTST' ORDER BY timestamp"
        ).fetchall()
        # The first day has no previous close, so only the second day is in the view.
        self.assertEqual([r["timestamp"] for r in rows], [date(2017, 6, 2)])
        self.assertAlmostEqual(rows[0]["r"], 0.2, places=5)

    def test_refresh_statistics_views(self):
        query.refresh_statistics_views()
        self.assertEqual(self.stats()["symbols"], ["AAPL", "MSFT"])

    def test_empty_portfolio_has_no_stocks(self):
        pid2 = query.create_portfolio(self.USER, "Empty")
        s = query.get_statistics(self.USER, "portfolio", pid2, self.START, self.END)
        self.assertEqual((s["symbols"], s["stocks"], s["correlation"]), ([], [], {}))

    def test_interval_rules(self):
        with self.assertRaisesRegex(ValueError, "Not enough data"):
            query.get_statistics(self.USER, "portfolio", self.pid, date(2019, 1, 1), date(2019, 3, 1))
        with self.assertRaisesRegex(ValueError, "before"):
            query.get_statistics(self.USER, "portfolio", self.pid, self.END, self.START)

    def test_other_users_portfolio_rejected(self):
        with self.assertRaisesRegex(ValueError, "not found"):
            query.get_statistics(self.USER, "portfolio", self.other_pid, self.START, self.END)


class TestStockQueries(QueryTestCase):
    """S8 Stock Detail (and S6): prices, history, predictions and adding daily data."""

    def last_day(self, symbol):
        """The symbol's own newest date (other symbols may have newer rows added in the app)."""
        return self.conn.execute("SELECT MAX(timestamp) AS d FROM stocks WHERE symbol = %s",
                                 (symbol,)).fetchone()["d"]

    def test_latest_price(self):
        latest = query.get_latest_price("AAPL")
        self.assertEqual(latest["date"], self.last_day("AAPL"))
        self.assertGreater(latest["close"], 0)
        self.assertIsNotNone(latest["prev_close"])
        self.assertIsNone(query.get_latest_price("ZZZZZ"))

    def test_history_is_ordered_and_in_range(self):
        start, end = date(2018, 1, 2), date(2018, 1, 31)
        rows = query.get_stock_history("AAPL", start, end)
        dates = [r["date"] for r in rows]
        self.assertEqual(len(rows), 21)  # trading days in January 2018
        self.assertEqual(dates, sorted(dates))
        self.assertTrue(all(start <= d <= end for d in dates))
        self.assertEqual(set(rows[0]), {"date", "open", "high", "low", "close", "volume"})
        self.assertEqual(query.get_stock_history("AAPL", date(2019, 1, 1), date(2019, 2, 1)), [])

    def test_search(self):
        self.assertEqual([r["symbol"] for r in query.search_stocks("aap")], ["AAP", "AAPL"])
        self.assertEqual([r["symbol"] for r in query.search_stocks("BRK")], ["BRK.B"])
        self.assertEqual(query.search_stocks("A_"), [])  # _ is not a wildcard
        self.assertEqual(len(query.search_stocks("")), len(query.get_stock_symbols()))

    def test_prediction(self):
        last = self.last_day("AAPL")
        rows = query.predict_prices("AAPL", 21)
        self.assertEqual(len(rows), 21)
        self.assertGreater(rows[0]["date"], last)
        self.assertTrue(all(r["date"].weekday() < 5 for r in rows))  # trading days only
        self.assertTrue(all(r["predicted"] > 0 for r in rows))
        self.assertEqual(query.predict_prices("ZZZZZ", 5), [])

    def test_add_stock_data_and_overwrite(self):
        day = date(2018, 2, 8)
        self.assertFalse(query.stock_day_exists("ZZTST", day))
        query.add_stock_data("ZZTST", day, 10, 11, 9, 10.5, 1000)
        self.assertTrue(query.stock_day_exists("ZZTST", day))
        with self.assertRaisesRegex(ValueError, "already has data"):
            query.add_stock_data("ZZTST", day, 1, 1, 1, 1, 1)
        query.add_stock_data("ZZTST", day, 12, 13, 11, 12.5, 2000, overwrite=True)
        [row] = query.get_stock_history("ZZTST", day, day)
        self.assertEqual((row["close"], row["volume"]), (12.5, 2000))


class SocialTestCase(QueryTestCase):
    """Three users (A, B, C) for friend and stock list tests.

    They are inserted directly, with a placeholder password, because hashing real
    passwords would make every test slow; the auth tests cover register_user.
    """

    A, B, C = "zz_test_alice", "zz_test_bob", "zz_test_carol"

    def setUp(self):
        super().setUp()
        for name in (self.A, self.B, self.C):
            self.conn.execute("INSERT INTO users (username, password) VALUES (%s, 'x')", (name,))

    def befriend(self, a, b):
        query.send_friend_request(a, b)
        query.accept_friend_request(b, a)

    def age_requests(self, minutes):
        """Pretend every request between the test users changed `minutes` ago."""
        users = (self.A, self.B, self.C)
        rows = self.conn.execute(
            "SELECT sender, receiver, changed_date, changed_time FROM friend_requests"
            " WHERE sender = %s OR sender = %s OR sender = %s", users,
        ).fetchall()
        for r in rows:
            moved = datetime.combine(r["changed_date"], r["changed_time"]) - timedelta(minutes=minutes)
            self.conn.execute(
                "UPDATE friend_requests SET changed_date = %s, changed_time = %s"
                " WHERE sender = %s AND receiver = %s",
                (moved.date(), moved.time(), r["sender"], r["receiver"]),
            )

    def names(self, rows):
        return [r["username"] for r in rows]


class TestFriendQueries(SocialTestCase):
    """S12 Friends: requests, accepting, rejecting, removing and the 5-minute cooldown."""

    def test_new_user_has_no_friends_or_requests(self):
        self.assertEqual(query.get_friends(self.A), [])
        self.assertEqual(query.get_incoming_requests(self.A), [])
        self.assertEqual(query.get_outgoing_requests(self.A), [])

    def test_send_request_shows_on_both_sides(self):
        with self.assertRaisesRegex(ValueError, "User not found"):  # usernames are case-sensitive
            query.send_friend_request(self.A, self.B.upper())
        self.assertEqual(query.send_friend_request(self.A, self.B), self.B)
        self.assertEqual(self.names(query.get_outgoing_requests(self.A)), [self.B])
        self.assertEqual(self.names(query.get_incoming_requests(self.B)), [self.A])
        self.assertEqual(query.get_incoming_requests(self.A), [])
        self.assertEqual(query.get_home_summary(self.B)["pending_requests"], 1)

    def test_send_request_rules(self):
        cases = [("zz_nobody_here", "User not found"), (self.A, "yourself"), ("", "User not found")]
        for other, message in cases:
            with self.subTest(other=other):
                with self.assertRaisesRegex(ValueError, message):
                    query.send_friend_request(self.A, other)

    def test_duplicate_and_reverse_requests_rejected(self):
        query.send_friend_request(self.A, self.B)
        with self.assertRaisesRegex(ValueError, "already sent"):
            query.send_friend_request(self.A, self.B)
        with self.assertRaisesRegex(ValueError, "Incoming tab"):  # B must accept, not send back
            query.send_friend_request(self.B, self.A)

    def test_accept_makes_friendship_mutual(self):
        self.befriend(self.A, self.B)
        self.assertEqual(self.names(query.get_friends(self.A)), [self.B])
        self.assertEqual(self.names(query.get_friends(self.B)), [self.A])
        self.assertEqual(query.get_incoming_requests(self.B), [])
        self.assertEqual(query.get_outgoing_requests(self.A), [])
        for a, b in ((self.A, self.B), (self.B, self.A)):
            with self.assertRaisesRegex(ValueError, "already friends"):
                query.send_friend_request(a, b)

    def test_only_the_receiver_can_answer(self):
        query.send_friend_request(self.A, self.B)
        with self.assertRaisesRegex(ValueError, "No pending request"):
            query.accept_friend_request(self.A, self.B)  # A sent it, so A can't accept it
        with self.assertRaisesRegex(ValueError, "No pending request"):
            query.reject_friend_request(self.C, self.A)

    def test_reject_starts_cooldown_for_sender_only(self):
        query.send_friend_request(self.A, self.B)
        query.reject_friend_request(self.B, self.A)
        self.assertEqual(query.get_incoming_requests(self.B), [])
        self.assertEqual(query.get_friends(self.A), [])
        with self.assertRaisesRegex(ValueError, r"in [45]:\d\d"):
            query.send_friend_request(self.A, self.B)
        query.send_friend_request(self.B, self.A)  # B (who rejected) doesn't wait
        self.assertEqual(self.names(query.get_incoming_requests(self.A)), [self.B])

    def test_can_ask_again_after_cooldown(self):
        query.send_friend_request(self.A, self.B)
        query.reject_friend_request(self.B, self.A)
        self.age_requests(4)
        with self.assertRaisesRegex(ValueError, r"in 1:00|in 0:\d\d"):
            query.send_friend_request(self.A, self.B)
        self.age_requests(2)
        query.send_friend_request(self.A, self.B)
        self.assertEqual(self.names(query.get_incoming_requests(self.B)), [self.A])

    def test_cancel_request(self):
        query.send_friend_request(self.A, self.B)
        query.cancel_friend_request(self.A, self.B)
        self.assertEqual(query.get_incoming_requests(self.B), [])
        query.send_friend_request(self.A, self.B)  # no cooldown after cancelling
        with self.assertRaisesRegex(ValueError, "No pending request"):
            query.cancel_friend_request(self.B, self.A)  # only the sender can cancel

    def test_remove_friend_starts_cooldown_for_both(self):
        self.befriend(self.A, self.B)
        query.remove_friend(self.B, self.A)  # either side can remove
        self.assertEqual(query.get_friends(self.A), [])
        self.assertEqual(query.get_friends(self.B), [])
        for a, b in ((self.A, self.B), (self.B, self.A)):
            with self.assertRaisesRegex(ValueError, "You can send a new request"):
                query.send_friend_request(a, b)
        self.age_requests(6)
        query.send_friend_request(self.B, self.A)
        query.accept_friend_request(self.A, self.B)
        self.assertEqual(self.names(query.get_friends(self.A)), [self.B])

    def test_remove_requires_friendship(self):
        query.send_friend_request(self.A, self.B)
        with self.assertRaisesRegex(ValueError, "not your friend"):
            query.remove_friend(self.A, self.B)  # only a pending request, not friends yet

    def test_friends_are_private_to_each_user(self):
        self.befriend(self.A, self.B)
        query.send_friend_request(self.C, self.A)
        self.assertEqual(query.get_friends(self.C), [])
        self.assertEqual(query.get_incoming_requests(self.B), [])
        self.assertEqual(self.names(query.get_incoming_requests(self.A)), [self.C])


class TestStockListQueries(SocialTestCase):
    """S10 Stock List Detail and S13 Friend Detail: access, editing and sharing."""

    def setUp(self):
        super().setUp()
        self.befriend(self.A, self.B)
        self.list_id = query.create_stock_list(self.A, "Tech")

    def items(self, user=None):
        return {i["symbol"]: i["shares"] for i in query.get_stock_list_items(user or self.A, self.list_id)}

    def test_new_list_is_private_and_empty(self):
        lst = query.get_stock_list(self.A, self.list_id)
        self.assertEqual((lst["name"], lst["owner"], lst["is_owner"], lst["visibility"]),
                         ("Tech", self.A, True, "PRIVATE"))
        self.assertEqual((lst["stock_count"], lst["market_value"], lst["shared_with"]), (0, 0, []))
        self.assertEqual(query.get_home_summary(self.A)["stock_list_count"], 1)
        self.assertEqual([l["name"] for l in query.get_my_stock_lists(self.A)], ["Tech"])

    def test_list_names(self):
        for name in ("Tech", "tech", "", "x" * 51):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    query.create_stock_list(self.A, name)
        query.create_stock_list(self.B, "Tech")  # other users may reuse a name
        query.rename_stock_list(self.A, self.list_id, "Big Tech")
        self.assertEqual(query.get_stock_list(self.A, self.list_id)["name"], "Big Tech")

    def test_private_list_is_hidden_from_others(self):
        self.assertIsNone(query.get_stock_list(self.B, self.list_id))
        with self.assertRaisesRegex(ValueError, "do not have access"):
            query.get_stock_list_items(self.B, self.list_id)

    def test_portfolio_holding_is_not_a_list(self):
        query.register_user("zz_test_holder", "holder-pass-1")
        pid = query.get_portfolios("zz_test_holder")[0]["portfolio_id"]
        holding = self.conn.execute(
            "SELECT holding_id FROM holding_access WHERE portfolio_id = %s", (pid,)
        ).fetchone()["holding_id"]
        self.assertIsNone(query.get_stock_list("zz_test_holder", holding))

    def test_add_edit_and_remove_items(self):
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 10)
        query.set_stock_list_item(self.A, self.list_id, "MSFT", 5)
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 3, add=True)
        self.assertEqual(self.items(), {"AAPL": 13, "MSFT": 5})
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 2)  # replace
        query.remove_stock_list_item(self.A, self.list_id, "MSFT")
        self.assertEqual(self.items(), {"AAPL": 2})
        with self.assertRaisesRegex(ValueError, "not in this list"):
            query.remove_stock_list_item(self.A, self.list_id, "MSFT")

    def test_item_rules(self):
        with self.assertRaisesRegex(ValueError, "Unknown stock"):
            query.set_stock_list_item(self.A, self.list_id, "ZZZZZ", 1)
        for shares in (0, -1, 2.5):
            with self.subTest(shares=shares):
                with self.assertRaises(ValueError):
                    query.set_stock_list_item(self.A, self.list_id, "AAPL", shares)

    def test_market_value_uses_latest_close(self):
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 4)
        close = Decimal(f"{query.get_latest_price('AAPL')['close']:.2f}")
        lst = query.get_stock_list(self.A, self.list_id)
        self.assertEqual((lst["stock_count"], lst["market_value"]), (1, close * 4))

    def test_share_with_friend(self):
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 10)
        query.share_stock_list(self.A, self.list_id, self.B)
        owner_view = query.get_stock_list(self.A, self.list_id)
        self.assertEqual((owner_view["visibility"], owner_view["shared_with"]), ("SHARED", [self.B]))
        viewer_view = query.get_stock_list(self.B, self.list_id)
        self.assertEqual((viewer_view["visibility"], viewer_view["is_owner"], viewer_view["shared_with"]),
                         ("SHARED", False, []))  # viewers don't see who else it's shared with
        self.assertEqual(self.items(self.B), {"AAPL": 10})
        with self.assertRaisesRegex(ValueError, "Already shared"):
            query.share_stock_list(self.A, self.list_id, self.B)

    def test_share_only_with_friends(self):
        with self.assertRaisesRegex(ValueError, "not your friend"):
            query.share_stock_list(self.A, self.list_id, self.C)
        query.send_friend_request(self.A, self.C)  # pending is not enough
        with self.assertRaisesRegex(ValueError, "not your friend"):
            query.share_stock_list(self.A, self.list_id, self.C)

    def test_viewer_cannot_change_the_list(self):
        query.share_stock_list(self.A, self.list_id, self.B)
        for action in (
            lambda: query.set_stock_list_item(self.B, self.list_id, "AAPL", 1),
            lambda: query.rename_stock_list(self.B, self.list_id, "Mine"),
            lambda: query.set_stock_list_public(self.B, self.list_id, True),
            lambda: query.share_stock_list(self.B, self.list_id, self.A),
            lambda: query.delete_stock_list(self.B, self.list_id),
        ):
            with self.assertRaisesRegex(ValueError, "Only the list's creator"):
                action()

    def test_unshare(self):
        query.share_stock_list(self.A, self.list_id, self.B)
        query.unshare_stock_list(self.A, self.list_id, self.B)
        self.assertIsNone(query.get_stock_list(self.B, self.list_id))
        self.assertEqual(query.get_stock_list(self.A, self.list_id)["visibility"], "PRIVATE")
        with self.assertRaisesRegex(ValueError, "not shared"):
            query.unshare_stock_list(self.A, self.list_id, self.B)

    def test_public_list_visible_to_everyone(self):
        query.set_stock_list_public(self.A, self.list_id, True)
        lst = query.get_stock_list(self.C, self.list_id)  # C is not a friend
        self.assertEqual((lst["visibility"], lst["is_owner"]), ("PUBLIC", False))
        query.set_stock_list_public(self.A, self.list_id, False)
        self.assertIsNone(query.get_stock_list(self.C, self.list_id))

    def test_making_private_keeps_shares(self):
        query.share_stock_list(self.A, self.list_id, self.B)
        query.set_stock_list_public(self.A, self.list_id, True)
        query.set_stock_list_public(self.A, self.list_id, False)
        self.assertEqual(query.get_stock_list(self.A, self.list_id)["visibility"], "SHARED")
        self.assertIsNotNone(query.get_stock_list(self.B, self.list_id))

    def test_unfriending_removes_shares_both_ways(self):
        b_list = query.create_stock_list(self.B, "Energy")
        query.share_stock_list(self.A, self.list_id, self.B)
        query.share_stock_list(self.B, b_list, self.A)
        query.remove_friend(self.A, self.B)
        self.assertIsNone(query.get_stock_list(self.B, self.list_id))
        self.assertIsNone(query.get_stock_list(self.A, b_list))
        self.assertEqual(query.get_stock_list(self.A, self.list_id)["visibility"], "PRIVATE")

    def test_delete_list_cascades(self):
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 1)
        query.share_stock_list(self.A, self.list_id, self.B)
        insert_review(self.conn, self.B, self.list_id, "Nice")
        query.delete_stock_list(self.A, self.list_id)
        self.assertIsNone(query.get_stock_list(self.A, self.list_id))
        for table in ("holding_stocks", "holding_access", "reviews"):
            n = self.conn.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE holding_id = %s",
                                  (self.list_id,)).fetchone()["n"]
            self.assertEqual(n, 0, table)

    def test_friend_lists(self):
        shared = query.create_stock_list(self.B, "Shared one")
        public = query.create_stock_list(self.B, "Public one")
        query.create_stock_list(self.B, "Private one")
        query.share_stock_list(self.B, shared, self.A)
        query.set_stock_list_public(self.B, public, True)
        query.set_stock_list_item(self.B, shared, "AAPL", 1)
        insert_review(self.conn, self.A, shared, "Good")
        rows = query.get_friend_lists(self.A, self.B)
        self.assertEqual([(r["name"], r["visibility"], r["stock_count"], r["my_review"]) for r in rows],
                         [("Public one", "PUBLIC", 0, False), ("Shared one", "SHARED", 1, True)])

    def test_lists_i_shared_with_friend(self):
        query.create_stock_list(self.A, "Not shared")
        query.share_stock_list(self.A, self.list_id, self.B)
        self.assertEqual([r["name"] for r in query.get_lists_shared_with(self.A, self.B)], ["Tech"])

    def test_friend_detail_requires_friendship(self):
        for action in (lambda: query.get_friend_lists(self.A, self.C),
                       lambda: query.get_lists_shared_with(self.A, self.C)):
            with self.assertRaisesRegex(ValueError, "not your friend"):
                action()

    def test_statistics_for_a_list(self):
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 1)
        query.set_stock_list_item(self.A, self.list_id, "MSFT", 1)
        query.share_stock_list(self.A, self.list_id, self.B)
        start, end = date(2017, 2, 7), date(2018, 2, 7)
        s = query.get_statistics(self.B, "stock_list", self.list_id, start, end)  # a viewer can see them
        self.assertEqual((s["name"], s["symbols"]), ("Tech", ["AAPL", "MSFT"]))
        query.set_stock_list_item(self.A, self.list_id, "AAPL", 2)  # edits show at once
        s = query.get_statistics(self.A, "stock_list", self.list_id, start, end)
        self.assertEqual(s["stocks"][0]["shares"], 2)
        with self.assertRaisesRegex(ValueError, "do not have access"):
            query.get_statistics(self.C, "stock_list", self.list_id, start, end)


class TestStockListsPage(SocialTestCase):
    """S9 Stock Lists: every accessible list, with filters and search."""

    def setUp(self):
        super().setUp()
        self.befriend(self.A, self.B)
        self.mine = query.create_stock_list(self.A, "My Tech")
        self.shared = query.create_stock_list(self.B, "Bob Shares")
        self.public = query.create_stock_list(self.C, "Carol Public")
        self.hidden = query.create_stock_list(self.C, "Carol Private")
        query.share_stock_list(self.B, self.shared, self.A)
        query.set_stock_list_public(self.C, self.public, True)

    def lists(self, user=None, **kwargs):
        """get_stock_lists, keeping only lists the test users created (the database may hold
        other users' public lists)."""
        return self.own(query.get_stock_lists(user or self.A, **kwargs))

    def own(self, rows):
        return [r for r in rows if r["owner"] in (self.A, self.B, self.C)]

    def names(self, rows):
        return [r["name"] for r in rows]

    def test_new_user_sees_only_public_lists(self):
        self.conn.execute("INSERT INTO users (username, password) VALUES ('zz_test_new', 'x')")
        self.assertEqual(self.names(self.lists("zz_test_new")), ["Carol Public"])

    def test_all_accessible_lists(self):
        rows = {r["name"]: r for r in self.lists()}
        self.assertEqual(sorted(rows), ["Bob Shares", "Carol Public", "My Tech"])  # not Carol Private
        self.assertEqual({n: (r["owner"], r["is_owner"], r["visibility"]) for n, r in rows.items()}, {
            "Bob Shares": (self.B, False, "SHARED"),
            "Carol Public": (self.C, False, "PUBLIC"),
            "My Tech": (self.A, True, "PRIVATE"),
        })

    def test_filters(self):
        self.assertEqual(self.names(self.lists(show="mine")), ["My Tech"])
        self.assertEqual(self.names(self.lists(show="shared")), ["Bob Shares"])
        self.assertEqual(self.names(self.lists(show="public")), ["Carol Public"])
        query.set_stock_list_public(self.A, self.mine, True)  # my public list counts as both
        self.assertEqual(self.names(self.lists(show="public")), ["Carol Public", "My Tech"])
        self.assertEqual(self.names(self.lists(show="mine")), ["My Tech"])
        with self.assertRaises(ValueError):
            self.lists(show="everything")

    def test_shared_and_public_list_shows_once_under_public(self):
        query.set_stock_list_public(self.B, self.shared, True)
        self.assertEqual(self.names(self.lists()).count("Bob Shares"), 1)
        self.assertEqual(self.names(self.lists(show="shared")), [])
        self.assertIn("Bob Shares", self.names(self.lists(show="public")))

    def test_search(self):
        self.assertEqual(self.names(self.lists(search="carol")), ["Carol Public"])
        self.assertEqual(self.names(self.lists(search=" TECH ")), ["My Tech"])
        self.assertEqual(self.lists(search="%"), [])  # wildcards are literal
        self.assertEqual(self.lists(search="_"), [])
        query.create_stock_list(self.A, "50% off_sale")
        self.assertEqual(self.names(self.lists(search="0% off_")), ["50% off_sale"])

    def test_counts_and_market_value(self):
        query.set_stock_list_item(self.A, self.mine, "AAPL", 2)
        query.set_stock_list_item(self.A, self.mine, "MSFT", 3)
        expected = sum(Decimal(f"{query.get_latest_price(s)['close']:.2f}") * n
                       for s, n in (("AAPL", 2), ("MSFT", 3)))
        [row] = self.lists(show="mine")
        self.assertEqual((row["stock_count"], row["market_value"]), (2, expected))
        self.assertEqual(query.get_stock_list(self.A, self.mine)["market_value"], expected)

    def test_review_count_follows_visibility(self):
        query.save_review(self.A, self.shared, "From Alice")
        insert_review(self.conn, self.B, self.shared, "From Bob")
        counts = {r["name"]: r["review_count"] for r in self.lists()}
        self.assertEqual(counts["Bob Shares"], 1)  # A (a viewer) sees only their own
        owner_counts = {r["name"]: r["review_count"] for r in self.lists(self.B)}
        self.assertEqual(owner_counts["Bob Shares"], 2)  # the creator sees all
        query.set_stock_list_public(self.B, self.shared, True)
        self.assertEqual({r["name"]: r["review_count"] for r in self.lists()}["Bob Shares"], 2)

    def test_deleted_list_disappears(self):
        query.delete_stock_list(self.A, self.mine)
        self.assertNotIn("My Tech", self.names(self.lists()))

    def test_unshared_list_disappears(self):
        query.unshare_stock_list(self.B, self.shared, self.A)
        self.assertNotIn("Bob Shares", self.names(self.lists()))


class TestReviewQueries(SocialTestCase):
    """S11 Reviews: writing, editing, deleting and who can see what."""

    def setUp(self):
        super().setUp()
        self.befriend(self.A, self.B)
        self.befriend(self.A, self.C)
        self.list_id = query.create_stock_list(self.A, "Reviewed")
        query.share_stock_list(self.A, self.list_id, self.B)
        query.share_stock_list(self.A, self.list_id, self.C)

    def authors(self, user):
        return sorted(r["author"] for r in query.get_reviews(user, self.list_id))

    def test_write_then_edit(self):
        query.save_review(self.B, self.list_id, "  Solid picks  ")
        mine = query.get_my_review(self.B, self.list_id)
        self.assertEqual((mine["content"], mine["updated_at"]), ("Solid picks", None))
        query.save_review(self.B, self.list_id, "Changed my mind")
        mine = query.get_my_review(self.B, self.list_id)
        self.assertEqual(mine["content"], "Changed my mind")
        self.assertIsNotNone(mine["updated_at"])
        n = self.conn.execute("SELECT COUNT(*) AS n FROM reviews WHERE holding_id = %s",
                              (self.list_id,)).fetchone()["n"]
        self.assertEqual(n, 1)  # one review per user per list

    def test_no_review_yet(self):
        self.assertIsNone(query.get_my_review(self.B, self.list_id))
        self.assertEqual(query.get_reviews(self.B, self.list_id), [])

    def test_length_rules(self):
        for content in ("", "   ", "x" * 4001, None):
            with self.subTest(length=len(content or "")):
                with self.assertRaises(ValueError):
                    query.save_review(self.B, self.list_id, content)
        query.save_review(self.B, self.list_id, "x" * 4000)  # the limit itself is fine

    def test_creator_can_review_own_list(self):
        query.save_review(self.A, self.list_id, "My own list")
        self.assertEqual(self.authors(self.A), [self.A])

    def test_review_needs_access(self):
        private = query.create_stock_list(self.B, "Bob only")
        with self.assertRaisesRegex(ValueError, "do not have access"):
            query.save_review(self.A, private, "Let me in")
        with self.assertRaisesRegex(ValueError, "do not have access"):
            query.get_reviews(self.A, private)

    def test_shared_list_viewers_see_only_their_own(self):
        query.save_review(self.B, self.list_id, "From Bob")
        query.save_review(self.C, self.list_id, "From Carol")
        self.assertEqual(self.authors(self.A), [self.B, self.C])  # the creator sees all
        self.assertEqual(self.authors(self.B), [self.B])
        self.assertEqual(self.authors(self.C), [self.C])

    def test_public_list_everyone_sees_all(self):
        query.save_review(self.B, self.list_id, "From Bob")
        query.save_review(self.C, self.list_id, "From Carol")
        query.set_stock_list_public(self.A, self.list_id, True)
        self.assertEqual(self.authors(self.B), [self.B, self.C])
        self.conn.execute("INSERT INTO users (username, password) VALUES ('zz_test_stranger', 'x')")
        self.assertEqual(self.authors("zz_test_stranger"), [self.B, self.C])

    def test_losing_access_hides_reviews(self):
        query.save_review(self.B, self.list_id, "From Bob")
        query.unshare_stock_list(self.A, self.list_id, self.B)
        with self.assertRaisesRegex(ValueError, "do not have access"):
            query.get_reviews(self.B, self.list_id)
        self.assertEqual(self.authors(self.A), [self.B])  # the review stays, the creator still sees it

    def test_who_can_delete(self):
        query.save_review(self.B, self.list_id, "From Bob")
        query.save_review(self.C, self.list_id, "From Carol")
        flags = {r["author"]: r["can_delete"] for r in query.get_reviews(self.A, self.list_id)}
        self.assertEqual(flags, {self.B: True, self.C: True})  # the creator can delete any
        [own] = query.get_reviews(self.B, self.list_id)
        self.assertTrue(own["can_delete"])
        carol = query.get_my_review(self.C, self.list_id)["review_id"]
        with self.assertRaisesRegex(ValueError, "can't delete"):
            query.delete_review(self.B, carol)  # another viewer
        query.delete_review(self.A, carol)  # the creator
        query.delete_review(self.B, own["review_id"])  # the author
        self.assertEqual(query.get_reviews(self.A, self.list_id), [])
        with self.assertRaisesRegex(ValueError, "not found"):
            query.delete_review(self.A, carol)

    def test_review_count_on_list(self):
        query.save_review(self.B, self.list_id, "From Bob")
        query.save_review(self.C, self.list_id, "From Carol")
        self.assertEqual(query.get_stock_list(self.A, self.list_id)["review_count"], 2)
        self.assertEqual(query.get_stock_list(self.B, self.list_id)["review_count"], 1)

    def test_my_review_flag_on_friend_detail(self):
        query.save_review(self.B, self.list_id, "From Bob")
        [row] = query.get_friend_lists(self.B, self.A)
        self.assertTrue(row["my_review"])

    def test_deleting_list_deletes_reviews(self):
        query.save_review(self.B, self.list_id, "From Bob")
        query.delete_stock_list(self.A, self.list_id)
        n = self.conn.execute("SELECT COUNT(*) AS n FROM reviews WHERE holding_id = %s",
                              (self.list_id,)).fetchone()["n"]
        self.assertEqual(n, 0)


class ProgressResult(unittest.TextTestResult):
    """Shows "Tests completed: n/total" on one updating line instead of a row of dots."""

    total = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dots = False  # -v (one line per test) still works as usual

    def stopTest(self, test):
        super().stopTest(test)
        if not self.showAll:
            problems = len(self.failures) + len(self.errors)
            note = f"  ({problems} failed)" if problems else ""
            self.stream.write(f"\rTests completed: {self.testsRun}/{self.total}{note}")
            self.stream.flush()

    def printErrors(self):
        if not self.showAll:
            self.stream.writeln()  # end the progress line
        problems = [("ERROR", t, e) for t, e in self.errors] + [("FAIL", t, e) for t, e in self.failures]
        if not problems:
            return

        # Full tracebacks for real failures; "not connected" ones would all be the same.
        for flavour, test, err in problems:
            if NOT_CONNECTED not in err:
                self.stream.writeln(self.separator1)
                self.stream.writeln(f"{flavour}: {self.getDescription(test)}")
                self.stream.writeln(self.separator2)
                self.stream.writeln(err)

        self.stream.writeln(self.separator1)
        if any(NOT_CONNECTED in err for _, _, err in problems):
            self.stream.writeln(f"{NOT_CONNECTED}: {connection_problem()}")
            self.stream.writeln("Is the VM on and the tunnel open (gcon, then gcdb)?")
            self.stream.writeln()
        self.stream.writeln(f"Failed tests ({len(problems)}):")
        for flavour, test, err in problems:
            reason = err.strip().splitlines()[-1].removeprefix("AssertionError: ")
            self.stream.writeln(f"  ✗ {test.id().removeprefix('__main__.')}  — {reason}")


class ProgressRunner(unittest.TextTestRunner):
    resultclass = ProgressResult

    def run(self, test):
        ProgressResult.total = test.countTestCases()
        return super().run(test)


if __name__ == "__main__":
    unittest.main(testRunner=ProgressRunner)
