"""All database access for the app.

Screens import functions from this module and never run SQL themselves.

Layout of this file:
  1. Settings and constants
  2. SQL — every statement the app runs, grouped by screen. Start here to read the queries.
  3. Connection and error handling
  4. Query functions, in the same order as the SQL groups. They only pick a statement from
     section 2, pass its parameters and apply the rules that need Python.

Tables are described in skills/SCHEMA.md. Stock prices come from the `stocks` table
(the 5-year historic data plus any daily data added in the app).
"""

import functools
import hashlib
import hmac
import json
import math
import os
import textwrap
import threading
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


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

PREDICTION_METHODS = {
    "linear": "Linear trend (1-year regression)",
    "drift": "Recent drift (3-month average return)",
}

STOCK_LIST_FILTERS = {"all": "All", "mine": "Mine", "shared": "Shared with me", "public": "Public"}

MAX_REVIEW = 4000          # characters
COOLDOWN = "5 minutes"     # wait after a rejected request or a removed friend

PRINT_QUERIES = True       # print every SQL statement as it runs (see _PrintingCursor)

# scrypt settings: 2^14 iterations of memory-hard hashing (about 50 ms per hash).
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_SALT_BYTES = 16


# =============================================================================
# 2. SQL
#
# Parameters are passed by psycopg (%s or %(name)s), never pasted into the text.
# A few statements share a fragment (e.g. VISIBILITY); those fragments are defined first
# and combined here, so each constant below is the complete statement that runs.
# =============================================================================

# -- Shared fragments ---------------------------------------------------------

# Latest close of stock `hs.symbol`, joined as `lc` (used for present market value).
LATEST_CLOSE_JOIN = """
LEFT JOIN LATERAL (SELECT s.close, s.timestamp FROM stocks AS s
                   WHERE s.symbol = hs.symbol
                   ORDER BY s.timestamp DESC LIMIT 1) AS lc ON TRUE"""

# PRIVATE / SHARED / PUBLIC tag of stock list `h` (a holdings row).
VISIBILITY = """
    CASE WHEN h.is_public THEN 'PUBLIC'
         WHEN EXISTS (SELECT 1 FROM holding_access AS x
                      WHERE x.holding_id = h.holding_id AND x.character = 'viewer') THEN 'SHARED'
         ELSE 'PRIVATE' END"""

# Can user %(u)s see review `r` of list `h`? (DESIGN_DOC 7.3) Yes on a public list or for the
# list's creator; otherwise only their own review.
REVIEW_VISIBLE = """
    (h.is_public OR r.author = %(u)s
     OR EXISTS (SELECT 1 FROM holding_access AS ro WHERE ro.holding_id = h.holding_id
                AND ro.username = %(u)s AND ro.character = 'owner'))"""


# -- S1 Login / Register ------------------------------------------------------

USER_BY_NAME = "SELECT username, password FROM users WHERE lower(username) = lower(%s)"

INSERT_USER = "INSERT INTO users (username, password) VALUES (%s, %s)"


# -- S6 / S8 Stocks -----------------------------------------------------------

STOCK_SYMBOLS = "SELECT DISTINCT symbol FROM stocks ORDER BY symbol"

SYMBOL_EXISTS = "SELECT 1 FROM stocks WHERE symbol = %s LIMIT 1"

# Each symbol starting with a prefix, with its latest close, the close before it and its row count.
SEARCH_STOCKS = """
SELECT c.symbol, c.latest_date, s.close AS latest_close, p.close AS prev_close, c.data_points
FROM (SELECT symbol, MAX(timestamp) AS latest_date, COUNT(*) AS data_points
      FROM stocks
      WHERE symbol ILIKE %s
      GROUP BY symbol) AS c
JOIN stocks AS s ON s.symbol = c.symbol AND s.timestamp = c.latest_date
LEFT JOIN LATERAL (SELECT close FROM stocks
                   WHERE symbol = c.symbol AND timestamp < c.latest_date
                   ORDER BY timestamp DESC LIMIT 1) AS p ON TRUE
ORDER BY c.symbol"""

LATEST_DATE = "SELECT MAX(timestamp) AS d FROM stocks"

EARLIEST_DATE = "SELECT MIN(timestamp) AS d FROM stocks"

EARLIEST_DATE_OF_SYMBOL = "SELECT MIN(timestamp) AS d FROM stocks WHERE symbol = %s"

LAST_TWO_CLOSES = "SELECT timestamp, close FROM stocks WHERE symbol = %s ORDER BY timestamp DESC LIMIT 2"

STOCK_HISTORY = """
SELECT timestamp AS date, open, high, low, close, volume
FROM stocks
WHERE symbol = %s AND timestamp BETWEEN %s AND %s
ORDER BY timestamp"""

STOCK_DAY_EXISTS = "SELECT 1 FROM stocks WHERE symbol = %s AND timestamp = %s"

# New daily data goes into the same table as the historic data (the unified view).
INSERT_STOCK_DAY = """
INSERT INTO stocks (symbol, timestamp, open, high, low, close, volume)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (symbol, timestamp) DO NOTHING"""

OVERWRITE_STOCK_DAY = """
INSERT INTO stocks (symbol, timestamp, open, high, low, close, volume)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (symbol, timestamp) DO UPDATE
SET open = EXCLUDED.open, high = EXCLUDED.high, low = EXCLUDED.low,
    close = EXCLUDED.close, volume = EXCLUDED.volume"""

# Cached statistics whose interval contains a day that just got new data.
CLEAR_STATISTICS_COVERING_DAY = "DELETE FROM statistics_cache WHERE %s BETWEEN start_date AND end_date"

