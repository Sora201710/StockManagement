# How Statistics, Caching and Prediction Work

This explains three features of the app and all the SQL behind them:

1. [The cache: two materialized views](#1-the-cache-two-materialized-views) (read this first: the statistics read from it)
2. [Portfolio statistics](#2-portfolio-statistics)
3. [The formulas, in math form](#3-the-formulas-in-math-form)
4. [Price prediction](#4-price-prediction)

The rule used throughout: **SQL does the heavy work over many rows** (finding, joining, filtering, and the
statistics themselves with PostgreSQL's built-in aggregates), and **Python does the final divisions** on the
few numbers SQL returns. Prediction is the
opposite: SQL only fetches one year of closing prices, and everything else is Python.

The SQL here is copied from `create_db_tables.py` (the views) and `query.py` (the queries). Each query's
name, such as `CLOSE_STATS`, is the name of its constant in `query.py`.

---

## 1. The cache: two materialized views

### What a materialized view is

A normal view (Lecture 7 p.20) is a saved query that runs again every time it is read. A **materialized
view** runs its query once and **stores the result rows**, like a table. Reading it is then as fast as
reading a table. The trade-off is that the stored rows go out of date when `stocks` changes, until
`REFRESH MATERIALIZED VIEW` re-runs the query and replaces the rows.

### What is cached, and why

Beta and the covariance/correlation matrix are based on **daily returns**: how much a stock went up or
down from one trading day to the next.

```
return = today's close / previous trading day's close - 1
```

Working this out means matching every row of `stocks` (about 619,000) with the row of its previous
trading day. That's slow, so it's done once and stored. Two views are cached:

| View | One row per | Columns |
|---|---|---|
| `stock_daily_returns` | stock per day (except its first day) | `symbol, timestamp, close, prev_timestamp, r` |
| `market_daily_returns` | day | `timestamp, m` (the market's return that day) |

### View 1: `stock_daily_returns`

```sql
CREATE MATERIALIZED VIEW stock_daily_returns AS
SELECT s.symbol, s.timestamp, s.close * 1.0 AS close, p.timestamp AS prev_timestamp,
       s.close * 1.0 / p.close - 1 AS r
FROM stocks s, stocks p
WHERE s.close > 0
  AND p.symbol = s.symbol
  AND p.timestamp = (SELECT MAX(x.timestamp) FROM stocks x
                     WHERE x.symbol = s.symbol AND x.timestamp < s.timestamp
                       AND x.close > 0)
```

**Joining each day to the previous day.** Each row `s` (today) is paired with a row `p` (the
previous trading day) from the same `stocks` table. This is a self-join, like `Star1, Star2` in Lecture 5
p.38. Which row is `p`?

```sql
p.timestamp = (SELECT MAX(x.timestamp) FROM stocks x
               WHERE x.symbol = s.symbol AND x.timestamp < s.timestamp AND x.close > 0)
```

This is the latest date of the same stock that is before today: the previous trading day. It is a
correlated subquery (Lecture 5 p.44), because it uses `s` from the outer query. Weekends and holidays are
skipped automatically, because they have no rows. Example for AAPL:

| s.timestamp | Dates before it | MAX = previous day |
|---|---|---|
| Mon 2018-02-05 | …, Thu 02-01, Fri 02-02 | Fri 2018-02-02 |
| Tue 2018-02-06 | …, Fri 02-02, Mon 02-05 | Mon 2018-02-05 |

The `SELECT` then outputs today's close, the previous day's date (`prev_timestamp`) and the return
`r = s.close / p.close - 1`. For example, a close of 102 after a close of 100 gives `r = 0.02` (+2%).

**Each stock's first day.** The first day has no previous day, so no row `p` matches it and the join
leaves it out. It has no return anyway, so the view holds one row per stock per day from its second day
on.

**Two small details:**
- **`s.close * 1.0`:** the `close` column in `stocks` is `REAL` (about 7 digits of precision).
  Multiplying by `1.0` makes PostgreSQL work in double precision (about 15 digits), the same trick as
  `length / 60.0` in Lecture 5 p.28. Returns are small numbers that get squared and summed thousands of
  times, so the extra precision matters.
- **`s.close > 0`:** skips bad rows, so there is never a division by zero.

### View 2: `market_daily_returns`

```sql
CREATE MATERIALIZED VIEW market_daily_returns AS
SELECT timestamp, AVG(r) AS m
FROM stock_daily_returns
GROUP BY timestamp
```

Beta compares a stock with "the market". Here the market is the average return of every stock on that
day (equal-weighted).
- `GROUP BY timestamp` makes one group per day, containing every stock's row for that day.
- `AVG(r)` is the average return.

It is computed from view 1, not from `stocks`, so it is fast.

### Indexes

Each view gets an index (Lecture 7 p.38), so lookups by stock and date are fast:

```sql
CREATE UNIQUE INDEX stock_daily_returns_idx ON stock_daily_returns (symbol, timestamp)
CREATE INDEX stock_daily_returns_day_idx ON stock_daily_returns (timestamp)
CREATE UNIQUE INDEX market_daily_returns_idx ON market_daily_returns (timestamp)
```

### Refreshing

```sql
REFRESH MATERIALIZED VIEW stock_daily_returns
REFRESH MATERIALIZED VIEW market_daily_returns
```

They are refreshed in that order, because view 2 is computed from view 1. This happens in three places:

1. **`create_db_tables.py`**, when the views are built.
2. **The Refresh Cache button** on the Statistics screen.
3. **Add Daily Data**, inside the same transaction as the insert (Lecture 9), so the new price and the
   cache are saved together or not at all. This is why saving takes about a minute.

### What is *not* cached, on purpose

- **Shares.** Share counts are read from `holding_stocks` when the statistics are requested, so buying,
  selling or editing a list shows up immediately, without a refresh.
- **Results per date range.** Users can pick any start and end, so there is no fixed set of answers to
  store. The cache stores daily building blocks, and each request adds up the ones in its range.
- **Stock pairs.** The matrix needs every pair of stocks: about 500 × 500 pairs × 1,250 days, roughly
  300 million rows. That's too many to store, so pairs are combined when requested, only for the stocks
  in that portfolio or list.

---

## 2. Portfolio statistics

`query.get_statistics(username, "portfolio" or "stock_list", id, start, end)` runs these steps. Stock
lists use exactly the same steps.

### Step 1: checks (Python and SQL)

- Python checks that `start < end`.
- `PORTFOLIOS` (for a portfolio) or `ACCESSIBLE_LISTS` (for a stock list) confirms the user is allowed to
  see it, and gives its `holding_id`.
- `TRADING_DAYS_BETWEEN` counts the trading days in the range. With fewer than 2, the app shows "Not
  enough data in this interval".
  ```sql
  SELECT COUNT(DISTINCT timestamp) AS n FROM stocks
  WHERE timestamp >= %s AND timestamp <= %s
  ```
- `HOLDING_SHARES` gives the stocks to show, one row each, with their share counts:
  ```sql
  SELECT symbol, shares FROM holding_stocks WHERE holding_id = %s ORDER BY symbol
  ```

### Step 2: the database computes the statistics (three SQL queries)

Each query reads the cache, keeps only the portfolio's stocks and the chosen dates, and computes the
statistics with PostgreSQL's built-in aggregates. The stock filter is the same in all three:

```sql
symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
```

#### (a) `CLOSE_STATS`: for the mean, standard deviation and coefficient of variation of each stock's close

```sql
SELECT symbol, COUNT(*) AS n, AVG(close) AS mean_close, STDDEV_SAMP(close) AS std_dev
FROM stock_daily_returns
WHERE symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND timestamp >= %(start)s AND timestamp <= %(end)s
GROUP BY symbol
```

For each stock: how many closes there are (n), their mean (`AVG`) and their sample standard deviation
(`STDDEV_SAMP`). For example, closes 10, 12 and 14 give n = 3, mean = 12, standard deviation = 2.

#### (b) `MARKET_STATS`: for Beta

```sql
SELECT d.symbol, COVAR_SAMP(d.r, m.m) AS cov_rm, VAR_SAMP(m.m) AS var_m
FROM stock_daily_returns d
JOIN market_daily_returns m ON m.timestamp = d.timestamp
WHERE d.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND d.prev_timestamp >= %(start)s AND d.timestamp <= %(end)s
GROUP BY d.symbol
```

- The `JOIN` puts the stock's return `r` next to the market's return `m` for the same day.
- For each stock it returns the sample covariance of `r` and `m` (`COVAR_SAMP`) and the sample variance
  of `m` (`VAR_SAMP`).
- **Why `prev_timestamp >= start` and not `timestamp >= start`:** a return compares two closes. The first
  day in the range has a return measured from a close *before* the range, so it is left out.

#### (c) `PAIR_STATS`: for the covariance and correlation matrix

```sql
SELECT a.symbol AS a, b.symbol AS b,
       COVAR_SAMP(a.r, b.r) AS covariance, CORR(a.r, b.r) AS correlation
FROM stock_daily_returns a
JOIN stock_daily_returns b ON b.timestamp = a.timestamp
WHERE a.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND b.symbol IN (SELECT symbol FROM holding_stocks WHERE holding_id = %(holding_id)s)
  AND a.prev_timestamp >= %(start)s AND a.timestamp <= %(end)s
  AND b.prev_timestamp >= %(start)s AND b.timestamp <= %(end)s
GROUP BY a.symbol, b.symbol
```

- This is a self-join on the date: stock `a`'s return and stock `b`'s return on the same day, side by
  side.
- Both `a` and `b` range over the portfolio's stocks, so with AAPL and MSFT there are four groups:
  AAPL–AAPL, AAPL–MSFT, MSFT–AAPL and MSFT–MSFT. Those are exactly the cells of the matrix.
- For each pair it returns the sample covariance (`COVAR_SAMP`) and the correlation (`CORR`) of their
  returns. These go straight into the matrix.

### Step 3: Python applies the formulas

SQL returns the finished statistics except for two divisions, which Python does in
`_stock_statistics` (`query.py`):
- COV = standard deviation ÷ mean. With the example closes: 2 / 12 ≈ 0.167.
- Beta = `cov_rm` ÷ `var_m`.

Edge cases: the aggregates return `NULL` (a blank) with fewer than 2 data points, and `CORR` returns
`NULL` for a stock whose price never moved. Python leaves Beta blank if the market's variance is 0.

### Which part is SQL and which is Python?

The project requires the statistics to be computed in the database, so all the data work happens in SQL:
the per-day returns (the cache), the joins with the market and between pairs, the date filtering and the
statistics. Python only does two divisions per stock.

---

## 3. The formulas, in math form

### The terms

| Symbol | Meaning |
|---|---|
| $n$ | The number of values being used (closes, or days with a return), the `COUNT(*)` from SQL |
| $i$ | Which value: $i = 1, 2, \dots, n$ |
| $x_i$ | The $i$-th closing price of a stock in the chosen interval |
| $P_t$ | A stock's closing price on trading day $t$ |
| $P_{t-1}$ | Its closing price on the previous trading day |
| $r_t$ | The stock's return on day $t$ |
| $N_t$ | The number of stocks that have a return on day $t$ |
| $m_t$ | The market's return on day $t$ |
| $a_t,\ b_t$ | The returns of two stocks A and B on the same day $t$ |
| $\sum$ | "Add up over all the values": $\sum x_i = x_1 + x_2 + \dots + x_n$ |
| $\bar{x}$ | The mean (average) of the $x_i$; likewise $\bar{r}$, $\bar{m}$, $\bar{a}$, $\bar{b}$ |
| $s$ | Standard deviation |

### Daily return (stored in `stock_daily_returns.r`)

$$
r_t = \frac{P_t}{P_{t-1}} - 1
$$

The fraction by which the price changed since the previous trading day. $r_t = 0.02$ means +2%, and
$r_t = -0.01$ means −1%.

### Market return (stored in `market_daily_returns.m`)

$$
m_t = \frac{1}{N_t} \sum_{\text{stocks } k} r_{k,t}
$$

The plain average of every stock's return on day $t$, where $r_{k,t}$ is stock $k$'s return that day.

### Mean close

$$
\bar{x} = \frac{1}{n} \sum_{i=1}^{n} x_i = \frac{\sum x_i}{n}
$$

The average closing price over the interval.

### Standard deviation of the close (sample)

$$
s = \sqrt{\frac{\sum_{i=1}^{n} (x_i - \bar{x})^2}{n - 1}}
$$

How far the closes typically are from their mean: a bigger $s$ means the price moved around more.
- $x_i - \bar{x}$ is how far one close is from the mean. Squaring makes every distance positive.
- Dividing by $n - 1$ instead of $n$ is the usual correction for a **sample** (the interval is a sample
  of the stock's history). It needs $n \ge 2$.
- Computed by `STDDEV_SAMP` in `CLOSE_STATS`; the mean $\bar{x}$ by `AVG`.

### Coefficient of variation (COV)

$$
\text{CV} = \frac{s}{\bar{x}}
$$

The standard deviation as a fraction of the mean price, so stocks with different prices can be compared.
A $10 stock that moves by $1 (CV = 0.1) is as volatile as a $100 stock that moves by $10.

### Beta

$$
\beta = \frac{\operatorname{Cov}(r, m)}{\operatorname{Var}(m)}
$$

How strongly the stock moves with the market. It is the slope of the best-fit straight line through the
points $(m_t, r_t)$: market return across, stock return up.
- $\beta = 1$: the stock moves with the market (the market +1%, the stock +1% on average).
- $\beta > 1$: it moves more than the market (e.g. 1.5 → +1.5% when the market is +1%).
- $0 < \beta < 1$: it moves less than the market.
- $\beta < 0$: it tends to move the opposite way.

It uses the days $t$ that have both a stock return and a market return in the interval. `MARKET_STATS`
computes $\operatorname{Cov}(r, m)$ with `COVAR_SAMP` and $\operatorname{Var}(m)$ with `VAR_SAMP`; Python
divides them. It needs $n \ge 2$, and $\operatorname{Var}(m)$ must not be 0.

### Covariance of two stocks (sample)

$$
\operatorname{Cov}(A, B) = \frac{\sum_{t} (a_t - \bar{a})(b_t - \bar{b})}{n - 1}
$$

Whether two stocks' returns move together.
- Positive: on days A is above its average, B tends to be above its average too.
- Negative: when one is up, the other tends to be down.
- Near 0: no clear relationship.

The sums are over the days on which both stocks have a return. The covariance of a stock with itself is
its variance. The size of the number depends on how volatile the stocks are, so it is hard to compare
between pairs; correlation fixes that. Computed by `COVAR_SAMP` in `PAIR_STATS`.

### Correlation of two stocks

$$
\rho(A, B) = \frac{\operatorname{Cov}(A, B)}{s_A \, s_B}
$$

The covariance divided by both stocks' standard deviations ($s_A$, $s_B$ of their returns), which scales
it to between −1 and +1:
- $+1$: the two always move together in a perfect straight-line relationship (a stock with itself is
  always +1, the matrix's diagonal);
- $-1$: they always move in opposite directions;
- $0$: no straight-line relationship.

Computed by `CORR` in `PAIR_STATS`.

### Where each statistic comes from

| Statistic | Aggregates used | SQL query |
|---|---|---|
| Mean, standard deviation, CV, # Obs | `AVG`, `STDDEV_SAMP`, `COUNT` (CV divided in Python) | `CLOSE_STATS` |
| Beta | `COVAR_SAMP`, `VAR_SAMP` (divided in Python) | `MARKET_STATS` |
| Covariance, correlation | `COVAR_SAMP`, `CORR` | `PAIR_STATS` |

---

## 4. Price prediction

`query.predict_prices(symbol, days)`.

### The only SQL: `RECENT_CLOSES`

```sql
SELECT timestamp, close
FROM stocks
WHERE symbol = %s AND close > 0
ORDER BY timestamp DESC
LIMIT 63
```

This gets the newest 63 closes, about 3 months of trading days. `ORDER BY ... DESC LIMIT 63` takes the
most recent ones; Python then reverses the list so it runs from oldest to newest.

### Everything else is Python

The idea: **draw the straight line that best fits the last 3 months of closing prices, and extend it
X trading days into the future** (the user picks X; default 63, at most 252). If a stock has fewer
than 3 closes, no prediction is made.

**Step 1: number the days.** The oldest close is day $x = 0$, the next $x = 1$, …, the newest
$x = n - 1$ (62). Trading days are counted, so weekends and holidays don't leave gaps. $y$ is the
close on each day.

**Step 2: fit the line** $\hat{y} = c + k\,x$ by least squares (simple linear regression, Python's
`statistics.linear_regression`). It picks the slope $k$ and intercept $c$ that make the squared
vertical distances from the points to the line as small as possible:

$$
k = \frac{\sum (x_i - \bar{x})(y_i - \bar{y})}{\sum (x_i - \bar{x})^2}, \qquad c = \bar{y} - k\,\bar{x}
$$

where $\bar{x}$ and $\bar{y}$ are the average day number and average close.
- $k$ is the trend in dollars per trading day: $k = 0.5$ means the price rose about \$0.50 a day.
- The line passes through the point $(\bar{x}, \bar{y})$, the middle of the data.

**Step 3: the future dates.** The next X weekdays after the last date in the data (Saturdays and
Sundays are skipped): $j = 1, 2, \dots, X$ trading days ahead.

**Step 4: the predicted price** $j$ trading days ahead is the line continued:

$$
\hat{P}_j = c + k\,(n - 1 + j)
$$

never below \$0 (for a falling stock the line could cross zero far ahead, but a price can't).

**Example:** closes 100, 100.5, 101, …, rising \$0.50 a day for 63 days (100 to 131). The regression
gives $k = 0.5$ and $c = 100$, so 1 day ahead is $100 + 0.5 \times 63 = \$131.50$ and 10 days ahead is
$100 + 0.5 \times 72 = \$136$.

On the chart it is a straight line continuing from the recent closes. It shows the 3-month trend only;
it doesn't try to predict day-to-day ups and downs.

---

## Summary

| Feature | SQL does | Python does |
|---|---|---|
| Cache | Computes every stock's daily return and the market's daily return, and stores them in two materialized views; refreshed when data is added | Nothing |
| Statistics | Access check, filtering the cache by stock and date, joins with the market and between pairs, the statistics (`AVG`, `STDDEV_SAMP`, `VAR_SAMP`, `COVAR_SAMP`, `CORR`) | The COV and Beta divisions |
| Prediction | Fetches the last 63 closes | The least-squares line, future weekdays, the line's values on them |
