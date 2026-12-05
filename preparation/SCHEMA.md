# Database Schema

Relational schema for the Stock Social Network. Each relation keeps its ID from the normalization work
(U.1, P.2, …) and gets a SQL table name. **PK** = primary key, **FK** = foreign key.

Every functional dependency listed has a key on its left-hand side, so each relation is in BCNF.

The tables use only the types and constraints from Lectures 6–7 (`INT`, `FLOAT`, `VARCHAR`, `BOOLEAN`,
`DATE`, `TIME`; `PRIMARY KEY`, `UNIQUE`, `NOT NULL`, `DEFAULT`, `CHECK`, `REFERENCES ... ON DELETE CASCADE`).
So:

- Ids are `INT` keys assigned by the app: the largest id in the table plus one.
- Money is stored in whole cents (`INT`), e.g. $1,595.40 is `159540`. The app converts to and from dollars.
- A moment is stored as a `DATE` column plus a `TIME` column, both written by the app.

## Statistics Interpretation

### COV (coefficient of variation)

It measures how much the price wandered around its average, relative to the price itself.

### Beta

Beta measures how much a stock's daily return moves with the market's daily return.

### Covariance matrix (of daily returns)

Each cell (A, B) is the covariance of A's and B's daily returns.

- Positive: A and B tend to go up on the same days and down on the same days.
- Negative: when one goes up, the other tends to go down.
- Near 0: no consistent relationship.
- Diagonal cells (A, A): the variance of A's returns, i.e. how volatile A is on its own.

### Correlation matrix

Correlation = covariance ÷ (std dev of A × std dev of B). That scales every cell to between −1 and +1.

- +1: the two always move together in proportion.
- 0.7 to 1: they move strongly together (e.g. two big tech stocks).
- around 0: unrelated.
- negative: they tend to move in opposite directions.
- The diagonal is always 1, since every stock is perfectly correlated with itself.

### Correlation vs Covariance

Covariance tells you the direction (+/−) and also mixes in how volatile the two stocks are.

- Its units are return × return, and it has no fixed range.
- A large value might mean the two stocks move together closely, or just that both are very volatile.

Correlation = cov(A, B) ÷ (std dev of A × std dev of B).

- Dividing out each stock's volatility leaves only how closely they move together.
- It's always between −1 and +1, so you can compare it across pairs.

### Reading it for a portfolio

- Diversification: if most pairs have high correlation, the stocks rise and fall together, so the portfolio is about as risky as any one of them. Pairs with low or negative correlation offset each other and lower the portfolio's overall swings.
- Risk: high-Beta stocks make the portfolio more sensitive to market moves. Low-Beta ones steady it.
- Typical use: look for stocks with high correlation to each other (redundant, adding little diversification) and stocks with low correlation to the rest (good diversifiers).
- Caveat: all of these depend on the interval you pick. They describe the past, and relationships between stocks can change.

## Relational Schema

```
Users(username, password)
FriendRequests(sender, receiver, status, changed_date, changed_time)
Stocks(symbol, timestamp, open, high, low, close, volume)
Portfolios(portfolio_id, username, name, cash)
Holdings(holding_id, name, is_public)
HoldingAccess(username, holding_id, portfolio_id, character)
HoldingStocks(holding_id, symbol, shares)
Transactions(transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
Reviews(review_id, author, holding_id, content, created_date, created_time, updated_date, updated_time)
StockDailyReturns(symbol, timestamp, close, prev_timestamp, r)
MarketDailyReturns(timestamp, m)
```

## Overview

