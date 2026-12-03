"""All database access for the app.

Screens import functions from this module and never run SQL themselves.

Stock data (S6, S8 and every price lookup) comes from the real `stocks` table:
    stocks(symbol, timestamp, open, high, low, close, volume), PRIMARY KEY (symbol, timestamp)

Login / register use the `users` table; passwords are stored as salted scrypt hashes.
Portfolios, holdings, transactions and cached statistics use the tables in skills/SCHEMA.md.
"""

import functools
import hashlib
import hmac
import json
import os
import threading
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

DB_CONFIG = {
    "host": "localhost",
    "port": 5433,
    "dbname": "postgres",
    "user": "postgres",
    "password": "postgres",
    "connect_timeout": 5,
}


class DBError(Exception):
    """Raised by query functions when the database can't be reached or a query fails."""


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
            _conn = psycopg.connect(**DB_CONFIG, autocommit=True, row_factory=dict_row)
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


# ---------------------------------------------------------------------------
# Users / auth
# ---------------------------------------------------------------------------

# scrypt settings: 2^14 iterations of memory-hard hashing (about 50 ms per hash).
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_SALT_BYTES = 16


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
    row = get_connection().execute(
        "SELECT username, password FROM users WHERE lower(username) = lower(%s)", (username,)
    ).fetchone()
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
            conn.execute(
                "INSERT INTO users (username, password) VALUES (%s, %s)",
                (username, hash_password(password)),
            )
            portfolio_id = conn.execute(
                "INSERT INTO portfolios (username, name) VALUES (%s, 'Main') RETURNING portfolio_id",
                (username,),
            ).fetchone()["portfolio_id"]
            holding_id = conn.execute(
                "INSERT INTO holdings DEFAULT VALUES RETURNING holding_id"
            ).fetchone()["holding_id"]
            conn.execute(
                """INSERT INTO holding_access (username, holding_id, portfolio_id, character)
                   VALUES (%s, %s, %s, 'holder')""",
                (username, holding_id, portfolio_id),
            )
    except psycopg.errors.UniqueViolation:
        raise ValueError("Username already exists") from None
    except (psycopg.errors.CheckViolation, psycopg.errors.StringDataRightTruncation):
        raise ValueError("Username: 3–30 letters, digits or _") from None
    return {"username": username}


# ---------------------------------------------------------------------------
# Stocks: S6 browser, S8 detail, prices
# ---------------------------------------------------------------------------

@_db
def get_stock_symbols():
    """Every symbol in the stocks table."""
    rows = get_connection().execute("SELECT DISTINCT symbol FROM stocks ORDER BY symbol").fetchall()
    return [r["symbol"] for r in rows]


@_db
def search_stocks(prefix=""):
    """S6 list: each symbol starting with `prefix`, with its latest close, change and row count."""
    return get_connection().execute(
        """
        SELECT c.symbol, c.latest_date, s.close AS latest_close, p.close AS prev_close,
               c.data_points
        FROM (SELECT symbol, MAX(timestamp) AS latest_date, COUNT(*) AS data_points
              FROM stocks
              WHERE symbol ILIKE %s
              GROUP BY symbol) AS c
        JOIN stocks AS s ON s.symbol = c.symbol AND s.timestamp = c.latest_date
        LEFT JOIN LATERAL (SELECT close FROM stocks
                           WHERE symbol = c.symbol AND timestamp < c.latest_date
                           ORDER BY timestamp DESC LIMIT 1) AS p ON TRUE
        ORDER BY c.symbol
        """,
        (prefix.replace("%", "").replace("_", r"\_") + "%",),
    ).fetchall()


@_db
def get_latest_date():
    """Most recent date in the stocks table (end of the preset intervals)."""
    return get_connection().execute("SELECT MAX(timestamp) AS d FROM stocks").fetchone()["d"]


@_db
def get_earliest_date(symbol=None):
    """Oldest date in the stocks table, for one symbol or for all."""
    if symbol is None:
        row = get_connection().execute("SELECT MIN(timestamp) AS d FROM stocks").fetchone()
    else:
        row = get_connection().execute(
            "SELECT MIN(timestamp) AS d FROM stocks WHERE symbol = %s", (symbol,)
        ).fetchone()
    return row["d"]