# Prediction. "linear" fits ln(close) against the trading-day index over the last year and
# extends the line over the next N weekdays. "drift" uses the average daily log return of the
# last 63 days, starting from the last close. The 95% band widens with the square root of the
# days ahead (and, for "linear", is never narrower than the regression's typical error).
PREDICT_PRICES = """
WITH recent AS (
    SELECT timestamp, ln(close) AS y
    FROM stocks
    WHERE symbol = %(symbol)s AND close > 0
    ORDER BY timestamp DESC
    LIMIT 252
), pts AS (
    SELECT timestamp, y,
           ROW_NUMBER() OVER (ORDER BY timestamp) - 1 AS x,
           y - LAG(y) OVER (ORDER BY timestamp) AS r
    FROM recent
), base AS (
    SELECT COUNT(*) AS n,
           MAX(timestamp) AS last_day,
           STDDEV_SAMP(r) AS vol,
           REGR_SLOPE(y, x) AS lin_slope,
           REGR_INTERCEPT(y, x) AS lin_intercept,
           AVG(r) FILTER (WHERE x > (SELECT MAX(x) - 63 FROM pts)) AS drift,
           (ARRAY_AGG(y ORDER BY x DESC))[1] AS last_y
    FROM pts
), fit AS (
    SELECT n, last_day, vol,
           CASE WHEN %(method)s = 'drift' THEN drift ELSE lin_slope END AS slope,
           CASE WHEN %(method)s = 'drift' THEN last_y - drift * (n - 1) ELSE lin_intercept END AS intercept
    FROM base
    WHERE n >= 3
), resid AS (
    SELECT CASE WHEN %(method)s = 'drift' THEN 0  -- drift's band comes from volatility alone
                ELSE SQRT(AVG(POWER(p.y - (f.intercept + f.slope * p.x), 2))) END AS sigma
    FROM pts AS p CROSS JOIN fit AS f
), future AS (
    SELECT d::date AS day, ROW_NUMBER() OVER (ORDER BY d) AS k
    FROM fit,
         generate_series(fit.last_day + 1, fit.last_day + %(days)s * 2 + 7, INTERVAL '1 day') AS d
    WHERE EXTRACT(ISODOW FROM d) < 6
)
SELECT u.day AS date,
       EXP(f.intercept + f.slope * (f.n - 1 + u.k)) AS predicted,
       EXP(f.intercept + f.slope * (f.n - 1 + u.k) - 1.96 * GREATEST(r.sigma, f.vol * SQRT(u.k))) AS low,
       EXP(f.intercept + f.slope * (f.n - 1 + u.k) + 1.96 * GREATEST(r.sigma, f.vol * SQRT(u.k))) AS high
FROM future AS u CROSS JOIN fit AS f CROSS JOIN resid AS r
WHERE u.k <= %(days)s
ORDER BY u.day"""


# -- S3 / S4 Portfolios -------------------------------------------------------
# A portfolio's stocks and transactions hang off its holding: the holding_access row with
# character = 'holder' links portfolios.portfolio_id to holdings.holding_id.

INSERT_PORTFOLIO = "INSERT INTO portfolios (username, name) VALUES (%s, %s) RETURNING portfolio_id"

INSERT_HOLDING = "INSERT INTO holdings DEFAULT VALUES RETURNING holding_id"

INSERT_HOLDER_ACCESS = """
INSERT INTO holding_access (username, holding_id, portfolio_id, character)
VALUES (%s, %s, %s, 'holder')"""

# The user's portfolio with its holding_id (no row = not theirs).
OWNED_PORTFOLIO = """
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios AS p
JOIN holding_access AS a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.portfolio_id = %s AND p.username = %s"""

# Same, locking the portfolio row until the transaction ends, so two trades on one portfolio
# can't both spend the same cash.
OWNED_PORTFOLIO_FOR_UPDATE = OWNED_PORTFOLIO + "\nFOR UPDATE OF p"

# Cash, present market value of the holdings (shares x latest close) and stock count.
_PORTFOLIO_SUMMARY = """
SELECT p.portfolio_id, p.name, p.cash,
       COALESCE(SUM(hs.shares * ROUND(lc.close::numeric, 2)), 0) AS holdings_value,
       COUNT(hs.symbol) AS stock_count,
       MAX(lc.timestamp) AS prices_as_of
FROM portfolios AS p
JOIN holding_access AS a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
LEFT JOIN holding_stocks AS hs ON hs.holding_id = a.holding_id""" + LATEST_CLOSE_JOIN + """
WHERE p.username = %(username)s{extra}
GROUP BY p.portfolio_id
ORDER BY p.portfolio_id"""

PORTFOLIOS = _PORTFOLIO_SUMMARY.format(extra="")

PORTFOLIO = _PORTFOLIO_SUMMARY.format(extra=" AND p.portfolio_id = %(portfolio_id)s")

PORTFOLIO_NAME_TAKEN = """
SELECT 1 FROM portfolios
WHERE username = %s AND lower(name) = lower(%s) AND portfolio_id IS DISTINCT FROM %s"""

RENAME_PORTFOLIO = "UPDATE portfolios SET name = %s WHERE portfolio_id = %s"

COUNT_PORTFOLIOS = "SELECT COUNT(*) AS n FROM portfolios WHERE username = %s"

HOLDING_HAS_STOCKS = "SELECT 1 FROM holding_stocks WHERE holding_id = %s LIMIT 1"

# Deleting a holding cascades to its access rows, stocks, transactions, reviews and cached statistics.
DELETE_HOLDING = "DELETE FROM holdings WHERE holding_id = %s"

DELETE_PORTFOLIO = "DELETE FROM portfolios WHERE portfolio_id = %s"

# Stocks in a holding (portfolio or stock list), valued at each stock's latest close.
HOLDING_STOCKS = """
SELECT hs.symbol, hs.shares,
       ROUND(lc.close::numeric, 2) AS last_close,
       lc.timestamp AS close_date,
       hs.shares * ROUND(lc.close::numeric, 2) AS market_value
FROM holding_stocks AS hs""" + LATEST_CLOSE_JOIN + """
WHERE hs.holding_id = %s
ORDER BY hs.symbol"""

ADD_CASH = "UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s"

REMOVE_CASH = "UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s"

INSERT_TRANSACTION = """
INSERT INTO transactions (holding_id, symbol, shares, type, amount)
VALUES (%s, %s, %s, %s, %s)"""


# -- S5 Transactions ----------------------------------------------------------

# Newest first. cash_after = cash now, minus everything that happened after that transaction.
TRANSACTIONS = """
SELECT t.transaction_id, t.timestamp, upper(t.type) AS type, t.symbol, t.shares, t.amount,
       CASE WHEN t.shares IS NOT NULL THEN ROUND(ABS(t.amount) / t.shares, 2) END AS price,
       %(cash)s - COALESCE(SUM(t.amount) OVER (
           ORDER BY t.timestamp DESC, t.transaction_id DESC
           ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS cash_after
FROM transactions AS t
WHERE t.holding_id = %(holding_id)s
ORDER BY t.timestamp DESC, t.transaction_id DESC"""

SHARES_HELD = "SELECT shares FROM holding_stocks WHERE holding_id = %s AND symbol = %s"

SHARES_HELD_FOR_UPDATE = SHARES_HELD + " FOR UPDATE"

