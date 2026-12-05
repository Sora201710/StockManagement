# End-to-End Test Checklist

Manual tests that run through the app the way the live demo will, one feature at a time, to check that
every requirement in [PROJECT_REQUIREMENTS.md](PROJECT_REQUIREMENTS.md) is implemented. A coverage table
at the end maps each requirement to the tests that prove it.

These tests complement the automated query tests (`python test-connection.py`), which check the SQL
directly. The tests here check that the screens, buttons and queries work together.

## How to run

1. Start the VM and open the tunnel: `gcon`, then `gcdb` in another shell.
2. Start the app: `python main.py`.
3. Run the sections **in order**. Later sections reuse the accounts, portfolios and lists created earlier.
4. Tick ☐ → ☑ as each test passes. Note the test ID next to anything that fails.

Some checks run SQL to show what's stored, as the demo asks ("show the SQL queries used"). Run those in
`psql` over the tunnel, or with `venv/bin/python -c "import query; print(query.get_connection().execute('…').fetchall())"`.

**Accounts:** `alice`, `bob` and `carol`, all with the password `password123`, created in L1.

**Data limits:** historic prices end on **2018-02-07**. New daily data in S-tests uses 2018-02-08 or later.

**Cleanup afterwards:** delete the three accounts. Their portfolios, lists, requests and reviews go with them:
```sql
DELETE FROM holdings WHERE holding_id IN
  (SELECT holding_id FROM holding_access WHERE username IN ('alice', 'bob', 'carol'));
DELETE FROM users WHERE username IN ('alice', 'bob', 'carol');
DELETE FROM users WHERE username = 'dave';                      -- from R5
DELETE FROM stocks WHERE symbol = 'ZZNEW';                        -- from S5
DELETE FROM stocks WHERE symbol = 'AAPL' AND timestamp > '2018-02-07';  -- from S6/S7
```

---

## 1. Login / Register (L)

| ID | Requirement | Steps | Expected | ✓ |
|---|---|---|---|---|
| L1 | Register for an account | On Login, type `alice` / `password123`, press **Register**. Repeat for `bob` and `carol`. | Green "Account created, you can now log in" each time. | ☐ |
| L2 | No duplicate accounts | Register `alice` again. | Refused with "Username already exists". (`ALICE` would be a different, new user: usernames are case-sensitive.) | ☐ |
| L3 | Input rules | Register `ab` / `password123`, then `has space` / `password123`, then `dave` / `short`, then leave both boxes empty. | "Username: 3–30 letters, digits or _"; same again; "Password must be at least 8 characters"; "Fields cannot be empty". No account created. | ☐ |
| L4 | Log in | Log in as `alice` / `password123`. Log out, then log in as `ALICE` / `password123`. | Home opens with "Welcome, alice" the first time. The second is refused with "Invalid username or password" (usernames are case-sensitive). | ☐ |
| L5 | Wrong credentials | Log in as `alice` / `wrongpass1`, then `nobody` / `password123`. | Both: "Invalid username or password" (no hint which part was wrong). | ☐ |
| L6 | Log out | From any screen, e.g. Portfolio Detail, press `ctrl+l`. | Back on Login. Logging in again starts on Home. | ☐ |
| L7 | Passwords stored safely | `SELECT username, password FROM users WHERE username IN ('alice', 'bob');` | Each password is a `scrypt$16384$8$1$<salt>$<hash>` value, never `password123`. The two salts and hashes differ even though the passwords are the same. | ☐ |

---

## 2. Portfolios (P)

Log in as **alice**.