@_db
def get_latest_price(symbol):
    """{"close", "date", "prev_close"} for a symbol, or None if the symbol is unknown."""
    rows = get_connection().execute(
        "SELECT timestamp, close FROM stocks WHERE symbol = %s ORDER BY timestamp DESC LIMIT 2",
        (symbol,),
    ).fetchall()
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
    return get_connection().execute(
        """
        SELECT timestamp AS date, open, high, low, close, volume
        FROM stocks
        WHERE symbol = %s AND timestamp BETWEEN %s AND %s
        ORDER BY timestamp
        """,
        (symbol, start, end),
    ).fetchall()


@_db
def stock_day_exists(symbol, day):
    """True if the stocks table already has a row for (symbol, day)."""
    row = get_connection().execute(
        "SELECT 1 FROM stocks WHERE symbol = %s AND timestamp = %s", (symbol, day)
    ).fetchone()
    return row is not None


@_db
def add_stock_data(symbol, day, open_, high, low, close, volume, overwrite=False):
    """Record one day of stock data. With overwrite=True an existing row for that day is replaced."""
    conflict = (
        "DO UPDATE SET open = EXCLUDED.open, high = EXCLUDED.high, low = EXCLUDED.low, "
        "close = EXCLUDED.close, volume = EXCLUDED.volume"
        if overwrite else "DO NOTHING"
    )
    conn = get_connection()
    with conn.transaction():
        cur = conn.execute(
            f"""
            INSERT INTO stocks (symbol, timestamp, open, high, low, close, volume)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (symbol, timestamp) {conflict}
            """,
            (symbol, day, open_, high, low, close, volume),
        )
        if cur.rowcount == 0:
            raise ValueError(f"{symbol} already has data for {day}")
        # Cached statistics covering this day are now out of date (Beta uses every stock's returns).
        conn.execute(
            "DELETE FROM statistics_cache WHERE %s BETWEEN start_date AND end_date", (day,)
        )
    return True


PREDICTION_METHODS = {
    "linear": "Linear trend (1-year regression)",
    "drift": "Recent drift (3-month average return)",
}

# Fits ln(close) against the trading-day index over the last year, then extends the line over
# the next N weekdays. "drift" instead uses the average daily log return of the last 63 days,
# starting from the last close. The 95% band widens with the square root of the days ahead
# (and is never narrower than the regression's typical error, for the linear method).
_PREDICT_SQL = """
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
ORDER BY u.day
"""


@_db
def predict_prices(symbol, trading_days, method="linear"):
    """Predicted closes for the next trading days: [{"date", "predicted", "low", "high"}].

    Computed in the database (see _PREDICT_SQL). Empty if the symbol has too little data.
    """
    return get_connection().execute(
        _PREDICT_SQL, {"symbol": symbol, "days": trading_days, "method": method}
    ).fetchall()


# ===========================================================================
# Portfolios: S3 Portfolios, S4 Portfolio Detail, S5 Transactions, S7 Statistics
#
# A portfolio's stocks and transactions hang off its holding: the holding_access row
# with character = 'holder' links portfolios.portfolio_id to holdings.holding_id.
# ===========================================================================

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


def _owned_portfolio_row(conn, username, portfolio_id, lock=False):
    """{"portfolio_id", "name", "cash", "holding_id"} of the user's portfolio, or ValueError.

    lock=True holds a row lock on the portfolio until the surrounding transaction ends,
    so two trades on the same portfolio can't both spend the same cash.
    """
    row = conn.execute(
        """
        SELECT p.portfolio_id, p.name, p.cash, a.holding_id
        FROM portfolios AS p
        JOIN holding_access AS a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
        WHERE p.portfolio_id = %s AND p.username = %s
        """ + (" FOR UPDATE OF p" if lock else ""),
        (portfolio_id, username),
    ).fetchone()
    if row is None:
        raise ValueError("Portfolio not found")
    return row


def _add_transaction(conn, holding_id, kind, amount, symbol=None, shares=None):
    conn.execute(
        """INSERT INTO transactions (holding_id, symbol, shares, type, amount)
           VALUES (%s, %s, %s, %s, %s)""",
        (holding_id, symbol, shares, kind, amount),
    )


def _clear_statistics(conn, holding_id):
    conn.execute("DELETE FROM statistics_cache WHERE holding_id = %s", (holding_id,))