| ID  | Table             | Holds                                    | Used by                                  |
| --- | ----------------- | ---------------------------------------- | ---------------------------------------- |
| U.1 | `users`           | Accounts                                 | Login / Register                         |
| U.2 | `friend_requests` | Friend requests and friendships          | Friends pages                            |
| —   | `stocks`          | Daily stock prices (historic + added)    | Stocks, Stock Detail, every price lookup |
| P.1 | `portfolios`      | Portfolios and their cash                | Portfolio pages                          |
| P.2 | `holding_access`  | Who can use each holding, and how        | Portfolios, Stock Lists, sharing         |
| P.3 | `holding_stocks`  | Stocks and share counts inside a holding | Holdings tables, statistics              |
| P.4 | `transactions`    | Trades and cash movements                | Transactions page                        |
| P.5 | `holdings`        | One row per holding: name and visibility | Stock Lists, public lists                |
| —   | `reviews`         | Reviews of stock lists                   | Reviews page                             |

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
    users ||--o{ reviews : writes
```

`stock_daily_returns` and `market_daily_returns` (see Statistics) are materialized views computed from `stocks`.

---

## Users

### U.1 `users`

| Column     | Type           | Constraints                      | Notes                                                            |
| ---------- | -------------- | -------------------------------- | ---------------------------------------------------------------- |
| `username` | `VARCHAR(30)`  | **PK**, `CHECK (username <> '')` | 3–30 letters, digits or `_` (checked by the app); case-sensitive |
| `password` | `VARCHAR(128)` | NOT NULL                         | Salted hash, never plaintext                                     |

**FD:** `username ⇒ password`

### U.2 `friend_requests`

One row per (sender, receiver) pair. It holds both pending requests and friendships.

| Column         | Type          | Constraints                                                          | Notes                                                         |
| -------------- | ------------- | -------------------------------------------------------------------- | ------------------------------------------------------------- |
| `sender`       | `VARCHAR(30)` | **PK**, FK → `users`                                                 |                                                               |
| `receiver`     | `VARCHAR(30)` | **PK**, FK → `users`                                                 | `CHECK (sender <> receiver)`                                  |
| `status`       | `VARCHAR(10)` | NOT NULL, `CHECK (status = 'requesting' OR … OR status = 'removed')` | `requesting`, `accepted` (= friends), `rejected` or `removed` |
| `changed_date` | `DATE`        | NOT NULL                                                             | When the status last changed, for the 5-minute cooldown       |
| `changed_time` | `TIME`        | NOT NULL                                                             |                                                               |

**FD:** `sender, receiver ⇒ status, changed_date, changed_time`

---

## Stocks

### `stocks`

The provided 5-year S&P 500 data. Daily data added in the app goes into the same table.

| Column      | Type         | Constraints | Notes                                      |
| ----------- | ------------ | ----------- | ------------------------------------------ |
| `symbol`    | `VARCHAR(5)` | **PK**      | e.g. `AAPL`, `BRK.B`                       |
| `timestamp` | `DATE`       | **PK**      | Trading day                                |
| `open`      | `REAL`       |             | A few historic rows have no open price     |
| `high`      | `REAL`       |             |                                            |
| `low`       | `REAL`       |             |                                            |
| `close`     | `REAL`       |             | Present market value uses the latest close |
| `volume`    | `INTEGER`    |             | Shares traded that day                     |

**FD:** `symbol, timestamp ⇒ open, high, low, close, volume`

---

## Portfolios and holdings

### P.1 `portfolios`

| Column         | Type          | Constraints                                               | Notes                                                                        |
| -------------- | ------------- | --------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `portfolio_id` | `INT`         | **PK**                                                    |                                                                              |
| `username`     | `VARCHAR(30)` | NOT NULL, FK → `users`                                    | Owner; portfolios are never shared                                           |
| `name`         | `VARCHAR(50)` | NOT NULL, `CHECK (name <> '')`, `UNIQUE (username, name)` | Default portfolio: "Main". The app also refuses names differing only in case |
| `cash`         | `INT`         | NOT NULL, default `0`, `CHECK (cash >= 0)`                | Cash account, in cents (at most $21,474,836.47)                              |

**FD:** `portfolio_id ⇒ username, name, cash`

### P.5 `holdings`

| Column       | Type          | Constraints               | Notes                                                                        |
| ------------ | ------------- | ------------------------- | ---------------------------------------------------------------------------- |
| `holding_id` | `INT`         | **PK**                    |                                                                              |
| `name`       | `VARCHAR(50)` |                           | Stock list name; NULL for a portfolio's holding (the portfolio has the name) |
| `is_public`  | `BOOLEAN`     | NOT NULL, default `FALSE` | Public lists are visible to every user                                       |

**FD:** `holding_id ⇒ name, is_public`

### P.2 `holding_access`

| Column         | Type          | Constraints                                                                             | Notes                                |
| -------------- | ------------- | --------------------------------------------------------------------------------------- | ------------------------------------ |
| `username`     | `VARCHAR(30)` | **PK**, FK → `users`                                                                    |                                      |
| `holding_id`   | `INT`         | **PK**, FK → `holdings` `ON DELETE CASCADE`                                             |                                      |
| `portfolio_id` | `INT`         | FK → `portfolios` `ON DELETE CASCADE`                                                   | Set only when `character = 'holder'` |
| `character`    | `VARCHAR(6)`  | NOT NULL, `CHECK (character = 'holder' OR character = 'owner' OR character = 'viewer')` | See below                            |

| `character` | Meaning                                                          |
| ----------- | ---------------------------------------------------------------- |
| `holder`    | The holding is the stocks of the user's portfolio `portfolio_id` |
| `owner`     | The user created this stock list                                 |
| `viewer`    | The stock list was shared with this user, a friend of the owner  |

**FD:** `username, holding_id ⇒ portfolio_id, character`

The app sets `portfolio_id` for `holder` rows only (not a `CHECK`: `IS NULL` is not in the lectures).

### P.3 `holding_stocks`

| Column       | Type         | Constraints                                 | Notes                                                                                 |
| ------------ | ------------ | ------------------------------------------- | ------------------------------------------------------------------------------------- |
| `holding_id` | `INT`        | **PK**, FK → `holdings` `ON DELETE CASCADE` |                                                                                       |
| `symbol`     | `VARCHAR(5)` | **PK**                                      | Must exist in `stocks` (checked by the app, because `symbol` alone isn't a key there) |
| `shares`     | `INT`        | NOT NULL, `CHECK (shares > 0)`              | Row deleted when shares reach 0                                                       |

**FD:** `holding_id, symbol ⇒ shares`

### P.4 `transactions`

| Column           | Type         | Constraints                                                | Notes                                                                                                                  |
| ---------------- | ------------ | ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `transaction_id` | `INT`        | **PK**                                                     |                                                                                                                        |
| `holding_id`     | `INT`        | NOT NULL, FK → `holdings` `ON DELETE CASCADE`              | The portfolio's holding                                                                                                |
| `symbol`         | `VARCHAR(5)` |                                                            | NULL for cash transactions                                                                                             |
| `shares`         | `INT`        | `CHECK (shares > 0)`                                       | NULL for cash transactions                                                                                             |
| `made_date`      | `DATE`       | NOT NULL                                                   |                                                                                                                        |
| `made_time`      | `TIME`       | NOT NULL                                                   |                                                                                                                        |
| `type`           | `VARCHAR(8)` | NOT NULL, `CHECK (type = 'buy' OR … OR type = 'transfer')` | `buy`, `sell`, `deposit`, `withdraw` or `transfer`                                                                     |
| `amount`         | `INT`        | NOT NULL                                                   | In cents. Signed change to cash: negative for buy, withdraw and transfer out. Price per share = `abs(amount) / shares` |

**FD:** `transaction_id ⇒ holding_id, symbol, shares, made_date, made_time, type, amount`

The app sets `symbol` and `shares` for buys and sells only (not a `CHECK`: `IS NULL` is not in the lectures).

---

## Social

### `reviews`

| Column         | Type            | Constraints                                   | Notes                                                          |
| -------------- | --------------- | --------------------------------------------- | -------------------------------------------------------------- |
| `review_id`    | `INT`           | **PK**                                        |                                                                |
| `author`       | `VARCHAR(30)`   | NOT NULL, FK → `users`                        |                                                                |
| `holding_id`   | `INT`           | NOT NULL, FK → `holdings` `ON DELETE CASCADE` | The stock list reviewed; deleting the list deletes its reviews |
| `content`      | `VARCHAR(4000)` | NOT NULL, `CHECK (content <> '')`             | At most 4000 characters                                        |
| `created_date` | `DATE`          | NOT NULL                                      |                                                                |
| `created_time` | `TIME`          | NOT NULL                                      |                                                                |
| `updated_date` | `DATE`          |                                               | Set when the review is edited (shown as "edited")              |
| `updated_time` | `TIME`          |                                               |                                                                |

`UNIQUE (author, holding_id)`: one review per user per list.

**FDs:** `review_id ⇒ author, holding_id, content, created_date, created_time, updated_date, updated_time` and `author, holding_id ⇒ review_id`

---

## Statistics

Statistics have no table of their own. The daily returns they need are cached in two **materialized
views** (query results stored in the database), created by `create_db_tables.py` from `stocks` (see
`QUERIES.md` 7.1). Adding daily data in the app refreshes them in the same transaction.
`query.py` computes the statistics from their rows over the chosen interval in `CLOSE_STATS`,
`MARKET_STATS` and `PAIR_STATS`.

### `stock_daily_returns`

| Column           | Type             | Notes                                                   |
| ---------------- | ---------------- | ------------------------------------------------------- |
| `symbol`         | `VARCHAR(5)`     | Unique index on (`symbol`, `timestamp`)                 |
| `timestamp`      | `DATE`           |                                                         |
| `close`          | double precision | Only days with `close > 0`                              |
| `prev_timestamp` | `DATE`           | The stock's previous trading day; NULL on its first day |
| `r`              | double precision | `close / previous close - 1`; NULL on its first day     |

**FD:** `symbol, timestamp ⇒ close, prev_timestamp, r` (copied from `stocks`, a cache)

Queries over [start, end] ignore `r` when `prev_timestamp < start`, so the results are the same as
computing returns from the closes inside the interval only.

### `market_daily_returns`

| Column      | Type             | Notes                                                                     |
| ----------- | ---------------- | ------------------------------------------------------------------------- |
| `timestamp` | `DATE`           | Unique index                                                              |
| `m`         | double precision | Average `r` of every stock that day (the equal-weighted market, for Beta) |

**FD:** `timestamp ⇒ m`

---

## Queries (relational algebra)

| Purpose                           | Query                                                                                                                                                               |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Get portfolios                    | `portfolio_list = π portfolio_id, name, cash (σ username = current_user (portfolios))`                                                                              |
| Stock holdings for display        | `stock_list = π symbol, shares (σ holding_id = required_holding (holding_stocks))`                                                                                  |
| Holdings I hold or own            | `holding_list = π holding_id (σ username = current_user ∧ character ∈ {holder, owner} (holding_access))`                                                            |
| Transaction history               | `transaction_history = π made_date, made_time, shares, symbol, type (holding_list ⋈ transactions)`                                                                  |
| Transaction history with prices   | `transaction_history_with_stock_price = π made_date, made_time, shares, symbol, open, close, type (transaction_history ⋈ stocks)`, joined on symbol and `made_date` |
| Visibility of a holding to a user | `visible = π character (σ holding_id = required_holding ∧ username = current_user (holding_access))`                                                                |
| Stocks bought                     | `stock_bought = π symbol (σ type = buy (transactions))`                                                                                                             |
| Incoming friend requests          | `incoming = π sender (σ receiver = current_user ∧ status = requesting (friend_requests))`                                                                           |
| Status of my request to a user    | `status = π status (σ sender = current_user ∧ receiver = required_user (friend_requests))`                                                                          |
