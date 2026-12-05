### Justifications

- We used materialized views because we realized some values are getting repeatedly computed, i.e. the daily stock returns and daily total market returns
- We used indices either for when we query something often without using the key, or when we always need the data sorted anyway.

With `tconsole` running, every action of the app prints its statements between two lines,
`NAME BEGIN` and `NAME END`. NAME is the `query.py` function that ran (`authenticate` is shown as
LOGIN and `register_user` as REGISTER). Between them, each statement is printed as its name in
brackets, its SQL and a line of dashes. Only the SQL is printed, never the parameters. A statement
built from a shared fragment (`REVIEWS`) shows the fragment's name in its place, then the fragment's
name and SQL underneath.

Opening a page usually runs several actions, each with its own BEGIN / END. When one action calls
another (Home's summary uses the portfolio list), only the outer one gets the lines.

Below is every action, with what it does above its log. The logs were captured from the real
database (and rolled back), so they are exactly what `tconsole` shows. Where an action can take two
paths (buying a new stock or more of one already held), both are shown. Actions that stop early
because a check fails print the statements up to that check, then END.

### 1 Account

**Register** (Login screen → Register). This is how a new person gets an account. We save their username along with a hashed version of their password, then set them up with a starting portfolio called "Main" so they have somewhere to put money right away. Picking the new ids and hashing the password happen in Python. It all happens in one go, so we never end up with a user who has no portfolio.

```text
--------------------------- REGISTER BEGIN ---------------------------
[INSERT_USER]
INSERT INTO users (username, password) VALUES (%s, %s)
----------------------------------------------------------------------
[MAX_PORTFOLIO_ID]
SELECT MAX(portfolio_id) AS m FROM portfolios
----------------------------------------------------------------------
[INSERT_PORTFOLIO]
INSERT INTO portfolios (portfolio_id, username, name) VALUES (%s, %s, %s)
----------------------------------------------------------------------
[MAX_HOLDING_ID]
SELECT MAX(holding_id) AS m FROM holdings
----------------------------------------------------------------------
[INSERT_HOLDING]
INSERT INTO holdings (holding_id) VALUES (%s)
----------------------------------------------------------------------
[INSERT_HOLDER_ACCESS]
INSERT INTO holding_access (username, holding_id, portfolio_id, character)
VALUES (%s, %s, %s, 'holder')
----------------------------------------------------------------------
---------------------------- REGISTER END ----------------------------
```

**Log in.** This lets an existing user into the app. We look up the account with that exact username, then do the rest (checking the typed password against the stored hash) in Python. A missing user and a wrong password get the same error, so nobody can tell which usernames exist.

```text
---------------------------- LOGIN BEGIN -----------------------------
[USER_BY_NAME]
SELECT username, password FROM users WHERE username = %s
----------------------------------------------------------------------
----------------------------- LOGIN END ------------------------------
```

### 2 Home page

**Home summary** (opening Home, or coming back to it). This fills in the numbers on the Home page. We grab the user's portfolios and, for each one, what stocks it holds and their most recent prices. We also grab the stock lists they can see and the friend requests waiting for them. Then we do the rest in Python: adding everything up into a net worth and counting the portfolios, lists and pending requests.

```text
----------------------- GET HOME SUMMARY BEGIN -----------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[INCOMING_REQUESTS]
SELECT sender AS username, changed_date, changed_time FROM friend_requests
WHERE receiver = %s AND status = 'requesting'
ORDER BY changed_date DESC, changed_time DESC, sender
----------------------------------------------------------------------
------------------------ GET HOME SUMMARY END ------------------------
```

### 3 Portfolios

**Portfolios table** (opening Portfolios). This shows every portfolio the user owns. We fetch their portfolios, then for each one the stocks inside it and the latest price of each stock. Then we do the rest in Python: working out each portfolio's stock value and total value (cash plus stocks).

```text
------------------------ GET PORTFOLIOS BEGIN ------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
------------------------- GET PORTFOLIOS END -------------------------
```

**Add a portfolio.** This creates a new, empty portfolio. We look at the user's existing portfolios, then do the rest (making sure the new name isn't already taken, ignoring case) in Python. Then we create the portfolio and link it to the user, the same way registering creates "Main".

```text
----------------------- CREATE PORTFOLIO BEGIN -----------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[MAX_PORTFOLIO_ID]
SELECT MAX(portfolio_id) AS m FROM portfolios
----------------------------------------------------------------------
[INSERT_PORTFOLIO]
INSERT INTO portfolios (portfolio_id, username, name) VALUES (%s, %s, %s)
----------------------------------------------------------------------
[MAX_HOLDING_ID]
SELECT MAX(holding_id) AS m FROM holdings
----------------------------------------------------------------------
[INSERT_HOLDING]
INSERT INTO holdings (holding_id) VALUES (%s)
----------------------------------------------------------------------
[INSERT_HOLDER_ACCESS]
INSERT INTO holding_access (username, holding_id, portfolio_id, character)
VALUES (%s, %s, %s, 'holder')
----------------------------------------------------------------------
------------------------ CREATE PORTFOLIO END ------------------------
```