# Present market value = shares x latest close in `stocks` (rounded to cents).
_PORTFOLIO_SUMMARY_SQL = """
SELECT p.portfolio_id, p.name, p.cash,
       COALESCE(SUM(hs.shares * ROUND(lc.close::numeric, 2)), 0) AS holdings_value,
       COUNT(hs.symbol) AS stock_count,
       MAX(lc.timestamp) AS prices_as_of
FROM portfolios AS p
JOIN holding_access AS a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
LEFT JOIN holding_stocks AS hs ON hs.holding_id = a.holding_id
LEFT JOIN LATERAL (SELECT s.close, s.timestamp FROM stocks AS s
                   WHERE s.symbol = hs.symbol
                   ORDER BY s.timestamp DESC LIMIT 1) AS lc ON TRUE
WHERE p.username = %(username)s {extra}
GROUP BY p.portfolio_id
ORDER BY p.portfolio_id
"""


def _with_total(row):
    return {**row, "total_value": row["cash"] + row["holdings_value"]}


# -- S3 Portfolios -------------------------------------------------------------

@_db
def get_portfolios(username):
    """All of the user's portfolios with cash, holdings value, total value and stock count."""
    rows = get_connection().execute(
        _PORTFOLIO_SUMMARY_SQL.format(extra=""), {"username": username}
    ).fetchall()
    return [_with_total(r) for r in rows]


@_db
def get_portfolio(username, portfolio_id):
    """One portfolio summary, or None if it doesn't exist or isn't the user's."""
    row = get_connection().execute(
        _PORTFOLIO_SUMMARY_SQL.format(extra="AND p.portfolio_id = %(portfolio_id)s"),
        {"username": username, "portfolio_id": portfolio_id},
    ).fetchone()
    return _with_total(row) if row else None


def _name_taken(conn, username, name, except_id=None):
    row = conn.execute(
        """SELECT 1 FROM portfolios
           WHERE username = %s AND lower(name) = lower(%s) AND portfolio_id IS DISTINCT FROM %s""",
        (username, name, except_id),
    ).fetchone()
    return row is not None


@_db
def create_portfolio(username, name):
    """Create an empty portfolio ($0 cash) and its holding. Returns the new portfolio_id."""
    name = name.strip()
    if not 1 <= len(name) <= 50:
        raise ValueError("Name must be 1–50 characters")
    conn = get_connection()
    with conn.transaction():
        if _name_taken(conn, username, name):
            raise ValueError(f'You already have a portfolio named "{name}"')
        portfolio_id = conn.execute(
            "INSERT INTO portfolios (username, name) VALUES (%s, %s) RETURNING portfolio_id",
            (username, name),
        ).fetchone()["portfolio_id"]
        holding_id = conn.execute(
            "INSERT INTO holdings DEFAULT VALUES RETURNING holding_id"
        ).fetchone()["holding_id"]
        conn.execute(
            """INSERT INTO holding_access (username, holding_id, portfolio_id, character)
               VALUES (%s, %s, %s, 'holder')""",
            (username, holding_id, portfolio_id),
        )
    return portfolio_id


@_db
def rename_portfolio(username, portfolio_id, name):
    name = name.strip()
    if not 1 <= len(name) <= 50:
        raise ValueError("Name must be 1–50 characters")
    conn = get_connection()
    with conn.transaction():
        _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        if _name_taken(conn, username, name, except_id=portfolio_id):
            raise ValueError(f'You already have a portfolio named "{name}"')
        conn.execute("UPDATE portfolios SET name = %s WHERE portfolio_id = %s", (name, portfolio_id))


@_db
def delete_portfolio(username, portfolio_id):
    """Allowed only for an empty portfolio (no stocks, $0 cash), and never the user's last one."""
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM portfolios WHERE username = %s", (username,)
        ).fetchone()["n"]
        if count <= 1:
            raise ValueError("You can't delete your only portfolio")
        has_stocks = conn.execute(
            "SELECT 1 FROM holding_stocks WHERE holding_id = %s LIMIT 1", (p["holding_id"],)
        ).fetchone()
        if has_stocks or p["cash"] != 0:
            raise ValueError("Sell all holdings and move all cash out before deleting")
        # Deleting the holding cascades to its access row, transactions and cached statistics.
        conn.execute("DELETE FROM holdings WHERE holding_id = %s", (p["holding_id"],))
        conn.execute("DELETE FROM portfolios WHERE portfolio_id = %s", (portfolio_id,))


