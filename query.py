"""All database access for the app."""

import functools
import hashlib
import hmac
import math
import os
import re
import statistics
import textwrap
import threading
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import psycopg
from psycopg.rows import dict_row


# =============================================================================
# 1. Settings and constants
# =============================================================================

DB_CONFIG = {
    "host": "localhost",
    "port": 5433,
    "dbname": "postgres",
    "user": "postgres",
    "password": "postgres",
    "connect_timeout": 5,
}

PREDICTION_DAYS = 63      # default number of trading days to predict (about 3 months)
MAX_PREDICTION_DAYS = 252  # at most a year ahead

STOCK_LIST_FILTERS = {"all": "All", "mine": "Mine", "shared": "Shared with me", "public": "Public"}

MAX_REVIEW = 4000                  # characters
COOLDOWN = timedelta(minutes=5)    # wait after a rejected request or a removed friend
MAX_AMOUNT = Decimal("10000000")   # largest single deposit, withdrawal, transfer or trade
USERNAME_RULE = re.compile(r"[A-Za-z0-9_]{3,30}")

PRINT_QUERIES = True       # print every SQL statement as it runs (see _PrintingCursor)

# scrypt settings: 2^14 iterations of memory-hard hashing (about 50 ms per hash).
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_SALT_BYTES = 16

_CENT = Decimal("0.01")


# =============================================================================
# 2. SQL
# =============================================================================

# -- Shared fragments ---------------------------------------------------------

# Statements built from fragments, so the log can show the fragments by name.
_COMPOSED = {}


def _compose(template, **fragments):
    """The statement `template` with each {NAME} replaced by the fragment's SQL."""
    sql = template.format(**fragments)
    _COMPOSED[sql] = (template.format(**{name: name for name in fragments}), fragments)
    return sql


# Can user %(u)s see review `r` of list `h`?
REVIEW_VISIBLE = """
    h.is_public OR r.author = %(u)s
    OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
               AND ro.username = %(u)s AND ro.character = 'owner')"""


# -- New ids --------------------------------------------------------------------

MAX_PORTFOLIO_ID = "SELECT MAX(portfolio_id) AS m FROM portfolios"

MAX_HOLDING_ID = "SELECT MAX(holding_id) AS m FROM holdings"

MAX_TRANSACTION_ID = "SELECT MAX(transaction_id) AS m FROM transactions"

MAX_REVIEW_ID = "SELECT MAX(review_id) AS m FROM reviews"


# -- Login / Register ---------------------------------------------------------

USER_BY_NAME = "SELECT username, password FROM users WHERE username = %s"

INSERT_USER = "INSERT INTO users (username, password) VALUES (%s, %s)"


# -- Stocks -------------------------------------------------------------------

STOCK_SYMBOLS = "SELECT DISTINCT symbol FROM stocks ORDER BY symbol"

# Each symbol starting with a prefix: its latest date and close, and its number of rows.
SEARCH_STOCKS = """
SELECT s.symbol, c.latest_date, s.close AS latest_close, c.data_points
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest_date, COUNT(*) AS data_points
      FROM stocks
      WHERE symbol LIKE %s
      GROUP BY symbol) c
WHERE s.symbol = c.symbol AND s.timestamp = c.latest_date
ORDER BY s.symbol"""

# The close on the trading day before each symbol's latest date.
PREVIOUS_CLOSES = """
SELECT s.symbol, s.close AS prev_close
FROM stocks s,
     (SELECT x.symbol, MAX(x.timestamp) AS prev_date
      FROM stocks x,
           (SELECT symbol, MAX(timestamp) AS latest_date
            FROM stocks
            WHERE symbol LIKE %s
            GROUP BY symbol) c
      WHERE x.symbol = c.symbol AND x.timestamp < c.latest_date
      GROUP BY x.symbol) p
WHERE s.symbol = p.symbol AND s.timestamp = p.prev_date"""

LATEST_DATE = "SELECT MAX(timestamp) AS d FROM stocks"

EARLIEST_DATE = "SELECT MIN(timestamp) AS d FROM stocks"

EARLIEST_DATE_OF_SYMBOL = "SELECT MIN(timestamp) AS d FROM stocks WHERE symbol = %s"

LAST_TWO_CLOSES = "SELECT timestamp, close FROM stocks WHERE symbol = %s ORDER BY timestamp DESC LIMIT 2"

STOCK_HISTORY = """
SELECT timestamp AS date, open, high, low, close, volume
FROM stocks
WHERE symbol = %s AND timestamp >= %s AND timestamp <= %s
ORDER BY timestamp"""

# Insert or replace one day of stock data.
INSERT_STOCK_DAY = """
INSERT INTO stocks (symbol, timestamp, open, high, low, close, volume)
VALUES (%s, %s, %s, %s, %s, %s, %s)"""

UPDATE_STOCK_DAY = """
UPDATE stocks SET open = %s, high = %s, low = %s, close = %s, volume = %s
WHERE symbol = %s AND timestamp = %s"""

# Prediction input: the last 63 closes, newest first.
RECENT_CLOSES = """
SELECT timestamp, close
FROM stocks
WHERE symbol = %s AND close > 0
ORDER BY timestamp DESC
LIMIT 63"""


# -- Portfolios ---------------------------------------------------------------

INSERT_PORTFOLIO = "INSERT INTO portfolios (portfolio_id, username, name) VALUES (%s, %s, %s)"

INSERT_HOLDING = "INSERT INTO holdings (holding_id) VALUES (%s)"

INSERT_HOLDER_ACCESS = """
INSERT INTO holding_access (username, holding_id, portfolio_id, character)
VALUES (%s, %s, %s, 'holder')"""

# The user's portfolios with their holding_id (cash in cents).
PORTFOLIOS = """
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id"""

RENAME_PORTFOLIO = "UPDATE portfolios SET name = %s WHERE portfolio_id = %s"

# Deleting a holding cascades to its access rows, stocks, transactions and reviews.
DELETE_HOLDING = "DELETE FROM holdings WHERE holding_id = %s"

DELETE_PORTFOLIO = "DELETE FROM portfolios WHERE portfolio_id = %s"

# Stocks in a holding (portfolio or stock list), with share counts.
HOLDING_SHARES = "SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol"

# The latest close (and its date) of every stock in a holding.
HOLDING_LATEST_CLOSES = """
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest"""

ADD_CASH = "UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s"

REMOVE_CASH = "UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s"

INSERT_TRANSACTION = """
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"""


# -- Transactions -------------------------------------------------------------

# A holding's transactions, newest first.
TRANSACTIONS = """
SELECT transaction_id, made_date, made_time, type, symbol, shares, amount
FROM transactions
WHERE holding_id = %s
ORDER BY made_date DESC, made_time DESC, transaction_id DESC"""