**Rename a portfolio.** This changes a portfolio's name. We look up the user's portfolios to make sure this one really belongs to them, and look again to make sure the new name isn't used by another of their portfolios (Python does both checks). Then we save the new name.

```text
----------------------- RENAME PORTFOLIO BEGIN -----------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[RENAME_PORTFOLIO]
UPDATE portfolios SET name = %s WHERE portfolio_id = %s
----------------------------------------------------------------------
------------------------ RENAME PORTFOLIO END ------------------------
```

**Delete a portfolio.** This removes a portfolio the user no longer wants. We make sure it's theirs and that it isn't their only one, and that it has no stocks left in it (Python also checks the cash is $0). Then we delete it, and its transaction history goes with it.

```text
----------------------- DELETE PORTFOLIO BEGIN -----------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[DELETE_HOLDING]
DELETE FROM holdings WHERE holding_id = %s
----------------------------------------------------------------------
[DELETE_PORTFOLIO]
DELETE FROM portfolios WHERE portfolio_id = %s
----------------------------------------------------------------------
------------------------ DELETE PORTFOLIO END ------------------------
```

### 4 Inside a portfolio

**Portfolio header** (opening a portfolio). This is the summary at the top of a portfolio's page. We make sure the portfolio belongs to the user, then get its stocks and each stock's latest price. Then we do the rest (the stock value and the total with cash) in Python.

```text
------------------------ GET PORTFOLIO BEGIN -------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
------------------------- GET PORTFOLIO END --------------------------
```

**Holdings table** of the same page. This lists what the portfolio owns. Like the header, we make sure the portfolio is the user's and get its stocks with their latest prices. Then we do the rest (each stock's market value and its share of the total) in Python.

```text
------------------------- GET HOLDINGS BEGIN -------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
-------------------------- GET HOLDINGS END --------------------------
```

**Deposit** from the bank. This adds money to a portfolio. We make sure the portfolio is the user's, add the amount to its cash, and write a deposit into its transaction history.

```text
--------------------------- DEPOSIT BEGIN ----------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[ADD_CASH]
UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
---------------------------- DEPOSIT END -----------------------------
```

**Withdraw** to the bank. This takes money out of a portfolio. We make sure the portfolio is the user's and check in Python that there's enough cash. Then we take the money out and record a withdrawal. The database also refuses the change if the cash would go below zero, in case something else spent it in the meantime.

```text
--------------------------- WITHDRAW BEGIN ---------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[REMOVE_CASH]
UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
---------------------------- WITHDRAW END ----------------------------
```

**Transfer** between two of the user's portfolios. This moves cash from one portfolio to another. We make sure both portfolios belong to the user, take the money out of one and put it into the other, then record the transfer in both histories. The two portfolios are always updated in the same order, so two transfers going opposite ways can't get stuck waiting on each other.

```text
--------------------------- TRANSFER BEGIN ---------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[REMOVE_CASH]
UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[ADD_CASH]
UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
---------------------------- TRANSFER END ----------------------------
```

**Buy** a stock the portfolio doesn't hold yet (Buy Stock dialog or Transactions page). This buys shares of a new stock. We make sure the portfolio is the user's and check in Python that it has enough cash for the purchase. We also make sure the stock exists. Then we pay for the shares, add the stock to the portfolio and record the buy.

```text
-------------------------- BUY STOCK BEGIN ---------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[LAST_TWO_CLOSES]
SELECT timestamp, close FROM stocks WHERE symbol = %s ORDER BY timestamp DESC LIMIT 2
----------------------------------------------------------------------
[REMOVE_CASH]
UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[INSERT_HOLDING_STOCK]
INSERT INTO holding_stocks (holding_id, symbol, shares) VALUES (%s, %s, %s)
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
--------------------------- BUY STOCK END ----------------------------
```

**Buy more** of a stock the portfolio already holds. This works the same as buying a new stock, except that the stock is already in the portfolio, so we add the new shares to the ones it already has.

```text
-------------------------- BUY STOCK BEGIN ---------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[LAST_TWO_CLOSES]
SELECT timestamp, close FROM stocks WHERE symbol = %s ORDER BY timestamp DESC LIMIT 2
----------------------------------------------------------------------
[REMOVE_CASH]
UPDATE portfolios SET cash = cash - %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[ADD_SHARES]
UPDATE holding_stocks SET shares = shares + %s WHERE holding_id = %s AND symbol = %s
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
--------------------------- BUY STOCK END ----------------------------
```

**Shares held** (the Transactions form, when a symbol is entered). This shows how many shares of a stock the portfolio owns. We make sure the portfolio is the user's and get its stocks, then do the rest (picking out this stock's share count, or 0) in Python.