# -- S4 Portfolio detail: holdings and cash -----------------------------------------

@_db
def get_holdings(username, portfolio_id):
    """Stocks in a portfolio, valued at each stock's latest close."""
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, portfolio_id)
    return conn.execute(
        """
        SELECT hs.symbol, hs.shares,
               ROUND(lc.close::numeric, 2) AS last_close,
               lc.timestamp AS close_date,
               hs.shares * ROUND(lc.close::numeric, 2) AS market_value
        FROM holding_stocks AS hs
        LEFT JOIN LATERAL (SELECT s.close, s.timestamp FROM stocks AS s
                           WHERE s.symbol = hs.symbol
                           ORDER BY s.timestamp DESC LIMIT 1) AS lc ON TRUE
        WHERE hs.holding_id = %s
        ORDER BY hs.symbol
        """,
        (p["holding_id"],),
    ).fetchall()


@_db
def deposit(username, portfolio_id, amount):
    """Deposit from an external bank account."""
    amount = _check_positive_money(amount)
    conn = get_connection()
    with conn.transaction():
        p = _owned_portfolio_row(conn, username, portfolio_id, lock=True)
        conn.execute("UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s", (amount, portfolio_id))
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
        conn.execute("UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s", (amount, portfolio_id))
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
        conn.execute("UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s", (amount, from_portfolio_id))
        conn.execute("UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s", (amount, to_portfolio_id))
        _add_transaction(conn, src["holding_id"], "transfer", -amount)
        _add_transaction(conn, dst["holding_id"], "transfer", amount)


# -- S5 Transactions: buy, sell, history ------------------------------------------

@_db
def get_transactions(username, portfolio_id):
    """All transactions of a portfolio, newest first.

    Each row: transaction_id, timestamp, type (BUY/SELL/DEPOSIT/WITHDRAW/TRANSFER), symbol,
    shares, amount (signed change to cash), price (|amount| / shares for trades) and
    cash_after (the cash balance right after that transaction).
    """
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, portfolio_id)
    return conn.execute(
        """
        SELECT t.transaction_id, t.timestamp, upper(t.type) AS type, t.symbol, t.shares, t.amount,
               CASE WHEN t.shares IS NOT NULL THEN ROUND(ABS(t.amount) / t.shares, 2) END AS price,
               -- cash now, minus everything that happened after this transaction
               %(cash)s - COALESCE(SUM(t.amount) OVER (
                   ORDER BY t.timestamp DESC, t.transaction_id DESC
                   ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS cash_after
        FROM transactions AS t
        WHERE t.holding_id = %(holding_id)s
        ORDER BY t.timestamp DESC, t.transaction_id DESC
        """,
        {"cash": p["cash"], "holding_id": p["holding_id"]},
    ).fetchall()


@_db
def get_shares_held(username, portfolio_id, symbol):
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, portfolio_id)
    row = conn.execute(
        "SELECT shares FROM holding_stocks WHERE holding_id = %s AND symbol = %s",
        (p["holding_id"], symbol),
    ).fetchone()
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
        if not conn.execute("SELECT 1 FROM stocks WHERE symbol = %s LIMIT 1", (symbol,)).fetchone():
            raise ValueError(f"Unknown stock symbol {symbol}")
        if cost > p["cash"]:
            raise ValueError(f"Insufficient cash: need ${cost:,.2f}, have ${p['cash']:,.2f}")
        conn.execute("UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s", (cost, portfolio_id))
        conn.execute(
            """INSERT INTO holding_stocks (holding_id, symbol, shares) VALUES (%s, %s, %s)
               ON CONFLICT (holding_id, symbol) DO UPDATE
               SET shares = holding_stocks.shares + EXCLUDED.shares""",
            (p["holding_id"], symbol, shares),
        )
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
        row = conn.execute(
            "SELECT shares FROM holding_stocks WHERE holding_id = %s AND symbol = %s FOR UPDATE",
            (p["holding_id"], symbol),
        ).fetchone()
        held = row["shares"] if row else 0
        if shares > held:
            raise ValueError(f"You only hold {held} shares of {symbol}")
        if shares == held:
            conn.execute(
                "DELETE FROM holding_stocks WHERE holding_id = %s AND symbol = %s", (p["holding_id"], symbol)
            )
        else:
            conn.execute(
                "UPDATE holding_stocks SET shares = shares - %s WHERE holding_id = %s AND symbol = %s",
                (shares, p["holding_id"], symbol),
            )
        conn.execute(
            "UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s", (price * shares, portfolio_id)
        )
        _add_transaction(conn, p["holding_id"], "sell", price * shares, symbol, shares)
        _clear_statistics(conn, p["holding_id"])