| ID | Requirement | Steps | Expected | ✓ |
|---|---|---|---|---|
| P1 | A user has one or more portfolios | Home → **Portfolios**. | One portfolio, **Main**, with $0.00 cash, $0.00 holdings, 0 stocks. Home shows Portfolios: 1. | ☐ |
| P2 | Manage portfolios | **New Portfolio** → `Growth`. Select it → **Rename** → `Long Term`. Try **New Portfolio** → `main`. | Long Term appears. `main` refused: "You already have a portfolio named …". | ☐ |
| P3 | Delete rules | Select **Main** → **Delete** → Yes. Later, after P4, try deleting a portfolio that has cash. | The first works only while Long Term exists; deleting the last portfolio is refused ("You can't delete your only portfolio"). A portfolio with cash or stocks is refused ("Sell all holdings and move all cash out…"). Recreate Main if you deleted it. | ☐ |
| P4 | Deposit and withdraw cash | Open **Main** → **Deposit** → External bank, `10000`. Then **Withdraw** → External bank, `500.50`. Then **Withdraw** `999999`. | Cash $10,000.00, then $9,499.50. The last is refused with "Insufficient cash". Invalid amounts (`0`, `-5`, `1.234`) are refused in the dialog. | ☐ |
| P5 | Deposit from another portfolio | In Main → **Transfer** → destination Long Term, `1000`. Open Long Term. | Main $8,499.50, Long Term $1,000.00. Each shows a TRANSFER row (−$1,000 / +$1,000). | ☐ |
| P6 | Record stocks bought | In Main → **Buy Stock** → search `AAPL`, shares `10`, keep the last-close price → **Buy**. Also buy `20` MSFT from **Transactions** (symbol, shares, price → **Buy**). | Cash falls by shares × price each time. The holdings table shows AAPL 10 and MSFT 20. | ☐ |
| P7 | Record stocks sold | In Main → **Sell Stock** → MSFT, `5`, price `95.00` → **Sell** (the dialog lists only Main's stocks). Or the same from **Transactions**. Then try selling `999` MSFT, and selling AAPL with `1000` shares. Buy `1000` NVDA. | MSFT drops to 15 and cash rises by $475.00. Selling too many: "You only hold N shares". Buying more than cash allows: "Insufficient cash: need …". | ☐ |
| P8 | Transaction history | Look at the Transactions history table. | Every deposit, withdrawal, transfer, buy and sell, newest first, with price per share and a running "Cash After" whose top row equals current cash. | ☐ |
| P9 | Present market value | Back on Portfolio Detail and on the Portfolios list. | Each holding: Last Close (2018-02-07 close), Market Value = shares × last close, % of Total. Summary: Cash + Holdings = Total market value. Portfolios screen shows the same totals. Home's net worth = sum of all portfolios. | ☐ |
| P10 | Portfolio statistics, any interval | Main → **Statistics**. Nothing is computed yet. Enter start `2016-01-01` and end `2017-01-01` → **Apply**, then another range, e.g. `2017-02-07` to `2018-02-07`. | Per stock: Mean Close, Std Dev, Coeff. of Variation, Beta, # Obs. Matrix shows correlation (switch to Covariance in the dropdown). AAPL–AAPL = +1.000. Values change with the interval. | ☐ |
| P11 | Statistics are cached in materialized views | Run `tconsole`, then press **Compute**. Then press **Refresh Cache**. | The console shows `[CLOSE_STATS]`, `[MARKET_STATS]` and `[PAIR_STATS]`, all reading `stock_daily_returns` (and `market_daily_returns`), never `stocks`. Status says "(from materialized views)". **Refresh Cache** prints `[REFRESH_STOCK_RETURNS]` and `[REFRESH_MARKET_RETURNS]`, and the status says "(views just refreshed)", with the same numbers. | ☐ |
| P12 | Trades show at once | Go back, buy 1 more AAPL, open **Statistics** again for the same interval. | AAPL shows the new share count (the cache holds prices, not shares, so no refresh is needed). | ☐ |
| P13 | Statistics computed in the database | Show the SQL behind statistics (`CLOSE_STATS`, `MARKET_STATS`, `PAIR_STATS` in `query.py`, and the materialized views in `create_db_tables.py`). | The database computes the statistics over the cached returns in the interval (`AVG`, `STDDEV_SAMP`, `VAR_SAMP`, `COVAR_SAMP`, `CORR`, grouped per stock and per pair of stocks); Python only divides for COV and Beta. | ☐ |
| P14 | Portfolios are private | Log in as **bob** → Portfolios. | Bob sees only his own Main ($0), none of alice's portfolios. | ☐ |

---

## 3. Stock data, history and prediction (S)

Log in as **alice**.

| ID | Requirement | Steps | Expected | ✓ |
|---|---|---|---|---|
| S1 | Stock data (5 years, S&P 500) | Home → **Stocks**. Type `AA` in the search box. | Symbols starting with AA (AAL, AAP, AAPL), each with latest close, change and data points (~1259 rows over 2013-02-08 → 2018-02-07). | ☐ |
| S2 | Historical prices from a holding | Portfolios → Main → select **AAPL** in holdings → **View Stock** (or Enter). On the **History** tab, check that no graph is shown yet, then enter `2017-02-07` to `2018-02-07` → **Apply**, then `2018-01-01` to `2018-02-07` → **Apply**. | No graph until **Apply**. Then a close-price plot and a daily table (open, high, low, close, volume) for each range. | ☐ |
| S3 | Custom interval | On History, enter `2015-01-01` → `2015-06-30` → **Apply**. | The plot and table cover exactly that range. | ☐ |
| S4 | Future price prediction | **Prediction** tab (63 days are predicted on open). Enter `30` → **Predict**, then `0` → **Predict**. | A plot of recent history plus a straight predicted line for the next 30 trading days after 2018-02-07, weekdays only. `0` shows "Enter between 1 and 252 trading days". | ☐ |
| S5 | Record new daily data (new symbol) | Stocks → **Add Daily Data** → symbol `ZZNEW`, date `2018-02-08`, open 10, high 11, low 9, close 10.5, volume 1000 → **Save**. | Asked to confirm adding a symbol that isn't in the data yet, then saved. Searching `ZZ` shows ZZNEW. | ☐ |
| S6 | Unified view of old + new data | **Add Daily Data** for `AAPL` on `2018-02-08` (e.g. close 161.00). Open AAPL → History → `2018-01-01` to `2018-02-08` → **Apply**. Then look at Main's holdings. | The new day appears at the end of AAPL's history table and plot. AAPL's Last Close in the portfolio is now 161.00 (2018-02-08), so market value updates. | ☐ |
| S7 | Overwriting asks first | **Add Daily Data** for AAPL on `2018-02-08` again with a different close. | Asked to confirm overwriting the existing day. "No" keeps the old row; "Yes" replaces it. | ☐ |
| S8 | Input checks | Try: high below low, a weekend date, a future date, a negative price. | Each refused in the dialog with a specific message. | ☐ |
| S9 | New data refreshes the statistics cache | Open Main → Statistics for an interval that includes 2018-02-08 (e.g. `2018-01-01` to `2018-02-08`) and note AAPL's Mean Close. Add or overwrite AAPL data for 2018-02-08 with a very different close. Open Statistics again. | `tconsole` shows `[REFRESH_STOCK_RETURNS]` and `[REFRESH_MARKET_RETURNS]` when the data is saved (about a minute). AAPL's Mean Close and # Obs include the new day. | ☐ |

---

## 4. Friends (F)

| ID | Requirement | Steps | Expected | ✓ |
|---|---|---|---|---|
| F1 | Send a request | As **alice**: Home → **Friends**, type `bob` → **Send Friend Request**. Try `nobody` and `alice`. | "Friend request sent". The **Outgoing (1)** tab lists bob as pending. Errors: "User not found", "You can't befriend yourself". | ☐ |
| F2 | No duplicate requests | Send to `bob` again. Then as **bob** send to `alice`. | "Request already sent to bob". For bob: "alice has already sent you a request — accept it in the Incoming tab". | ☐ |
| F3 | View and accept requests | As **bob**: Home shows "Pending friend requests: 1". Friends → **Incoming (1)** → select alice → **Accept**. | Bob's **Friends (1)** lists alice, and Incoming is empty. As alice, Friends lists bob and Outgoing is empty (mutual). | ☐ |
| F4 | Reject + 5-minute cooldown | As **carol**: send to `alice`. As **alice**: Incoming → **Reject**. As **carol**: send to `alice` again. | Carol: "You can send a new request to alice in 4:5x" (counting down). Alice can still send to carol straight away. | ☐ |
| F5 | Re-send after 5 minutes | Wait 5 minutes (or age the row: `UPDATE friend_requests SET changed_date = '2000-01-01' WHERE sender = 'carol';`). Carol sends to alice again. | Accepted as a new request. Alice sees it in Incoming. Alice accepts so carol is a friend for later tests. | ☐ |
| F6 | Cancel an outgoing request | As **bob**: send to `carol`, then Outgoing → **Cancel Request**. | Gone from bob's Outgoing and carol's Incoming. Bob can send again immediately (no cooldown). | ☐ |
| F7 | Remove a friend + cooldown | As **alice**: Friends → select carol → **Remove Friend** → Yes. Both alice and carol try to send a request to each other. | Carol disappears from alice's friends (and alice from carol's). Both get the "in m:ss" cooldown message. After 5 minutes (or aging the row), they can befriend again. Re-befriend them before section 5. | ☐ |
| F8 | Friends are private | As **carol**, look at Friends. Confirm in code that every friend query filters on the logged-in user. | Carol sees only her own friends and requests, never alice ↔ bob's. There is no screen that takes another user's name to list their friends. | ☐ |

