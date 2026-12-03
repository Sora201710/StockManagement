"""S6 — Stock browser: search all stocks, open one (S8), and add new daily data."""

from datetime import timedelta

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Footer, Input, Static

import query
from components import AddStockDataDialog, AppScreen, ConfirmDialog, NavBar, fmt_money, right
from screens.stock_detail import StockDetailScreen

SEARCH_DELAY = 0.25  # seconds to wait after typing before querying


def _next_weekday(day):
    day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


class StockBrowserScreen(AppScreen):
    DEFAULT_CSS = """
    #stocks-search-row { height: auto; margin: 1 2 0 2; }
    #stocks-search { width: 40; }
    #stocks-count { width: 1fr; height: 3; content-align: right middle; color: $text-muted; }
    #stocks-table { height: 1fr; margin: 1 2 0 2; }
    #stocks-actions { height: auto; margin: 1 2; }
    #stocks-actions Button { margin-right: 1; }
    """

    def __init__(self):
        super().__init__()
        self.rows = {}  # symbol -> row from query.search_stocks
        self._search_timer = None

    def compose(self) -> ComposeResult:
        yield NavBar("Stocks")
        with Horizontal(id="stocks-search-row"):
            yield Input(placeholder="Search by symbol, e.g. AA", id="stocks-search")
            yield Static("", id="stocks-count")
        yield DataTable(id="stocks-table", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="stocks-actions"):
            yield Button("View", id="view", variant="primary")
            yield Button("Add Daily Data", id="add", variant="success")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns(
            "Symbol", "Latest Date", "Latest Close", "Daily Change", "# Data Points"
        )
        self.query_one("#stocks-search", Input).focus()

    # -- loading / searching ------------------------------------------------

    def load_data(self) -> None:
        self._search(self.query_one("#stocks-search", Input).value.strip())

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "stocks-search":
            return
        if self._search_timer is not None:
            self._search_timer.stop()
        self._search_timer = self.set_timer(SEARCH_DELAY, self.load_data)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "stocks-search":
            self.query_one(DataTable).focus()

    def _search(self, prefix) -> None:
        self.query_one(DataTable).loading = True
        self._search_worker(prefix)

    @work(thread=True, exclusive=True)
    def _search_worker(self, prefix) -> None:
        try:
            rows = query.search_stocks(prefix)
        except query.DBError as e:
            self.app.call_from_thread(self._search_failed, str(e))
            return
        self.app.call_from_thread(self._show_rows, rows, prefix)

    def _search_failed(self, message) -> None:
        self.query_one(DataTable).loading = False
        self.notify(message, title="Database error", severity="error", timeout=8)

    def _show_rows(self, rows, prefix) -> None:
        table = self.query_one(DataTable)
        table.loading = False
        selected = self.selected_symbol()
        table.clear()
        self.rows = {r["symbol"]: r for r in rows}
        for r in rows:
            prev = r["prev_close"]
            if prev:
                pct = (r["latest_close"] - prev) / prev * 100
                change = Text(f"{pct:+.2f}%", style="green" if pct >= 0 else "red", justify="right")
            else:
                change = right("—")
            table.add_row(
                r["symbol"],
                str(r["latest_date"]),
                right(fmt_money(r["latest_close"])),
                change,
                right(f"{r['data_points']:,}"),
                key=r["symbol"],
            )
        if selected in self.rows:
            table.move_cursor(row=table.get_row_index(selected))
        what = f'matching "{prefix.upper()}"' if prefix else "in the database"
        self.query_one("#stocks-count", Static).update(f"{len(rows)} stocks {what}")

    def selected_symbol(self):
        table = self.query_one(DataTable)
        if table.row_count == 0:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    # -- actions --------------------------------------------------------------

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.app.push_screen(StockDetailScreen(event.row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "view":
            symbol = self.selected_symbol()
            if symbol is None:
                self.notify("No stock selected", severity="warning")
            else:
                self.app.push_screen(StockDetailScreen(symbol))
        elif event.button.id == "add":
            self._open_add_dialog()

    def _open_add_dialog(self) -> None:
        symbols = self.safe(query.get_stock_symbols)
        if symbols is None:
            return
        symbol = self.selected_symbol()
        day = _next_weekday(self.rows[symbol]["latest_date"]) if symbol else None
        self.app.push_screen(AddStockDataDialog(symbols, symbol or "", day), self._confirm_new_symbol)

    # Saving takes up to three steps: confirm a new symbol, confirm overwriting, then insert.

    def _confirm_new_symbol(self, data) -> None:
        if data is None:
            return
        if data["is_new"]:
            self.app.push_screen(
                ConfirmDialog(f"{data['symbol']} is not in the database yet. Add it as a new stock?"),
                lambda ok: ok and self._confirm_overwrite(data),
            )
        else:
            self._confirm_overwrite(data)

    def _confirm_overwrite(self, data) -> None:
        exists = self.safe(query.stock_day_exists, data["symbol"], data["day"])
        if exists is None:
            return
        if exists:
            self.app.push_screen(
                ConfirmDialog(f"{data['symbol']} already has data for {data['day']}. Replace it?"),
                lambda ok: ok and self._save(data, overwrite=True),
            )
        else:
            self._save(data, overwrite=False)

    def _save(self, data, overwrite) -> None:
        try:
            saved = self.safe(
                query.add_stock_data,
                data["symbol"], data["day"], data["open"], data["high"], data["low"],
                data["close"], data["volume"], overwrite,
            )
        except ValueError as e:
            self.notify(str(e), severity="error")
            return
        if not saved:
            return
        verb = "Replaced" if overwrite else "Added"
        self.notify(f"{verb} {data['symbol']} data for {data['day']}")
        self.load_data()