# Add a stock to a holding, or change its share count.
INSERT_HOLDING_STOCK = "INSERT INTO holding_stocks (holding_id, symbol, shares) VALUES (%s, %s, %s)"

ADD_SHARES = "UPDATE holding_stocks SET shares = shares + %s WHERE holding_id = %s AND symbol = %s"

SET_SHARES = "UPDATE holding_stocks SET shares = %s WHERE holding_id = %s AND symbol = %s"

REMOVE_SHARES = "UPDATE holding_stocks SET shares = shares - %s WHERE holding_id = %s AND symbol = %s"

DELETE_HOLDING_STOCK = "DELETE FROM holding_stocks WHERE holding_id = %s AND symbol = %s"


# -- Statistics ---------------------------------------------------------------

TRADING_DAYS_BETWEEN = """
SELECT COUNT(DISTINCT timestamp) AS n FROM stocks
WHERE timestamp >= %s AND timestamp <= %s"""

# Per stock: number of closes, their mean and standard deviation (for COV).
CLOSE_STATS = """
SELECT symbol, COUNT(*) AS n, AVG(close) AS mean_close, STDDEV_SAMP(close) AS std_dev
FROM stock_daily_returns
WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND timestamp >= %(start)s AND timestamp <= %(end)s
GROUP BY symbol"""

# Per stock: covariance of its returns with the market's, and the market's variance (for Beta).
MARKET_STATS = """
SELECT d.symbol, COVAR_SAMP(d.r, m.m) AS cov_rm, VAR_SAMP(m.m) AS var_m
FROM stock_daily_returns d
JOIN market_daily_returns m ON m.timestamp = d.timestamp
WHERE d.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND d.prev_timestamp >= %(start)s AND d.timestamp <= %(end)s
GROUP BY d.symbol"""

# Per pair of stocks: covariance and correlation of their returns (for the matrix).
PAIR_STATS = """
SELECT a.symbol AS a, b.symbol AS b,
       COVAR_SAMP(a.r, b.r) AS covariance, CORR(a.r, b.r) AS correlation
FROM stock_daily_returns a
JOIN stock_daily_returns b ON b.timestamp = a.timestamp
WHERE a.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND b.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND a.prev_timestamp >= %(start)s AND a.timestamp <= %(end)s
  AND b.prev_timestamp >= %(start)s AND b.timestamp <= %(end)s
GROUP BY a.symbol, b.symbol"""

# Refresh the statistics cache (stock_daily_returns first, market_daily_returns uses it).
REFRESH_STOCK_RETURNS = "REFRESH MATERIALIZED VIEW stock_daily_returns"

REFRESH_MARKET_RETURNS = "REFRESH MATERIALIZED VIEW market_daily_returns"


# -- Home ---------------------------------------------------------------------



# -- Friends ------------------------------------------------------------------

# Friends the user sent the request to, plus friends who sent it to the user.
FRIENDS = """
(SELECT receiver AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND sender = %(u)s)
UNION
(SELECT sender AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND receiver = %(u)s)"""

INCOMING_REQUESTS = """
SELECT sender AS username, changed_date, changed_time FROM friend_requests
WHERE receiver = %s AND status = 'requesting'
ORDER BY changed_date DESC, changed_time DESC, sender"""

OUTGOING_REQUESTS = """
SELECT receiver AS username, changed_date, changed_time FROM friend_requests
WHERE sender = %s AND status = 'requesting'
ORDER BY changed_date DESC, changed_time DESC, receiver"""

USER_EXISTS = "SELECT username FROM users WHERE username = %s"

# Both rows between two users (the cooldown is checked in Python from changed_date/changed_time).
REQUESTS_BETWEEN = """
SELECT sender, status, changed_date, changed_time
FROM friend_requests
WHERE (sender = %(a)s AND receiver = %(b)s) OR (sender = %(b)s AND receiver = %(a)s)"""

# A first request from sender to receiver (one row per pair) ...
SEND_REQUEST = """
INSERT INTO friend_requests (sender, receiver, status, changed_date, changed_time)
VALUES (%s, %s, 'requesting', %s, %s)"""

# ... or their earlier rejected/removed row set back to 'requesting'.
RESEND_REQUEST = """
UPDATE friend_requests SET status = 'requesting', changed_date = %s, changed_time = %s
WHERE sender = %s AND receiver = %s"""

# Accept or reject: status = 'accepted' / 'rejected'.
ANSWER_REQUEST = """
UPDATE friend_requests SET status = %s, changed_date = %s, changed_time = %s
WHERE sender = %s AND receiver = %s AND status = 'requesting'"""

CANCEL_REQUEST = "DELETE FROM friend_requests WHERE sender = %s AND receiver = %s AND status = 'requesting'"

REMOVE_FRIEND = """
UPDATE friend_requests SET status = 'removed', changed_date = %(d)s, changed_time = %(t)s
WHERE status = 'accepted'
  AND ((sender = %(a)s AND receiver = %(b)s) OR (sender = %(b)s AND receiver = %(a)s))"""

# After unfriending: stop sharing each other's stock lists.
UNSHARE_BETWEEN = """
DELETE FROM holding_access
WHERE character = 'viewer'
  AND ((username = %(a)s AND holding_id IN (SELECT holding_id FROM holding_access
                                            WHERE username = %(b)s AND character = 'owner'))
    OR (username = %(b)s AND holding_id IN (SELECT holding_id FROM holding_access
                                            WHERE username = %(a)s AND character = 'owner')))"""


# -- Stock lists --------------------------------------------------------------

SHARED_HOLDINGS = "SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'"

INSERT_LIST = "INSERT INTO holdings (holding_id, name) VALUES (%s, %s)"

INSERT_OWNER_ACCESS = "INSERT INTO holding_access (username, holding_id, character) VALUES (%s, %s, 'owner')"

LIST_SHARED_WITH = "SELECT username FROM holding_access WHERE holding_id = %s AND character = 'viewer'"

SET_LIST_PUBLIC = "UPDATE holdings SET is_public = %s WHERE holding_id = %s"

RENAME_LIST = "UPDATE holdings SET name = %s WHERE holding_id = %s"

SHARE_LIST = "INSERT INTO holding_access (username, holding_id, character) VALUES (%s, %s, 'viewer')"

UNSHARE_LIST = "DELETE FROM holding_access WHERE username = %s AND holding_id = %s AND character = 'viewer'"

# My lists that are explicitly shared with the friend.
LISTS_SHARED_WITH_FRIEND = """
SELECT h.holding_id, h.name, h.is_public
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
WHERE o.username = %(owner)s AND EXISTS (
    SELECT 1 FROM holding_access v WHERE v.holding_id = h.holding_id
      AND v.username = %(friend)s AND v.character = 'viewer')"""

