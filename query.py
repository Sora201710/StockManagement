"""All database access for the app.

Screens import functions from this module and never run SQL themselves.

For now every function works on SIMULATED in-memory data, so the UI can be built
without the database. To move to the real database, replace each function body with
SQL run through get_connection(). Keep the same arguments and the same returned dict
shapes (psycopg's dict_row gives dicts like these), and the screens will not need to
change.

Simulated login: username "demo", password "demo1234".
"""

import math
import random
import statistics
import time
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import psycopg

DB_CONFIG = {
    "host": "localhost",
    "port": 5433,
    "dbname": "postgres",
    "user": "postgres",
    "password": "postgres",
}


def get_connection():
    """Open a connection to the PostgreSQL database (through the SSH tunnel)."""
    return psycopg.connect(**DB_CONFIG)


# ---------------------------------------------------------------------------
# Simulated data (remove once real queries are in place)
# ---------------------------------------------------------------------------

_users = {
    "demo": {"user_id": 1, "username": "demo", "password": "demo1234"},
}

_LAST_DAY = date(2018, 2, 7)
_FIVE_YEARS_AGO = date(2013, 2, 8)

_final_close = {  # symbol -> close on _LAST_DAY; history is generated backwards from it
    "AAPL": 159.54, "MSFT": 89.61, "GOOGL": 1055.41, "AMZN": 1416.78,
    "NVDA": 217.52, "JNJ": 134.20, "XOM": 78.75,
}

_portfolios = {
    1: {"portfolio_id": 1, "owner_id": 1, "name": "Main", "cash": Decimal("5000.00")},
    2: {"portfolio_id": 2, "owner_id": 1, "name": "Retirement", "cash": Decimal("1250.50")},
}

_holdings = {  # portfolio_id -> {symbol: shares}
    1: {"AAPL": 10, "MSFT": 25, "GOOGL": 2},
    2: {"JNJ": 40, "XOM": 15},
}

_transactions = {}   # portfolio_id -> list of transaction dicts (oldest first)
_stats_cache = {}    # (subject_type, subject_id, start, end) -> statistics dict
_stock_list_counts = {1: 2}        # user_id -> number of stock lists
_pending_friend_requests = {1: 1}  # user_id -> number of incoming requests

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
    """Deterministic random walk ending at the symbol's final close."""
    rng = random.Random(symbol)
    days = list(_weekdays(_FIVE_YEARS_AGO, _LAST_DAY))
    drift, vol = rng.uniform(-0.0002, 0.0008), rng.uniform(0.010, 0.022)
    closes = [1.0]
    for _ in days[1:]:
        closes.append(closes[-1] * math.exp(rng.gauss(drift, vol)))
    scale = _final_close[symbol] / closes[-1]
    rows = []
    for i, (d, c) in enumerate(zip(days, closes)):
        close = c * scale
        open_ = close * math.exp(rng.gauss(0, vol / 2))
        high = max(open_, close) * (1 + abs(rng.gauss(0, vol / 2)))
        low = min(open_, close) * (1 - abs(rng.gauss(0, vol / 2)))
        rows.append({
            "date": d, "open": _money(open_), "high": _money(high), "low": _money(low),
            "close": _money(close), "volume": int(rng.uniform(5e6, 6e7)),
            # Pretend the last AAPL day was entered by a user, to show the Source column.
            "source": "user" if symbol == "AAPL" and i == len(days) - 1 else "historic",
        })
    return rows


_history = {s: _make_history(s) for s in _final_close}


def _close_on(symbol, day):
    return next(r["close"] for r in reversed(_history[symbol]) if r["date"] <= day)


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


def _seed_transactions():
    """Create a deposit + buys that lead to the starting cash and holdings above."""
    buy_day = date(2018, 1, 4)
    for pid, holdings in _holdings.items():
        p = _portfolios[pid]
        costs = {s: _close_on(s, buy_day) * n for s, n in holdings.items()}
        final_cash = p["cash"]
        p["cash"] = final_cash + sum(costs.values())
        _record(pid, "DEPOSIT", p["cash"], when=datetime(2018, 1, 3, 9, 30))
        for i, (symbol, cost) in enumerate(costs.items()):
            p["cash"] -= cost
            _record(pid, "BUY", -cost, symbol, holdings[symbol], datetime(2018, 1, 4, 10, i))


_seed_transactions()


def _owned_portfolio(user_id, portfolio_id):
    p = _portfolios.get(portfolio_id)
    if p is None or p["owner_id"] != user_id:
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

def authenticate(username, password):
    """Return {"user_id", "username"} if the credentials are valid, else None."""
    u = _users.get(username.lower())
    if u is None or u["password"] != password:
        return None
    return {"user_id": u["user_id"], "username": u["username"]}


