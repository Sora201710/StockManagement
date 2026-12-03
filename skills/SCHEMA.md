# Database Schema

Relational schema for the Stock Social Network. Each relation keeps its ID from the normalization work
(U.1, P.2, …) and gets a SQL table name. **PK** = primary key, **FK** = foreign key.

Every functional dependency listed has a key on its left-hand side, so each relation is in BCNF.

## Relational Schema

```
Users(username, password)
FriendRequests(sender, receiver, status, timestamp)
Stocks(symbol, timestamp, open, high, low, close, volume)
Portfolios(portfolio_id, username, name, cash)
Holdings(holding_id, name, is_public)
HoldingAccess(username, holding_id, portfolio_id, character)
HoldingStocks(holding_id, symbol, shares)
Transactions(transaction_id, holding_id, symbol, shares, timestamp, type, amount)
Reviews(review_id, author, holding_id, content, created_at, updated_at)
StatisticsCache(holding_id, start_date, end_date, statistics, computed_at)
```

## Overview

| ID | Table | Holds | Used by |
|---|---|---|---|
| U.1 | `users` | Accounts | Login / Register |
| U.2 | `friend_requests` | Friend requests and friendships | Friends pages |
| — | `stocks` | Daily stock prices (historic + added) | Stocks, Stock Detail, every price lookup |
| P.1 | `portfolios` | Portfolios and their cash | Portfolio pages |
| P.2 | `holding_access` | Who can use each holding, and how | Portfolios, Stock Lists, sharing |
| P.3 | `holding_stocks` | Stocks and share counts inside a holding | Holdings tables, statistics |
| P.4 | `transactions` | Trades and cash movements | Transactions page |
| P.5 | `holdings` | One row per holding: name and visibility | Stock Lists, public lists |
| — | `reviews` | Reviews of stock lists | Reviews page |
| — | `statistics_cache` | Cached COV / Beta / matrix results | Statistics page |

A **holding** is a collection of stocks. Every portfolio has one holding for its stocks, and every
stock list is a holding of its own.

```mermaid
erDiagram
    users ||--o{ friend_requests : "sends / receives"
    users ||--o{ portfolios : owns
    users ||--o{ holding_access : has
    portfolios ||--o| holding_access : "its holding"
    holdings ||--o{ holding_access : "accessed via"
    holdings ||--o{ holding_stocks : contains
    holdings ||--o{ transactions : records
    holdings ||--o{ reviews : "reviewed in"
    holdings ||--o{ statistics_cache : "cached for"
    users ||--o{ reviews : writes
```

---

## Users

### U.1 `users`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `username` | `VARCHAR(30)` | **PK** | 3–30 letters, digits or `_`; unique ignoring case |
| `password` | `VARCHAR(128)` | NOT NULL | Salted hash, never plaintext |

**FD:** `username ⇒ password`

### U.2 `friend_requests`

One row per (sender, receiver) pair. It holds both pending requests and friendships.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `sender` | `VARCHAR(30)` | **PK**, FK → `users` | |
| `receiver` | `VARCHAR(30)` | **PK**, FK → `users` | `CHECK (sender <> receiver)` |
| `status` | `VARCHAR(10)` | NOT NULL, `CHECK` in (`requesting`, `accepted`, `rejected`, `removed`) | `accepted` = the two users are friends |
| `timestamp` | `TIMESTAMP` | NOT NULL, default `now()` | When the status last changed, for the 5-minute cooldown |

**FD:** `sender, receiver ⇒ status, timestamp`

---

## Stocks

### `stocks`

The provided 5-year S&P 500 data. Daily data added in the app goes into the same table.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `symbol` | `VARCHAR(5)` | **PK** | e.g. `AAPL`, `BRK.B` |
| `timestamp` | `DATE` | **PK** | Trading day |
| `open` | `REAL` | | A few historic rows have no open price |
| `high` | `REAL` | | |
| `low` | `REAL` | | |
| `close` | `REAL` | | Present market value uses the latest close |
| `volume` | `INTEGER` | | Shares traded that day |

**FD:** `symbol, timestamp ⇒ open, high, low, close, volume`

---

## Portfolios and holdings

### P.1 `portfolios`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `portfolio_id` | `SERIAL` | **PK** | |
| `username` | `VARCHAR(30)` | NOT NULL, FK → `users` | Owner; portfolios are never shared |
| `name` | `VARCHAR(50)` | NOT NULL, `UNIQUE (username, name)` | Default portfolio: "Main" |
| `cash` | `NUMERIC(14,2)` | NOT NULL, default `0`, `CHECK (cash >= 0)` | Cash account |

**FD:** `portfolio_id ⇒ username, name, cash`

### P.5 `holdings`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `holding_id` | `SERIAL` | **PK** | |
| `name` | `VARCHAR(50)` | | Stock list name; NULL for a portfolio's holding (the portfolio has the name) |
| `is_public` | `BOOLEAN` | NOT NULL, default `FALSE` | Public lists are visible to every user |

**FD:** `holding_id ⇒ name, is_public`