# Every list user %(u)s can access: their own, shared with them, and public ones.
ACCESSIBLE_LISTS = """
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'"""


# -- Reviews ------------------------------------------------------------------

# The reviews user %(u)s may see.
REVIEWS = _compose("""
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND ({REVIEW_VISIBLE})""", REVIEW_VISIBLE=REVIEW_VISIBLE)

# One review per user per list: insert the first, replace it on later writes.
INSERT_REVIEW = """
INSERT INTO reviews (review_id, author, holding_id, content, created_date, created_time)
VALUES (%s, %s, %s, %s, %s, %s)"""

UPDATE_REVIEW = """
UPDATE reviews SET content = %s, updated_date = %s, updated_time = %s
WHERE review_id = %s"""

REVIEW_EXISTS = "SELECT author, holding_id FROM reviews WHERE review_id = %s"

# Only the review's author or the list's creator can delete it.
DELETE_REVIEW = """
DELETE FROM reviews
WHERE review_id = %(id)s
  AND (author = %(u)s OR EXISTS (
       SELECT 1 FROM holding_access o WHERE o.holding_id = reviews.holding_id
         AND o.username = %(u)s AND o.character = 'owner'))"""


# =============================================================================
# 3. Connection and error handling
# =============================================================================

class DBError(Exception):
    """Raised by query functions when the database can't be reached or a query fails."""


class _PrintingCursor(psycopg.Cursor):
    """Cursor that prints each SQL statement's name and text before running it."""

    def execute(self, query, params=None, **kwargs):
        if PRINT_QUERIES:
            sql = str(query)
            shown, fragments = _COMPOSED.get(sql, (sql, {}))
            print(f"[{_query_name(query)}]")
            print(textwrap.dedent(shown).strip())
            for name, fragment in fragments.items():
                print()
                print(name)
                print(textwrap.dedent(fragment).strip())
            print("-" * 70)
        return super().execute(query, params, **kwargs)


# Banner names for actions whose function name doesn't say it plainly.
_ACTION_NAMES = {"authenticate": "LOGIN", "register_user": "REGISTER"}

_action_depth = threading.local()  # how many query functions this thread is inside


def _banner(text):
    print(f" {text} ".center(70, "-"))


_QUERY_NAMES = None


def _query_name(query):
    """Name of the SQL constant in section 2 that holds this statement, e.g. "HOLDING_SHARES"."""
    global _QUERY_NAMES
    if _QUERY_NAMES is None:  # built on first use, once every constant exists
        _QUERY_NAMES = {}
        for name, value in globals().items():
            if name.isupper() and isinstance(value, str):
                _QUERY_NAMES.setdefault(value, name)
    return _QUERY_NAMES.get(str(query), "unnamed query")


_conn = None
_conn_lock = threading.Lock()


def get_connection():
    """Shared connection to PostgreSQL (through the SSH tunnel), reopened if it was lost."""
    global _conn
    with _conn_lock:
        if _conn is None or _conn.closed or _conn.broken:
            _conn = psycopg.connect(**DB_CONFIG, autocommit=True, row_factory=dict_row,
                                    cursor_factory=_PrintingCursor)
        return _conn


def _db(func):
    """Turn psycopg errors into DBError and mark the function's statements in the printed log."""
    action = _ACTION_NAMES.get(func.__name__, func.__name__.upper().replace("_", " "))

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        depth = getattr(_action_depth, "n", 0)
        outermost = PRINT_QUERIES and depth == 0
        if outermost:
            _banner(f"{action} BEGIN")
        _action_depth.n = depth + 1
        try:
            return func(*args, **kwargs)
        except psycopg.OperationalError as e:
            raise DBError(
                "Can't reach the database. Is the VM on and the tunnel open (gcon, gcdb)?"
            ) from e
        except psycopg.errors.NumericValueOutOfRange:
            raise ValueError("Amount too large: a portfolio can hold at most $21,474,836.47") from None
        except psycopg.Error as e:
            raise DBError(f"Database error: {e}") from e
        finally:
            _action_depth.n = depth
            if outermost:
                _banner(f"{action} END")

    return wrapper


# =============================================================================
# 4. Query functions
# =============================================================================

# -- Conversions ----------------------------------------------------------------

def _cents(dollars):
    """Decimal dollars -> whole cents, as stored in the database."""
    return int((dollars * 100).to_integral_value(ROUND_HALF_UP))


def _dollars(cents):
    """Whole cents from the database -> Decimal dollars with 2 decimal places."""
    return Decimal(cents).scaleb(-2)


def _price(close):
    """A close price (REAL in the database) rounded to cents, as Decimal."""
    return Decimal(close).quantize(_CENT, ROUND_HALF_UP)


def _now():
    """(date, time) of this moment, for the DATE and TIME columns."""
    now = datetime.now()
    return now.date(), now.time()


def _at(day, time):
    """A DATE and a TIME column back into one datetime (None if the date is NULL)."""
    return datetime.combine(day, time) if day is not None else None


def _next_id(conn, statement):
    """A new id: the largest id in the table (from a MAX_..._ID statement) plus one."""
    largest = conn.execute(statement).fetchone()["m"]
    return (largest or 0) + 1


def _same_name(a, b):
    return a.casefold() == b.casefold()


# -- Login / Register ---------------------------------------------------------

def hash_password(password):
    """Salted scrypt hash of a password, stored as "scrypt$n$r$p$salt$hash"."""
    salt = os.urandom(_SALT_BYTES)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    """True if `password` matches a value made by hash_password()."""
    try:
        algorithm, n, r, p, salt_hex, hash_hex = stored.split("$")
        if algorithm != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(hash_hex) // 2,
        )
    except ValueError:  # malformed stored value
        return False
    return hmac.compare_digest(digest.hex(), hash_hex)


@_db
def authenticate(username, password):
    """Return {"username"} if the credentials are valid, else None. Usernames are case-sensitive."""
    row = get_connection().execute(USER_BY_NAME, (username,)).fetchone()
    if row is None or not verify_password(password, row["password"]):
        return None
    return {"username": row["username"]}


@_db
def register_user(username, password):
    """Create a user and their default "Main" portfolio, all in one transaction.

    Raises ValueError if the username is taken or not 3–30 letters, digits or _.
    """
    if not USERNAME_RULE.fullmatch(username or ""):
        raise ValueError("Username: 3–30 letters, digits or _")
    conn = get_connection()
    try:
        with conn.transaction():
            conn.execute(INSERT_USER, (username, hash_password(password)))
            _create_portfolio_rows(conn, username, "Main")
    except psycopg.errors.UniqueViolation:
        raise ValueError("Username already exists") from None
    return {"username": username}


# -- Stocks -------------------------------------------------------------------

