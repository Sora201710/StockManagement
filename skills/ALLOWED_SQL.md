# Allowed SQL Features

SQL features covered in the course lectures (CSC C43, Lectures 5–7, and transactions from Lecture 9).
The app's SQL uses **only** these features plus the ones the project rules below allow (`ORDER BY`, `LIMIT`, materialized views, statistical aggregates). Anything that is
neither in the lectures nor explicitly allowed is not used; that work is done in Python instead.

## Project rules (decided for this app)

| Feature | Rule | Use instead |
|---|---|---|
| `ORDER BY` (with `ASC` / `DESC`) | Allowed | — |
| `LIMIT` | Allowed | — |
| `CREATE MATERIALIZED VIEW`, `REFRESH MATERIALIZED VIEW`, `DROP MATERIALIZED VIEW` | Allowed, for the statistics cache | — |
| `STDDEV_SAMP`, `VAR_SAMP`, `COVAR_SAMP`, `CORR` (statistical aggregates) | Allowed, for the portfolio statistics | — |
| `BETWEEN` | Not allowed | `x >= a AND x <= b` |
| `COALESCE` | Not allowed | Handle `NULL` in Python (e.g. `value if value is not None else 0`) |
| `ON CONFLICT` (upsert) | Not allowed | `SELECT` to check whether the row exists, then `INSERT` or `UPDATE` |
| `OVER (...)` (window functions: `LAG`, `ROW_NUMBER`, running `SUM`, …) | Not allowed | Correlated subquery (e.g. `MAX(timestamp) ... WHERE timestamp < t` for the previous row), or compute in Python |
| `RETURNING` | Not allowed | Choose the new id first: `SELECT MAX(id)` + 1 |
| `ILIKE` | Not allowed | `LIKE`; make the case match in Python first (symbols are stored in capitals) |
| `SELECT ... FOR UPDATE` | Not allowed | Transactions (Lecture 9): `UPDATE`/`DELETE` lock their rows automatically; `CHECK` constraints and the number of rows changed catch a conflicting action |
| Anything else not in the lectures | Not allowed | Python |

Things the lectures don't cover, and what the app does instead:

| Not in the lectures | Done instead |
|---|---|
| `SERIAL` / sequences, `currval` | `INT` ids: the largest id in the table + 1 |
| `NUMERIC(p, s)`, `ROUND`, casts (`::`, `CAST`) | Money in whole cents (`INT`), converted and rounded in Python; `* 1.0` for a decimal division (L5 p.28) |
| `TIMESTAMP`, `now()`, `LOCALTIMESTAMP`, `INTERVAL` | A `DATE` and a `TIME` column, written by Python; time differences (the friend-request cooldown) in Python |
| `lower()` / `upper()`, case-insensitive indexes | Usernames are case-sensitive; other names are compared ignoring case in Python |
| `CASE`, `GREATEST`, `IS DISTINCT FROM` | Python |
| `IS NULL` / `IS NOT NULL` | Not used: the app keeps those column rules itself, and `NULL`s are handled in Python |
| `WITH` (CTEs), `INSERT ... DEFAULT VALUES` | Subqueries in `FROM`; the id chosen first and inserted like any column |

- When something needs complicated operations (regression, running balances, labels), fetch the data with
  simple SQL and do the rest in Python.
- Break any overly complicated statement into several simple ones, combined in Python.
- Exception: the course requires the portfolio statistics (COV, Beta, covariance/correlation matrix) to be
  computed *in the database*. There, SQL uses PostgreSQL's statistical aggregates (`STDDEV_SAMP`,
  `VAR_SAMP`, `COVAR_SAMP`, `CORR`) with `GROUP BY`, and Python only does the final divisions.

Each source is written as `L<lecture> p.<page>`. Page = PDF page number, which is the same as the slide number. Some features show up in both Lecture 5 and Lecture 6, so both places are listed.

---

## 1. Data Query Language (DQL)

