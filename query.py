"""All database access for the app.

Screens import functions from this module and never run SQL themselves.

Stock data (S6, S8 and every price lookup) comes from the real `stocks` table:
    stocks(symbol, timestamp, open, high, low, close, volume), PRIMARY KEY (symbol, timestamp)

Login / register use the real `users` table; passwords are stored as salted scrypt hashes.
Portfolios, transactions and statistics are still SIMULATED in memory (marked below).
To move one of them to the real database, replace the function body with SQL run through
get_connection(), keeping the same arguments and returned dict shapes.
"""

import functools
import hashlib
import hmac
import math
import os
import random
import statistics
import threading
import time
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import psycopg
from psycopg.rows import dict_row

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
# SIMULATED data for portfolios, transactions and statistics
# (remove once their real queries are in place). It lives in memory, keyed by
# username, so it starts empty each time the app runs.
# ---------------------------------------------------------------------------

# Only the simulated statistics use this fake price history; everything else reads `stocks`.
_SIM_LAST_DAY = date(2018, 2, 7)
_SIM_FIRST_DAY = date(2013, 2, 8)
_SIM_MARKET = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "JNJ", "XOM"]

_portfolios = {}     # portfolio_id -> {"portfolio_id", "owner", "name", "cash"}
_holdings = {}       # portfolio_id -> {symbol: shares}

_transactions = {}   # portfolio_id -> list of transaction dicts (oldest first)
_stats_cache = {}    # (subject_type, subject_id, start, end) -> statistics dict
_stock_list_counts = {}       # username -> number of stock lists
_pending_friend_requests = {}  # username -> number of incoming requests

_CENT = Decimal("0.01")