@_db
def get_stock_symbols():
    """Every symbol in the stocks table."""
    return [r["symbol"] for r in get_connection().execute(STOCK_SYMBOLS).fetchall()]


@_db
def search_stocks(prefix=""):
    """Each symbol starting with `prefix` (any case), with its latest close, previous close and row count."""
    prefix = (prefix or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9.\-]*", prefix):  # no symbol contains anything else
        return []
    pattern = prefix + "%"
    conn = get_connection()
    rows = conn.execute(SEARCH_STOCKS, (pattern,)).fetchall()
    previous = {r["symbol"]: r["prev_close"] for r in conn.execute(PREVIOUS_CLOSES, (pattern,))}
    for row in rows:
        row["prev_close"] = previous.get(row["symbol"])
    return rows


@_db
def get_latest_date():
    """Most recent date in the stocks table (end of the preset intervals)."""
    return get_connection().execute(LATEST_DATE).fetchone()["d"]


@_db
def get_earliest_date(symbol=None):
    """Oldest date in the stocks table, for one symbol or for all."""
    if symbol is None:
        return get_connection().execute(EARLIEST_DATE).fetchone()["d"]
    return get_connection().execute(EARLIEST_DATE_OF_SYMBOL, (symbol,)).fetchone()["d"]


@_db
def get_latest_price(symbol):
    """{"close", "date", "prev_close"} for a symbol, or None if the symbol is unknown."""
    rows = get_connection().execute(LAST_TWO_CLOSES, (symbol,)).fetchall()
    if not rows:
        return None
    return {
        "close": rows[0]["close"],
        "date": rows[0]["timestamp"],
        "prev_close": rows[1]["close"] if len(rows) > 1 else None,
    }


@_db
def get_stock_history(symbol, start, end):
    """Daily rows (date, open, high, low, close, volume) between start and end, oldest first."""
    return get_connection().execute(STOCK_HISTORY, (symbol, start, end)).fetchall()


@_db
def stock_day_exists(symbol, day):
    """True if the stocks table already has a row for (symbol, day)."""
    return _stock_day_exists(get_connection(), symbol, day)


def _stock_day_exists(conn, symbol, day):
    return bool(conn.execute(STOCK_HISTORY, (symbol, day, day)).fetchall())


def _symbol_exists(conn, symbol):
    """Is the symbol in the stocks table? (It has a latest close.)"""
    return bool(conn.execute(LAST_TWO_CLOSES, (symbol,)).fetchall())


@_db
def add_stock_data(symbol, day, open_, high, low, close, volume, overwrite=False):
    """Record one day of stock data. With overwrite=True an existing row for that day is replaced."""
    conn = get_connection()
    with conn.transaction():
        exists = _stock_day_exists(conn, symbol, day)
        if exists and not overwrite:
            raise ValueError(f"{symbol} already has data for {day}")
        if exists:
            conn.execute(UPDATE_STOCK_DAY, (open_, high, low, close, volume, symbol, day))
        else:
            conn.execute(INSERT_STOCK_DAY, (symbol, day, open_, high, low, close, volume))
        # Same transaction, so the cached statistics never lag behind the stocks table.
        _refresh_statistics_views(conn)
    return True


def _next_weekdays(day, count):
    """The `count` weekdays after `day` (the trading days a prediction covers)."""
    days = []
    while len(days) < count:
        day += timedelta(days=1)
        if day.weekday() < 5:
            days.append(day)
    return days


@_db
def predict_prices(symbol, trading_days=PREDICTION_DAYS):
    """Predicted closes for the next `trading_days` trading days (linear regression on the last 63 closes)."""
    rows = get_connection().execute(RECENT_CLOSES, (symbol,)).fetchall()
    rows.reverse()  # oldest first
    n = len(rows)
    if n < 3:
        return []

    x = list(range(n))
    y = [r["close"] for r in rows]
    slope, intercept = statistics.linear_regression(x, y)

    days = _next_weekdays(rows[-1]["timestamp"], trading_days)
    # The line can drop below $0 far ahead for a falling stock; a price can't, so stop at 0.
    return [{"date": day, "predicted": max(0.0, intercept + slope * (n - 1 + k))}
            for k, day in enumerate(days, start=1)]


# -- Portfolios ---------------------------------------------------------------

def _check_positive_money(amount, what="Amount"):
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError(f"{what} must be greater than 0")
    if amount.as_tuple().exponent < -2:
        raise ValueError(f"{what}: at most 2 decimal places")
    if amount > MAX_AMOUNT:
        raise ValueError(f"{what}: at most ${MAX_AMOUNT:,.2f}")
    return amount


def _check_shares(shares):
    if not isinstance(shares, int) or isinstance(shares, bool) or shares <= 0:
        raise ValueError("Shares must be a whole number greater than 0")
    return shares


def _check_name(name):
    name = (name or "").strip()
    if not 1 <= len(name) <= 50:
        raise ValueError("Name must be 1–50 characters")
    return name


def _portfolio(row):
    """A PORTFOLIOS row with its cash in dollars."""
    return {**row, "cash": _dollars(row["cash"])}


def _portfolio_rows(conn, username):
    """The user's PORTFOLIOS rows, cash in dollars."""
    return [_portfolio(r) for r in conn.execute(PORTFOLIOS, (username,)).fetchall()]


def _owned_portfolio_row(conn, username, portfolio_id):
    """{"portfolio_id", "name", "cash", "holding_id"} of the user's portfolio, or ValueError."""
    for p in _portfolio_rows(conn, username):
        if p["portfolio_id"] == portfolio_id:
            return p
    raise ValueError("Portfolio not found")


def _portfolio_name_taken(conn, username, name, portfolio_id=None):
    """Does the user have another portfolio with this name (ignoring case)?"""
    return any(_same_name(p["name"], name) and p["portfolio_id"] != portfolio_id
               for p in _portfolio_rows(conn, username))


def _create_portfolio_rows(conn, username, name):
    """Insert a portfolio, its holding and the holder access row. Returns the portfolio_id."""
    portfolio_id = _next_id(conn, MAX_PORTFOLIO_ID)
    conn.execute(INSERT_PORTFOLIO, (portfolio_id, username, name))
    holding_id = _next_id(conn, MAX_HOLDING_ID)
    conn.execute(INSERT_HOLDING, (holding_id,))
    conn.execute(INSERT_HOLDER_ACCESS, (username, holding_id, portfolio_id))
    return portfolio_id


def _shares_held(conn, holding_id, symbol):
    """Shares of `symbol` in the holding (0 if it has none)."""
    for h in conn.execute(HOLDING_SHARES, (holding_id,)):
        if h["symbol"] == symbol:
            return h["shares"]
    return 0