### Basic query structure
| Feature | Syntax / Example | Source |
|---|---|---|
| SELECT-FROM-WHERE | `SELECT cols FROM rel WHERE cond` | L5 p.22, p.23 |
| `SELECT *` (all attributes) | `SELECT * FROM Movies WHERE ...` | L5 p.25 |
| Projection (list columns) | `SELECT title, length FROM ...` | L5 p.26 |
| Column renaming with `AS` | `SELECT title AS name, length AS duration` | L5 p.27 |
| Expressions in SELECT | `SELECT length / 60.0 AS duration` | L5 p.28 |
| Constants in SELECT | `SELECT ..., 'hours' AS unit` | L5 p.29 |

### WHERE conditions
| Feature | Syntax / Example | Source |
|---|---|---|
| Comparison operators | `=`, `<>`, `<`, `>`, `<=`, `>=` | L5 p.23, p.30, p.44 |
| Logical operators | `AND`, `OR`, `NOT`, parentheses | L5 p.30 |
| Escaping a quote in a string | `'Wayne''s World'` | L5 p.30 |
| `LIKE` / `NOT LIKE` patterns | `%` = any string, `_` = one character | L5 p.31; L7 p.15 |
| `NULL` values and 3-valued logic (`UNKNOWN`) | Rows are returned only when WHERE is TRUE | L5 p.32–34 |

### Multi-relation queries and joins
| Feature | Syntax / Example | Source |
|---|---|---|
| Several relations in FROM (cartesian product) | `FROM Movies, MovieExec WHERE producer_cno = certno` | L5 p.35–37 |
| `Relation.attribute` to disambiguate | `Star1.name` | L5 p.35, p.38 |
| Tuple variables (table aliases) / self-join | `FROM MovieStars Star1, MovieStars Star2` | L5 p.38 |
| `NATURAL JOIN` | `R NATURAL JOIN S` | L5 p.47; L6 p.10 |
| `JOIN ... ON` | `R JOIN S ON R.B = S.B` | L5 p.47, p.48; L6 p.10, p.11 |
| `CROSS JOIN` | `R CROSS JOIN S` | L5 p.47; L6 p.10 |
| `OUTER JOIN` (with `LEFT` / `RIGHT` / `FULL`, optional `NATURAL`, optional `ON`) | `R LEFT OUTER JOIN S ON ...` | L5 p.47; L6 p.10 |

### Set operations
| Feature | Syntax / Example | Source |
|---|---|---|
| `INTERSECT` | `(SELECT ...) INTERSECT (SELECT ...)` | L5 p.39 |
| `EXCEPT` (difference) | `(SELECT ...) EXCEPT (SELECT ...)` | L5 p.40 |
| `UNION` | `(SELECT ...) UNION (SELECT ...)` | L5 p.41 |
| `UNION ALL` / `INTERSECT ALL` / `EXCEPT ALL` (bag semantics) | `(SELECT ...) UNION ALL (SELECT ...)` | L5 p.49, p.50; L6 p.12, p.13 |
| `DISTINCT` (set semantics) | `SELECT DISTINCT name FROM ...` | L5 p.49, p.50; L6 p.12, p.13 |

### Subqueries
| Feature | Syntax / Example | Source |
|---|---|---|
| Scalar subquery in WHERE | `WHERE length = (SELECT length FROM ...)` | L5 p.42 |
| `IN` / `NOT IN` | `WHERE name IN (SELECT ...)` | L5 p.43; L6 p.6 |
| `EXISTS` / `NOT EXISTS` | `WHERE NOT EXISTS (SELECT * ...)` | L5 p.44; L6 p.7 |
| Correlated subqueries | Inner query uses outer query's tuple variables | L5 p.44; L6 p.7 |
| `ANY` / `ALL` quantifiers | `WHERE length >= ALL (SELECT length FROM Movies)` | L5 p.45; L6 p.8 |
| Subquery in FROM (derived table with alias) | `FROM MovieExec, (SELECT ...) Prod` | L5 p.46; L6 p.9 |