# -- S7 Statistics (computed in the database, cached) -------------------------------

# Per stock over [start, end]: mean and standard deviation of the close, the coefficient of
# variation (std / mean), and Beta = slope of the stock's daily return against the market's.
# The market is the equal-weighted average daily return of every stock in the table.
_STOCK_STATS_SQL = """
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
ORDER BY hs.symbol
"""

# Covariance and correlation of daily returns for every pair of the holding's stocks.
_MATRIX_SQL = """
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
GROUP BY a.symbol, b.symbol
"""


def _compute_statistics(conn, holding_id, start, end):
    """Compute the statistics in SQL. Returns a JSON-friendly dict (matrix as a list of pairs)."""
    days = conn.execute(
        "SELECT COUNT(DISTINCT timestamp) AS n FROM stocks WHERE timestamp BETWEEN %s AND %s",
        (start, end),
    ).fetchone()["n"]
    if days < 2:
        raise ValueError("Not enough data in this interval (need at least 2 trading days)")
    params = {"holding_id": holding_id, "start": start, "end": end}
    stocks = conn.execute(_STOCK_STATS_SQL, params).fetchall()
    pairs = conn.execute(_MATRIX_SQL, params).fetchall()
    return {
        "symbols": [s["symbol"] for s in stocks],
        "stocks": stocks,
        "pairs": [[p["a"], p["b"], p["covariance"], p["correlation"]] for p in pairs],
    }


@_db
def get_statistics(username, subject_type, subject_id, start, end, force=False):
    """COV and Beta of each stock and the covariance/correlation matrix, over [start, end].

    Results are cached in statistics_cache per (holding, start, end); force=True recomputes.
    Returns {"name", "computed_at", "cached", "symbols", "stocks": [...],
    "covariance": {(a, b): v}, "correlation": {(a, b): v}}.
    Raises ValueError for an interval with too little data or a subject the user can't access.
    """
    if subject_type != "portfolio":
        raise ValueError("Stock list statistics are not available yet")
    if start >= end:
        raise ValueError("Start date must be before end date")
    conn = get_connection()
    p = _owned_portfolio_row(conn, username, subject_id)
    key = (p["holding_id"], start, end)

    row = None if force else conn.execute(
        """SELECT statistics, computed_at FROM statistics_cache
           WHERE holding_id = %s AND start_date = %s AND end_date = %s""",
        key,
    ).fetchone()
    cached = row is not None
    if not cached:
        stats = _compute_statistics(conn, p["holding_id"], start, end)
        row = conn.execute(
            """INSERT INTO statistics_cache (holding_id, start_date, end_date, statistics)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (holding_id, start_date, end_date)
               DO UPDATE SET statistics = EXCLUDED.statistics, computed_at = now()
               RETURNING statistics, computed_at""",
            (*key, Jsonb(stats, dumps=_json_dumps)),
        ).fetchone()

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


def _json_dumps(obj):
    return json.dumps(obj, default=lambda v: float(v) if isinstance(v, Decimal) else str(v))


# -- S2 Home --------------------------------------------------------------------

@_db
def get_home_summary(username):
    """Net worth over all portfolios, plus counts of stock lists and pending friend requests."""
    portfolios = get_portfolios(username)
    counts = get_connection().execute(
        """SELECT
             (SELECT COUNT(*) FROM holding_access
              WHERE username = %(u)s AND character = 'owner') AS stock_list_count,
             (SELECT COUNT(*) FROM friend_requests
              WHERE receiver = %(u)s AND status = 'requesting') AS pending_requests""",
        {"u": username},
    ).fetchone()
    return {
        "net_worth": sum((p["total_value"] for p in portfolios), Decimal("0")),
        "portfolio_count": len(portfolios),
        **counts,
    }