ADD_SHARES = """
INSERT INTO holding_stocks (holding_id, symbol, shares) VALUES (%s, %s, %s)
ON CONFLICT (holding_id, symbol) DO UPDATE SET shares = holding_stocks.shares + EXCLUDED.shares"""

SET_SHARES = """
INSERT INTO holding_stocks (holding_id, symbol, shares) VALUES (%s, %s, %s)
ON CONFLICT (holding_id, symbol) DO UPDATE SET shares = EXCLUDED.shares"""

REMOVE_SHARES = "UPDATE holding_stocks SET shares = shares - %s WHERE holding_id = %s AND symbol = %s"

DELETE_HOLDING_STOCK = "DELETE FROM holding_stocks WHERE holding_id = %s AND symbol = %s"


# -- S7 Statistics (computed in the database, cached) -------------------------

TRADING_DAYS_BETWEEN = "SELECT COUNT(DISTINCT timestamp) AS n FROM stocks WHERE timestamp BETWEEN %s AND %s"

# Per stock over [start, end]: mean and standard deviation of the close, the coefficient of
# variation (std / mean), and Beta = slope of the stock's daily return against the market's.
# The market is the equal-weighted average daily return of every stock in the table.
STOCK_STATISTICS = """
WITH px AS (
    SELECT symbol, timestamp, close,
           close / LAG(close) OVER (PARTITION BY symbol ORDER BY timestamp) - 1 AS r
    FROM stocks
    WHERE timestamp BETWEEN %(start)s AND %(end)s AND close > 0
), market AS (
    SELECT timestamp, AVG(r) AS mr FROM px WHERE r IS NOT NULL GROUP BY timestamp
)
SELECT hs.symbol, hs.shares,
       AVG(px.close) AS mean_close,
       STDDEV_SAMP(px.close) AS std_dev,
       STDDEV_SAMP(px.close) / NULLIF(AVG(px.close), 0) AS cov,
       REGR_SLOPE(px.r, market.mr) AS beta,
       COUNT(px.close) AS observations
FROM holding_stocks AS hs
LEFT JOIN px ON px.symbol = hs.symbol
LEFT JOIN market ON market.timestamp = px.timestamp
WHERE hs.holding_id = %(holding_id)s
GROUP BY hs.symbol, hs.shares
ORDER BY hs.symbol"""

# Covariance and correlation of daily returns for every pair of the holding's stocks.
COVARIANCE_MATRIX = """
WITH r AS (
    SELECT symbol, timestamp,
           close / LAG(close) OVER (PARTITION BY symbol ORDER BY timestamp) - 1 AS r
    FROM stocks
    WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
      AND timestamp BETWEEN %(start)s AND %(end)s AND close > 0
)
SELECT a.symbol AS a, b.symbol AS b,
       COVAR_SAMP(a.r, b.r) AS covariance,
       CORR(a.r, b.r) AS correlation
FROM r AS a
JOIN r AS b ON a.timestamp = b.timestamp
GROUP BY a.symbol, b.symbol"""

CACHED_STATISTICS = """
SELECT statistics, computed_at FROM statistics_cache
WHERE holding_id = %s AND start_date = %s AND end_date = %s"""

SAVE_STATISTICS = """
INSERT INTO statistics_cache (holding_id, start_date, end_date, statistics)
VALUES (%s, %s, %s, %s)
ON CONFLICT (holding_id, start_date, end_date)
DO UPDATE SET statistics = EXCLUDED.statistics, computed_at = now()
RETURNING statistics, computed_at"""

CLEAR_STATISTICS = "DELETE FROM statistics_cache WHERE holding_id = %s"


# -- S2 Home ------------------------------------------------------------------

HOME_COUNTS = """
SELECT (SELECT COUNT(*) FROM holding_access
        WHERE username = %(u)s AND character = 'owner') AS stock_list_count,
       (SELECT COUNT(*) FROM friend_requests
        WHERE receiver = %(u)s AND status = 'requesting') AS pending_requests"""


# -- S12 / S13 Friends (rules: DESIGN_DOC 7.1) --------------------------------
# One friend_requests row per (sender, receiver). Two users are friends when a row between them,
# in either direction, has status 'accepted'. `timestamp` is when the status last changed.

ARE_FRIENDS = """
SELECT 1 FROM friend_requests
WHERE status = 'accepted'
  AND ((sender = %(a)s AND receiver = %(b)s) OR (sender = %(b)s AND receiver = %(a)s))"""

FRIENDS = """
SELECT CASE WHEN sender = %(u)s THEN receiver ELSE sender END AS username,
       timestamp AS since
FROM friend_requests
WHERE status = 'accepted' AND %(u)s IN (sender, receiver)
ORDER BY lower(CASE WHEN sender = %(u)s THEN receiver ELSE sender END)"""

INCOMING_REQUESTS = """
SELECT sender AS username, timestamp AS sent_at FROM friend_requests
WHERE receiver = %s AND status = 'requesting'
ORDER BY timestamp DESC, sender"""

OUTGOING_REQUESTS = """
SELECT receiver AS username, timestamp AS sent_at FROM friend_requests
WHERE sender = %s AND status = 'requesting'
ORDER BY timestamp DESC, receiver"""

USERNAME_ANY_CASE = "SELECT username FROM users WHERE lower(username) = lower(%s)"

# Both rows between two users, with how long is left of the cooldown (0 once it has passed).
REQUESTS_BETWEEN = f"""
SELECT sender, status,
       GREATEST(interval '{COOLDOWN}' - (LOCALTIMESTAMP - timestamp), interval '0') AS wait
FROM friend_requests
WHERE (sender = %(a)s AND receiver = %(b)s) OR (sender = %(b)s AND receiver = %(a)s)
FOR UPDATE"""

# A new request, or a rejected/removed row set back to 'requesting' (one row per pair).
SEND_REQUEST = """
INSERT INTO friend_requests (sender, receiver, status, timestamp)
VALUES (%s, %s, 'requesting', LOCALTIMESTAMP)
ON CONFLICT (sender, receiver)
DO UPDATE SET status = 'requesting', timestamp = LOCALTIMESTAMP"""

# Accept or reject: status = 'accepted' / 'rejected'.
ANSWER_REQUEST = """
UPDATE friend_requests SET status = %s, timestamp = LOCALTIMESTAMP
WHERE sender = %s AND receiver = %s AND status = 'requesting'"""