### P.2 `holding_access`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `username` | `VARCHAR(30)` | **PK**, FK → `users` | |
| `holding_id` | `INTEGER` | **PK**, FK → `holdings` `ON DELETE CASCADE` | |
| `portfolio_id` | `INTEGER` | FK → `portfolios` `ON DELETE CASCADE` | Set only when `character = 'holder'` |
| `character` | `VARCHAR(6)` | NOT NULL, `CHECK` in (`holder`, `owner`, `viewer`) | See below |

| `character` | Meaning |
|---|---|
| `holder` | The holding is the stocks of the user's portfolio `portfolio_id` |
| `owner` | The user created this stock list |
| `viewer` | The stock list was shared with this user, a friend of the owner |

**FD:** `username, holding_id ⇒ portfolio_id, character`

Constraint: `CHECK ((character = 'holder') = (portfolio_id IS NOT NULL))`

### P.3 `holding_stocks`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `holding_id` | `INTEGER` | **PK**, FK → `holdings` `ON DELETE CASCADE` | |
| `symbol` | `VARCHAR(5)` | **PK** | Must exist in `stocks` (checked by the app, because `symbol` alone isn't a key there) |
| `shares` | `INTEGER` | NOT NULL, `CHECK (shares > 0)` | Row deleted when shares reach 0 |

**FD:** `holding_id, symbol ⇒ shares`

### P.4 `transactions`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `transaction_id` | `SERIAL` | **PK** | |
| `holding_id` | `INTEGER` | NOT NULL, FK → `holdings` `ON DELETE CASCADE` | The portfolio's holding |
| `symbol` | `VARCHAR(5)` | | NULL for cash transactions |
| `shares` | `INTEGER` | `CHECK (shares > 0)` | NULL for cash transactions |
| `timestamp` | `TIMESTAMP` | NOT NULL, default `now()` | |
| `type` | `VARCHAR(8)` | NOT NULL, `CHECK` in (`buy`, `sell`, `deposit`, `withdraw`, `transfer`) | |
| `amount` | `NUMERIC(14,2)` | NOT NULL | Signed change to cash: negative for buy, withdraw and transfer out. Price per share = `abs(amount) / shares` |

**FD:** `transaction_id ⇒ holding_id, symbol, shares, timestamp, type, amount`

Constraint: `CHECK ((type IN ('buy', 'sell')) = (symbol IS NOT NULL AND shares IS NOT NULL))`

---

## Social

### `reviews`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `review_id` | `SERIAL` | **PK** | |
| `author` | `VARCHAR(30)` | NOT NULL, FK → `users` | |
| `holding_id` | `INTEGER` | NOT NULL, FK → `holdings` `ON DELETE CASCADE` | The stock list reviewed; deleting the list deletes its reviews |
| `content` | `VARCHAR(4000)` | NOT NULL, `CHECK (length(content) >= 1)` | At most 4000 characters |
| `created_at` | `TIMESTAMP` | NOT NULL, default `now()` | |
| `updated_at` | `TIMESTAMP` | | Set when the review is edited (shown as "edited") |

`UNIQUE (author, holding_id)`: one review per user per list.

**FDs:** `review_id ⇒ author, holding_id, content, created_at, updated_at` and `author, holding_id ⇒ review_id`

---

## Statistics

### `statistics_cache`

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `holding_id` | `INTEGER` | **PK**, FK → `holdings` `ON DELETE CASCADE` | A portfolio's holding or a stock list |
| `start_date` | `DATE` | **PK** | |
| `end_date` | `DATE` | **PK** | `CHECK (start_date < end_date)` |
| `statistics` | `JSONB` | NOT NULL | Per-stock COV and Beta, and the covariance / correlation matrix |
| `computed_at` | `TIMESTAMP` | NOT NULL, default `now()` | |

**FD:** `holding_id, start_date, end_date ⇒ statistics, computed_at`

Rows for a holding are deleted when its stocks change. Rows covering a date are deleted when daily data
is added for that date.

---

## Queries (relational algebra)

| Purpose | Query |
|---|---|
| Get portfolios | `portfolio_list = π portfolio_id, name, cash (σ username = current_user (portfolios))` |
| Stock holdings for display | `stock_list = π symbol, shares (σ holding_id = required_holding (holding_stocks))` |
| Holdings I hold or own | `holding_list = π holding_id (σ username = current_user ∧ character ∈ {holder, owner} (holding_access))` |
| Transaction history | `transaction_history = π timestamp, shares, symbol, type (holding_list ⋈ transactions)` |
| Transaction history with prices | `transaction_history_with_stock_price = π timestamp, shares, symbol, open, close, type (transaction_history ⋈ stocks)`, joined on symbol and the transaction's date |
| Visibility of a holding to a user | `visible = π character (σ holding_id = required_holding ∧ username = current_user (holding_access))` |
| Stocks bought | `stock_bought = π symbol (σ type = buy (transactions))` |
| Incoming friend requests | `incoming = π sender (σ receiver = current_user ∧ status = requesting (friend_requests))` |
| Status of my request to a user | `status = π status (σ sender = current_user ∧ receiver = required_user (friend_requests))` |