```text
----------------------- GET SHARES HELD BEGIN ------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
------------------------ GET SHARES HELD END -------------------------
```

**Sell** part of a holding (Sell Stock dialog or Transactions page). This sells some of the shares the portfolio owns. We make sure the portfolio is the user's and check in Python that it holds enough shares. Then we take the shares away, add the money from the sale to the cash and record the sell. If another sale got there first, the database refuses the change and the app tells the user.

```text
-------------------------- SELL STOCK BEGIN --------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[REMOVE_SHARES]
UPDATE holding_stocks SET shares = shares - %s WHERE holding_id = %s AND symbol = %s
----------------------------------------------------------------------
[ADD_CASH]
UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
--------------------------- SELL STOCK END ---------------------------
```

**Sell every share** of a stock. This is the same as a normal sell, except all the shares are sold, so the stock is removed from the portfolio completely instead of being left at zero.

```text
-------------------------- SELL STOCK BEGIN --------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[DELETE_HOLDING_STOCK]
DELETE FROM holding_stocks WHERE holding_id = %s AND symbol = %s
----------------------------------------------------------------------
[ADD_CASH]
UPDATE portfolios SET cash = cash + %s WHERE portfolio_id = %s
----------------------------------------------------------------------
[MAX_TRANSACTION_ID]
SELECT MAX(transaction_id) AS m FROM transactions
----------------------------------------------------------------------
[INSERT_TRANSACTION]
INSERT INTO transactions (transaction_id, holding_id, symbol, shares, made_date, made_time, type, amount)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
--------------------------- SELL STOCK END ---------------------------
```

**Transaction history** (opening Transactions). This shows everything that has happened in a portfolio. We make sure the portfolio is the user's and get all of its transactions, newest first. Then we do the rest (the price per share of each trade and the cash balance after each transaction) in Python.

```text
----------------------- GET TRANSACTIONS BEGIN -----------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[TRANSACTIONS]
SELECT transaction_id, made_date, made_time, type, symbol, shares, amount
FROM transactions
WHERE holding_id = %s
ORDER BY made_date DESC, made_time DESC, transaction_id DESC
----------------------------------------------------------------------
------------------------ GET TRANSACTIONS END ------------------------
```

### 5 Stocks

**All symbols** (for the symbol box on Transactions, Add Daily Data and Edit Shares). This gives us the list of stocks the app knows about, so it can suggest and check symbols as the user types. We get every symbol once, in alphabetical order.

```text
---------------------- GET STOCK SYMBOLS BEGIN -----------------------
[STOCK_SYMBOLS]
SELECT DISTINCT symbol FROM stocks ORDER BY symbol
----------------------------------------------------------------------
----------------------- GET STOCK SYMBOLS END ------------------------
```

**Stock search** (Stocks page as you type, and loaded once by the Buy, Sell and Add Stock dialogs). This finds the stocks that match what the user typed. For each matching symbol we get its latest closing price and how many days of data it has, then the closing price from the trading day before. Then we do the rest (the daily change) in Python.

```text
------------------------ SEARCH STOCKS BEGIN -------------------------
[SEARCH_STOCKS]
SELECT s.symbol, c.latest_date, s.close AS latest_close, c.data_points
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest_date, COUNT(*) AS data_points
      FROM stocks
      WHERE symbol LIKE %s
      GROUP BY symbol) c
WHERE s.symbol = c.symbol AND s.timestamp = c.latest_date
ORDER BY s.symbol
----------------------------------------------------------------------
[PREVIOUS_CLOSES]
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
WHERE s.symbol = p.symbol AND s.timestamp = p.prev_date
----------------------------------------------------------------------
------------------------- SEARCH STOCKS END --------------------------
```

**Newest date in the data.** This finds the most recent day we have stock data for. It's used as a date hint on a stock's History tab and on Statistics, and as the end of the recent prices drawn on the prediction chart.

```text
----------------------- GET LATEST DATE BEGIN ------------------------
[LATEST_DATE]
SELECT MAX(timestamp) AS d FROM stocks
----------------------------------------------------------------------
------------------------ GET LATEST DATE END -------------------------
```

**Oldest date in the data.** This finds the earliest day we have stock data for, shown as a date hint on Statistics.

```text
---------------------- GET EARLIEST DATE BEGIN -----------------------
[EARLIEST_DATE]
SELECT MIN(timestamp) AS d FROM stocks
----------------------------------------------------------------------
----------------------- GET EARLIEST DATE END ------------------------
```

**A stock's oldest date.** This finds the first day we have data for one stock, shown as a date hint on its History tab. If there's nothing, the page says the stock has no data.

```text
---------------------- GET EARLIEST DATE BEGIN -----------------------
[EARLIEST_DATE_OF_SYMBOL]
SELECT MIN(timestamp) AS d FROM stocks WHERE symbol = %s
----------------------------------------------------------------------
----------------------- GET EARLIEST DATE END ------------------------
```