CANCEL_REQUEST = "DELETE FROM friend_requests WHERE sender = %s AND receiver = %s AND status = 'requesting'"

REMOVE_FRIEND = """
UPDATE friend_requests SET status = 'removed', timestamp = LOCALTIMESTAMP
WHERE status = 'accepted'
  AND ((sender = %(a)s AND receiver = %(b)s) OR (sender = %(b)s AND receiver = %(a)s))"""

# After unfriending: stop sharing each other's stock lists.
UNSHARE_BETWEEN = """
DELETE FROM holding_access AS v
USING holding_access AS o
WHERE v.character = 'viewer' AND o.character = 'owner' AND o.holding_id = v.holding_id
  AND ((v.username = %(a)s AND o.username = %(b)s)
    OR (v.username = %(b)s AND o.username = %(a)s))"""


# -- S9 / S10 Stock lists (rules: DESIGN_DOC 7.2) -----------------------------
# A stock list is a holding with a name. holding_access gives its creator character 'owner' and
# each friend it is shared with character 'viewer'. Anyone can see a public list.

LIST_NAME_TAKEN = """
SELECT 1 FROM holdings AS h
JOIN holding_access AS a ON a.holding_id = h.holding_id AND a.character = 'owner'
WHERE a.username = %s AND lower(h.name) = lower(%s) AND h.holding_id IS DISTINCT FROM %s"""

# The list as user %(u)s may see it; no row = no access (not owner, not shared, not public).
LIST_ACCESS = """
SELECT h.holding_id, h.name, h.is_public, o.username AS owner,
       o.username = %(u)s AS is_owner,""" + VISIBILITY + """ AS visibility
FROM holdings AS h
JOIN holding_access AS o ON o.holding_id = h.holding_id AND o.character = 'owner'
WHERE h.holding_id = %(id)s
  AND (h.is_public OR EXISTS (SELECT 1 FROM holding_access AS a
                              WHERE a.holding_id = h.holding_id AND a.username = %(u)s
                                AND a.character IN ('owner', 'viewer')))"""

INSERT_LIST = "INSERT INTO holdings (name) VALUES (%s) RETURNING holding_id"

INSERT_OWNER_ACCESS = "INSERT INTO holding_access (username, holding_id, character) VALUES (%s, %s, 'owner')"

MY_STOCK_LISTS = """
SELECT h.holding_id, h.name, h.is_public,""" + VISIBILITY + """ AS visibility
FROM holdings AS h
JOIN holding_access AS a ON a.holding_id = h.holding_id
WHERE a.username = %s AND a.character = 'owner'
ORDER BY lower(h.name)"""

LIST_SHARED_WITH = """
SELECT username FROM holding_access
WHERE holding_id = %s AND character = 'viewer'
ORDER BY lower(username)"""

VISIBLE_REVIEW_COUNT = """
SELECT COUNT(*) AS n FROM reviews AS r JOIN holdings AS h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s AND""" + REVIEW_VISIBLE

SET_LIST_PUBLIC = "UPDATE holdings SET is_public = %s WHERE holding_id = %s"

RENAME_LIST = "UPDATE holdings SET name = %s WHERE holding_id = %s"

SHARE_LIST = """
INSERT INTO holding_access (username, holding_id, character) VALUES (%s, %s, 'viewer')
ON CONFLICT (username, holding_id) DO NOTHING"""

UNSHARE_LIST = "DELETE FROM holding_access WHERE username = %s AND holding_id = %s AND character = 'viewer'"

# Lists created by %(owner)s, with whether %(viewer)s has reviewed each one.
_LISTS_OF_OWNER = """
SELECT h.holding_id, h.name,""" + VISIBILITY + """ AS visibility,
       (SELECT COUNT(*) FROM holding_stocks AS hs WHERE hs.holding_id = h.holding_id) AS stock_count,
       EXISTS (SELECT 1 FROM reviews AS r
               WHERE r.holding_id = h.holding_id AND r.author = %(viewer)s) AS my_review
FROM holdings AS h
JOIN holding_access AS o ON o.holding_id = h.holding_id AND o.character = 'owner'
WHERE o.username = %(owner)s AND {condition}
ORDER BY lower(h.name)"""

# S13: the friend's lists that are shared with me or public.
FRIEND_LISTS = _LISTS_OF_OWNER.format(condition="""(h.is_public OR EXISTS (
    SELECT 1 FROM holding_access AS v WHERE v.holding_id = h.holding_id
      AND v.username = %(viewer)s AND v.character = 'viewer'))""")

# S13: my lists that are explicitly shared with the friend.
LISTS_SHARED_WITH_FRIEND = _LISTS_OF_OWNER.format(condition="""EXISTS (
    SELECT 1 FROM holding_access AS v WHERE v.holding_id = h.holding_id
      AND v.username = %(friend)s AND v.character = 'viewer')""")

# S9: every list user %(u)s can access, matching a name pattern, plus one filter.
_ACCESSIBLE_LISTS = """
SELECT h.holding_id, h.name, o.username AS owner, o.username = %(u)s AS is_owner,""" + VISIBILITY + """ AS visibility,
       (SELECT COUNT(*) FROM holding_stocks AS hs WHERE hs.holding_id = h.holding_id) AS stock_count,
       (SELECT COALESCE(SUM(hs.shares * ROUND(lc.close::numeric, 2)), 0)
        FROM holding_stocks AS hs""" + LATEST_CLOSE_JOIN + """
        WHERE hs.holding_id = h.holding_id) AS market_value,
       (SELECT COUNT(*) FROM reviews AS r
        WHERE r.holding_id = h.holding_id AND""" + REVIEW_VISIBLE + """) AS review_count
FROM holdings AS h
JOIN holding_access AS o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT JOIN holding_access AS me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE (h.is_public OR me.character IN ('owner', 'viewer'))
  AND {condition}
  AND h.name ILIKE %(pattern)s
ORDER BY lower(h.name), lower(o.username)"""

ACCESSIBLE_LISTS = {
    "all": _ACCESSIBLE_LISTS.format(condition="TRUE"),
    "mine": _ACCESSIBLE_LISTS.format(condition="o.username = %(u)s"),
    "shared": _ACCESSIBLE_LISTS.format(condition="NOT h.is_public AND me.character = 'viewer'"),
    "public": _ACCESSIBLE_LISTS.format(condition="h.is_public"),
}


# -- S11 Reviews (rules: DESIGN_DOC 7.3) --------------------------------------