def _put_shares(conn, holding_id, symbol, shares, add):
    """Give the holding `shares` of `symbol`: added to what it has (add=True) or replacing it."""
    if _shares_held(conn, holding_id, symbol) == 0:
        conn.execute(INSERT_HOLDING_STOCK, (holding_id, symbol, shares))
    else:
        conn.execute(ADD_SHARES if add else SET_SHARES, (shares, holding_id, symbol))


def _add_transaction(conn, holding_id, kind, amount, symbol=None, shares=None):
    """Log a transaction. amount is the signed change to cash, in dollars."""
    day, time = _now()
    conn.execute(INSERT_TRANSACTION, (_next_id(conn, MAX_TRANSACTION_ID), holding_id, symbol,
                                      shares, day, time, kind, _cents(amount)))


def _holding_rows(conn, holding_id):
    """Stocks in a holding, valued at each stock's latest close:
    [{"symbol", "shares", "last_close", "close_date", "market_value"}], by symbol."""
    latest = {r["symbol"]: r for r in conn.execute(HOLDING_LATEST_CLOSES, (holding_id,))}
    rows = []
    for h in conn.execute(HOLDING_SHARES, (holding_id,)):
        close = latest.get(h["symbol"])
        last_close = _price(close["close"]) if close and close["close"] is not None else None
        rows.append({
            "symbol": h["symbol"],
            "shares": h["shares"],
            "last_close": last_close,
            "close_date": close["timestamp"] if close else None,
            "market_value": h["shares"] * last_close if last_close is not None else None,
        })
    return rows


def _with_value(conn, portfolio):
    """Add holdings_value (Σ shares × latest close), stock_count, prices_as_of (the newest price
    date used) and total_value (cash + holdings_value)."""
    items = _holding_rows(conn, portfolio["holding_id"])
    holdings_value = sum((i["market_value"] or 0 for i in items), Decimal("0"))
    dates = [i["close_date"] for i in items if i["close_date"] is not None]
    return {
        **portfolio,
        "holdings_value": holdings_value,
        "stock_count": len(items),
        "prices_as_of": max(dates) if dates else None,
        "total_value": portfolio["cash"] + holdings_value,
    }


@_db
def get_portfolios(username):
    """All of the user's portfolios with cash, holdings value, total value and stock count."""
    conn = get_connection()
    return [_with_value(conn, p) for p in _portfolio_rows(conn, username)]


@_db
def get_portfolio(username, portfolio_id):
    """One portfolio summary, or None if it doesn't exist or isn't the user's."""
    conn = get_connection()
    try:
        return _with_value(conn, _owned_portfolio_row(conn, username, portfolio_id))
    except ValueError:
        return None


@_db
def create_portfolio(username, name):
    """Create an empty portfolio ($0 cash) and its holding. Returns the new portfolio_id."""
    name = _check_name(name)
    conn = get_connection()
    with conn.transaction():
        if _portfolio_name_taken(conn, username, name):
            raise ValueError(f'You already have a portfolio named "{name}"')
        return _create_portfolio_rows(conn, username, name)


@_db
def rename_portfolio(username, portfolio_id, name):
    name = _check_name(name)
    conn = get_connection()
    with conn.transaction():
        _owned_portfolio_row(conn, username, portfolio_id)
        if _portfolio_name_taken(conn, username, name, portfolio_id):
            raise ValueError(f'You already have a portfolio named "{name}"')
        conn.execute(RENAME_PORTFOLIO, (name, portfolio_id))


@_db
def delete_portfolio(username, portfolio_id):
    """Allowed only for an empty portfolio (no stocks, $0 cash), and never the user's last one."""
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id)
        if len(_portfolio_rows(conn, username)) <= 1:
            raise ValueError("You can't delete your only portfolio")
        if conn.execute(HOLDING_SHARES, (p["holding_id"],)).fetchall() or p["cash"] != 0:
            raise ValueError("Sell all holdings and move all cash out before deleting")
        conn.execute(DELETE_HOLDING, (p["holding_id"],))
        conn.execute(DELETE_PORTFOLIO, (portfolio_id,))


@_db
def get_holdings(username, portfolio_id):
    """Stocks in a portfolio, valued at each stock's latest close."""
    conn = get_connection()
    return _holding_rows(conn, _owned_portfolio_row(conn, username, portfolio_id)["holding_id"])


@_db
def deposit(username, portfolio_id, amount):
    """Deposit from an external bank account."""
    amount = _check_positive_money(amount)
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id)
        conn.execute(ADD_CASH, (_cents(amount), portfolio_id))
        _add_transaction(conn, p["holding_id"], "deposit", amount)


def _remove_cash(conn, portfolio, amount):
    """Take `amount` out of the portfolio's cash. CHECK (cash >= 0) rejects the UPDATE if another
    action spent the money since `portfolio` was read; that becomes "Insufficient cash"."""
    if amount > portfolio["cash"]:
        raise ValueError(f"Insufficient cash in {portfolio['name']}: have ${portfolio['cash']:,.2f}")
    try:
        conn.execute(REMOVE_CASH, (_cents(amount), portfolio["portfolio_id"]))
    except psycopg.errors.CheckViolation:
        raise ValueError(f"Insufficient cash in {portfolio['name']}") from None


@_db
def withdraw(username, portfolio_id, amount):
    """Withdraw to an external bank account."""
    amount = _check_positive_money(amount)
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id)
        _remove_cash(conn, p, amount)
        _add_transaction(conn, p["holding_id"], "withdraw", -amount)


@_db
def transfer(username, from_portfolio_id, to_portfolio_id, amount):
    """Move cash between two of the user's portfolios."""
    amount = _check_positive_money(amount)
    if from_portfolio_id == to_portfolio_id:
        raise ValueError("Source and destination must differ")
    conn = get_connection()
    with conn.transaction():
        src = _owned_portfolio_row(conn, username, from_portfolio_id)
        dst = _owned_portfolio_row(conn, username, to_portfolio_id)
        # Update in id order so two opposite transfers can't deadlock.
        if from_portfolio_id < to_portfolio_id:
            _remove_cash(conn, src, amount)
            conn.execute(ADD_CASH, (_cents(amount), to_portfolio_id))
        else:
            conn.execute(ADD_CASH, (_cents(amount), to_portfolio_id))
            _remove_cash(conn, src, amount)
        _add_transaction(conn, src["holding_id"], "transfer", -amount)
        _add_transaction(conn, dst["holding_id"], "transfer", amount)


# -- Transactions -------------------------------------------------------------