**Stock header** (opening a stock). This is the summary at the top of a stock's page. We get the stock's two most recent closing prices, so we can show the last close and whether it went up or down from the day before.

```text
----------------------- GET LATEST PRICE BEGIN -----------------------
[LAST_TWO_CLOSES]
SELECT timestamp, close FROM stocks WHERE symbol = %s ORDER BY timestamp DESC LIMIT 2
----------------------------------------------------------------------
------------------------ GET LATEST PRICE END ------------------------
```

**History tab**, after entering From / To and pressing Apply. This shows how a stock did over a period of time. We get every day of data for the stock in that range, oldest first, for the graph and the table. Then we do the rest (the low, high, % change and average volume) in Python.

```text
---------------------- GET STOCK HISTORY BEGIN -----------------------
[STOCK_HISTORY]
SELECT timestamp AS date, open, high, low, close, volume
FROM stocks
WHERE symbol = %s AND timestamp >= %s AND timestamp <= %s
ORDER BY timestamp
----------------------------------------------------------------------
----------------------- GET STOCK HISTORY END ------------------------
```

**Prediction tab** (on opening, and on Predict). This guesses where a stock's price is heading. We get its last 63 closing prices (about three months), then do the rest in Python: fitting a straight trend line through them and extending it into the future. The tab also loads the recent history so the real prices can be drawn before the prediction.

```text
------------------------ PREDICT PRICES BEGIN ------------------------
[RECENT_CLOSES]
SELECT timestamp, close
FROM stocks
WHERE symbol = %s AND close > 0
ORDER BY timestamp DESC
LIMIT 63
----------------------------------------------------------------------
------------------------- PREDICT PRICES END -------------------------
```

**Add Daily Data, first check.** Before adding a new day of data for a stock, we check whether that stock already has data for that day. If it does, the app asks the user before overwriting it.

```text
----------------------- STOCK DAY EXISTS BEGIN -----------------------
[STOCK_HISTORY]
SELECT timestamp AS date, open, high, low, close, volume
FROM stocks
WHERE symbol = %s AND timestamp >= %s AND timestamp <= %s
ORDER BY timestamp
----------------------------------------------------------------------
------------------------ STOCK DAY EXISTS END ------------------------
```

**Add Daily Data, saving a new day.** This records a new day of prices for a stock. We check once more that the day is new, add it alongside the historic data, then rebuild the saved statistics data so it includes the new day. Rebuilding is the slow part (about a minute). It all happens together, so the statistics never fall behind the price data.

```text
------------------------ ADD STOCK DATA BEGIN ------------------------
[STOCK_HISTORY]
SELECT timestamp AS date, open, high, low, close, volume
FROM stocks
WHERE symbol = %s AND timestamp >= %s AND timestamp <= %s
ORDER BY timestamp
----------------------------------------------------------------------
[INSERT_STOCK_DAY]
INSERT INTO stocks (symbol, timestamp, open, high, low, close, volume)
VALUES (%s, %s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
[REFRESH_STOCK_RETURNS]
REFRESH MATERIALIZED VIEW stock_daily_returns
----------------------------------------------------------------------
[REFRESH_MARKET_RETURNS]
REFRESH MATERIALIZED VIEW market_daily_returns
----------------------------------------------------------------------
------------------------- ADD STOCK DATA END -------------------------
```

**Add Daily Data, overwriting an existing day** (after confirming). This is the same as saving a new day, except the day already exists, so we replace its prices instead of adding a new row. The saved statistics data is rebuilt the same way.

```text
------------------------ ADD STOCK DATA BEGIN ------------------------
[STOCK_HISTORY]
SELECT timestamp AS date, open, high, low, close, volume
FROM stocks
WHERE symbol = %s AND timestamp >= %s AND timestamp <= %s
ORDER BY timestamp
----------------------------------------------------------------------
[UPDATE_STOCK_DAY]
UPDATE stocks SET open = %s, high = %s, low = %s, close = %s, volume = %s
WHERE symbol = %s AND timestamp = %s
----------------------------------------------------------------------
[REFRESH_STOCK_RETURNS]
REFRESH MATERIALIZED VIEW stock_daily_returns
----------------------------------------------------------------------
[REFRESH_MARKET_RETURNS]
REFRESH MATERIALIZED VIEW market_daily_returns
----------------------------------------------------------------------
------------------------- ADD STOCK DATA END -------------------------
```

### 6 Statistics

**Compute** on the Statistics page of a portfolio (after a range is applied). This shows how risky and connected the stocks in a portfolio are. We make sure the user can see the portfolio and that the range has enough trading days, then get its stocks. Next the database works out the statistics from the saved daily prices and returns over the range: each stock's average price and how much it swings, how each stock moves against the market as a whole, and how every pair of stocks moves together. Then we do the rest (dividing to get COV and Beta) in Python. A stock list works the same way, except we check access to the list instead.