# Newest first; can_delete is passed in as %(owner)s (is the viewer the list's creator?).
REVIEWS = """
SELECT r.review_id, r.author, r.content, r.created_at, r.updated_at,
       (r.author = %(u)s OR %(owner)s) AS can_delete
FROM reviews AS r JOIN holdings AS h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s AND""" + REVIEW_VISIBLE + """
ORDER BY COALESCE(r.updated_at, r.created_at) DESC, r.review_id DESC"""

MY_REVIEW = """
SELECT review_id, author, content, created_at, updated_at FROM reviews
WHERE author = %s AND holding_id = %s"""

# One review per user per list: writing again replaces the text and marks it edited.
SAVE_REVIEW = """
INSERT INTO reviews (author, holding_id, content, created_at)
VALUES (%s, %s, %s, LOCALTIMESTAMP)
ON CONFLICT (author, holding_id)
DO UPDATE SET content = EXCLUDED.content, updated_at = LOCALTIMESTAMP"""

REVIEW_EXISTS = "SELECT author, holding_id FROM reviews WHERE review_id = %s"

# Only the review's author or the list's creator can delete it.
DELETE_REVIEW = """
DELETE FROM reviews AS r
WHERE r.review_id = %(id)s
  AND (r.author = %(u)s OR EXISTS (
       SELECT 1 FROM holding_access AS o WHERE o.holding_id = r.holding_id
         AND o.username = %(u)s AND o.character = 'owner'))"""


# =============================================================================
# 3. Connection and error handling
# =============================================================================

class DBError(Exception):
    """Raised by query functions when the database can't be reached or a query fails."""


class _PrintingCursor(psycopg.Cursor):
    """Cursor that prints each SQL statement's name and text before running it, then a separator.

    Every query in this file goes through conn.execute(), which uses this cursor, so all of
    them are printed. Only the SQL text is printed, not the parameters (they can include
    password hashes). Inside the Textual app, print() output shows in `textual console`.
    """

    def execute(self, query, params=None, **kwargs):
        if PRINT_QUERIES:
            print(f"[{_query_name(query)}]")
            print(textwrap.dedent(str(query)).strip())
            print("-" * 70)
        return super().execute(query, params, **kwargs)


_QUERY_NAMES = None


def _query_name(query):
    """Name of the SQL constant in section 2 that holds this statement, e.g. "SHARES_HELD"."""
    global _QUERY_NAMES
    if _QUERY_NAMES is None:  # built on first use, once every constant exists
        _QUERY_NAMES = {}
        for name, value in globals().items():
            if name.isupper() and isinstance(value, str):
                _QUERY_NAMES.setdefault(value, name)
            elif name == "ACCESSIBLE_LISTS":
                for show, sql in value.items():
                    _QUERY_NAMES.setdefault(sql, f'ACCESSIBLE_LISTS["{show}"]')
    return _QUERY_NAMES.get(str(query), "unnamed query")


_conn = None
_conn_lock = threading.Lock()


def get_connection():
    """Shared connection to PostgreSQL (through the SSH tunnel), reopened if it was lost.

    Autocommit is on, so each read sees the latest data. Writes that change several rows
    wrap themselves in `with conn.transaction():`.
    """
    global _conn
    with _conn_lock:
        if _conn is None or _conn.closed or _conn.broken:
            _conn = psycopg.connect(**DB_CONFIG, autocommit=True, row_factory=dict_row,
                                    cursor_factory=_PrintingCursor)
        return _conn


def _db(func):
    """Turn psycopg errors into DBError with a readable message."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except psycopg.OperationalError as e:
            raise DBError(
                "Can't reach the database. Is the VM on and the tunnel open (gcon, gcdb)?"
            ) from e
        except psycopg.Error as e:
            raise DBError(f"Database error: {e}") from e

    return wrapper


# =============================================================================
# 4. Query functions
# =============================================================================

# -- S1 Login / Register ------------------------------------------------------

def hash_password(password):
    """Salted scrypt hash of a password, stored as "scrypt$n$r$p$salt$hash" (hex, 114 characters).

    Every call uses a new random salt, so the same password never produces the same stored value.
    """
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
    """Return {"username"} if the credentials are valid, else None.

    Usernames are matched ignoring case; the returned username has its registered spelling.
    """
    row = get_connection().execute(USER_BY_NAME, (username,)).fetchone()
    if row is None or not verify_password(password, row["password"]):
        return None
    return {"username": row["username"]}


@_db
def register_user(username, password):
    """Create a user and their default "Main" portfolio, all in one transaction.

    Raises ValueError if the username is taken (ignoring case) or not 3–30 letters, digits or _.
    """
    conn = get_connection()
    try:
        with conn.transaction():
            conn.execute(INSERT_USER, (username, hash_password(password)))
            _create_portfolio_rows(conn, username, "Main")
    except psycopg.errors.UniqueViolation:
        raise ValueError("Username already exists") from None
    except (psycopg.errors.CheckViolation, psycopg.errors.StringDataRightTruncation):
        raise ValueError("Username: 3–30 letters, digits or _") from None
    return {"username": username}


# -- S6 / S8 Stocks -----------------------------------------------------------

@_db
def get_stock_symbols():
    """Every symbol in the stocks table."""
    return [r["symbol"] for r in get_connection().execute(STOCK_SYMBOLS).fetchall()]


@_db
def search_stocks(prefix=""):
    """S6 list: each symbol starting with `prefix`, with its latest close, change and row count."""
    pattern = prefix.replace("%", "").replace("_", r"\_") + "%"
    return get_connection().execute(SEARCH_STOCKS, (pattern,)).fetchall()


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
    return get_connection().execute(STOCK_DAY_EXISTS, (symbol, day)).fetchone() is not None


@_db
def add_stock_data(symbol, day, open_, high, low, close, volume, overwrite=False):
    """Record one day of stock data. With overwrite=True an existing row for that day is replaced."""
    conn = get_connection()
    with conn.transaction():
        cur = conn.execute(OVERWRITE_STOCK_DAY if overwrite else INSERT_STOCK_DAY,
                           (symbol, day, open_, high, low, close, volume))
        if cur.rowcount == 0:
            raise ValueError(f"{symbol} already has data for {day}")
        # Cached statistics covering this day are now out of date (Beta uses every stock's returns).
        conn.execute(CLEAR_STATISTICS_COVERING_DAY, (day,))
    return True


@_db
def predict_prices(symbol, trading_days, method="linear"):
    """Predicted closes for the next trading days: [{"date", "predicted", "low", "high"}].

    Computed in the database (see PREDICT_PRICES). Empty if the symbol has too little data.
    """
    return get_connection().execute(
        PREDICT_PRICES, {"symbol": symbol, "days": trading_days, "method": method}
    ).fetchall()


# -- S3 / S4 Portfolios -------------------------------------------------------

def _check_positive_money(amount, what="Amount"):
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError(f"{what} must be greater than 0")
    if amount.as_tuple().exponent < -2:
        raise ValueError(f"{what}: at most 2 decimal places")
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


def _owned_portfolio_row(conn, username, portfolio_id, lock=False):
    """{"portfolio_id", "name", "cash", "holding_id"} of the user's portfolio, or ValueError."""
    row = conn.execute(OWNED_PORTFOLIO_FOR_UPDATE if lock else OWNED_PORTFOLIO,
                       (portfolio_id, username)).fetchone()
    if row is None:
        raise ValueError("Portfolio not found")
    return row