def register_user(username, password):
    """Create a user and their default "Main" portfolio. Raises ValueError if the username is taken."""
    if username.lower() in _users:
        raise ValueError("Username already exists")
    user_id = max(u["user_id"] for u in _users.values()) + 1
    _users[username.lower()] = {"user_id": user_id, "username": username, "password": password}
    create_portfolio(user_id, "Main")
    return {"user_id": user_id, "username": username}


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------

def get_home_summary(user_id):
    portfolios = get_portfolios(user_id)
    return {
        "net_worth": sum((p["total_value"] for p in portfolios), Decimal("0")),
        "portfolio_count": len(portfolios),
        "stock_list_count": _stock_list_counts.get(user_id, 0),
        "pending_requests": _pending_friend_requests.get(user_id, 0),
    }


# ---------------------------------------------------------------------------
# Portfolios
# ---------------------------------------------------------------------------

def get_portfolios(user_id):
    """All portfolios owned by the user, with cash, holdings value and total value."""
    return [_portfolio_row(p) for p in _portfolios.values() if p["owner_id"] == user_id]


def get_portfolio(user_id, portfolio_id):
    """One portfolio summary, or None if it does not exist or is not the user's."""
    try:
        return _portfolio_row(_owned_portfolio(user_id, portfolio_id))
    except ValueError:
        return None


def get_holdings(portfolio_id):
    """Holdings of a portfolio, valued at each stock's latest close."""
    rows = []
    for symbol, shares in sorted(_holdings.get(portfolio_id, {}).items()):
        latest = get_latest_price(symbol)
        rows.append({
            "symbol": symbol,
            "shares": shares,
            "last_close": latest["close"],
            "close_date": latest["date"],
            "market_value": latest["close"] * shares,
        })
    return rows


def create_portfolio(user_id, name):
    if any(p["owner_id"] == user_id and p["name"].lower() == name.lower() for p in _portfolios.values()):
        raise ValueError(f'You already have a portfolio named "{name}"')
    pid = max(_portfolios, default=0) + 1
    _portfolios[pid] = {"portfolio_id": pid, "owner_id": user_id, "name": name, "cash": Decimal("0.00")}
    _holdings[pid] = {}
    return pid


def rename_portfolio(user_id, portfolio_id, name):
    p = _owned_portfolio(user_id, portfolio_id)
    if any(
        q["owner_id"] == user_id and q["portfolio_id"] != portfolio_id and q["name"].lower() == name.lower()
        for q in _portfolios.values()
    ):
        raise ValueError(f'You already have a portfolio named "{name}"')
    p["name"] = name


def delete_portfolio(user_id, portfolio_id):
    """Allowed only for an empty portfolio (no holdings, $0 cash), and never the user's last one."""
    p = _owned_portfolio(user_id, portfolio_id)
    if sum(1 for q in _portfolios.values() if q["owner_id"] == user_id) <= 1:
        raise ValueError("You can't delete your only portfolio")
    if _holdings.get(portfolio_id) or p["cash"] != 0:
        raise ValueError("Sell all holdings and move all cash out before deleting")
    del _portfolios[portfolio_id]
    _holdings.pop(portfolio_id, None)
    _transactions.pop(portfolio_id, None)


def deposit(user_id, portfolio_id, amount):
    """Deposit from an external bank account."""
    _owned_portfolio(user_id, portfolio_id)["cash"] += amount
    _record(portfolio_id, "DEPOSIT", amount)


def withdraw(user_id, portfolio_id, amount):
    """Withdraw to an external bank account."""
    p = _owned_portfolio(user_id, portfolio_id)
    if amount > p["cash"]:
        raise ValueError(f"Insufficient cash: have ${p['cash']:,.2f}")
    p["cash"] -= amount
    _record(portfolio_id, "WITHDRAW", -amount)


def transfer(user_id, from_portfolio_id, to_portfolio_id, amount):
    """Move cash between two of the user's portfolios."""
    if from_portfolio_id == to_portfolio_id:
        raise ValueError("Source and destination must differ")
    src = _owned_portfolio(user_id, from_portfolio_id)
    dst = _owned_portfolio(user_id, to_portfolio_id)
    if amount > src["cash"]:
        raise ValueError(f"Insufficient cash in {src['name']}: have ${src['cash']:,.2f}")
    src["cash"] -= amount
    dst["cash"] += amount
    _record(from_portfolio_id, "TRANSFER", -amount)
    _record(to_portfolio_id, "TRANSFER", amount)


# ---------------------------------------------------------------------------
# Transactions (buy / sell)
# ---------------------------------------------------------------------------

def get_transactions(user_id, portfolio_id):
    """All transactions of a portfolio, newest first. price = |amount| / shares for trades."""
    _owned_portfolio(user_id, portfolio_id)
    rows = []
    for t in reversed(_transactions.get(portfolio_id, [])):
        price = abs(t["amount"]) / t["shares"] if t["shares"] else None
        rows.append({**t, "price": price.quantize(_CENT) if price is not None else None})
    return rows


def get_shares_held(portfolio_id, symbol):
    return _holdings.get(portfolio_id, {}).get(symbol, 0)