@_db
def get_transactions(username, portfolio_id):
    """All transactions of a portfolio, newest first, with the cash balance after each."""
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, portfolio_id)
    rows = []
    cash_after = p["cash"]  # the newest transaction left the cash as it is now
    for t in conn.execute(TRANSACTIONS, (p["holding_id"],)):
        amount = _dollars(t["amount"])
        price = None
        if t["shares"] is not None:
            price = (abs(amount) / t["shares"]).quantize(_CENT, ROUND_HALF_UP)
        rows.append({
            "transaction_id": t["transaction_id"],
            "timestamp": _at(t["made_date"], t["made_time"]),
            "type": t["type"].upper(),
            "symbol": t["symbol"],
            "shares": t["shares"],
            "amount": amount,
            "price": price,
            "cash_after": cash_after,
        })
        cash_after -= amount  # undo it: the cash before this transaction
    return rows


@_db
def get_shares_held(username, portfolio_id, symbol):
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, portfolio_id)
    return _shares_held(conn, p["holding_id"], symbol)


@_db
def buy_stock(username, portfolio_id, symbol, shares, price):
    """Spend shares x price of the portfolio's cash on a stock."""
    shares = _check_shares(shares)
    price = _check_positive_money(price, "Price")
    cost = price * shares
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id)
        if not _symbol_exists(conn, symbol):
            raise ValueError(f"Unknown stock symbol {symbol}")
        if cost > p["cash"]:
            raise ValueError(f"Insufficient cash: need ${cost:,.2f}, have ${p['cash']:,.2f}")
        _remove_cash(conn, p, cost)
        _put_shares(conn, p["holding_id"], symbol, shares, add=True)
        _add_transaction(conn, p["holding_id"], "buy", -cost, symbol, shares)


@_db
def sell_stock(username, portfolio_id, symbol, shares, price):
    """Sell shares of a stock the portfolio holds; the money goes into its cash."""
    shares = _check_shares(shares)
    price = _check_positive_money(price, "Price")
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id)
        held = _shares_held(conn, p["holding_id"], symbol)
        if shares > held:
            raise ValueError(f"You only hold {held} shares of {symbol}")
        # Another action sold some of these shares since they were read.
        try:
            if shares == held:
                changed = conn.execute(DELETE_HOLDING_STOCK, (p["holding_id"], symbol)).rowcount
            else:
                changed = conn.execute(REMOVE_SHARES, (shares, p["holding_id"], symbol)).rowcount
        except psycopg.errors.CheckViolation:
            changed = 0
        if changed == 0:
            raise ValueError(f"You no longer hold {shares} shares of {symbol}")
        conn.execute(ADD_CASH, (_cents(price * shares), portfolio_id))
        _add_transaction(conn, p["holding_id"], "sell", price * shares, symbol, shares)


# -- Statistics ---------------------------------------------------------------

def _refresh_statistics_views(conn):
    """Refresh the two materialized views that cache the daily returns, in order."""
    conn.execute(REFRESH_STOCK_RETURNS)
    conn.execute(REFRESH_MARKET_RETURNS)


@_db
def refresh_statistics_views():
    """Refresh the statistics cache from the stocks table. Adding daily data already refreshes it."""
    conn = get_connection()
    with conn.transaction():
        _refresh_statistics_views(conn)


@_db
def get_statistics(username, subject_type, subject_id, start, end):
    """COV and Beta of each stock and the covariance/correlation matrix, over [start, end]."""
    if start >= end:
        raise ValueError("Start date must be before end date")
    conn = get_connection()
    if subject_type == "portfolio":
        p = _owned_portfolio_row(conn, username, subject_id)
    elif subject_type == "stock_list":
        p = _list_access(conn, username, subject_id)
    else:
        raise ValueError(f"Unknown subject type {subject_type}")
    if conn.execute(TRADING_DAYS_BETWEEN, (start, end)).fetchone()["n"] < 2:
        raise ValueError("Not enough data in this interval (need at least 2 trading days)")

    params = {"holding_id": p["holding_id"], "start": start, "end": end}
    holding = conn.execute(HOLDING_SHARES, (p["holding_id"],)).fetchall()
    closes = {r["symbol"]: r for r in conn.execute(CLOSE_STATS, params)}
    market = {r["symbol"]: r for r in conn.execute(MARKET_STATS, params)}
    pairs = conn.execute(PAIR_STATS, params).fetchall()

    stocks = [_stock_statistics(h["symbol"], h["shares"], closes.get(h["symbol"]), market.get(h["symbol"]))
              for h in holding]
    return {
        "name": p["name"],
        "computed_at": datetime.now(),
        "symbols": [s["symbol"] for s in stocks],
        "stocks": stocks,
        "covariance": {(r["a"], r["b"]): r["covariance"] for r in pairs},
        "correlation": {(r["a"], r["b"]): r["correlation"] for r in pairs},
    }


def _stock_statistics(symbol, shares, closes, market):
    """One row of the statistics table: mean_close, std_dev, cov and beta of a stock."""
    mean = closes["mean_close"] if closes else None
    std_dev = closes["std_dev"] if closes else None
    beta = None
    if market and market["cov_rm"] is not None and market["var_m"]:
        beta = market["cov_rm"] / market["var_m"]
    return {
        "symbol": symbol,
        "shares": shares,
        "mean_close": mean,
        "std_dev": std_dev,
        "cov": std_dev / mean if std_dev is not None and mean else None,
        "beta": beta,
        "observations": closes["n"] if closes else 0,
    }


# -- Home ---------------------------------------------------------------------

@_db
def get_home_summary(username):
    """Net worth over all portfolios, plus counts of stock lists and pending friend requests."""
    portfolios = get_portfolios(username)
    conn = get_connection()
    return {
        "net_worth": sum((p["total_value"] for p in portfolios), Decimal("0")),
        "portfolio_count": len(portfolios),
        "stock_list_count": len(_own_lists(conn, username)),
        "pending_requests": len(conn.execute(INCOMING_REQUESTS, (username,)).fetchall()),
    }


# -- Friends ------------------------------------------------------------------

def _require_friend(conn, username, friend):
    friends = [r["username"] for r in conn.execute(FRIENDS, {"u": username})]
    if friend not in friends:
        raise ValueError(f"{friend} is not your friend")


def _people(rows, when):
    """[{"username", when}] from rows with username, changed_date and changed_time."""
    return [{"username": r["username"], when: _at(r["changed_date"], r["changed_time"])} for r in rows]


@_db
def get_friends(username):
    """[{"username", "since"}] of the user's friends, alphabetical (ignoring case)."""
    rows = get_connection().execute(FRIENDS, {"u": username}).fetchall()
    return sorted(_people(rows, "since"), key=lambda r: r["username"].casefold())


@_db
def get_incoming_requests(username):
    """[{"username", "sent_at"}] of pending requests sent to the user, newest first."""
    return _people(get_connection().execute(INCOMING_REQUESTS, (username,)).fetchall(), "sent_at")