def _create_portfolio_rows(conn, username, name):
    """Insert a portfolio, its holding and the holder access row. Returns the portfolio_id."""
    portfolio_id = conn.execute(INSERT_PORTFOLIO, (username, name)).fetchone()["portfolio_id"]
    holding_id = conn.execute(INSERT_HOLDING).fetchone()["holding_id"]
    conn.execute(INSERT_HOLDER_ACCESS, (username, holding_id, portfolio_id))
    return portfolio_id


def _add_transaction(conn, holding_id, kind, amount, symbol=None, shares=None):
    conn.execute(INSERT_TRANSACTION, (holding_id, symbol, shares, kind, amount))


def _clear_statistics(conn, holding_id):
    conn.execute(CLEAR_STATISTICS, (holding_id,))


def _holding_rows(conn, holding_id):
    return conn.execute(HOLDING_STOCKS, (holding_id,)).fetchall()


def _with_total(row):
    return {**row, "total_value": row["cash"] + row["holdings_value"]}


@_db
def get_portfolios(username):
    """All of the user's portfolios with cash, holdings value, total value and stock count."""
    return [_with_total(r) for r in get_connection().execute(PORTFOLIOS, {"username": username})]


@_db
def get_portfolio(username, portfolio_id):
    """One portfolio summary, or None if it doesn't exist or isn't the user's."""
    row = get_connection().execute(
        PORTFOLIO, {"username": username, "portfolio_id": portfolio_id}
    ).fetchone()
    return _with_total(row) if row else None


@_db
def create_portfolio(username, name):
    """Create an empty portfolio ($0 cash) and its holding. Returns the new portfolio_id."""
    name = _check_name(name)
    conn = get_connection()
    with conn.transaction():
        if conn.execute(PORTFOLIO_NAME_TAKEN, (username, name, None)).fetchone():
            raise ValueError(f'You already have a portfolio named "{name}"')
        return _create_portfolio_rows(conn, username, name)


@_db
def rename_portfolio(username, portfolio_id, name):
    name = _check_name(name)
    conn = get_connection()
    with conn.transaction():
        _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        if conn.execute(PORTFOLIO_NAME_TAKEN, (username, name, portfolio_id)).fetchone():
            raise ValueError(f'You already have a portfolio named "{name}"')
        conn.execute(RENAME_PORTFOLIO, (name, portfolio_id))


@_db
def delete_portfolio(username, portfolio_id):
    """Allowed only for an empty portfolio (no stocks, $0 cash), and never the user's last one."""
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        if conn.execute(COUNT_PORTFOLIOS, (username,)).fetchone()["n"] <= 1:
            raise ValueError("You can't delete your only portfolio")
        if conn.execute(HOLDING_HAS_STOCKS, (p["holding_id"],)).fetchone() or p["cash"] != 0:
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
        p = _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        conn.execute(ADD_CASH, (amount, portfolio_id))
        _add_transaction(conn, p["holding_id"], "deposit", amount)


@_db
def withdraw(username, portfolio_id, amount):
    """Withdraw to an external bank account."""
    amount = _check_positive_money(amount)
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        if amount > p["cash"]:
            raise ValueError(f"Insufficient cash: have ${p['cash']:,.2f}")
        conn.execute(REMOVE_CASH, (amount, portfolio_id))
        _add_transaction(conn, p["holding_id"], "withdraw", -amount)


@_db
def transfer(username, from_portfolio_id, to_portfolio_id, amount):
    """Move cash between two of the user's portfolios."""
    amount = _check_positive_money(amount)
    if from_portfolio_id == to_portfolio_id:
        raise ValueError("Source and destination must differ")
    conn = get_connection()
    with conn.transaction():
        # Lock both rows in id order so two opposite transfers can't deadlock.
        first, second = sorted((from_portfolio_id, to_portfolio_id))
        locked = {pid: _owned_portfolio_row(conn, username, pid, lock=True) for pid in (first, second)}
        src, dst = locked[from_portfolio_id], locked[to_portfolio_id]
        if amount > src["cash"]:
            raise ValueError(f"Insufficient cash in {src['name']}: have ${src['cash']:,.2f}")
        conn.execute(REMOVE_CASH, (amount, from_portfolio_id))
        conn.execute(ADD_CASH, (amount, to_portfolio_id))
        _add_transaction(conn, src["holding_id"], "transfer", -amount)
        _add_transaction(conn, dst["holding_id"], "transfer", amount)


# -- S5 Transactions ----------------------------------------------------------

@_db
def get_transactions(username, portfolio_id):
    """All transactions of a portfolio, newest first.

    Each row: transaction_id, timestamp, type (BUY/SELL/DEPOSIT/WITHDRAW/TRANSFER), symbol,
    shares, amount (signed change to cash), price (|amount| / shares for trades) and
    cash_after (the cash balance right after that transaction).
    """
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, portfolio_id)
    return conn.execute(TRANSACTIONS, {"cash": p["cash"], "holding_id": p["holding_id"]}).fetchall()


@_db
def get_shares_held(username, portfolio_id, symbol):
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, portfolio_id)
    row = conn.execute(SHARES_HELD, (p["holding_id"], symbol)).fetchone()
    return row["shares"] if row else 0