```text
------------------------ GET STATISTICS BEGIN ------------------------
[PORTFOLIOS]
SELECT p.portfolio_id, p.name, p.cash, a.holding_id
FROM portfolios p
JOIN holding_access a ON a.portfolio_id = p.portfolio_id AND a.character = 'holder'
WHERE p.username = %s
ORDER BY p.portfolio_id
----------------------------------------------------------------------
[TRADING_DAYS_BETWEEN]
SELECT COUNT(DISTINCT timestamp) AS n FROM stocks
WHERE timestamp >= %s AND timestamp <= %s
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[CLOSE_STATS]
SELECT symbol, COUNT(*) AS n, AVG(close) AS mean_close, STDDEV_SAMP(close) AS std_dev
FROM stock_daily_returns
WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND timestamp >= %(start)s AND timestamp <= %(end)s
GROUP BY symbol
----------------------------------------------------------------------
[MARKET_STATS]
SELECT d.symbol, COVAR_SAMP(d.r, m.m) AS cov_rm, VAR_SAMP(m.m) AS var_m
FROM stock_daily_returns d
JOIN market_daily_returns m ON m.timestamp = d.timestamp
WHERE d.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND d.prev_timestamp >= %(start)s AND d.timestamp <= %(end)s
GROUP BY d.symbol
----------------------------------------------------------------------
[PAIR_STATS]
SELECT a.symbol AS a, b.symbol AS b,
       COVAR_SAMP(a.r, b.r) AS covariance, CORR(a.r, b.r) AS correlation
FROM stock_daily_returns a
JOIN stock_daily_returns b ON b.timestamp = a.timestamp
WHERE a.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND b.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND a.prev_timestamp >= %(start)s AND a.timestamp <= %(end)s
  AND b.prev_timestamp >= %(start)s AND b.timestamp <= %(end)s
GROUP BY a.symbol, b.symbol
----------------------------------------------------------------------
------------------------- GET STATISTICS END -------------------------
```

**Refresh Cache** on the Statistics page. This rebuilds the saved statistics data from the current stock prices, in case it's out of date. We rebuild each stock's daily returns first, then the market's daily returns, which are worked out from them. After that the app computes the statistics again (above).

```text
------------------- REFRESH STATISTICS VIEWS BEGIN -------------------
[REFRESH_STOCK_RETURNS]
REFRESH MATERIALIZED VIEW stock_daily_returns
----------------------------------------------------------------------
[REFRESH_MARKET_RETURNS]
REFRESH MATERIALIZED VIEW market_daily_returns
----------------------------------------------------------------------
-------------------- REFRESH STATISTICS VIEWS END --------------------
```

### 7 Friends

**Friends table** (opening Friends). This lists the user's friends. We find every accepted friend request between the user and someone else, whichever side sent it, and show when they became friends.

```text
------------------------- GET FRIENDS BEGIN --------------------------
[FRIENDS]
(SELECT receiver AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND sender = %(u)s)
UNION
(SELECT sender AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND receiver = %(u)s)
----------------------------------------------------------------------
-------------------------- GET FRIENDS END ---------------------------
```

**Incoming tab.** This shows the friend requests other people have sent the user that are still waiting for an answer, newest first.

```text
-------------------- GET INCOMING REQUESTS BEGIN ---------------------
[INCOMING_REQUESTS]
SELECT sender AS username, changed_date, changed_time FROM friend_requests
WHERE receiver = %s AND status = 'requesting'
ORDER BY changed_date DESC, changed_time DESC, sender
----------------------------------------------------------------------
--------------------- GET INCOMING REQUESTS END ----------------------
```

**Outgoing tab.** This shows the friend requests the user has sent that haven't been answered yet, newest first.

```text
-------------------- GET OUTGOING REQUESTS BEGIN ---------------------
[OUTGOING_REQUESTS]
SELECT receiver AS username, changed_date, changed_time FROM friend_requests
WHERE sender = %s AND status = 'requesting'
ORDER BY changed_date DESC, changed_time DESC, receiver
----------------------------------------------------------------------
--------------------- GET OUTGOING REQUESTS END ----------------------
```

**Send a request.** This asks someone to be the user's friend. We make sure the other user exists and look at any past requests between the two of them. Then we do the rest in Python: checking they aren't already friends, there's no request already waiting, and any cooldown from a rejection or removal has passed. Then we save the request, or reopen the old one if there was one before.