---

## 5. Stock lists (SL)

alice, bob and carol: alice ↔ bob friends, alice ↔ carol friends, bob and carol **not** friends.

| ID | Requirement | Steps | Expected | ✓ |
|---|---|---|---|---|
| SL1 | Zero or more lists | As **alice**: Home → **Stock Lists**. | Empty table (no public lists yet). Home shows Stock lists: 0. | ☐ |
| SL2 | Create and edit a list | **New List** → `Tech Picks`. On the list page: **Add Stock** → type `AA` in the search, pick AAPL, `10`; then MSFT `5`. **Add Stock** AAPL `3` → it shows "Already in this list: 10 shares"; choose "Add to the share count". Select MSFT → **Edit Shares** → `8`. Add NVDA `1`, then select it → **Remove Stock** → Yes. | Ends with AAPL 13, MSFT 8. The summary shows "by alice", PRIVATE, 2 stocks and the market value. Unknown symbols and shares ≤ 0 are refused. | ☐ |
| SL3 | Same contents, different creators | As **bob**: New List `Tech Picks` with AAPL 13, MSFT 8. As alice, try a second list named `tech picks`. | Bob's list is created (same name and contents are fine for different users). Alice's duplicate name is refused. | ☐ |
| SL4 | Share with a friend (from the list) | As **alice**: open Tech Picks → **Share with Friends** → tick bob → **Save**. | Badge changes to SHARED, "Shared with: bob". | ☐ |
| SL5 | Share with a friend (from Friends) | As **alice**: New List `Energy` (add XOM 5). Friends → select carol → **Share a List** → pick Energy → **Share**. | Carol → Friends → alice → **View Shared Lists** shows Energy (SHARED). | ☐ |
| SL6 | Visibility tags per viewer | Open Stock Lists as each user. | **alice:** Tech Picks SHARED (you), Energy SHARED (you). **bob:** his Tech Picks PRIVATE, alice's Tech Picks SHARED. **carol:** alice's Energy SHARED only, not alice's Tech Picks. | ☐ |
| SL7 | Only friends can be shared with | As **bob**: open his Tech Picks → **Share with Friends**. | Only bob's friends (alice) are offered, never carol. (Query test: sharing with a non-friend raises "is not your friend".) | ☐ |
| SL8 | A viewer can't edit | As **bob**: open alice's Tech Picks. | Stocks and value shown. No Add/Edit/Remove/Share/Rename/Delete buttons or Public switch. Statistics, Reviews and View Stock are available. | ☐ |
| SL9 | Make public / private | As **alice**: Tech Picks → turn **Public** on. As **carol**: Stock Lists → filter **Public**. Then alice turns Public off. | Badge PUBLIC. Carol sees and can open it though it was never shared with her. After turning it off it's SHARED again (bob keeps access) and carol loses it. | ☐ |
| SL10 | Filters and search | As **alice**: Stock Lists → each filter (All / Mine / Shared with me / Public) and type `tech` in search. | Each filter shows only the matching lists; search narrows by name in any case. | ☐ |
| SL11 | Statistics for any accessible list | As **alice** (owner), **bob** (shared) and **carol** (after making it public): open Tech Picks → **Statistics**. | All three see COV, Beta and the matrix for AAPL and MSFT. While the list is private, carol can't open it at all. | ☐ |
| SL12 | Unfriending removes shares | As **alice**: remove bob as a friend. As **bob**: Stock Lists. | Alice's Tech Picks no longer appears for bob (unless public). Re-befriend and re-share afterwards if needed. | ☐ |
| SL13 | Only the creator can delete | As **bob**: select alice's Tech Picks in Stock Lists → **Delete**. As **alice**: **Delete** Energy → Yes. | Bob: "You can only delete lists you created". Alice: the confirmation warns how many reviews are also deleted, and Energy disappears for alice and carol. | ☐ |

