"""Database connection and schema tests.

Run with the tunnel open (gcon, then gcdb in another shell):
    python test-connection.py        # add -v for one line per test

Every test that writes data does it inside a transaction that is rolled back,
so running the tests never changes what is stored in the database.
"""

import unittest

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
    "friend_requests": ["sender", "receiver", "status", "timestamp"],
    "portfolios": ["portfolio_id", "username", "name", "cash"],
    "holdings": ["holding_id", "name", "is_public"],
    "holding_access": ["username", "holding_id", "portfolio_id", "character"],
    "holding_stocks": ["holding_id", "symbol", "shares"],
    "transactions": ["transaction_id", "holding_id", "symbol", "shares", "timestamp", "type", "amount"],
    "reviews": ["review_id", "author", "holding_id", "content", "created_at", "updated_at"],
    "statistics_cache": ["holding_id", "start_date", "end_date", "statistics", "computed_at"],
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
    "statistics_cache": ["holding_id", "start_date", "end_date"],
}


class DatabaseTestCase(unittest.TestCase):
    """Opens one connection for the whole test class."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.conn = psycopg.connect(**DB_CONFIG, autocommit=True, row_factory=dict_row)
        except psycopg.OperationalError as e:
            raise unittest.SkipTest(f"Database not reachable (is the tunnel open?): {e}")

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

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
            """SELECT a.attname
               FROM pg_index i
               JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey)
               WHERE i.indrelid = %s::regclass AND i.indisprimary
               ORDER BY array_position(i.indkey, a.attnum)""",
            (table,),
        ).fetchall()
        return [r["attname"] for r in rows]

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

    def test_tables_are_selectable(self):
        for table in EXPECTED_COLUMNS:
            with self.subTest(table=table):
                self.conn.execute(f"SELECT * FROM {table} LIMIT 1").fetchall()

    # -- behaviour (all rolled back) --------------------------------------------

    def create_user_with_portfolio(self, username="zz_test_user"):
        """Insert a user, a portfolio and its holding. Returns (portfolio_id, holding_id)."""
        self.conn.execute("INSERT INTO users VALUES (%s, 'hash')", (username,))
        pid = self.conn.execute(
            "INSERT INTO portfolios (username, name, cash) VALUES (%s, 'Main', 100) RETURNING portfolio_id",
            (username,),
        ).fetchone()["portfolio_id"]
        hid = self.conn.execute("INSERT INTO holdings DEFAULT VALUES RETURNING holding_id").fetchone()["holding_id"]
        self.conn.execute(
            "INSERT INTO holding_access VALUES (%s, %s, %s, 'holder')", (username, hid, pid)
        )
        return pid, hid

    def test_full_insert_round_trip(self):
        with self.rollback_only():
            pid, hid = self.create_user_with_portfolio()
            self.conn.execute("INSERT INTO users VALUES ('zz_test_friend', 'hash')")
            self.conn.execute(
                "INSERT INTO friend_requests (sender, receiver, status) VALUES ('zz_test_user', 'zz_test_friend', 'requesting')"
            )
            self.conn.execute("INSERT INTO holding_stocks VALUES (%s, 'AAPL', 10)", (hid,))
            self.conn.execute(
                "INSERT INTO transactions (holding_id, symbol, shares, type, amount) VALUES (%s, 'AAPL', 10, 'buy', -1595.40)",
                (hid,),
            )
            self.conn.execute(
                "INSERT INTO transactions (holding_id, type, amount) VALUES (%s, 'deposit', 500)", (hid,)
            )
            self.conn.execute(
                "INSERT INTO reviews (author, holding_id, content) VALUES ('zz_test_friend', %s, 'Nice list')", (hid,)
            )
            self.conn.execute(
                """INSERT INTO statistics_cache (holding_id, start_date, end_date, statistics)
                   VALUES (%s, '2017-02-07', '2018-02-07', '{"stocks": []}')""",
                (hid,),
            )
            count = self.conn.execute(
                "SELECT COUNT(*) AS n FROM transactions WHERE holding_id = %s", (hid,)
            ).fetchone()["n"]
            self.assertEqual(count, 2)

    def test_username_unique_ignoring_case(self):
        with self.rollback_only():
            self.conn.execute("INSERT INTO users VALUES ('zz_test_user', 'hash')")
            self.assertRejected("INSERT INTO users VALUES ('ZZ_TEST_USER', 'hash')")

    def test_friend_request_rules(self):
        with self.rollback_only():
            self.conn.execute("INSERT INTO users VALUES ('zz_test_a', 'h'), ('zz_test_b', 'h')")
            self.assertRejected(  # can't befriend yourself
                "INSERT INTO friend_requests (sender, receiver, status) VALUES ('zz_test_a', 'zz_test_a', 'requesting')"
            )
            self.assertRejected(  # unknown status
                "INSERT INTO friend_requests (sender, receiver, status) VALUES ('zz_test_a', 'zz_test_b', 'maybe')"
            )
            self.conn.execute(
                "INSERT INTO friend_requests (sender, receiver, status) VALUES ('zz_test_a', 'zz_test_b', 'requesting')"
            )
            self.assertRejected(  # no duplicate requests
                "INSERT INTO friend_requests (sender, receiver, status) VALUES ('zz_test_a', 'zz_test_b', 'requesting')"
            )

    def test_portfolio_rules(self):
        with self.rollback_only():
            pid, hid = self.create_user_with_portfolio()
            self.assertRejected("UPDATE portfolios SET cash = -1 WHERE portfolio_id = %s", (pid,))
            self.assertRejected(  # names unique per user
                "INSERT INTO portfolios (username, name) VALUES ('zz_test_user', 'Main')"
            )
            self.assertRejected("INSERT INTO holding_stocks VALUES (%s, 'AAPL', 0)", (hid,))

    def test_holding_access_character_rules(self):
        with self.rollback_only():
            pid, _ = self.create_user_with_portfolio()
            hid = self.conn.execute("INSERT INTO holdings (name) VALUES ('List') RETURNING holding_id").fetchone()["holding_id"]
            self.assertRejected(  # holder needs a portfolio
                "INSERT INTO holding_access VALUES ('zz_test_user', %s, NULL, 'holder')", (hid,)
            )
            self.assertRejected(  # owner must not have one
                "INSERT INTO holding_access VALUES ('zz_test_user', %s, %s, 'owner')", (hid, pid)
            )
            self.conn.execute("INSERT INTO holding_access VALUES ('zz_test_user', %s, NULL, 'owner')", (hid,))

    def test_transaction_rules(self):
        with self.rollback_only():
            _, hid = self.create_user_with_portfolio()
            self.assertRejected(  # buy needs symbol and shares
                "INSERT INTO transactions (holding_id, type, amount) VALUES (%s, 'buy', -10)", (hid,)
            )
            self.assertRejected(  # deposit must not have a symbol
                "INSERT INTO transactions (holding_id, symbol, shares, type, amount) VALUES (%s, 'AAPL', 1, 'deposit', 10)",
                (hid,),
            )
            self.assertRejected(  # unknown type
                "INSERT INTO transactions (holding_id, type, amount) VALUES (%s, 'gift', 10)", (hid,)
            )

    def test_review_rules(self):
        with self.rollback_only():
            _, hid = self.create_user_with_portfolio()
            self.conn.execute("INSERT INTO reviews (author, holding_id, content) VALUES ('zz_test_user', %s, 'ok')", (hid,))
            self.assertRejected(  # one review per user per list
                "INSERT INTO reviews (author, holding_id, content) VALUES ('zz_test_user', %s, 'again')", (hid,)
            )
            with self.assertRaises(psycopg.errors.StringDataRightTruncation):  # max 4000 characters
                with self.conn.transaction():
                    self.conn.execute(
                        "UPDATE reviews SET content = %s WHERE holding_id = %s", ("x" * 4001, hid)
                    )

    def test_deleting_a_holding_cascades(self):
        with self.rollback_only():
            _, hid = self.create_user_with_portfolio()
            self.conn.execute("INSERT INTO holding_stocks VALUES (%s, 'AAPL', 5)", (hid,))
            self.conn.execute("INSERT INTO reviews (author, holding_id, content) VALUES ('zz_test_user', %s, 'ok')", (hid,))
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


class TestAuthQueries(unittest.TestCase):
    """query.register_user / authenticate against the real tables.

    Each test runs inside a transaction on query.py's own connection and is rolled back,
    so no test users are left behind.
    """

    USER, PASSWORD = "zz_test_login", "correct-horse-1"

    @classmethod
    def setUpClass(cls):
        try:
            cls.conn = query.get_connection()
        except psycopg.OperationalError as e:
            raise unittest.SkipTest(f"Database not reachable (is the tunnel open?): {e}")

    def setUp(self):
        self.transaction = self.conn.transaction(force_rollback=True)
        self.transaction.__enter__()

    def tearDown(self):
        self.transaction.__exit__(None, None, None)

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
        for name in (self.USER, self.USER.upper()):  # also when only the case differs
            with self.subTest(username=name):
                with self.assertRaisesRegex(ValueError, "already exists"):
                    query.register_user(name, "another-password")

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

    def test_login_ignores_username_case(self):
        query.register_user(self.USER, self.PASSWORD)
        self.assertEqual(query.authenticate(self.USER.upper(), self.PASSWORD), {"username": self.USER})

    def test_login_with_wrong_password(self):
        query.register_user(self.USER, self.PASSWORD)
        self.assertIsNone(query.authenticate(self.USER, "wrong-password"))
        self.assertIsNone(query.authenticate(self.USER, self.PASSWORD.upper()))

    def test_login_unknown_user(self):
        self.assertIsNone(query.authenticate("zz_nobody_here", self.PASSWORD))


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
        super().printErrors()


class ProgressRunner(unittest.TextTestRunner):
    resultclass = ProgressResult

    def run(self, test):
        ProgressResult.total = test.countTestCases()
        return super().run(test)


if __name__ == "__main__":
    unittest.main(testRunner=ProgressRunner)