```text
--------------------- SEND FRIEND REQUEST BEGIN ----------------------
[USER_EXISTS]
SELECT username FROM users WHERE username = %s
----------------------------------------------------------------------
[REQUESTS_BETWEEN]
SELECT sender, status, changed_date, changed_time
FROM friend_requests
WHERE (sender = %(a)s AND receiver = %(b)s) OR (sender = %(b)s AND receiver = %(a)s)
----------------------------------------------------------------------
[SEND_REQUEST]
INSERT INTO friend_requests (sender, receiver, status, changed_date, changed_time)
VALUES (%s, %s, 'requesting', %s, %s)
----------------------------------------------------------------------
---------------------- SEND FRIEND REQUEST END -----------------------
```

**Accept** an incoming request. This makes the two users friends. We mark the waiting request as accepted. If it had been cancelled in the meantime, nothing changes and the user is told.

```text
-------------------- ACCEPT FRIEND REQUEST BEGIN ---------------------
[ANSWER_REQUEST]
UPDATE friend_requests SET status = %s, changed_date = %s, changed_time = %s
WHERE sender = %s AND receiver = %s AND status = 'requesting'
----------------------------------------------------------------------
--------------------- ACCEPT FRIEND REQUEST END ----------------------
```

**Reject** an incoming request. This turns down a friend request. We mark it as rejected, which also starts a 5-minute wait before the sender can ask again.

```text
-------------------- REJECT FRIEND REQUEST BEGIN ---------------------
[ANSWER_REQUEST]
UPDATE friend_requests SET status = %s, changed_date = %s, changed_time = %s
WHERE sender = %s AND receiver = %s AND status = 'requesting'
----------------------------------------------------------------------
--------------------- REJECT FRIEND REQUEST END ----------------------
```

**Cancel** one of the user's own pending requests. This takes back a friend request that hasn't been answered yet by deleting it.

```text
-------------------- CANCEL FRIEND REQUEST BEGIN ---------------------
[CANCEL_REQUEST]
DELETE FROM friend_requests WHERE sender = %s AND receiver = %s AND status = 'requesting'
----------------------------------------------------------------------
--------------------- CANCEL FRIEND REQUEST END ----------------------
```

**Remove a friend.** This ends a friendship. We mark the friendship as removed (both users then wait 5 minutes before they can send a new request), and stop sharing any stock lists the two had shared with each other.

```text
------------------------ REMOVE FRIEND BEGIN -------------------------
[REMOVE_FRIEND]
UPDATE friend_requests SET status = 'removed', changed_date = %(d)s, changed_time = %(t)s
WHERE status = 'accepted'
  AND ((sender = %(a)s AND receiver = %(b)s) OR (sender = %(b)s AND receiver = %(a)s))
----------------------------------------------------------------------
[UNSHARE_BETWEEN]
DELETE FROM holding_access
WHERE character = 'viewer'
  AND ((username = %(a)s AND holding_id IN (SELECT holding_id FROM holding_access
                                            WHERE username = %(b)s AND character = 'owner'))
    OR (username = %(b)s AND holding_id IN (SELECT holding_id FROM holding_access
                                            WHERE username = %(a)s AND character = 'owner')))
----------------------------------------------------------------------
------------------------- REMOVE FRIEND END --------------------------
```

**Friend page, "Lists they share with you".** This shows the stock lists a friend has made visible to the user. We make sure they're actually friends, then get every list the user can see. Then we do the rest in Python: keeping only the friend's lists, labelling each one private, shared or public, and filling in its number of stocks and whether the user has reviewed it.

```text
----------------------- GET FRIEND LISTS BEGIN -----------------------
[FRIENDS]
(SELECT receiver AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND sender = %(u)s)
UNION
(SELECT sender AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND receiver = %(u)s)
----------------------------------------------------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
------------------------ GET FRIEND LISTS END ------------------------
```

**Friend page, "Lists you've shared with them".** This shows which of the user's own lists this friend can see. We make sure they're friends, then get the user's lists that have been shared with that friend, along with each list's stocks and the user's review of it.

```text
-------------------- GET LISTS SHARED WITH BEGIN ---------------------
[FRIENDS]
(SELECT receiver AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND sender = %(u)s)
UNION
(SELECT sender AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND receiver = %(u)s)
----------------------------------------------------------------------
[LISTS_SHARED_WITH_FRIEND]
SELECT h.holding_id, h.name, h.is_public
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
WHERE o.username = %(owner)s AND EXISTS (
    SELECT 1 FROM holding_access v WHERE v.holding_id = h.holding_id
      AND v.username = %(friend)s AND v.character = 'viewer')
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
--------------------- GET LISTS SHARED WITH END ----------------------
```

### 8 Stock lists

**Stock Lists table** (opening Stock Lists, filtering or searching). This shows every stock list the user can see: their own, ones friends shared with them, and public ones. For each list we get its stocks with their latest prices and the reviews the user is allowed to see. Then we do the rest (the filter, the name search, the private/shared/public labels, market values and review counts) in Python.

```text
----------------------- GET STOCK LISTS BEGIN ------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
------------------------ GET STOCK LISTS END -------------------------
```