---

## 6. Reviews (R)

Start with alice's Tech Picks **not public** and shared with bob and carol (alice ↔ carol are friends).

| ID | Requirement | Steps | Expected | ✓ |
|---|---|---|---|---|
| R1 | Write a review | As **bob**: Stock Lists → alice's Tech Picks → **Reviews** → **Write Review**, type a short text → **Save**. | The card shows bob (you), the time and the text. "My review" shows it with **Edit** and **Delete**. | ☐ |
| R2 | Edit a review, one per list | **Edit** → change the text → **Save**. | The text updates, the card shows "(edited …)", and there's still one card (no Write Review button any more). | ☐ |
| R3 | 4000-character limit | **Edit** → paste more than 4000 characters. Then clear the box and **Save**. | The counter shows "n / 4000" and turns red past the limit. Save is refused ("at most 4000 characters"), and an empty review is refused ("Review cannot be empty"). | ☐ |
| R4 | Non-public: reviewer + creator only | As **carol**: write a review on Tech Picks (via Friends → alice → **Review**). As bob and carol, open Reviews. As **alice**, open Reviews. | Bob sees only his review, carol only hers, each with a note that the list isn't public. Alice (creator) sees both. | ☐ |
| R5 | Public: everyone sees all | As **alice**: make Tech Picks **Public**. Register or use a user who is nobody's friend (e.g. `dave` / `password123`), open Stock Lists → Public → Tech Picks → Reviews. Also check bob's view. | Dave and bob both see all reviews. Dave can also write his own. | ☐ |
| R6 | Review only accessible lists | As **dave**: try to reach bob's private Tech Picks (it's not listed). Query test `test_review_needs_access`. | No way to open or review a list you can't access ("You do not have access to this list"). | ☐ |
| R7 | Delete by reviewer or creator | As **bob**: delete his own review (**Delete** in My review → Yes). As **alice**: delete carol's review via the card's **Delete**. As **carol** on the public list, look at dave's card. | Both deletions work. Carol sees no Delete button on someone else's review. | ☐ |
| R8 | "My review" on Friend Detail | As **carol**: Friends → alice. Note the **My Review** column, write a review via **Review**, come back. | Column changes from — to ✓ for Tech Picks. | ☐ |
| R9 | Deleting a list deletes its reviews | Note the list id: `SELECT holding_id FROM holdings WHERE name = 'Tech Picks';` As **alice**: Stock Lists → Tech Picks → **Delete** → Yes. Then `SELECT count(*) FROM reviews WHERE holding_id = <id>;` | The confirmation mentions the review count. The count afterwards is 0. | ☐ |