### Aggregation and grouping
| Feature | Syntax / Example | Source |
|---|---|---|
| `SUM`, `AVG`, `MIN`, `MAX`, `COUNT` | `SELECT AVG(length) FROM Movies` | L5 p.10, p.51; L6 p.14 |
| `COUNT(*)` | Counts rows | L5 p.51; L6 p.14 |
| `DISTINCT` inside an aggregate | `COUNT(DISTINCT length)` | L5 p.52; L6 p.15 |
| `GROUP BY` | `SELECT year, AVG(length) FROM Movies GROUP BY year` | L5 p.53, p.54; L6 p.16, p.17 |
| SELECT rule with aggregates | Every non-aggregated SELECT column must be in GROUP BY | L5 p.55; L6 p.18 |
| `HAVING` | `GROUP BY name HAVING MIN(year) < 1930` | L5 p.56, p.57; L6 p.19, p.20 |
| `GROUP BY CUBE(...)` (OLAP) | `GROUP BY CUBE(item_name, color, size)` | L7 p.54–56 |

### Sorting and limiting
| Feature | Syntax / Example | Source |
|---|---|---|
| Sorting (relational algebra τ operator) | Covered as an algebra operator only | L5 p.8 |
| `ORDER BY ... ASC / DESC` | `ORDER BY timestamp DESC` | Allowed by the project rules (`ASC` / `DESC` also on L7 p.38, as index options) |
| `LIMIT` | `LIMIT 252` | Allowed by the project rules |

---

## 2. Data Manipulation Language (DML)

| Feature | Syntax / Example | Source |
|---|---|---|
| `INSERT INTO ... VALUES` | `INSERT INTO R VALUES (...)` | L6 p.22 |
| `INSERT` with column list | `INSERT INTO StarsIn(movie_title, star_name, movie_year) VALUES (...)` | L6 p.22, p.33 |
| `INSERT INTO ... <subquery>` | `INSERT INTO Studios(name) SELECT DISTINCT ...` | L6 p.23 |
| `DELETE FROM ... WHERE` | `DELETE FROM StarsIn WHERE ...` | L6 p.24 |
| `DELETE FROM` (delete all rows) | `DELETE FROM StarsIn` | L6 p.24 |
| `UPDATE ... SET ... WHERE` | `UPDATE MovieExec SET name = ... WHERE ...` | L6 p.25 |
| String concatenation `\|\|` | `'Pres. ' \|\| name` | L6 p.25 |

---

## 3. Data Definition Language (DDL)

### Tables
| Feature | Syntax / Example | Source |
|---|---|---|
| `CREATE TABLE` | `CREATE TABLE Studios (name CHAR(20), ...)` | L6 p.26 |
| `DROP TABLE` (and `DROP X name` in general) | `DROP TABLE Studios` | L6 p.26 |
| `ALTER TABLE ... ADD` | `ALTER TABLE MovieStars ADD phone CHAR(16) DEFAULT 'unlisted'` | L6 p.34 |
| `ALTER TABLE ... DROP` | `ALTER TABLE MovieStars DROP birthdate` | L6 p.34 |

### Data types
| Feature | Source |
|---|---|
| `INT` / `INTEGER` | L6 p.27 |
| `BOOLEAN` | L6 p.27 |
| `REAL` / `FLOAT` | L6 p.27 |
| `CHAR(n)` | L6 p.27 |
| `VARCHAR(n)` | L6 p.27 |
| `DATE` / `TIME` | L6 p.27 |

### Keys and column properties
| Feature | Syntax / Example | Source |
|---|---|---|
| `PRIMARY KEY` (on a column, or as a separate element) | `name CHAR(30) PRIMARY KEY` / `PRIMARY KEY(name)` | L6 p.28–30, p.32 |
| `UNIQUE` (on a column, or on several columns) | `address VARCHAR(20) UNIQUE` / `UNIQUE(address, pres_cno)` | L6 p.28, p.31 |
| `NOT NULL` | `pres_cno REAL NOT NULL` | L6 p.32 |
| `DEFAULT` | `addr CHAR(50) DEFAULT '123 Sesame St'` | L6 p.32 |

