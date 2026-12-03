"""All database access for the app.

Screens import functions from this module and never run SQL themselves.

For now every function works on SIMULATED in-memory data, so the UI can be built
without the database. To move to the real database, replace each function body with
SQL run through get_connection(). Keep the same arguments and the same returned dict
shapes (psycopg's dict_row gives dicts like these), and the screens will not need to
change.

Simulated login: username "demo", password "demo1234".
"""

from datetime import date
from decimal import Decimal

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

_latest_close = {  # symbol -> (last close, date of that close)
    "AAPL": (Decimal("159.54"), date(2018, 2, 7)),
    "MSFT": (Decimal("89.61"), date(2018, 2, 7)),
    "GOOGL": (Decimal("1055.41"), date(2018, 2, 7)),
    "JNJ": (Decimal("134.20"), date(2018, 2, 7)),
    "XOM": (Decimal("78.75"), date(2018, 2, 7)),
}

_portfolios = {
    1: {"portfolio_id": 1, "owner_id": 1, "name": "Main", "cash": Decimal("5000.00")},
    2: {"portfolio_id": 2, "owner_id": 1, "name": "Retirement", "cash": Decimal("1250.50")},
}

_holdings = {  # portfolio_id -> {symbol: shares}
    1: {"AAPL": 10, "MSFT": 25, "GOOGL": 2},
    2: {"JNJ": 40, "XOM": 15},
}

_stock_list_counts = {1: 2}        # user_id -> number of stock lists
_pending_friend_requests = {1: 1}  # user_id -> number of incoming requests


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
        close, close_date = _latest_close[symbol]
        rows.append({
            "symbol": symbol,
            "shares": shares,
            "last_close": close,
            "close_date": close_date,
            "market_value": close * shares,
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


def deposit(user_id, portfolio_id, amount):
    """Deposit from an external bank account."""
    _owned_portfolio(user_id, portfolio_id)["cash"] += amount


def withdraw(user_id, portfolio_id, amount):
    """Withdraw to an external bank account."""
    p = _owned_portfolio(user_id, portfolio_id)
    if amount > p["cash"]:
        raise ValueError(f"Insufficient cash: have ${p['cash']:,.2f}")
    p["cash"] -= amount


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