@_db
def buy_stock(username, portfolio_id, symbol, shares, price):
    """Spend shares x price of the portfolio's cash on a stock."""
    shares = _check_shares(shares)
    price = _check_positive_money(price, "Price")
    cost = price * shares
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        if not conn.execute(SYMBOL_EXISTS, (symbol,)).fetchone():
            raise ValueError(f"Unknown stock symbol {symbol}")
        if cost > p["cash"]:
            raise ValueError(f"Insufficient cash: need ${cost:,.2f}, have ${p['cash']:,.2f}")
        conn.execute(REMOVE_CASH, (cost, portfolio_id))
        conn.execute(ADD_SHARES, (p["holding_id"], symbol, shares))
        _add_transaction(conn, p["holding_id"], "buy", -cost, symbol, shares)
        _clear_statistics(conn, p["holding_id"])


@_db
def sell_stock(username, portfolio_id, symbol, shares, price):
    """Sell shares of a stock the portfolio holds; the money goes into its cash."""
    shares = _check_shares(shares)
    price = _check_positive_money(price, "Price")
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        row = conn.execute(SHARES_HELD_FOR_UPDATE, (p["holding_id"], symbol)).fetchone()
        held = row["shares"] if row else 0
        if shares > held:
            raise ValueError(f"You only hold {held} shares of {symbol}")
        if shares == held:
            conn.execute(DELETE_HOLDING_STOCK, (p["holding_id"], symbol))
        else:
            conn.execute(REMOVE_SHARES, (shares, p["holding_id"], symbol))
        conn.execute(ADD_CASH, (price * shares, portfolio_id))
        _add_transaction(conn, p["holding_id"], "sell", price * shares, symbol, shares)
        _clear_statistics(conn, p["holding_id"])


# -- S7 Statistics ------------------------------------------------------------

def _json_dumps(obj):
    return json.dumps(obj, default=lambda v: float(v) if isinstance(v, Decimal) else str(v))


def _compute_statistics(conn, holding_id, start, end):
    """Compute the statistics in SQL. Returns a JSON-friendly dict (matrix as a list of pairs)."""
    if conn.execute(TRADING_DAYS_BETWEEN, (start, end)).fetchone()["n"] < 2:
        raise ValueError("Not enough data in this interval (need at least 2 trading days)")
    params = {"holding_id": holding_id, "start": start, "end": end}
    stocks = conn.execute(STOCK_STATISTICS, params).fetchall()
    pairs = conn.execute(COVARIANCE_MATRIX, params).fetchall()
    return {
        "symbols": [s["symbol"] for s in stocks],
        "stocks": stocks,
        "pairs": [[p["a"], p["b"], p["covariance"], p["correlation"]] for p in pairs],
    }


@_db
def get_statistics(username, subject_type, subject_id, start, end, force=False):
    """COV and Beta of each stock and the covariance/correlation matrix, over [start, end].

    subject_type is "portfolio" or "stock_list". Results are cached in statistics_cache per
    (holding, start, end); force=True recomputes. Returns {"name", "computed_at", "cached",
    "symbols", "stocks": [...], "covariance": {(a, b): v}, "correlation": {(a, b): v}}.
    Raises ValueError for an interval with too little data or a subject the user can't access.
    """
    if start >= end:
        raise ValueError("Start date must be before end date")
    conn = get_connection()
    if subject_type == "portfolio":
        p = _owned_portfolio_row(conn, username, subject_id)
    elif subject_type == "stock_list":
        p = _list_access(conn, username, subject_id)
    else:
        raise ValueError(f"Unknown subject type {subject_type}")
    key = (p["holding_id"], start, end)

    row = None if force else conn.execute(CACHED_STATISTICS, key).fetchone()
    cached = row is not None
    if not cached:
        stats = _compute_statistics(conn, p["holding_id"], start, end)
        row = conn.execute(SAVE_STATISTICS, (*key, Jsonb(stats, dumps=_json_dumps))).fetchone()

    stats = row["statistics"]
    return {
        "name": p["name"],
        "computed_at": row["computed_at"],
        "cached": cached,
        "symbols": stats["symbols"],
        "stocks": stats["stocks"],
        "covariance": {(a, b): cov for a, b, cov, _ in stats["pairs"]},
        "correlation": {(a, b): corr for a, b, _, corr in stats["pairs"]},
    }


# -- S2 Home ------------------------------------------------------------------

@_db
def get_home_summary(username):
    """Net worth over all portfolios, plus counts of stock lists and pending friend requests."""
    portfolios = get_portfolios(username)
    counts = get_connection().execute(HOME_COUNTS, {"u": username}).fetchone()
    return {
        "net_worth": sum((p["total_value"] for p in portfolios), Decimal("0")),
        "portfolio_count": len(portfolios),
        **counts,
    }


# -- S12 / S13 Friends --------------------------------------------------------

def _require_friend(conn, username, friend):
    if conn.execute(ARE_FRIENDS, {"a": username, "b": friend}).fetchone() is None:
        raise ValueError(f"{friend} is not your friend")


@_db
def get_friends(username):
    """[{"username", "since"}] of the user's friends, alphabetical."""
    return get_connection().execute(FRIENDS, {"u": username}).fetchall()


@_db
def get_incoming_requests(username):
    """[{"username", "sent_at"}] of pending requests sent to the user, newest first."""
    return get_connection().execute(INCOMING_REQUESTS, (username,)).fetchall()


@_db
def get_outgoing_requests(username):
    """[{"username", "sent_at"}] of the user's own pending requests, newest first."""
    return get_connection().execute(OUTGOING_REQUESTS, (username,)).fetchall()


@_db
def send_friend_request(username, other):
    """Send a request to `other` (any case). Returns their username as registered.

    Raises ValueError with the reason when a rule in DESIGN_DOC 7.1 is broken.
    """
    conn = get_connection()
    with conn.transaction():
        row = conn.execute(USERNAME_ANY_CASE, ((other or "").strip(),)).fetchone()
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
        waits = [r["wait"] for r in rows
                 if r["wait"].total_seconds() > 0
                 and (r["status"] == "removed" or (r is mine and r["status"] == "rejected"))]
        if waits:
            seconds = math.ceil(max(waits).total_seconds())
            raise ValueError(f"You can send a new request to {other} in {seconds // 60}:{seconds % 60:02d}")

        conn.execute(SEND_REQUEST, (username, other))
    return other


def _answer_request(username, sender, status):
    if get_connection().execute(ANSWER_REQUEST, (status, sender, username)).rowcount == 0:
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
    with conn.transaction():
        if conn.execute(REMOVE_FRIEND, {"a": username, "b": friend}).rowcount == 0:
            raise ValueError(f"{friend} is not your friend")
        conn.execute(UNSHARE_BETWEEN, {"a": username, "b": friend})