---

## Coverage

| Requirement (PROJECT_REQUIREMENTS.md) | Tests |
|---|---|
| Register for an account and log in | L1–L7 |
| Access portfolios; one or more per user; owner only | P1–P3, P14 |
| Deposit and withdraw cash (external or other portfolios) | P4, P5 |
| Record stocks bought and sold | P6, P7, P8 |
| Record new daily stock information | S5, S7, S8 |
| Unified view of historic + new stock data | S6, S9 |
| Examine portfolio: cash and holdings | P9 |
| Present market value (last close) of portfolio, holdings and cash | P9, S6 |
| Portfolio statistics: COV, Beta, covariance/correlation matrix, any interval, computed in the DB, cached in materialized views | P10–P13, S9 |
| Historical prices of holdings: table + plot, set interval | S2, S3 |
| Future price predictions: plot, user-selected interval | S4 |
| Send / view / accept / reject friend requests; view and remove friends | F1, F3, F4, F6, F7 |
| No duplicate requests; 5-minute limit after reject or removal | F2, F4, F5, F7 |
| Friend lists and requests private to the user | F8 |
| Zero or more stock lists; same contents allowed for different creators | SL1–SL3 |
| Share lists with friends; make public | SL4, SL5, SL7, SL9, SL12 |
| View all accessible lists tagged private / shared / public | SL6, SL10 |
| Delete only own lists | SL13 |
| Statistics for any accessible list | SL11 |
| Write at most one review per accessible list; edit it; ≤ 4000 characters | R1–R3, R6 |
| Non-public reviews visible only to reviewer and creator; public reviews visible to all | R4, R5 |
| Delete review by reviewer or creator; deleting a list deletes its reviews | R7, R9, SL13 |