@_db
def get_outgoing_requests(username):
    """[{"username", "sent_at"}] of the user's own pending requests, newest first."""
    return _people(get_connection().execute(OUTGOING_REQUESTS, (username,)).fetchall(), "sent_at")


@_db
def send_friend_request(username, other):
    """Send a request to `other` (exact username). Returns their username."""
    conn = get_connection()
    try:
        with conn.transaction():
            row = conn.execute(USER_EXISTS, ((other or "").strip(),)).fetchone()
            if row is None:
                raise ValueError("User not found")
            other = row["username"]
            if other == username:
                raise ValueError("You can't befriend yourself")

            rows = conn.execute(REQUESTS_BETWEEN, {"a": username, "b": other}).fetchall()
            mine = next((r for r in rows if r["sender"] == username), None)
            theirs = next((r for r in rows if r["sender"] == other), None)

            if any(r["status"] == "accepted" for r in rows):
                raise ValueError(f"You are already friends with {other}")
            if mine and mine["status"] == "requesting":
                raise ValueError(f"Request already sent to {other}")
            if theirs and theirs["status"] == "requesting":
                raise ValueError(f"{other} has already sent you a request — accept it in the Incoming tab")
            # Cooldown: after they rejected me (only I wait), or after a removal either way (both wait).
            now = datetime.now()
            waits = [COOLDOWN - (now - _at(r["changed_date"], r["changed_time"])) for r in rows
                     if r["status"] == "removed" or (r is mine and r["status"] == "rejected")]
            waits = [w for w in waits if w.total_seconds() > 0]
            if waits:
                seconds = math.ceil(max(waits).total_seconds())
                raise ValueError(f"You can send a new request to {other} in {seconds // 60}:{seconds % 60:02d}")

            day, time = now.date(), now.time()
            if mine:
                conn.execute(RESEND_REQUEST, (day, time, username, other))
            else:
                conn.execute(SEND_REQUEST, (username, other, day, time))
    except psycopg.errors.UniqueViolation:  # the same request was just sent from elsewhere
        raise ValueError(f"Request already sent to {other}") from None
    return other


def _answer_request(username, sender, status):
    day, time = _now()
    if get_connection().execute(ANSWER_REQUEST, (status, day, time, sender, username)).rowcount == 0:
        raise ValueError(f"No pending request from {sender}")


@_db
def accept_friend_request(username, sender):
    _answer_request(username, sender, "accepted")


@_db
def reject_friend_request(username, sender):
    """Reject a request; the sender must wait 5 minutes before asking again."""
    _answer_request(username, sender, "rejected")


@_db
def cancel_friend_request(username, receiver):
    """Withdraw one of the user's own pending requests (no cooldown)."""
    if get_connection().execute(CANCEL_REQUEST, (username, receiver)).rowcount == 0:
        raise ValueError(f"No pending request to {receiver}")


@_db
def remove_friend(username, friend):
    """End a friendship. Both users wait 5 minutes before a new request, and the stock lists
    they shared with each other stop being shared."""
    conn = get_connection()
    day, time = _now()
    with conn.transaction():
        if conn.execute(REMOVE_FRIEND, {"a": username, "b": friend, "d": day, "t": time}).rowcount == 0:
            raise ValueError(f"{friend} is not your friend")
        conn.execute(UNSHARE_BETWEEN, {"a": username, "b": friend})


# -- Stock lists --------------------------------------------------------------

def _labelled(conn, rows, username=None):
    """Add "visibility" (PUBLIC / SHARED / PRIVATE) to list rows, and "is_owner" when they have an
    owner and a username is given."""
    shared = {r["holding_id"] for r in conn.execute(SHARED_HOLDINGS)}
    out = []
    for row in rows:
        row = dict(row)
        row["visibility"] = ("PUBLIC" if row["is_public"]
                             else "SHARED" if row["holding_id"] in shared else "PRIVATE")
        if username is not None and "owner" in row:
            row["is_owner"] = row["owner"] == username
        out.append(row)
    return out


def _by_name(rows):
    return sorted(rows, key=lambda r: r["name"].casefold())


def _accessible_lists(conn, username):
    """ACCESSIBLE_LISTS rows: every list the user can access."""
    return conn.execute(ACCESSIBLE_LISTS, {"u": username}).fetchall()


def _own_lists(conn, username):
    """The lists the user created."""
    return [r for r in _accessible_lists(conn, username) if r["owner"] == username]


def _list_access(conn, username, holding_id, owner_only=False):
    """The list as the user may see it, or ValueError if they can't access it."""
    row = next((r for r in _accessible_lists(conn, username) if r["holding_id"] == holding_id), None)
    if row is None:
        raise ValueError("You do not have access to this list")
    [row] = _labelled(conn, [row], username)
    if owner_only and not row["is_owner"]:
        raise ValueError("Only the list's creator can change it")
    return row


def _list_name_taken(conn, username, name, holding_id=None):
    """Does the user have another list with this name (ignoring case)?"""
    return any(_same_name(r["name"], name) and r["holding_id"] != holding_id
               for r in _own_lists(conn, username))


@_db
def create_stock_list(username, name):
    """A new private, empty stock list. Returns its holding_id."""
    name = _check_name(name)
    conn = get_connection()
    with conn.transaction():
        if _list_name_taken(conn, username, name):
            raise ValueError(f'You already have a stock list named "{name}"')
        holding_id = _next_id(conn, MAX_HOLDING_ID)
        conn.execute(INSERT_LIST, (holding_id, name))
        conn.execute(INSERT_OWNER_ACCESS, (username, holding_id))
    return holding_id


@_db
def get_my_stock_lists(username):
    """[{"holding_id", "name", "is_public", "visibility"}] of the lists the user created."""
    conn = get_connection()
    return _by_name(_labelled(conn, _own_lists(conn, username)))


@_db
def get_stock_list(username, holding_id):
    """The list plus its stock count, market value and review count; None if not accessible."""
    conn = get_connection()
    try:
        info = _list_access(conn, username, holding_id)
    except ValueError:
        return None
    shared_with = []
    if info["is_owner"]:
        shared_with = sorted((r["username"] for r in conn.execute(LIST_SHARED_WITH, (holding_id,))),
                             key=str.casefold)
    return {**info, **_list_totals(conn, username, holding_id), "shared_with": shared_with}


def _list_totals(conn, username, holding_id):
    """{"stock_count", "market_value", "review_count"} of a list. review_count counts the reviews
    this user can see (all of them for the list's creator)."""
    items = _holding_rows(conn, holding_id)
    return {
        "stock_count": len(items),
        "market_value": sum((i["market_value"] or 0 for i in items), Decimal("0")),
        "review_count": len(_visible_reviews(conn, username, holding_id)),
    }