# -- S9 / S10 / S13 Stock lists -----------------------------------------------

def _list_access(conn, username, holding_id, owner_only=False):
    """The list as the user may see it, or ValueError if they can't access it.

    Returns {"holding_id", "name", "is_public", "owner", "is_owner", "visibility"}.
    """
    row = conn.execute(LIST_ACCESS, {"u": username, "id": holding_id}).fetchone()
    if row is None:
        raise ValueError("You do not have access to this list")
    if owner_only and not row["is_owner"]:
        raise ValueError("Only the list's creator can change it")
    return row


@_db
def create_stock_list(username, name):
    """A new private, empty stock list. Returns its holding_id."""
    name = _check_name(name)
    conn = get_connection()
    with conn.transaction():
        if conn.execute(LIST_NAME_TAKEN, (username, name, None)).fetchone():
            raise ValueError(f'You already have a stock list named "{name}"')
        holding_id = conn.execute(INSERT_LIST, (name,)).fetchone()["holding_id"]
        conn.execute(INSERT_OWNER_ACCESS, (username, holding_id))
    return holding_id


@_db
def get_my_stock_lists(username):
    """[{"holding_id", "name", "is_public", "visibility"}] of the lists the user created."""
    return get_connection().execute(MY_STOCK_LISTS, (username,)).fetchall()


@_db
def get_stock_list(username, holding_id):
    """S10 header: the list plus its stock count, market value and review count; None if not
    accessible. Owners also get "shared_with": the friends it is shared with (others get [])."""
    conn = get_connection()
    try:
        info = _list_access(conn, username, holding_id)
    except ValueError:
        return None
    items = _holding_rows(conn, holding_id)
    shared_with = []
    if info["is_owner"]:
        shared_with = [r["username"] for r in conn.execute(LIST_SHARED_WITH, (holding_id,))]
    review_count = conn.execute(VISIBLE_REVIEW_COUNT, {"u": username, "id": holding_id}).fetchone()["n"]
    return {
        **info,
        "stock_count": len(items),
        "market_value": sum((i["market_value"] or 0 for i in items), Decimal("0")),
        "shared_with": shared_with,
        "review_count": review_count,  # the reviews this user can see (all of them for the creator)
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
        if not conn.execute(SYMBOL_EXISTS, (symbol,)).fetchone():
            raise ValueError(f"Unknown stock symbol {symbol}")
        conn.execute(ADD_SHARES if add else SET_SHARES, (holding_id, symbol, shares))
        _clear_statistics(conn, holding_id)


@_db
def remove_stock_list_item(username, holding_id, symbol):
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        if conn.execute(DELETE_HOLDING_STOCK, (holding_id, symbol)).rowcount == 0:
            raise ValueError(f"{symbol} is not in this list")
        _clear_statistics(conn, holding_id)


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
        if conn.execute(LIST_NAME_TAKEN, (username, name, holding_id)).fetchone():
            raise ValueError(f'You already have a stock list named "{name}"')
        conn.execute(RENAME_LIST, (name, holding_id))


@_db
def delete_stock_list(username, holding_id):
    """Delete a list with its items, shares, reviews and cached statistics (all cascade)."""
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
        if conn.execute(SHARE_LIST, (friend, holding_id)).rowcount == 0:
            raise ValueError(f"Already shared with {friend}")


@_db
def unshare_stock_list(username, holding_id, friend):
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id, owner_only=True)
        if conn.execute(UNSHARE_LIST, (friend, holding_id)).rowcount == 0:
            raise ValueError(f"This list is not shared with {friend}")


@_db
def get_friend_lists(username, friend):
    """S13: lists the friend created that are shared with the user or public."""
    conn = get_connection()
    _require_friend(conn, username, friend)
    return conn.execute(FRIEND_LISTS, {"owner": friend, "viewer": username}).fetchall()


@_db
def get_lists_shared_with(username, friend):
    """S13: the user's own lists that are explicitly shared with the friend."""
    conn = get_connection()
    _require_friend(conn, username, friend)
    return conn.execute(
        LISTS_SHARED_WITH_FRIEND, {"owner": username, "viewer": username, "friend": friend}
    ).fetchall()


@_db
def get_stock_lists(username, show="all", search=""):
    """Every stock list the user can access: their own, shared with them, and public ones.

    show: "all" | "mine" | "shared" (shared with me, not public) | "public".
    search: part of the name, any case. Each row: holding_id, name, owner, is_owner, visibility,
    stock_count, market_value, review_count (only the reviews this user can see).
    """
    if show not in ACCESSIBLE_LISTS:
        raise ValueError(f"Unknown filter {show}")
    pattern = "%" + (search or "").strip().replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    return get_connection().execute(ACCESSIBLE_LISTS[show], {"u": username, "pattern": pattern}).fetchall()


# -- S11 Reviews --------------------------------------------------------------

@_db
def get_reviews(username, holding_id):
    """The reviews of a list the user may see, newest first.

    Each row: review_id, author, content, created_at, updated_at (None if never edited),
    can_delete (the user wrote it or created the list).
    """
    conn = get_connection()
    info = _list_access(conn, username, holding_id)
    return conn.execute(REVIEWS, {"u": username, "id": holding_id, "owner": info["is_owner"]}).fetchall()


@_db
def get_my_review(username, holding_id):
    """The user's own review of a list, or None."""
    conn = get_connection()
    _list_access(conn, username, holding_id)
    return conn.execute(MY_REVIEW, (username, holding_id)).fetchone()


@_db
def save_review(username, holding_id, content):
    """Write the user's review of a list, or replace the text of the one they already wrote."""
    content = (content or "").strip()
    if not content:
        raise ValueError("Review cannot be empty")
    if len(content) > MAX_REVIEW:
        raise ValueError(f"Review must be at most {MAX_REVIEW} characters")
    conn = get_connection()
    with conn.transaction():
        _list_access(conn, username, holding_id)
        conn.execute(SAVE_REVIEW, (username, holding_id, content))


@_db
def delete_review(username, review_id):
    """Delete a review: allowed for its author and for the list's creator."""
    conn = get_connection()
    with conn.transaction():
        if conn.execute(REVIEW_EXISTS, (review_id,)).fetchone() is None:
            raise ValueError("Review not found")
        if conn.execute(DELETE_REVIEW, {"id": review_id, "u": username}).rowcount == 0:
            raise ValueError("You can't delete this review")