**New List.** This creates an empty stock list. We look at the user's lists and check in Python that the name isn't taken. Then we create the list, private to start with, and mark the user as its creator.

```text
---------------------- CREATE STOCK LIST BEGIN -----------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[MAX_HOLDING_ID]
SELECT MAX(holding_id) AS m FROM holdings
----------------------------------------------------------------------
[INSERT_LIST]
INSERT INTO holdings (holding_id, name) VALUES (%s, %s)
----------------------------------------------------------------------
[INSERT_OWNER_ACCESS]
INSERT INTO holding_access (username, holding_id, character) VALUES (%s, %s, 'owner')
----------------------------------------------------------------------
----------------------- CREATE STOCK LIST END ------------------------
```

**My lists** (the list picker of "Share a List" on the Friends page). This lets the user pick one of their own lists to share. We get the lists they can see, then do the rest (keeping only the ones they created and labelling them) in Python.

```text
---------------------- GET MY STOCK LISTS BEGIN ----------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
----------------------- GET MY STOCK LISTS END -----------------------
```

**List header** (opening a list). This is the summary at the top of a stock list's page. We make sure the user is allowed to see the list, and if they created it, who it's shared with. Then we get its stocks with their latest prices and the reviews the user can see. Then we do the rest (stock count, market value and review count) in Python.

```text
------------------------ GET STOCK LIST BEGIN ------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[LIST_SHARED_WITH]
SELECT username FROM holding_access WHERE holding_id = %s AND character = 'viewer'
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
------------------------- GET STOCK LIST END -------------------------
```