@_db
def get_stock_list_items(username, holding_id):
    """Stocks in a list (same shape as get_holdings), for anyone who can access it."""
    conn = get_connection()
    _list_access(conn, username, holding_id)
    return _holding_rows(conn, holding_id)


@_db
def set_stock_list_item(username, holding_id, symbol, shares, add=False):
    """Put `shares` of `symbol` in the list, replacing its count (or adding to it with add=True)."""
    shares = _check_shares(shares)
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        if not _symbol_exists(conn, symbol):
            raise ValueError(f"Unknown stock symbol {symbol}")
        _put_shares(conn, holding_id, symbol, shares, add)


@_db
def remove_stock_list_item(username, holding_id, symbol):
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        if conn.execute(DELETE_HOLDING_STOCK, (holding_id, symbol)).rowcount == 0:
            raise ValueError(f"{symbol} is not in this list")


@_db
def set_stock_list_public(username, holding_id, is_public):
    """Make a list public or not. Explicit shares are kept either way."""
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        conn.execute(SET_LIST_PUBLIC, (bool(is_public), holding_id))


@_db
def rename_stock_list(username, holding_id, name):
    name = _check_name(name)
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        if _list_name_taken(conn, username, name, holding_id):
            raise ValueError(f'You already have a stock list named "{name}"')
        conn.execute(RENAME_LIST, (name, holding_id))


@_db
def delete_stock_list(username, holding_id):
    """Delete a list with its items, shares and reviews (all cascade)."""
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        conn.execute(DELETE_HOLDING, (holding_id,))


@_db
def share_stock_list(username, holding_id, friend):
    """Share one of the user's lists with a current friend."""
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        _require_friend(conn, username, friend)
        if friend in [r["username"] for r in conn.execute(LIST_SHARED_WITH, (holding_id,))]:
            raise ValueError(f"Already shared with {friend}")
        conn.execute(SHARE_LIST, (friend, holding_id))


@_db
def unshare_stock_list(username, holding_id, friend):
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        if conn.execute(UNSHARE_LIST, (friend, holding_id)).rowcount == 0:
            raise ValueError(f"This list is not shared with {friend}")


def _lists_with_review_flags(conn, rows, viewer):
    """Add "visibility", "stock_count" and "my_review" (has `viewer` reviewed it?), by name."""
    out = []
    for row in _labelled(conn, rows):
        row["stock_count"] = len(conn.execute(HOLDING_SHARES, (row["holding_id"],)).fetchall())
        row["my_review"] = _my_review(conn, viewer, row["holding_id"]) is not None
        out.append(row)
    return _by_name(out)


@_db
def get_friend_lists(username, friend):
    """Lists the friend created that are shared with the user or public."""
    conn = get_connection()
    _require_friend(conn, username, friend)
    rows = [r for r in _accessible_lists(conn, username) if r["owner"] == friend]
    return _lists_with_review_flags(conn, rows, username)


@_db
def get_lists_shared_with(username, friend):
    """The user's own lists that are explicitly shared with the friend."""
    conn = get_connection()
    _require_friend(conn, username, friend)
    rows = conn.execute(LISTS_SHARED_WITH_FRIEND, {"owner": username, "friend": friend}).fetchall()
    return _lists_with_review_flags(conn, rows, username)


@_db
def get_stock_lists(username, show="all", search=""):
    """Every stock list the user can access: their own, shared with them, and public ones."""
    shown = {
        "all": lambda r: True,
        "mine": lambda r: r["owner"] == username,
        # Not public and not mine: the user can only see it because it is shared with them.
        "shared": lambda r: not r["is_public"] and r["owner"] != username,
        "public": lambda r: r["is_public"],
    }
    if show not in shown:
        raise ValueError(f"Unknown filter {show}")
    search = (search or "").strip().casefold()
    conn = get_connection()
    rows = [r for r in _accessible_lists(conn, username)
            if shown[show](r) and search in r["name"].casefold()]
    rows = [{**row, **_list_totals(conn, username, row["holding_id"])}
            for row in _labelled(conn, rows, username)]
    return sorted(rows, key=lambda r: (r["name"].casefold(), r["owner"].casefold()))


# -- Reviews ------------------------------------------------------------------

def _review(row):
    """A review row with created_at and updated_at (None if never edited) as datetimes."""
    return {
        "review_id": row["review_id"],
        "author": row["author"],
        "content": row["content"],
        "created_at": _at(row["created_date"], row["created_time"]),
        "updated_at": _at(row["updated_date"], row["updated_time"]),
    }


def _visible_reviews(conn, username, holding_id):
    """REVIEWS rows: the reviews of the list the user may see."""
    return conn.execute(REVIEWS, {"u": username, "id": holding_id}).fetchall()


def _my_review(conn, username, holding_id):
    """The user's own REVIEWS row for the list, or None."""
    return next((r for r in _visible_reviews(conn, username, holding_id) if r["author"] == username), None)


@_db
def get_reviews(username, holding_id):
    """The reviews of a list the user may see, newest first."""
    conn = get_connection()
    info = _list_access(conn, username, holding_id)
    rows = [_review(r) for r in _visible_reviews(conn, username, holding_id)]
    for row in rows:
        row["can_delete"] = row["author"] == username or info["is_owner"]
    # Newest first: by the time of the last edit, or of writing if never edited.
    rows.sort(key=lambda r: (r["updated_at"] or r["created_at"], r["review_id"]), reverse=True)
    return rows


@_db
def get_my_review(username, holding_id):
    """The user's own review of a list, or None."""
    conn = get_connection()
    _list_access(conn, username, holding_id)
    row = _my_review(conn, username, holding_id)
    return _review(row) if row else None


@_db
def save_review(username, holding_id, content):
    """Write the user's review of a list, or replace the text of the one they already wrote."""
    content = (content or "").strip()
    if not content:
        raise ValueError("Review cannot be empty")
    if len(content) > MAX_REVIEW:
        raise ValueError(f"Review must be at most {MAX_REVIEW} characters")
    conn = get_connection()
    day, time = _now()
    with conn.transaction():
        _list_access(conn, username, holding_id)
        mine = _my_review(conn, username, holding_id)
        if mine is None:
            conn.execute(INSERT_REVIEW, (_next_id(conn, MAX_REVIEW_ID), username, holding_id,
                                         content, day, time))
        else:
            conn.execute(UPDATE_REVIEW, (content, day, time, mine["review_id"]))


@_db
def delete_review(username, review_id):
    """Delete a review: allowed for its author and for the list's creator."""
    conn = get_connection()
    with conn.transaction():
        if conn.execute(REVIEW_EXISTS, (review_id,)).fetchone() is None:
            raise ValueError("Review not found")
        if conn.execute(DELETE_REVIEW, {"id": review_id, "u": username}).rowcount == 0:
            raise ValueError("You can't delete this review")
