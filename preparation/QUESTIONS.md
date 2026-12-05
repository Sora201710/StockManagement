# Interview Questions

Practice questions for the demo. For each one, show the feature in the app first, then explain the SQL
behind it. Run `tconsole` during the demo so the queries the app runs are printed with their names.
"See" points to the section of `QUERIES.md` to check your answer against. It isn't the answer.

---

## Part A: Statistics, caching and prediction

**1. Materialized views.** Open the Statistics screen for a portfolio and press **Compute**.
Which tables do the statistics read from? Show the `CREATE MATERIALIZED VIEW` statements. What does a
materialized view store, and when is it filled? How is that different from a normal view?
*See: 7.1.*

**2. Why a materialized view?** Why did we cache the daily returns in a materialized view instead of
(a) computing everything from `stocks` on every request, or (b) a normal table that the app updates by
hand? What does each option cost?
*See: 7.1, 7.3.*

**3. Keeping the cache fresh.** Add a day of data for AAPL, then reopen its statistics. When and where
do the views get refreshed? Why are they refreshed in that order, and why in the same transaction as the
insert? Why does buying more shares *not* need a refresh?
*See: 6.2, 7.3.*

**4. Indexes.** Which indexes did we create, and which queries does each one speed up? Why does
`stock_daily_returns` need both a `(symbol, timestamp)` index and a separate `(timestamp)` index? Which
indexes exist without a `CREATE INDEX`?
*See: 7.1; `create_db_tables.py`.*

**5. Daily returns.** Walk through the `stock_daily_returns` query. How does it find the *previous
trading day* for each row, given weekends and holidays? Why `s.close * 1.0`? What happens to each
stock's first day?
*See: 7.1.*

**6. COV, Beta and the matrix.** Pick an interval and read out one stock's COV and Beta and one cell of
the correlation matrix. What does each number mean? Show `CLOSE_STATS`, `MARKET_STATS` and
`PAIR_STATS`. Which built-in aggregates (`STDDEV_SAMP`, `VAR_SAMP`, `COVAR_SAMP`, `CORR`) compute what?
Why `prev_timestamp >= start` instead of `timestamp >= start`?
*See: 7.2.*

**7. Prediction.** Open a stock and predict the next 30 trading days, then 100. What does
`RECENT_CLOSES` fetch? How is the regression line fitted (slope and intercept), and how is it turned
into future prices? Why does the prediction skip weekends?
*See: 6.5.*

---

## Part B: Accounts and portfolios

**8. Register and log in.** Register a new user, then try the same username again. Show
`INSERT_USER` and the default portfolio inserts. Which constraint rejects the duplicate? How is the
password stored? Why are these inserts in one transaction?
*See: 1.1, 1.2.*

**9. Portfolios table.** Show the Portfolios screen. Show the query that computes each portfolio's
stock value and total. How does it find each stock's *latest* close?
*See: 3.1.*

**10. Cash and transfers.** Withdraw more cash than the portfolio has, then transfer cash between two
portfolios. What stops the balance going negative? How many rows does a transfer write, and what
happens if the second step fails?
*See: 4.3, 4.4.*

**11. Buy and sell.** Buy 10 shares of a stock, then try to sell 11. Show every statement a buy runs,
in order. How is the price chosen, and how is the holding row inserted or updated? What happens if two
sells of the same stock run at the same time?
*See: 4.5, 4.6.*

**12. Transaction history.** Open the transaction history of a portfolio. Show the query. How is the
price per share worked out, and how are the newest transactions shown first?
*See: 4.7.*

---

## Part C: Stock lists and reviews

**13. Creating and viewing lists.** Create a list and add stocks to it. Then use the **Mine /
Shared with me / Public** filters. Show the query for the lists table. How does it decide which lists a
user may see?
*See: 5.1, 5.2.*

**14. Sharing and visibility.** Share a list with a friend, then make it public, then private again.
Which rows change in `holding_access` and `holdings`? What does the friend see after each step? What
happens to the share if you unfriend them?
*See: 5.5, 8.7, 8.5.*

**15. Reviews.** As a friend, write a review on a shared list, then edit it. As the owner, delete
someone else's review. Show the review queries. Who can see a review on a private list versus a public
one? What stops a user writing two reviews on the same list?
*See: 5.7.*

**16. Deleting.** Delete a list that has stocks, shares and reviews. Which `DELETE` does the app run,
and how do the other rows go away? Then delete a portfolio that still has cash: what happens to the
cash?
*See: 5.4, 3.4.*

---

## Part D: Friends

**17. Friend requests.** Send a request, accept it from the other account, then remove the friend and
try sending again straight away. Show the queries. How are requests and friendships stored in one
table? How is the 5-minute cooldown checked?
*See: 8.1–8.5.*

**18. A friend's lists.** Open a friend's page and show the lists they share with you. Show the query.
How does it combine `friend_requests` and `holding_access`?
*See: 8.6.*

---

## Part E: Stock data

**19. Search and stock detail.** Search for a symbol and open it. Show the search query and the
latest-price query. How does the search filter as you type without being case-sensitive in the SQL?
*See: 6.1, 6.3.*

**20. Adding data and the growth graph.** Add a day of data for a stock, then overwrite it. Then show
its growth graph for two different date ranges (enter From / To, then **Apply**). Show how the app checks the day exists, `INSERT_STOCK_DAY` and `UPDATE_STOCK_DAY`,
and the query behind the graph. How does new data become part of the history (the "unified view")?
*See: 6.2, 6.4.*