def buy_stock(user_id, portfolio_id, symbol, shares, price):
    p = _owned_portfolio(user_id, portfolio_id)
    cost = price * shares
    if cost > p["cash"]:
        raise ValueError(f"Insufficient cash: need ${cost:,.2f}, have ${p['cash']:,.2f}")
    p["cash"] -= cost
    holdings = _holdings.setdefault(portfolio_id, {})
    holdings[symbol] = holdings.get(symbol, 0) + shares
    _record(portfolio_id, "BUY", -cost, symbol, shares)
    _invalidate_stats("portfolio", portfolio_id)


def sell_stock(user_id, portfolio_id, symbol, shares, price):
    p = _owned_portfolio(user_id, portfolio_id)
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
# Stocks: prices, history, prediction
# ---------------------------------------------------------------------------

def get_stock_symbols():
    """Every symbol in the unified stock data."""
    return sorted(_history)


def get_latest_date():
    """Most recent date in the unified stock data (end of the preset intervals)."""
    return max(rows[-1]["date"] for rows in _history.values())


def get_earliest_date(symbol=None):
    """Oldest date in the unified stock data (for one symbol, or for all)."""
    if symbol is not None:
        return _history[symbol][0]["date"]
    return min(rows[0]["date"] for rows in _history.values())


def get_latest_price(symbol):
    """{"close", "date", "prev_close"} for a symbol, or None if the symbol is unknown."""
    rows = _history.get(symbol)
    if not rows:
        return None
    return {"close": rows[-1]["close"], "date": rows[-1]["date"], "prev_close": rows[-2]["close"]}


def get_stock_history(symbol, start, end):
    """Daily rows (date, open, high, low, close, volume, source) between start and end, oldest first."""
    return [r for r in _history.get(symbol, []) if start <= r["date"] <= end]


PREDICTION_METHODS = {
    "linear": "Linear trend (1-year regression)",
    "drift": "Recent drift (3-month average return)",
}


def predict_prices(symbol, trading_days, method="linear"):
    """Predicted closes for the next trading days: [{"date", "predicted", "low", "high"}]."""
    time.sleep(0.3)  # simulate work
    closes = [float(r["close"]) for r in _history[symbol][-252:]]
    logs = [math.log(c) for c in closes]
    n = len(logs)
    if method == "drift":
        rets = [b - a for a, b in zip(logs[-64:], logs[-63:])]
        slope, intercept = statistics.mean(rets), logs[-1] - statistics.mean(rets) * (n - 1)
    else:
        slope, intercept = statistics.linear_regression(range(n), logs)
    resid = statistics.stdev(y - (intercept + slope * x) for x, y in enumerate(logs))
    daily_vol = statistics.stdev(b - a for a, b in zip(logs, logs[1:]))

    rows, d, k = [], _history[symbol][-1]["date"], 0
    while k < trading_days:
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        k += 1
        mid = intercept + slope * (n - 1 + k)
        band = max(resid, daily_vol * math.sqrt(k))
        rows.append({
            "date": d,
            "predicted": _money(math.exp(mid)),
            "low": _money(math.exp(mid - 1.96 * band)),
            "high": _money(math.exp(mid + 1.96 * band)),
        })
    return rows


# ---------------------------------------------------------------------------
# Statistics (COV, Beta, covariance/correlation matrix), cached
# ---------------------------------------------------------------------------

def _daily_returns(symbol, start, end):
    rows = get_stock_history(symbol, start, end)
    return {b["date"]: float(b["close"]) / float(a["close"]) - 1 for a, b in zip(rows, rows[1:])}


def get_statistics(user_id, subject_type, subject_id, start, end, force=False):
    """Statistics of a portfolio (or, later, a stock list) over [start, end].

    Returns {"name", "computed_at", "cached", "symbols", "stocks": [...], "covariance": {(a, b): v},
    "correlation": {(a, b): v}}. Uses the cache unless force=True.
    Raises ValueError if there is not enough data.
    """
    if subject_type != "portfolio":
        raise ValueError("Stock list statistics are not available yet")
    p = _owned_portfolio(user_id, subject_id)
    key = (subject_type, subject_id, start, end)
    if not force and key in _stats_cache:
        return {**_stats_cache[key], "cached": True}

    time.sleep(0.5)  # simulate a slow in-database computation
    holdings = _holdings.get(subject_id, {})
    symbols = sorted(holdings)
    returns = {s: _daily_returns(s, start, end) for s in _history}
    days = sorted(set().union(*(r.keys() for r in returns.values())))
    if len(days) < 2:
        raise ValueError("Not enough data in this interval (need at least 2 trading days)")
    market = {d: statistics.mean(returns[s][d] for s in returns if d in returns[s]) for d in days}
    market_var = statistics.variance(market.values())

    stocks = []
    for s in symbols:
        closes = [float(r["close"]) for r in get_stock_history(s, start, end)]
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