def _money(x):
    return Decimal(str(x)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _weekdays(start, end):
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def _make_history(symbol):
    """Deterministic fake random walk (used only by the simulated statistics)."""
    rng = random.Random(symbol)
    days = list(_weekdays(_SIM_FIRST_DAY, _SIM_LAST_DAY))
    drift, vol = rng.uniform(-0.0002, 0.0008), rng.uniform(0.010, 0.022)
    closes = [1.0]
    for _ in days[1:]:
        closes.append(closes[-1] * math.exp(rng.gauss(drift, vol)))
    scale = 100 / closes[-1]
    rows = []
    for d, c in zip(days, closes):
        close = c * scale
        rows.append({"date": d, "close": close})
    return rows


_sim_history = {}


def _sim_rows(symbol, start, end):
    if symbol not in _sim_history:
        _sim_history[symbol] = _make_history(symbol)
    return [r for r in _sim_history[symbol] if start <= r["date"] <= end]


def _record(portfolio_id, kind, amount, symbol=None, shares=None, when=None):
    txns = _transactions.setdefault(portfolio_id, [])
    txns.append({
        "txn_id": sum(len(t) for t in _transactions.values()) + 1,
        "timestamp": when or datetime.now().replace(microsecond=0),
        "type": kind,
        "symbol": symbol,
        "shares": shares,
        "amount": amount,  # signed cash effect on this portfolio
        "cash_after": _portfolios[portfolio_id]["cash"],
    })


def _ensure_default_portfolio(username):
    """Mirror the real "Main" portfolio that register_user() creates, in the simulated store."""
    if not any(p["owner"] == username for p in _portfolios.values()):
        create_portfolio(username, "Main")


def _owned_portfolio(username, portfolio_id):
    p = _portfolios.get(portfolio_id)
    if p is None or p["owner"] != username:
        raise ValueError("Portfolio not found")
    return p


def _portfolio_row(p):
    holdings = get_holdings(p["portfolio_id"])
    holdings_value = sum((h["market_value"] for h in holdings), Decimal("0"))
    return {
        "portfolio_id": p["portfolio_id"],
        "name": p["name"],
        "cash": p["cash"],
        "holdings_value": holdings_value,
        "total_value": p["cash"] + holdings_value,
        "stock_count": len(holdings),
        "prices_as_of": max((h["close_date"] for h in holdings), default=None),
    }


def _invalidate_stats(subject_type, subject_id):
    for key in [k for k in _stats_cache if k[0] == subject_type and k[1] == subject_id]:
        del _stats_cache[key]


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
# Home
# ---------------------------------------------------------------------------

def get_home_summary(username):
    portfolios = get_portfolios(username)
    return {
        "net_worth": sum((p["total_value"] for p in portfolios), Decimal("0")),
        "portfolio_count": len(portfolios),
        "stock_list_count": _stock_list_counts.get(username, 0),
        "pending_requests": _pending_friend_requests.get(username, 0),
    }


# ---------------------------------------------------------------------------
# Portfolios
# ---------------------------------------------------------------------------

def get_portfolios(username):
    """All portfolios owned by the user, with cash, holdings value and total value."""
    _ensure_default_portfolio(username)
    return [_portfolio_row(p) for p in _portfolios.values() if p["owner"] == username]


def get_portfolio(username, portfolio_id):
    """One portfolio summary, or None if it does not exist or is not the user's."""
    try:
        return _portfolio_row(_owned_portfolio(username, portfolio_id))
    except ValueError:
        return None


def get_holdings(portfolio_id):
    """Holdings of a portfolio, valued at each stock's latest close."""
    rows = []
    for symbol, shares in sorted(_holdings.get(portfolio_id, {}).items()):
        latest = get_latest_price(symbol)  # real query
        close = _money(latest["close"])
        rows.append({
            "symbol": symbol,
            "shares": shares,
            "last_close": close,
            "close_date": latest["date"],
            "market_value": close * shares,
        })
    return rows


def create_portfolio(username, name):
    if any(p["owner"] == username and p["name"].lower() == name.lower() for p in _portfolios.values()):
        raise ValueError(f'You already have a portfolio named "{name}"')
    pid = max(_portfolios, default=0) + 1
    _portfolios[pid] = {"portfolio_id": pid, "owner": username, "name": name, "cash": Decimal("0.00")}
    _holdings[pid] = {}
    return pid


def rename_portfolio(username, portfolio_id, name):
    p = _owned_portfolio(username, portfolio_id)
    if any(
        q["owner"] == username and q["portfolio_id"] != portfolio_id and q["name"].lower() == name.lower()
        for q in _portfolios.values()
    ):
        raise ValueError(f'You already have a portfolio named "{name}"')
    p["name"] = name


def delete_portfolio(username, portfolio_id):
    """Allowed only for an empty portfolio (no holdings, $0 cash), and never the user's last one."""
    p = _owned_portfolio(username, portfolio_id)
    if sum(1 for q in _portfolios.values() if q["owner"] == username) <= 1:
        raise ValueError("You can't delete your only portfolio")
    if _holdings.get(portfolio_id) or p["cash"] != 0:
        raise ValueError("Sell all holdings and move all cash out before deleting")
    del _portfolios[portfolio_id]
    _holdings.pop(portfolio_id, None)
    _transactions.pop(portfolio_id, None)


def deposit(username, portfolio_id, amount):
    """Deposit from an external bank account."""
    _owned_portfolio(username, portfolio_id)["cash"] += amount
    _record(portfolio_id, "DEPOSIT", amount)


def withdraw(username, portfolio_id, amount):
    """Withdraw to an external bank account."""
    p = _owned_portfolio(username, portfolio_id)
    if amount > p["cash"]:
        raise ValueError(f"Insufficient cash: have ${p['cash']:,.2f}")
    p["cash"] -= amount
    _record(portfolio_id, "WITHDRAW", -amount)


def transfer(username, from_portfolio_id, to_portfolio_id, amount):
    """Move cash between two of the user's portfolios."""
    if from_portfolio_id == to_portfolio_id:
        raise ValueError("Source and destination must differ")
    src = _owned_portfolio(username, from_portfolio_id)
    dst = _owned_portfolio(username, to_portfolio_id)
    if amount > src["cash"]:
        raise ValueError(f"Insufficient cash in {src['name']}: have ${src['cash']:,.2f}")
    src["cash"] -= amount
    dst["cash"] += amount
    _record(from_portfolio_id, "TRANSFER", -amount)
    _record(to_portfolio_id, "TRANSFER", amount)


# ---------------------------------------------------------------------------
# Transactions (buy / sell)
# ---------------------------------------------------------------------------

def get_transactions(username, portfolio_id):
    """All transactions of a portfolio, newest first. price = |amount| / shares for trades."""
    _owned_portfolio(username, portfolio_id)
    rows = []
    for t in reversed(_transactions.get(portfolio_id, [])):
        price = abs(t["amount"]) / t["shares"] if t["shares"] else None
        rows.append({**t, "price": price.quantize(_CENT) if price is not None else None})
    return rows


def get_shares_held(portfolio_id, symbol):
    return _holdings.get(portfolio_id, {}).get(symbol, 0)


def buy_stock(username, portfolio_id, symbol, shares, price):
    p = _owned_portfolio(username, portfolio_id)
    cost = price * shares
    if cost > p["cash"]:
        raise ValueError(f"Insufficient cash: need ${cost:,.2f}, have ${p['cash']:,.2f}")
    p["cash"] -= cost
    holdings = _holdings.setdefault(portfolio_id, {})
    holdings[symbol] = holdings.get(symbol, 0) + shares
    _record(portfolio_id, "BUY", -cost, symbol, shares)
    _invalidate_stats("portfolio", portfolio_id)


def sell_stock(username, portfolio_id, symbol, shares, price):
    p = _owned_portfolio(username, portfolio_id)
    held = get_shares_held(portfolio_id, symbol)
    if shares > held:
        raise ValueError(f"You only hold {held} shares of {symbol}")
    p["cash"] += price * shares
    if held == shares:
        del _holdings[portfolio_id][symbol]
    else:
        _holdings[portfolio_id][symbol] = held - shares
    _record(portfolio_id, "SELL", price * shares, symbol, shares)
    _invalidate_stats("portfolio", portfolio_id)


# ---------------------------------------------------------------------------
# Stocks (REAL queries on the `stocks` table): S6 browser, S8 detail, prices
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
    cur = get_connection().execute(
        f"""
        INSERT INTO stocks (symbol, timestamp, open, high, low, close, volume)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (symbol, timestamp) {conflict}
        """,
        (symbol, day, open_, high, low, close, volume),
    )
    if cur.rowcount == 0:
        raise ValueError(f"{symbol} already has data for {day}")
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


# ---------------------------------------------------------------------------
# Statistics (COV, Beta, covariance/correlation matrix), cached
# ---------------------------------------------------------------------------

def _daily_returns(symbol, start, end):
    rows = _sim_rows(symbol, start, end)
    return {b["date"]: b["close"] / a["close"] - 1 for a, b in zip(rows, rows[1:])}


def get_statistics(username, subject_type, subject_id, start, end, force=False):
    """SIMULATED statistics of a portfolio (or, later, a stock list) over [start, end].

    Returns {"name", "computed_at", "cached", "symbols", "stocks": [...], "covariance": {(a, b): v},
    "correlation": {(a, b): v}}. Uses the cache unless force=True.
    Raises ValueError if there is not enough data.
    """
    if subject_type != "portfolio":
        raise ValueError("Stock list statistics are not available yet")
    p = _owned_portfolio(username, subject_id)
    key = (subject_type, subject_id, start, end)
    if not force and key in _stats_cache:
        return {**_stats_cache[key], "cached": True}

    time.sleep(0.5)  # simulate a slow in-database computation
    holdings = _holdings.get(subject_id, {})
    symbols = sorted(holdings)
    returns = {s: _daily_returns(s, start, end) for s in set(_SIM_MARKET) | set(symbols)}
    days = sorted(set().union(*(r.keys() for r in returns.values())))
    if len(days) < 2:
        raise ValueError("Not enough data in this interval (need at least 2 trading days)")
    market = {d: statistics.mean(returns[s][d] for s in returns if d in returns[s]) for d in days}
    market_var = statistics.variance(market.values())

    stocks = []
    for s in symbols:
        closes = [r["close"] for r in _sim_rows(s, start, end)]
        r_s = [returns[s][d] for d in days]
        mean, std = statistics.mean(closes), statistics.stdev(closes)
        stocks.append({
            "symbol": s,
            "shares": holdings[s],
            "mean_close": _money(mean),
            "std_dev": _money(std),
            "cov": std / mean,
            "beta": statistics.covariance(r_s, [market[d] for d in days]) / market_var,
            "observations": len(closes),
        })

    covariance, correlation = {}, {}
    for a in symbols:
        for b in symbols:
            ra, rb = [returns[a][d] for d in days], [returns[b][d] for d in days]
            covariance[(a, b)] = statistics.covariance(ra, rb)
            correlation[(a, b)] = statistics.correlation(ra, rb)

    result = {
        "name": p["name"],
        "computed_at": datetime.now().replace(microsecond=0),
        "symbols": symbols,
        "stocks": stocks,
        "covariance": covariance,
        "correlation": correlation,
    }
    _stats_cache[key] = result
    return {**result, "cached": False}
