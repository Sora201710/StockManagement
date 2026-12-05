# Stock Social Network — Detailed Design Document

This document refines `HIGH_LEVEL_DESIGN_DOC.md` into a screen-by-screen specification for the Textual
terminal application. Every requirement in `PROJECT_REQUIREMENTS.md` is assigned to at least one screen;
see the [Requirements Traceability Matrix](#9-requirements-traceability-matrix) at the end.

Items marked **Decision** fill gaps or ambiguities in the requirements. They are choices we made, not
requirements, and can be revisited.

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Navigation Model & Screen Map](#2-navigation-model--screen-map)
3. [Cross-Cutting Conventions](#3-cross-cutting-conventions)
4. [Reusable Components](#4-reusable-components)
5. [Screens](#5-screens)
6. [Modal Dialogs](#6-modal-dialogs)
7. [Business Rules](#7-business-rules)
8. [Data Model (from SCHEMA.md)](#8-data-model-from-schemamd)
9. [Requirements Traceability Matrix](#9-requirements-traceability-matrix)
10. [Optional / Extra-Credit Ideas](#10-optional--extra-credit-ideas)

---

## 1. Architecture Overview

| Layer | Technology | Notes |
|---|---|---|
| UI | [Textual](https://textual.textualize.io/) (Python) | One `Screen` subclass per page, `ModalScreen` for forms and confirmations. |
| Charts | `textual-plotext` (`PlotextPlot` widget) | Must be added to `requirements.txt`. Line charts for price history and predictions. |
| DB driver | `psycopg` 3 | Already in `requirements.txt`. |
| Database | PostgreSQL on a GCP VM | Reached through the SSH tunnel on `localhost:5433` (see README). |

### Proposed code layout

```
main.py                  # entry point: creates StockApp and pushes LoginScreen
app/
  app.py                 # StockApp(App): holds the DB connection and the logged-in user (session)
  db.py                  # connection management, transaction helper
  queries/               # ALL SQL lives here, one module per domain (needed for the live demo)
    auth.py  portfolios.py  stocks.py  stats.py  lists.py  friends.py  reviews.py
  services/              # business logic and validation that wraps the queries
    prediction.py        # the prediction tool (see S8)
  screens/               # one file per screen in Section 5
  modals/                # one file per modal in Section 6
  widgets/               # reusable components in Section 4
sql/
  schema.sql             # DDL: tables, constraints, indexes, views
  seed.sql               # loads the historical data
```

**Rule:** screens never contain SQL. They call `services`/`queries` functions. This keeps the SQL for every
feature in one place, so it is easy to show during the demo.

---

## 2. Navigation Model & Screen Map

Navigation uses Textual's screen stack: opening a page calls `app.push_screen(...)`, and **Back** calls
`app.pop_screen()`. That gives every page a "back to the previous page" action for free.

```
S1 Login
 └── S2 Home
      ├── S3 Portfolios
      │    └── S4 Portfolio Detail
      │         ├── S5 Transactions (buy / sell + history)
      │         ├── S7 Statistics (portfolio mode)
      │         └── S8 Stock Detail (history + prediction)
      ├── S9 Stock Lists
      │    └── S10 Stock List Detail
      │         ├── S7 Statistics (stock-list mode)
      │         ├── S11 Reviews
      │         └── S8 Stock Detail
      ├── S12 Friends
      │    └── S13 Friend Detail (lists shared by that friend)
      │         └── S10 Stock List Detail
      └── S6 Stock Browser
           └── S8 Stock Detail
```

S7 (Statistics) and S8 (Stock Detail) are **reusable screens**. They take their subject as a constructor
argument, so a single implementation serves portfolios, stock lists and the stock browser.

### Global key bindings (shown in the `Footer`)

| Key | Action | Where |
|---|---|---|
| `escape` | Back (pop screen / close modal) | Every screen except Login and Home |
| `h` | Go to Home (pop to Home) | Every screen after login |
| `r` | Refresh data on the current screen | Every data screen |
| `ctrl+l` | Log out (return to Login, clear session) | Every screen after login |
| `q` | Quit app | Login, Home |

Each screen also has a visible **Back** button (top-left, in a shared header bar), as the high-level design
asks for.

---

## 3. Cross-Cutting Conventions

- **Session:** after login, `app.user` holds `{user_id, username}`. Every query that reads or changes
  user-owned data filters by `app.user.user_id` on the server side. **We never trust IDs from the UI
  alone.** For example, opening portfolio 7 checks `owner_id = current user`.
- **Feedback:** success and error messages use `app.notify(...)` toasts (`severity="error"` for failures).
  Validation errors on forms also appear inline under the field.
- **Confirmation:** destructive actions (delete list, remove friend, delete review, sell all) open the
  `ConfirmDialog` modal (M9).
- **Transactions:** any action that changes more than one row (buy/sell, cash transfer, delete list) runs
  in a single DB transaction (`with conn.transaction():`).
- **Refresh on return:** when a modal or child screen closes, the parent re-queries its data (use the
  `on_screen_resume` handler or the modal's dismiss callback). Example: the cash balance is updated after
  a trade.
- **Money and quantities:** money is stored in whole cents (`INT`) and shown as `$12,345.67`. Share counts
  are positive integers (**Decision:** no fractional shares).
- **"Present market value"** of a stock is `shares × latest close` in the unified stock data (see 7.4).
  The screen shows the date of that close, e.g. "as of 2018-02-07".
- **Empty states:** every list or table shows a friendly placeholder when it is empty, e.g.
  "You have no stock lists yet. Press **New List** to create one."
- **SQL log (demo aid):** a toggleable panel (`F12`) shows the last SQL statement(s) that ran on the
  current screen. This helps meet the evaluation requirement to "show the SQL queries used to implement
  each function".

---

## 4. Reusable Components

| Component | Description | Used by |
|---|---|---|
| `NavBar` | Back button + screen title + logged-in username | All screens after login |
| `IntervalPicker` | `Start`/`End` date inputs (`YYYY-MM-DD`) and an **Apply** button, with the range the data covers as a hint. Emits `IntervalPicker.Changed(start, end)` only when a valid range is applied. | S7, S8 |
| `HoldingsTable` | `DataTable` with columns Symbol, Shares, Last Close, Close Date, Market Value, % of Total. Selecting a row and pressing `enter` opens S8 for that symbol. | S4, S10 |
| `PriceChart` | `PlotextPlot` wrapper: draws close price against date and can add a second series for predictions | S8, (optional) S2 |
| `VisibilityBadge` | Coloured tag: `PRIVATE` / `SHARED` / `PUBLIC` | S9, S10, S13 |
| `SymbolInput` | `Input` with autocomplete (Textual `Suggester`) over known stock symbols. Rejects unknown symbols. | M4, M6, M7 |

---

## 5. Screens

Each screen below lists: **Purpose**, **Layout/Widgets**, **Features & Actions**, **Validation & Rules**.

---

### S1. Login / Register Screen (`LoginScreen`)

**Purpose:** First screen. Lets a user create an account or log in.

**Layout/Widgets**
- App title
- `Input` Username
- `Input` Password (`password=True`)
- Buttons: **Login** (primary), **Register**
- Inline status/error `Static`

**Features & Actions**
- **Register:** creates the user. The same DB transaction also creates a **default portfolio** named
  "Main" with $0.00 cash, so the user has one portfolio by default (as the high-level design requires).
  On success it shows "Account created, you can now log in" and keeps the username filled in.
- **Login:** checks the credentials, stores the session, and replaces the screen stack with S2 Home
  (`switch_screen`), so Back cannot return to Login.
- `enter` in the password field triggers Login.

**Validation & Rules**
- Username: 3–30 characters, `[A-Za-z0-9_]`, unique and **case-sensitive** (`alice` and `Alice` are different users; usernames are matched exactly).
- Password: at least 8 characters.
- Error messages: "Username already exists", "Invalid username or password" (one generic message, so the
  app does not reveal which accounts exist), "Fields cannot be empty".
- Passwords are stored as **salted hashes** using `hashlib.scrypt` from the standard library. Plaintext is
  never stored.

---

### S2. Home Screen (`HomeScreen`)

**Purpose:** Dashboard and hub for navigation.

**Layout/Widgets**
- `NavBar` showing "Welcome, *username*" (no Back button; it has **Log out** instead)
- Summary panel:
  - Total net worth across all portfolios (sum of cash + market value)
  - Number of portfolios and number of stock lists
  - **Pending friend requests: N** (highlighted when N > 0)
- Navigation buttons: **Portfolios**, **Stock Lists**, **Friends**, **Stocks** (browser), **Log out**
- *(Optional)* `PriceChart` with total portfolio value over the last 3 months. This value is
  reconstructed from the transaction history and daily closes.

**Features & Actions**
- Each button pushes its screen.
- The summary refreshes whenever Home is resumed.

---

### S3. Portfolios Screen (`PortfoliosScreen`)

**Purpose:** Lists all of the user's portfolios with a short summary of each.

**Layout/Widgets**
- `NavBar`
- `DataTable` of portfolios with columns: Name, Cash, Holdings Value, Total Value, # Stocks
- Footer row: totals across all portfolios
- Buttons: **Open**, **New Portfolio**, **Rename**, **Delete**

**Features & Actions**
- **Open** (or `enter` on a row) → S4 Portfolio Detail.
- **New Portfolio** → M1 (name prompt). Creates the portfolio with $0 cash.
- **Rename** → M1 prefilled with the current name.
- **Delete** → M9 confirm. **Decision:** allowed only if the portfolio has no holdings and $0 cash. The
  user must sell or transfer everything out first, so no money "disappears". The user's last remaining
  portfolio cannot be deleted.

**Validation & Rules**
- Portfolio names are non-empty, at most 50 characters, and unique per user.
- Only the owner's portfolios are ever listed. Portfolios are private and never shared.

---

### S4. Portfolio Detail Screen (`PortfolioDetailScreen(portfolio_id)`)

**Purpose:** "Examine the portfolio": cash, holdings, and present market value, plus entry points to
trading, statistics and per-stock charts.

**Layout/Widgets**
- `NavBar` titled with the portfolio name
- Summary panel:
  - **Cash balance**
  - **Holdings market value** (sum over holdings of shares × last close)
  - **Total market value** = cash + holdings
  - "Prices as of *date*"
- `HoldingsTable` listing each holding with its present market value
- Buttons: **Deposit**, **Withdraw**, **Transfer**, **Buy Stock**, **Sell Stock** (only the portfolio's own
  stocks, at most the shares held), **Transactions** (→ S5),
  **Statistics** (→ S7), **View Stock** (→ S8 for the selected row)

**Features & Actions**
- **Deposit** → M2 in deposit mode. Source: *External bank account*, or *another one of my portfolios*.
- **Withdraw** → M2 in withdraw mode. Destination: *External bank account*, or *another one of my portfolios*.
- **Transfer** → M2 in transfer mode, with explicit From and To portfolios. This is a shortcut for the
  portfolio-to-portfolio case.
- Selecting a holding and pressing **View Stock** or `enter` opens S8 for that symbol. S8 shows both the
  historical table and plot and the future prediction ("click on any holding" requirement).
- **Statistics** opens S7 in portfolio mode for this portfolio.
- `r` refreshes the screen.

**Validation & Rules**
- The screen opens only if `portfolio.owner_id = current user`.

---

### S5. Transactions Screen (`TransactionsScreen(portfolio_id)`)

**Purpose:** Record stocks bought and sold, and view the portfolio's full transaction history (stock trades
and cash movements).

**Layout/Widgets**
- `NavBar` titled "*Portfolio name* — Transactions"
- Cash balance (updates live after each trade)
- **Trade form:**
  - `SymbolInput` Symbol
  - Shows the last close price and its date for the symbol once it is entered
  - `Input` Shares (integer)
  - `Input` Price per share. It defaults to the latest close; the user may override it to record the
    price a real trade happened at.
  - Estimated total = shares × price
  - Shares currently held of this symbol
  - Buttons: **Buy**, **Sell**
- `DataTable` **Transaction history**, newest first: Date/Time, Type (`BUY`, `SELL`, `DEPOSIT`,
  `WITHDRAW`, `TRANSFER` in or out by the sign of `amount`), Symbol, Shares, Price, Amount, Cash After
- Filter `Select`: All / Trades only / Cash only

**Features & Actions**
- **Buy:** in one transaction, subtract `shares × price` from cash, add shares to the holding (insert or
  update), and insert a `BUY` transaction row.
- **Sell:** in one transaction, add `shares × price` to cash, reduce the holding (delete the holding row
  when it reaches 0), and insert a `SELL` row.
- After a trade the form clears, and the cash label and history table refresh. Returning to S4 also shows
  the updated holdings.

**Validation & Rules**
- The symbol must exist in the unified stock data.
- Shares must be an integer > 0. Price must be > 0.
- **Buy:** fails with "Insufficient cash: need $X, have $Y" if `shares × price > cash`.
- **Sell:** fails with "You only hold N shares of SYM" if `shares > held`.
- These checks are also enforced in the database (`CHECK (cash >= 0)` on P.1, `CHECK (number of shares > 0)` on P.3), so the UI is not the only safeguard: if another
  action changed the cash or shares in the meantime, the `UPDATE` is refused and nothing is changed.

---

### S6. Stock Browser Screen (`StockBrowserScreen`)

**Purpose:** Lists the available stocks and lets the user add new daily stock data.

**Layout/Widgets**
- `NavBar`
- `Input` search box that filters by symbol prefix
- `DataTable` of stocks: Symbol, Latest Date, Latest Close, Daily Change %, # Data Points
- Buttons: **View** (→ S8), **Add Daily Data** (→ M3), *(optional)* **Import CSV** (→ M3 in bulk mode),
  *(optional)* **Fetch Latest Online**

**Features & Actions**
- Search updates the table as you type, using `LIKE 'ABC%'` (the typed text is turned into capitals first, as symbols are stored in capitals).
- `enter` on a row opens S8 for that symbol.
- **Add Daily Data** → M3. After saving, the row refreshes, and the materialized views that cache the
  statistics are refreshed in the same transaction (see 7.5).
- The table reads the **Stock** table, which holds both the historic and the added data, so new rows show up immediately.

---

### S7. Statistics Screen (`StatisticsScreen(subject_type, subject_id)`)

`subject_type ∈ {portfolio, stock_list}`. This one screen covers both "Portfolio Statistics" and the
"statistics extended to stock lists" requirement.

**Purpose:** Shows risk statistics computed **inside the database** over a user-selectable time interval.

**Layout/Widgets**
- `NavBar` titled "Statistics — *name*"
- `IntervalPicker` (nothing is computed until a range is applied)
- **Per-stock table:** Symbol, Shares, Mean Close, Std Dev, **Coefficient of Variation** (σ/μ of close),
  **Beta** (vs. market), # Observations
- **Matrix view:** a `DataTable` with symbols as both rows and columns, and a toggle between
  **Correlation** and **Covariance** of daily returns. Every cell is coloured by its correlation
  (positive = red, negative = green; bold when |r| ≥ 0.6, dim when |r| < 0.3), the diagonal included.
- Status line: "Read at *timestamp* (from materialized views)", or "(views just refreshed)"
- Buttons: **Compute**, **Refresh Cache** (refreshes the materialized views, then computes)

**Features & Actions**
- Changing the interval reads the statistics for that interval from the materialized views (7.5).
- The computation runs in a Textual **worker** (`@work(thread=True)`), so the UI stays responsive and
  shows a `LoadingIndicator`.
- With a single stock, the matrix is just `[1.0]` plus a note saying so. With zero stocks, the screen shows
  an empty state.

**Computation (statistics in SQL, final divisions in Python)**
- Daily return: close ÷ the stock's previous close − 1, cached in the `stock_daily_returns` view (7.5).
- The database computes the statistics over the cached rows of the interval with the aggregates
  `AVG`, `STDDEV_SAMP`, `VAR_SAMP`, `COVAR_SAMP` and `CORR`, grouped per stock (`CLOSE_STATS`,
  `MARKET_STATS`) or per pair of stocks (`PAIR_STATS`, a self-join on day). Python only divides
  (COV = std dev ÷ mean, Beta = Cov(r, m) ÷ Var(m)).
- **COV** = sample standard deviation of the close ÷ mean close over the interval.
- **Market return** — **Decision:** the dataset has no index series, so the "market" is the
  **equal-weighted average daily return of all stocks** in the unified data for each day. This is
  computed by a view over **Stock** (see 7.4).
- **Beta** = least-squares slope of the stock's daily return against the market's, joined on day.
- **Covariance / correlation matrix** = sample covariance and correlation of the daily returns of each
  pair of the subject's symbols, over the days both have a return.

**Validation & Rules**
- Access: a portfolio is visible only to its owner. A stock list is visible if the user is its creator, it
  is shared with the user, or it is public (see 7.2).
- Start must be before End. The interval needs at least 2 trading days of data, otherwise the screen shows
  "Not enough data".

---

### S8. Stock Detail Screen (`StockDetailScreen(symbol)`)

**Purpose:** Historical prices (table + plot) and future price predictions for one stock. It can be opened
from a portfolio holding, a stock-list item, or the stock browser.

**Layout/Widgets**
- `NavBar` titled with the symbol, plus a header line: latest close, date, and change from the previous close
- `TabbedContent` with two tabs:

**Tab "History"**
- `IntervalPicker` — From / To dates and **Apply**
- `PriceChart` of **close price vs. date** for the interval, shown only after a range is applied
- `DataTable` of daily rows: Date, Open, High, Low, Close, Volume
- Summary over the interval: min, max, % change, average volume

**Tab "Prediction"**
- "Predict the next [X] trading days" input with a **Predict** button (default 63, 1–252)
- `PriceChart` that shows recent actual closes as one series and the **predicted closes** as a second
  series in a different colour (the trend only, no band).
- `DataTable` of predicted (Date, Predicted Close) rows
- Notice: "For academic purposes only — not investment advice."

**Features & Actions**
- Every query reads the **Stock** table, so the history includes added daily data.
- The prediction runs in a worker, each time the screen is opened or refreshed.

**Prediction tool (S8 backend)**
- **Simple linear regression:** SQL fetches the last 63 closes (about 3 months); Python fits the
  least-squares line close = intercept + slope × day number and extends it over the next X **trading
  days** (weekends skipped).
- Predicted dates are generated in Python, skipping weekends.

**Validation & Rules**
- The custom interval must be valid (start < end). An empty interval shows "No data in this range".

---

### S9. Stock Lists Screen (`StockListsScreen`)

**Purpose:** Shows **every stock list accessible to the user**, each tagged with its visibility category,
and lets the user create and delete their own lists.

**Layout/Widgets**
- `NavBar`
- Filter row: `Select` **Show:** All / Mine / Shared with me / Public, and a search box over list names
- `DataTable`: Name, Creator, `VisibilityBadge` (PRIVATE / SHARED / PUBLIC), # Stocks, Market Value, # Reviews (visible to me)
- Buttons: **Open**, **New List**, **Delete** (enabled only for lists I created)

**Visibility tag rules (as seen by the viewing user)**
| Situation | Tag |
|---|---|
| I created it, not shared, not public | `PRIVATE` |
| I created it and shared it with ≥ 1 friend (not public) | `SHARED` |
| A friend created it and shared it with me (not public) | `SHARED` |
| Public (created by anyone, including me) | `PUBLIC` |

**Features & Actions**
- **Open** / `enter` → S10.
- **New List** → M1 (name prompt). The new list starts as private and empty, and S10 opens for it.
- **Delete** → M9 confirm ("This also deletes N reviews and all shares"). Deletion cascades to items,
  shares (P.2 rows) and **all reviews** (`ON DELETE CASCADE` on `Review.holding_id`).

**Validation & Rules**
- A user starts with 0 stock lists.
- List names are non-empty, at most 50 characters, and unique per creator. Different users may create
  lists with identical contents.

---

### S10. Stock List Detail Screen (`StockListDetailScreen(holding_id)`)

**Purpose:** View a stock list's contents. Its creator can also edit it, manage visibility and sharing, and
reach statistics and reviews from here.

**Layout/Widgets**
- `NavBar` titled with the list name, the creator's username, and a `VisibilityBadge`
- `HoldingsTable` of items (Symbol, Shares, Last Close, Market Value), with the total market value
- **Owner-only controls:**
  - **Add Stock** (→ `AddListStockDialog`: the Buy Stock search and table, without price or cash),
    **Edit Shares** (→ M4 prefilled), **Remove Stock** (confirm)
  - **Visibility:** a `Switch` "Public". When toggled, the badge updates.
  - **Share with Friend** (→ M5), plus a panel "Shared with:" listing friends, each with **Unshare**
  - **Rename**, **Delete List**
- **Everyone with access:**
  - **Statistics** (→ S7, stock-list mode)
  - **Reviews** (→ S11)
  - **View Stock** (→ S8 for the selected item)

**Features & Actions**
- The controls a user sees depend on whether they are the creator.
- Adding a symbol that is already in the list merges into the existing item. **Decision:** we ask whether
  to replace or add to the existing share count.

**Validation & Rules**
- The screen opens only if the list is accessible to the user (7.2). Otherwise it shows "You do not have
  access to this list" and returns.
- Shares must be an integer > 0. The symbol must exist.
- Sharing is only possible with **current friends** (requirement: "share stock lists with friends").

---

### S11. Reviews Screen (`ReviewsScreen(holding_id)`)

**Purpose:** Read, write, edit and delete reviews of a stock list, following the visibility rules.

**Layout/Widgets**
- `NavBar` titled "Reviews — *list name*"
- A scrollable `ListView` of review cards, each showing: reviewer username, created/edited timestamps, and
  the review text. Each card has **Delete** when the viewer is the reviewer **or** the list creator.
- **My Review** panel:
  - If I have not reviewed: **Write Review** (→ M6)
  - If I have: my review is shown with **Edit** (→ M6 prefilled) and **Delete**

**Which reviews are shown (enforced in SQL, see 7.3)**
| List type | Viewer = creator | Viewer = other user |
|---|---|---|
| Public | All reviews | All reviews |
| Non-public (private/shared) | All reviews | **Only their own review** |

**Validation & Rules**
- One review per (user, list), enforced on **Review** with a `UNIQUE (author, holding_id)` constraint (FD `author, holding_id ⇒ review_id`).
- Review text: 1–4000 characters (`VARCHAR(4000)` and `CHECK (length(content) >= 1)`), with a live character
  counter in M6.
- A user can review only a list that is accessible to them. **Decision:** creators may also review their
  own lists, since the requirement allows any user with access.
- An edit sets `updated_date` and `updated_time`. The card then shows "(edited)".

---

### S12. Friends Screen (`FriendsScreen`)

**Purpose:** Manage friends and friend requests. All data shown belongs **only to the logged-in user**.

**Layout/Widgets** — `TabbedContent` with three tabs, plus an action bar:

- **Action bar:** `Input` username + **Send Friend Request** button
- **Tab "Friends (N)":** `DataTable` with Username and Friends Since. Row actions: **View Shared Lists**
  (→ S13), **Share a List** (→ M5 with the friend preselected), **Remove Friend** (confirm).
- **Tab "Incoming (N)":** `DataTable` with From and Sent At. Row actions: **Accept**, **Reject**.
- **Tab "Outgoing (N)":** `DataTable` with To, Sent At and Status (pending). Row action: **Cancel Request**.
  (**Decision:** cancelling is not required but is useful. A cancelled request has no cooldown.)

**Features & Actions**
- **Send Friend Request** applies the rules in 7.1 and shows a specific error when one is broken.
- **Accept** sets the U.2 row's `Status` to `accepted`. One row makes the friendship mutual, and the
  request leaves both users' pending lists.
- **Reject** sets `Status = rejected` and records when that happened. This starts the 5-minute cooldown
  for the requester.
- **Remove Friend** sets `Status = removed` and records when that happened, which starts the 5-minute
  cooldown (7.1). It also deletes the P.2 rows that share stock lists between the two users (7.2).
- **Cancel Request** deletes the user's own U.2 row while it is still `requesting`.

**Validation & Rules**
- No screen or query exposes another user's friend list or requests.

---

### S13. Friend Detail Screen (`FriendDetailScreen(friend_id)`)

**Purpose:** Shows the stock lists that a friend has shared with me, so I can open and review them.

**Layout/Widgets**
- `NavBar` titled with the friend's username
- `DataTable` of lists the friend created that are shared with me or public: Name, `VisibilityBadge`,
  # Stocks, "My review: ✓/—"
- Buttons: **Open** (→ S10), **Review** (→ S11)
- A secondary section "Lists I've shared with *friend*", with **Unshare**

**Validation & Rules**
- Opens only if `friend_id` is currently a friend.

---

## 6. Modal Dialogs

All modals are `ModalScreen`s. They return their result through `dismiss(result)`, and `escape` cancels.

| ID | Modal | Fields | Validation | Used by |
|---|---|---|---|---|
| M1 | `NameDialog` | Name | non-empty, ≤ 50 chars, unique per owner | S3, S9, S10 |
| M2 | `CashDialog(mode)` | Mode (Deposit / Withdraw / Transfer); Amount; Source or Destination: *External bank* or a `Select` of my other portfolios | amount > 0 with at most 2 decimals; withdraw/transfer ≤ available cash; source ≠ destination | S4 |
| M3 | `AddStockDataDialog` | Symbol (`SymbolInput`, new symbols allowed after confirmation); Date; Open; High; Low; Close; Volume. *(Optional)* bulk mode: path to a CSV file | all prices > 0; `low ≤ min(open, close)`; `high ≥ max(open, close)`; volume integer ≥ 0; date not in the future and not a weekend; if the (symbol, date) already exists → offer **Overwrite** | S6 |
| M4 | `StockListItemDialog` | Symbol; Shares | symbol exists; shares integer > 0 | S10 |
| M5 | `ShareListDialog` | Pick one of my lists (when opened from S12) **or** pick friends (multi-select `SelectionList`, when opened from S10) | only my own lists, only current friends; already-shared pairs shown as checked | S10, S12 |
| M6 | `ReviewEditor` | `TextArea` body + live character counter "1234 / 4000" | 1–4000 chars; list accessible to me | S11, S13 |
| M7 | *(reserved)* Quick trade | Symbol, shares, Buy/Sell | same as S5 | optional, from S4/S8 |
| M9 | `ConfirmDialog(message)` | Yes / No | — | all destructive actions |

---

## 7. Business Rules

### 7.1 Friend requests

Friend requests and friendships are both stored in **U.2** `(Sender, Receiver ⇒ Status)`. A pair of users
is friends when a U.2 row between them, in either direction, has `Status = accepted`.

When **A** sends a request to **B**:

1. B must exist in **U.1**, and B ≠ A → "User not found" / "You can't befriend yourself".
2. No U.2 row between A and B (either direction) has `Status = accepted` → "You are already friends".
3. There is no U.2 row (A, B) with `Status = requesting` → "Request already sent". The U.2 key
   `(Sender, Receiver)` already prevents duplicate rows.
4. If a U.2 row (B, A) has `Status = requesting` → "*B* has already sent you a request — accept it in the
   Incoming tab." (**Decision:** we do not auto-accept.)
5. **Cooldown:** if B **rejected** A's request, or B **removed** A as a friend, less than **5 minutes** ago
   → "You can send a new request to *B* in m:ss."
   - Checked in the app from U.2's `changed_date` and `changed_time` (when the status last changed).
   - **Decision:** after a **rejection**, only the rejected user (A) waits; the row (A, B) is `rejected`.
     After a **removal**, U.2 doesn't record who removed whom, so both users wait 5 minutes (any U.2 row
     between them with `Status = removed`).
6. Otherwise the (A, B) row is inserted, or updated back to `Status = requesting` if a rejected or removed
   row already exists, because the key allows only one row per pair.

Statuses: `requesting → accepted | rejected`, then `accepted → removed`, and `rejected/removed → requesting`
once the cooldown has passed.

Example queries from SCHEMA.md:

- Incoming requests: `π Sender (σ Receiver = current_user ∧ Status = requesting (U.2))`
- Status of my request to a user: `π Status (σ Sender = current_user ∧ Receiver = required_user (U.2))`

### 7.2 Stock list access & sharing

A stock list is a **holding** (`holding_id`). Each user's relationship to a holding is the `character`
column of **P.2**:

| `character` | Meaning | Allowed actions |
|---|---|---|
| `holder` | The holding is a portfolio's stocks (`portfolio_id` set) | Owner of the portfolio only |
| `owner` | Creator of the stock list | View, edit, share/unshare, change visibility, delete, review |
| `viewer` | A friend the list is shared with | View, statistics, review |

The list's name and public flag are in **P.5** `(holding_id ⇒ name, is_public)`.

A user **can access** a list if a P.2 row gives them a character for that `holding_id`, **or**
`P.5.is_public` is true. This is the SCHEMA.md query
`visible = π character (σ holding_id = required_holdingId ∧ user = current_user (P.2))` plus the P.5 check,
implemented as one SQL function that every list query uses.

- Only the `owner` can edit, share or unshare, change visibility, or delete a list.
- Shares can only be created towards current friends (an `accepted` row in U.2).
- **Decision — unfriending:** when a friendship is removed, the P.2 rows that gave each user access to the
  other's lists are deleted. The former friend loses access unless the list is public. Their existing
  reviews stay, and the owner can still see and delete them.
- Making a list **public** (`P.5.is_public`) keeps existing shares. Making it **private** again keeps the explicit shares,
  so the list goes back to `SHARED` if any shares exist.

### 7.3 Review visibility

Reviews of holding L that viewer V can see (using **Review** `review_id ⇒ author, holding_id, content`):

```sql
SELECT r.* FROM review r
WHERE r.holding_id = :L
  AND ( (SELECT is_public FROM p5 WHERE p5.holding_id = :L)
        OR r.author = :V
        OR EXISTS (SELECT 1 FROM p2 WHERE p2.holding_id = :L
                   AND p2.username = :V AND p2.character = 'owner') );
```

- A review can be deleted by its `author` or by the list's `owner`.
- A review can be edited by its `author` only.
- Deleting a list deletes its reviews (`ON DELETE CASCADE` on `holding_id`).
- At most one review per user per list (`author, holding_id ⇒ review_id`), at most 4000 characters.

### 7.4 Unified stock data

- **Stock** `(Symbol, timestamp ⇒ open, close, high, low, volume)` holds all daily price data: the
  `stocks` table, loaded with the 5-year historic data.
- New daily data entered in M3 is inserted into the same **Stock** table. Every price, statistic and
  prediction query reads only **Stock**, so the unified view comes for free.
- **Decision:** we don't track where a row came from. Added rows are stored like any other, and an
  existing (symbol, date) can be overwritten after confirmation.
- "Latest close" for a symbol = `close` at `MAX(timestamp)` for that `Symbol` in **Stock**.
- The market return used for Beta is computed as a **view** over **Stock** (the average daily return of all
  symbols per day). It is not a stored table.
- SCHEMA.md also defines a transaction-history query that joins in prices:
  `transaction_history_with_stock_price = π timestamps, num_of_shares, symbol, open, close,
  nature_of_transaction (transaction_history ⋈ Stock)`. S5 uses it.

### 7.5 Statistics caching

- The daily returns the statistics need are cached in the database, in two **materialized views**
  (query results stored in the database; SCHEMA.md lists them). There is no other cache: the app keeps nothing in memory.
  - `stock_daily_returns`: every stock's daily return.
  - `market_daily_returns`: the market's daily return (average of all stocks), for Beta.
- Because the users pick any interval, the views can't store one row per interval. Each request adds up
  the cached rows of its interval in SQL (counts and sums per stock, and per pair of stocks for the
  matrix), and Python turns the totals into mean, standard deviation, COV, Beta, covariance and
  correlation. Nothing is recomputed from **Stock**.
- The covariance/correlation matrix needs every pair of stocks (about 500 × 500 × 1,250 days), too many
  to store, so it is added up from the cached returns in `stock_daily_returns` for the subject's stocks.
- The views cache prices only. Shares are read from **P.3** at request time, so trading or editing a list
  needs no refresh.
- **Refreshing:** adding daily stock data refreshes the two views, in order, in the same transaction as
  the insert, so they never lag behind **Stock**. S7's **Refresh Cache** button refreshes them on demand.
- Results match computing directly from **Stock** (checked by `test-connection.py`).

### 7.6 Portfolio cash and value

- **P.1** `(portfolio_id, username ⇒ name, cash)` is the portfolio relation. Its stocks are in **P.3**,
  under the `holding_id` that P.2 links to the portfolio with `character = holder`.
- Market value is not stored. S3/S4 compute it as cash + shares × latest close.
- Cash must never go negative (`CHECK (cash >= 0)`).
- Every trade and cash movement is a **P.4** row with an `amount`. For buys and sells, the price per share
  is `amount / number of shares`. For deposits and withdrawals, `stock symbol` and `number of shares` are
  empty.
- A transfer between portfolios writes two `transfer` rows in one DB transaction: a negative `amount` on the
  source and a positive one on the destination. Both portfolios must belong to the current user.

---

## 8. Data Model (from SCHEMA.md)

This section mirrors `SCHEMA.md`. That file is the source of truth: when it changes, update this section
and the rule references in Section 7.

### 8.1 Relations

| ID | Relation | Attributes | Functional dependency / key | Used by |
|---|---|---|---|---|
| U.1 | User | `Username`, `Password` (salted hash) | `Username ⇒ Password` | S1 |
| U.2 | Friend request / friendship | `Sender`, `Receiver`, `Status` (requesting / accepted / rejected / removed), `changed_date`, `changed_time` | `Sender, Receiver ⇒ Status, changed_date, changed_time` | S12, S13, 7.1 |
| — | Stock | `Symbol`, `timestamp`, `open`, `close`, `high`, `low`, `volume` | `Symbol, timestamp ⇒ open, close, high, low, volume` | S4–S8, S10, M3, 7.4 |
| P.1 | Portfolio | `username`, `portfolio_id`, `name`, `cash` | `Portfolio_id, username ⇒ name, cash` | S2, S3, S4 |
| P.2 | Holding membership / access | `username`, `portfolio_id` (empty for a stock list), `holding_id`, `character` (holder / owner / viewer) | `Username, holding_id ⇒ portfolio_id, character` | S4, S9, S10, S11, 7.2 |
| P.3 | Shares in a holding | `holding_id`, `symbol`, `number of shares` | `Holding_id, symbol ⇒ number of shares` | S4, S5, S10, `HoldingsTable` |
| P.4 | Transaction | `holding_id`, `stock symbol`, `transaction id`, `number of shares`, `made_date`, `made_time`, `nature of transaction` (buy / sell / deposit / withdraw / transfer), `amount` | `transaction_id ⇒ holding_id, stock_symbol, number of shares, made_date, made_time, nature of transaction, amount` | S5, 7.6 |
| P.5 | Holding info | `holding_id`, `name`, `is_public` | `Holding_id ⇒ name, is_public` | S9, S10, 7.2 |
| — | Review | `review ID`, `author`, `holding_ID`, `content` (≤ 4000 chars) | `review_id ⇒ author, holding_id, content`; `author, holding_id ⇒ review_id` | S11, M6, 7.3 |

**How screens map onto the schema:**

- A **portfolio** is a P.1 row.
- A **holding** (`holding_id`) is a collection of stocks. It is used both for a portfolio's holdings and
  for a **stock list**.
- P.2 links holdings to portfolios and records each party's `character`. P.3 holds the stocks of every
  holding, and P.5 gives each holding a name and public flag.
- **Reviews** attach to a `holding_id`, which means a stock list.

### 8.2 Queries defined in SCHEMA.md

| Query | Relational algebra | Screen |
|---|---|---|
| Get portfolios | `π portfolio (σ user = current_user (P.1))` | S3 |
| Stock holdings for display | `π symbol, number_of_shares (σ holding_id = required_holdingId (P.3))` | S4, S10 |
| Holding IDs I hold or own | `π holding_id (σ user = current_user ∧ character ∈ {holder, owner} (P.2))` | S9 |
| Transaction history | `π timestamps, num_of_shares, symbol, nature_of_transaction (holding_list ⋈ P.4)` | S5 |
| Transaction history with prices | `π timestamps, num_of_shares, symbol, open, close, nature_of_transaction (transaction_history ⋈ Stock)` | S5 |
| Visibility of a holding to a user | `π character (σ holding_id = required ∧ user = current_user (P.2))` | S9, S10, 7.2 |
| Stocks bought | `π symbol (σ nature_of_transaction = buy (P.4))` | S5 |
| Incoming friend requests | `π sender (σ receiver = current_user ∧ status = requesting (U.2))` | S12 |
| Request status with a user | `π status (σ sender = current_user ∧ receiver = required_user (U.2))` | S12, 7.1 |

---

## 9. Requirements Traceability Matrix

| # | Requirement (PROJECT_REQUIREMENTS.md) | Screen(s) / Section |
|---|---|---|
| R1 | Register for an account and log in | S1 |
| R2 | A user may have one or more portfolios; access them | S1 (default portfolio), S3, S4 |
| R3 | Portfolio has a cash account | S4, 7.6 |
| R4 | Deposit and withdraw cash (from/to external bank or other portfolios) | S4, M2, 7.6 |
| R5 | Record stocks bought and sold (updates cash & holdings) | S5 |
| R6 | Portfolio holdings = symbol + number of shares (no lots, taxes, dividends, fees) | S4, S5, §8 P.3 / P.4 |
| R7 | Record new daily stock info (OHLCV) beyond historic data | S6, M3 |
| R8 | Unified view of historic + new stock data | 7.4 (**Stock**), used by S4–S8, S10 |
| R9 | Examine portfolio: total cash + holdings | S4 |
| R10 | Estimated present market value of portfolio, each holding, and cash (based on last close) | S3, S4, `HoldingsTable` |
| R11 | Portfolio statistics: COV and Beta of each stock | S7 |
| R12 | Covariance/correlation matrix of the stocks in the portfolio | S7 |
| R13 | Statistics over any interval of time | S7 (`IntervalPicker` + custom dates) |
| R14 | Statistics computed within the database | S7 "Computation (statistics in SQL, final divisions in Python)" |
| R15 | Statistics cached | S7, 7.5 |
| R16 | Click a holding → table and plot of past close price | S4 → S8 History tab |
| R17 | Selectable history intervals (week, month, quarter, year, five years) | S8 `IntervalPicker` |
| R18 | History integrates historic and new data | S8 (reads **Stock**) |
| R19 | Select a holding → plot of predicted future close for a user-selected interval | S8 Prediction tab (next X trading days) |
| R20 | Prediction tool integrated with the database | S8 "Prediction tool" (SQL fetch + linear regression in Python) |
| R21 | Manage stock lists; zero or more per user | S9, S10 |
| R22 | Stock list = (symbol, shares) pairs with a creator; duplicates across users allowed | S10, M4, §8 |
| R23 | View all accessible stock lists, tagged private / shared / public | S9 tag rules |
| R24 | Share stock list with friends | S10, S12, M5, 7.2 |
| R25 | Make stock list public (visible to all current and future users) | S10 Public switch, 7.2 |
| R26 | Creator can delete own stock lists | S9, S10 |
| R27 | Stock-list statistics (COV, Beta, matrix) for any accessible list | S7 (stock-list mode), from S10 |
| R28 | Send friend requests to any user | S12, 7.1 |
| R29 | View friends, incoming requests, outgoing pending requests | S12 tabs |
| R30 | Accept or reject incoming requests; friendship is mutual | S12, 7.1 |
| R31 | No duplicate requests | 7.1 rule 3 (U.2 key) |
| R32 | Rejected request can be re-sent after 5 minutes | 7.1 rule 5 |
| R33 | Delete friends; 5-minute limit also applies after deletion | S12, 7.1 rule 5 |
| R34 | Friend list and requests not accessible to other users | S12 rules, §3 Session |
| R35 | Write reviews (≤ 4000 chars) for accessible stock lists | S11, M6 |
| R36 | At most one review per user per list; editable by reviewer | S11, M6, `author, holding_id ⇒ review_id` |
| R37 | Non-public list reviews visible only to reviewer and creator | S11 table, 7.3 |
| R38 | Public list reviews visible to all users | S11 table, 7.3 |
| R39 | Review deletable by reviewer or list creator | S11, 7.3 |
| R40 | Deleting a stock list deletes its reviews | S9 delete, 7.3 (CASCADE) |
| R41 | Portfolios accessible by owner only | S3/S4 rules, §3 Session |
| R42 | Demo: show the SQL used for each function | §1 `queries/` layout, §3 SQL log panel (F12) |
| HLD | Every page has a Back action | §2 NavBar + `escape` |
| HLD | Home shows username + nav buttons (+ optional overview chart) | S2 |
| HLD | Stocks page lists stocks with history and an add-data button | S6 |
| HLD | Friend page: view friends' shared lists and review them | S13 → S10 / S11 |

---

## 10. Optional / Extra-Credit Ideas

These are not required. Do them after all of the above works.

- **Fetch latest data online** (S6): pull daily OHLCV from a free quote API into **Stock**.
- **Portfolio value over time** chart on S2/S4, reconstructed from **P.4** transactions and daily closes.
- **Additional predictors** (S8): exponential smoothing or ARIMA; show back-test error on the last N days.
- **Portfolio optimizer:** suggest weights for a target Beta using the S7 statistics.
- **Simple trading strategy simulator:** back-test a moving-average-crossover strategy over a portfolio
  over a past interval.
- **Copy a stock list into a portfolio** (buy all items at the latest close).