**List stocks table** of the same page. This lists the stocks in a stock list. We make sure the user can see the list, then get its stocks and their latest prices. Then we do the rest (each stock's market value) in Python.

```text
--------------------- GET STOCK LIST ITEMS BEGIN ---------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[HOLDING_LATEST_CLOSES]
SELECT s.symbol, s.timestamp, s.close
FROM stocks s,
     (SELECT symbol, MAX(timestamp) AS latest
      FROM stocks
      WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %s)
      GROUP BY symbol) m
WHERE s.symbol = m.symbol AND s.timestamp = m.latest
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
---------------------- GET STOCK LIST ITEMS END ----------------------
```

**Add Stock / Edit Shares.** This puts a stock into a list or changes how many shares it has. We make sure the user created the list and the stock exists, then see whether the list already has it. If it doesn't, we add it. If it does, we either replace the share count or add to it, depending on what the user chose.

```text
--------------------- SET STOCK LIST ITEM BEGIN ----------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[LAST_TWO_CLOSES]
SELECT timestamp, close FROM stocks WHERE symbol = %s ORDER BY timestamp DESC LIMIT 2
----------------------------------------------------------------------
[HOLDING_SHARES]
SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
----------------------------------------------------------------------
[INSERT_HOLDING_STOCK]
INSERT INTO holding_stocks (holding_id, symbol, shares) VALUES (%s, %s, %s)
----------------------------------------------------------------------
---------------------- SET STOCK LIST ITEM END -----------------------
```

**Remove Stock.** This takes a stock out of a list. We make sure the user created the list, then remove the stock.

```text
-------------------- REMOVE STOCK LIST ITEM BEGIN --------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[DELETE_HOLDING_STOCK]
DELETE FROM holding_stocks WHERE holding_id = %s AND symbol = %s
----------------------------------------------------------------------
--------------------- REMOVE STOCK LIST ITEM END ---------------------
```

**Rename** a list. This changes a list's name. We make sure the user created the list, look at their other lists and check in Python that the new name isn't taken, then save it.

```text
---------------------- RENAME STOCK LIST BEGIN -----------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[RENAME_LIST]
UPDATE holdings SET name = %s WHERE holding_id = %s
----------------------------------------------------------------------
----------------------- RENAME STOCK LIST END ------------------------
```

**Public switch.** This makes a list public (anyone can see it) or private again. We make sure the user created the list, then flip the setting. Anyone it was already shared with keeps access either way.

```text
-------------------- SET STOCK LIST PUBLIC BEGIN ---------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[SET_LIST_PUBLIC]
UPDATE holdings SET is_public = %s WHERE holding_id = %s
----------------------------------------------------------------------
--------------------- SET STOCK LIST PUBLIC END ----------------------
```

**Share with Friends → Save**, once per newly ticked friend. This gives a friend access to one of the user's lists. We make sure the user created the list, that the person is still their friend and that it isn't already shared with them, then give them access.

```text
----------------------- SHARE STOCK LIST BEGIN -----------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[FRIENDS]
(SELECT receiver AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND sender = %(u)s)
UNION
(SELECT sender AS username, changed_date, changed_time FROM friend_requests
 WHERE status = 'accepted' AND receiver = %(u)s)
----------------------------------------------------------------------
[LIST_SHARED_WITH]
SELECT username FROM holding_access WHERE holding_id = %s AND character = 'viewer'
----------------------------------------------------------------------
[SHARE_LIST]
INSERT INTO holding_access (username, holding_id, character) VALUES (%s, %s, 'viewer')
----------------------------------------------------------------------
------------------------ SHARE STOCK LIST END ------------------------
```

**Share with Friends → Save**, once per unticked friend (also **Unshare** on a friend's page). This takes a friend's access to a list away. We make sure the user created the list, then remove the friend's access.

```text
---------------------- UNSHARE STOCK LIST BEGIN ----------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[UNSHARE_LIST]
DELETE FROM holding_access WHERE username = %s AND holding_id = %s AND character = 'viewer'
----------------------------------------------------------------------
----------------------- UNSHARE STOCK LIST END -----------------------
```

**Delete List.** This removes a stock list for good. We make sure the user created it, then delete it. Its stocks, everyone's access to it and its reviews all go with it.

```text
---------------------- DELETE STOCK LIST BEGIN -----------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[DELETE_HOLDING]
DELETE FROM holdings WHERE holding_id = %s
----------------------------------------------------------------------
----------------------- DELETE STOCK LIST END ------------------------
```

### 9 Reviews

**Reviews page** (opening it). This shows the reviews on a stock list. We make sure the user can see the list, then get the reviews they're allowed to see: everyone's on a public list or one they created, otherwise only their own. Then we do the rest (sorting them newest first and working out which ones the user may delete) in Python.

```text
------------------------- GET REVIEWS BEGIN --------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
-------------------------- GET REVIEWS END ---------------------------
```

**Write / Edit My Review** (opening the editor). This opens the box for the user's own review. We make sure they can see the list, get the reviews they're allowed to see, and pick out their own in Python so the editor starts with their current text.

```text
------------------------ GET MY REVIEW BEGIN -------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
------------------------- GET MY REVIEW END --------------------------
```

**Saving a first review.** This posts the user's review of a list. We make sure they can see the list and check that they haven't reviewed it yet, then save the review with the current date and time. Each user can only have one review per list.

```text
------------------------- SAVE REVIEW BEGIN --------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
[MAX_REVIEW_ID]
SELECT MAX(review_id) AS m FROM reviews
----------------------------------------------------------------------
[INSERT_REVIEW]
INSERT INTO reviews (review_id, author, holding_id, content, created_date, created_time)
VALUES (%s, %s, %s, %s, %s, %s)
----------------------------------------------------------------------
-------------------------- SAVE REVIEW END ---------------------------
```

**Saving an edited review.** This is the same as saving a first review, except the user already has one, so we replace its text and mark it as edited.

```text
------------------------- SAVE REVIEW BEGIN --------------------------
[ACCESSIBLE_LISTS]
SELECT h.holding_id, h.name, h.is_public, o.username AS owner
FROM holdings h
JOIN holding_access o ON o.holding_id = h.holding_id AND o.character = 'owner'
LEFT OUTER JOIN holding_access me ON me.holding_id = h.holding_id AND me.username = %(u)s
WHERE h.is_public OR me.character = 'owner' OR me.character = 'viewer'
----------------------------------------------------------------------
[SHARED_HOLDINGS]
SELECT DISTINCT holding_id FROM holding_access WHERE character = 'viewer'
----------------------------------------------------------------------
[REVIEWS]
SELECT r.review_id, r.author, r.content, r.created_date, r.created_time,
       r.updated_date, r.updated_time
FROM reviews r JOIN holdings h ON h.holding_id = r.holding_id
WHERE r.holding_id = %(id)s
  AND (REVIEW_VISIBLE)

REVIEW_VISIBLE
h.is_public OR r.author = %(u)s
OR EXISTS (SELECT 1 FROM holding_access ro WHERE ro.holding_id = h.holding_id
           AND ro.username = %(u)s AND ro.character = 'owner')
----------------------------------------------------------------------
[UPDATE_REVIEW]
UPDATE reviews SET content = %s, updated_date = %s, updated_time = %s
WHERE review_id = %s
----------------------------------------------------------------------
-------------------------- SAVE REVIEW END ---------------------------
```

**Delete a review.** This removes a review. We make sure the review exists, then delete it, but only if the user wrote it or created the list. Otherwise nothing is deleted and the user is told they can't.

```text
------------------------ DELETE REVIEW BEGIN -------------------------
[REVIEW_EXISTS]
SELECT author, holding_id FROM reviews WHERE review_id = %s
----------------------------------------------------------------------
[DELETE_REVIEW]
DELETE FROM reviews
WHERE review_id = %(id)s
  AND (author = %(u)s OR EXISTS (
       SELECT 1 FROM holding_access o WHERE o.holding_id = reviews.holding_id
         AND o.username = %(u)s AND o.character = 'owner'))
----------------------------------------------------------------------
------------------------- DELETE REVIEW END --------------------------
```