### Constraints
| Feature | Syntax / Example | Source |
|---|---|---|
| Foreign key on a column (`REFERENCES`) | `pres_cno REAL REFERENCES MovieExec(certno)` | L7 p.8 |
| Foreign key as a separate element | `FOREIGN KEY (pres_cno) REFERENCES MovieExec(certno)` | L7 p.9 |
| `ON DELETE` / `ON UPDATE` with `CASCADE` / `SET NULL` (default: reject) | `ON DELETE SET NULL ON UPDATE CASCADE` | L7 p.10, p.11 |
| Attribute-based `CHECK` | `pres_cno REAL CHECK (pres_cno >= 100000)` | L7 p.12, p.13 |
| Tuple-based `CHECK` | `CHECK (gender = 'F' OR name NOT LIKE 'Ms. %')` | L7 p.14, p.15 |
| `CREATE ASSERTION` | `CREATE ASSERTION RichPres CHECK (NOT EXISTS (...))` | L7 p.16, p.17 |

### Triggers, views, indexes
| Feature | Syntax / Example | Source |
|---|---|---|
| `CREATE TRIGGER` (`AFTER UPDATE OF ... ON`, `REFERENCING OLD ROW AS / NEW ROW AS`, `FOR EACH ROW`, `WHEN`) | See the `NetWorthTrigger` example | L7 p.18, p.19 |
| `CREATE VIEW ... AS <query>` | `CREATE VIEW ParamountMovies AS SELECT ...` | L7 p.20, p.21 |
| Querying a view like a table | `SELECT title FROM ParamountMovies WHERE ...` | L7 p.21–26 |
| `CREATE [UNIQUE] INDEX ... ON tbl (cols)` | `CREATE INDEX part_of_title ON Movies (title(10))` | L7 p.38 |
| Index column prefix length, `ASC` / `DESC`, `USING BTREE \| HASH` | `CREATE UNIQUE INDEX id_index ON MovieExec (cno) USING BTREE` | L7 p.38 |

---

## 4. Transactions (Lecture 9)

The app runs each action that changes several rows as one transaction (`with conn.transaction():` in
psycopg sends `BEGIN`, then `COMMIT`, or `ROLLBACK` on an error).

| Feature | Syntax / Example | Source |
|---|---|---|
| Transaction: a sequence of reads and writes that either commits or aborts | `BEGIN A=A+100, B=B-100 END` | L9 p.9, p.17 |
| ACID: atomicity, consistency, isolation, durability | All actions happen, or none happen | L9 p.12–16 |
| Transactions that violate integrity constraints are aborted | A `CHECK` violation undoes the whole transaction | L9 p.14 |
| Serializable schedules; anomalies (dirty reads, unrepeatable reads, dirty writes) | | L9 p.19, p.20 |
| Locking (2PL, Strict 2PL): S lock to read, X lock to write, obtained automatically, released at the end | `UPDATE` locks the rows it changes until `COMMIT` | L9 p.21, p.22 |
| PostgreSQL isolation levels: Serializable, Repeatable read, Read committed (the default) | | L9 p.28–30 |
| Deadlocks: prevention and detection | Lock rows in a fixed order (the app updates two portfolios in id order) | L9 p.31–35 |

---

## 5. Data Control Language (DCL)

| Feature | Syntax / Example | Source |
|---|---|---|
| `GRANT` | `GRANT SELECT ON Movies TO user1` | L6 p.35 |
| `REVOKE` | `REVOKE INSERT ON Movies FROM user2` | L6 p.35 |

---

## Notes
- SQL keywords are not case-sensitive. Only text inside quoted strings is case-sensitive. (L5 p.30)
- By default, SELECT-FROM-WHERE returns a bag (duplicates kept). UNION, INTERSECT and EXCEPT return a set (duplicates removed). (L5 p.49; L6 p.12)
- Features that are **not** in the lectures (for example `CASE`, `WITH`, window functions, `ROLLUP`, `BETWEEN`, `ILIKE`, `FOR UPDATE`) are not used. The only exceptions are the ones the project rules allow: `ORDER BY`, `LIMIT` and materialized views.
