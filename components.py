"""Reusable UI pieces shared by the screens: base screen, nav bar, tables and dialogs."""

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.suggester import SuggestFromList
from textual.validation import Function
from textual.widgets import Button, DataTable, Input, Label, Select, SelectionList, Static, TextArea
from textual_plotext import PlotextPlot

from query import MAX_REVIEW, DBError


def fmt_money(value):
    """$1,234.56, or an em dash when the value is missing (some stock rows have no open price)."""
    if value is None:
        return "—"
    return f"-${-value:,.2f}" if value < 0 else f"${value:,.2f}"


def right(text):
    """Right-aligned table cell (for numbers)."""
    return Text(str(text), justify="right")


VISIBILITY_STYLES = {"PRIVATE": "bold white on grey30", "SHARED": "bold black on yellow",
                     "PUBLIC": "bold white on green"}


def visibility_badge(visibility):
    """PRIVATE / SHARED / PUBLIC tag for a stock list."""
    return Text(f" {visibility} ", style=VISIBILITY_STYLES.get(visibility, ""))


# ---------------------------------------------------------------------------
# Base screen + navigation bar
# ---------------------------------------------------------------------------

class NavBar(Horizontal):
    """Top bar: Back button, screen title, logged-in username."""

    DEFAULT_CSS = """
    NavBar {
        height: 3;
        dock: top;
        background: $panel;
        padding: 0 1;
    }
    NavBar #nav-back { min-width: 10; }
    NavBar #nav-title {
        width: 1fr;
        content-align: center middle;
        height: 3;
        text-style: bold;
    }
    NavBar #nav-user {
        width: auto;
        height: 3;
        content-align: right middle;
        color: $text-muted;
    }
    """

    def __init__(self, title, show_back=True):
        super().__init__()
        self.title_text = title
        self.show_back = show_back

    def compose(self) -> ComposeResult:
        if self.show_back:
            yield Button("← Back", id="nav-back")
        user = self.app.user
        yield Static(self.title_text, id="nav-title")
        yield Static(f"👤 {user['username']}" if user else "", id="nav-user")

    def set_title(self, title):
        self.query_one("#nav-title", Static).update(title)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "nav-back":
            event.stop()
            self.screen.action_back()


class AppScreen(Screen):
    """Base class for every screen after login: shared key bindings and refresh-on-return."""

    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("h", "home", "Home"),
        Binding("r", "refresh_data", "Refresh"),
        Binding("ctrl+l", "logout", "Log out"),
    ]

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_home(self) -> None:
        self.app.go_home()

    def action_logout(self) -> None:
        self.app.logout()

    def action_refresh_data(self) -> None:
        self.safe(self.load_data)

    def load_data(self) -> None:
        """Override: (re)load everything the screen shows from query.py."""

    def on_screen_resume(self) -> None:
        # Runs when the screen is first shown and every time we come back to it,
        # so data changed on a child screen or dialog is always up to date.
        if self.app.user is None:  # passing through this screen while logging out
            return
        self.safe(self.load_data)

    def safe(self, func, *args):
        """Call func(*args); if the database fails, show the error instead of crashing."""
        try:
            return func(*args)
        except DBError as e:
            self.notify(str(e), title="Database error", severity="error", timeout=8)
            return None


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

class HoldingsTable(DataTable):
    """Symbol, shares and present market value of each holding. Row key = symbol."""

    def on_mount(self) -> None:
        self.cursor_type = "row"
        self.zebra_stripes = True
        self.add_columns("Symbol", "Shares", "Last Close", "Close Date", "Market Value", "% of Total")

    def load(self, holdings) -> None:
        self.clear()
        total = sum((h["market_value"] for h in holdings), Decimal("0"))
        for h in holdings:
            pct = (h["market_value"] / total * 100) if total else Decimal("0")
            self.add_row(
                h["symbol"],
                right(h["shares"]),
                right(fmt_money(h["last_close"])),
                str(h["close_date"]),
                right(fmt_money(h["market_value"])),
                right(f"{pct:.1f}%"),
                key=h["symbol"],
            )

    def selected_symbol(self):
        if self.row_count == 0:
            return None
        return self.coordinate_to_cell_key(self.cursor_coordinate).row_key.value


def parse_money(raw):
    """Decimal > 0 with at most 2 decimals, or raise ValueError with a user-facing message."""
    try:
        value = Decimal(raw.strip().replace(",", "").lstrip("$"))
    except InvalidOperation:
        raise ValueError("Enter a valid amount, e.g. 250.00") from None
    if value <= 0:
        raise ValueError("Amount must be greater than 0")
    if value.as_tuple().exponent < -2:
        raise ValueError("At most 2 decimal places")
    return value


# ---------------------------------------------------------------------------
# Inputs and pickers
# ---------------------------------------------------------------------------

class SymbolInput(Input):
    """Stock symbol input with autocomplete over the known symbols. Rejects unknown symbols."""

    def __init__(self, symbols, **kwargs):
        self.symbols = {s.upper() for s in symbols}
        super().__init__(
            placeholder="Symbol, e.g. AAPL",
            suggester=SuggestFromList(sorted(self.symbols), case_sensitive=False),
            validators=[Function(lambda v: v.strip().upper() in self.symbols, "Unknown symbol")],
            **kwargs,
        )

    @property
    def symbol(self):
        """The entered symbol in upper case, or None if it is not a known symbol."""
        value = self.value.strip().upper()
        return value if value in self.symbols else None


PICKER_CSS = """
{name} {
    height: auto;
    margin: 1 2 0 2;
}
{name} Button {
    min-width: 6;
    margin-right: 1;
}
{name} Input { width: 16; margin-right: 1; }
{name} .picker-label { width: auto; height: 3; content-align: left middle; margin-right: 1; }
"""


class IntervalPicker(Horizontal):
    """Preset buttons 1W / 1M / 3M / 1Y / 5Y / All plus custom Start / End dates.

    Posts IntervalPicker.Changed(start, end) when a preset is chosen or a custom range is applied.
    Presets count back from `latest` (the newest date in the data); "All" starts at `earliest`.
    """

    DEFAULT_CSS = PICKER_CSS.replace("{name}", "IntervalPicker")
    PRESETS = {"1W": 7, "1M": 30, "3M": 91, "1Y": 365, "5Y": 1826, "All": None}

    class Changed(Message):
        def __init__(self, start, end):
            super().__init__()
            self.start = start
            self.end = end

    def __init__(self, latest, earliest, default="1Y", **kwargs):
        super().__init__(**kwargs)
        self.latest = latest
        self.earliest = earliest
        self.default = default

    def compose(self) -> ComposeResult:
        for label in self.PRESETS:
            yield Button(label, name=label, classes="preset")
        yield Static("From", classes="picker-label")
        yield Input(placeholder="YYYY-MM-DD", id="interval-start")
        yield Static("to", classes="picker-label")
        yield Input(placeholder="YYYY-MM-DD", id="interval-end")
        yield Button("Apply", id="interval-apply", variant="primary")

    def on_mount(self) -> None:
        self.select_preset(self.default)

    def select_preset(self, label) -> None:
        days = self.PRESETS[label]
        start = self.earliest if days is None else max(self.earliest, self.latest - timedelta(days=days))
        for b in self.query(".preset").results(Button):
            b.variant = "primary" if b.name == label else "default"
        self._emit(start, self.latest)

    def _emit(self, start, end) -> None:
        self.query_one("#interval-start", Input).value = start.isoformat()
        self.query_one("#interval-end", Input).value = end.isoformat()
        self.post_message(self.Changed(start, end))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._apply_custom()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()  # keep picker buttons away from the screen's own button handler
        if event.button.id == "interval-apply":
            self._apply_custom()
        else:
            self.select_preset(event.button.name)

    def _apply_custom(self) -> None:
        try:
            start = date.fromisoformat(self.query_one("#interval-start", Input).value.strip())
            end = date.fromisoformat(self.query_one("#interval-end", Input).value.strip())
        except ValueError:
            self.app.notify("Dates must look like 2017-02-07", severity="error")
            return
        if start >= end:
            self.app.notify("Start date must be before end date", severity="error")
            return
        for b in self.query(".preset").results(Button):
            b.variant = "default"
        self._emit(start, end)


class HorizonPicker(Horizontal):
    """How far ahead to predict: presets 1W / 1M / 3M / 6M / 1Y or a custom number of trading days.

    Posts HorizonPicker.Changed(trading_days).
    """

    DEFAULT_CSS = PICKER_CSS.replace("{name}", "HorizonPicker")
    PRESETS = {"1W": 5, "1M": 21, "3M": 63, "6M": 126, "1Y": 252}
    MAX_DAYS = 1260

    class Changed(Message):
        def __init__(self, trading_days):
            super().__init__()
            self.trading_days = trading_days

    def __init__(self, default="1M", **kwargs):
        super().__init__(**kwargs)
        self.default = default

    def compose(self) -> ComposeResult:
        yield Static("Predict", classes="picker-label")
        for label in self.PRESETS:
            yield Button(label, name=label, classes="preset")
        yield Input(placeholder="trading days", type="integer", id="horizon-days")
        yield Button("Apply", id="horizon-apply", variant="primary")

    def on_mount(self) -> None:
        self.select_preset(self.default)

    def select_preset(self, label) -> None:
        for b in self.query(".preset").results(Button):
            b.variant = "primary" if b.name == label else "default"
        self._emit(self.PRESETS[label])

    def _emit(self, days) -> None:
        self.query_one("#horizon-days", Input).value = str(days)
        self.post_message(self.Changed(days))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._apply_custom()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "horizon-apply":
            self._apply_custom()
        else:
            self.select_preset(event.button.name)

    def _apply_custom(self) -> None:
        raw = self.query_one("#horizon-days", Input).value.strip()
        if not raw.isdigit() or not 1 <= int(raw) <= self.MAX_DAYS:
            self.app.notify(f"Enter between 1 and {self.MAX_DAYS} trading days", severity="error")
            return
        for b in self.query(".preset").results(Button):
            b.variant = "default"
        self._emit(int(raw))


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

class PriceChart(PlotextPlot):
    """Line chart of prices over dates. Each series: (label, dates, values, color)."""

    def on_mount(self) -> None:
        self.plt.date_form("Y-m-d")

    def show(self, series, title="", empty_message="No data in this range") -> None:
        plt = self.plt
        plt.clear_data()
        plt.title(title)
        if not any(dates for _, dates, _, _ in series):
            plt.title(empty_message)
        for label, dates, values, color in series:
            if dates:
                plt.plot(
                    [d.isoformat() for d in dates], [float(v) for v in values],
                    label=label, color=color, marker="braille",
                )
        self.refresh()


# ---------------------------------------------------------------------------
# Dialogs
# ---------------------------------------------------------------------------

class Dialog(ModalScreen):
    """Base for pop-up dialogs: centred box, error line, button row, escape cancels (dismiss None)."""

    DEFAULT_CSS = """
    Dialog {
        align: center middle;
    }
    Dialog > Vertical {
        width: 60;
        height: auto;
        border: thick $primary;
        background: $surface;
        padding: 1 2;
    }
    Dialog .dialog-title {
        text-style: bold;
        width: 100%;
        margin-bottom: 1;
    }
    Dialog .dialog-error {
        color: $error;
        height: auto;
    }
    Dialog .dialog-buttons {
        height: auto;
        align: right middle;
        margin-top: 1;
    }
    Dialog .dialog-buttons Button { margin-left: 1; }
    Dialog Input, Dialog Select { margin-bottom: 1; }
    """
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def action_cancel(self) -> None:
        self.dismiss(None)


class NameDialog(Dialog):
    """Ask for a name (new/rename portfolio or list). Dismisses with the name, or None if cancelled."""

    def __init__(self, title, initial=""):
        super().__init__()
        self.title_text = title
        self.initial = initial

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.title_text, classes="dialog-title")
            yield Input(value=self.initial, placeholder="Name", id="name")
            yield Static("", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("OK", id="ok", variant="primary")

    def on_input_submitted(self) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._submit()
        else:
            self.dismiss(None)

    def _submit(self) -> None:
        name = self.query_one("#name", Input).value.strip()
        if not name:
            self.query_one(".dialog-error", Static).update("Name cannot be empty")
        elif len(name) > 50:
            self.query_one(".dialog-error", Static).update("Name must be at most 50 characters")
        else:
            self.dismiss(name)


EXTERNAL = "external"


class CashDialog(Dialog):
    """Deposit / withdraw / transfer cash.

    mode: "deposit", "withdraw" or "transfer".
    other_portfolios: list of (portfolio_id, name) the money can come from or go to.
    Dismisses with {"amount": Decimal, "other": portfolio_id or EXTERNAL}, or None if cancelled.
    """

    def __init__(self, mode, other_portfolios, available_cash):
        super().__init__()
        self.mode = mode
        self.other_portfolios = other_portfolios
        self.available_cash = available_cash

    def compose(self) -> ComposeResult:
        titles = {"deposit": "Deposit Cash", "withdraw": "Withdraw Cash", "transfer": "Transfer Cash"}
        options = [(name, pid) for pid, name in self.other_portfolios]
        if self.mode != "transfer":
            options.insert(0, ("External bank account", EXTERNAL))
        direction = "From" if self.mode == "deposit" else "To"

        with Vertical():
            yield Label(titles[self.mode], classes="dialog-title")
            yield Label(f"Available cash: {fmt_money(self.available_cash)}")
            yield Label(direction)
            if options:
                yield Select(options, allow_blank=False, id="other")
            else:
                yield Static("You have no other portfolios to transfer to.")
            yield Label("Amount")
            yield Input(placeholder="0.00", id="amount")
            yield Static("", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("OK", id="ok", variant="primary", disabled=not options)

    def on_mount(self) -> None:
        self.query_one("#amount", Input).focus()

    def on_input_submitted(self) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._submit()
        else:
            self.dismiss(None)

    def _submit(self) -> None:
        error = self.query_one(".dialog-error", Static)
        try:
            amount = parse_money(self.query_one("#amount", Input).value)
        except ValueError as e:
            error.update(str(e))
            return
        if self.mode != "deposit" and amount > self.available_cash:
            error.update(f"Insufficient cash: have {fmt_money(self.available_cash)}")
        else:
            other = self.query_one("#other", Select).value
            self.dismiss({"amount": amount, "other": other})


SYMBOL_RE = re.compile(r"^[A-Z][A-Z.]{0,4}$")
MAX_VOLUME = 2_147_483_647  # stocks.volume is an INTEGER


class AddStockDataDialog(Dialog):
    """M3: record one day of stock data (open, high, low, close, volume).

    Dismisses with {"symbol", "day", "open", "high", "low", "close", "volume", "is_new"}, or None.
    `is_new` is True when the symbol is not in `known_symbols` (the screen asks to confirm it).
    """

    DEFAULT_CSS = """
    AddStockDataDialog > Vertical { width: 64; }
    AddStockDataDialog Grid {
        grid-size: 2;
        grid-columns: 1fr 1fr;
        grid-rows: auto;
        grid-gutter: 0 2;
        height: auto;
    }
    AddStockDataDialog Grid > Vertical { height: auto; }
    AddStockDataDialog Grid Input { margin-bottom: 0; }
    """

    FIELDS = [("open", "Open"), ("high", "High"), ("low", "Low"), ("close", "Close")]

    def __init__(self, known_symbols, symbol="", day=None):
        super().__init__()
        self.known_symbols = set(known_symbols)
        self.symbol = symbol
        self.day = day

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("Add daily stock data", classes="dialog-title")
            with Grid():
                with Vertical():
                    yield Label("Symbol")
                    yield Input(
                        value=self.symbol, placeholder="e.g. AAPL", id="symbol",
                        suggester=SuggestFromList(sorted(self.known_symbols), case_sensitive=False),
                    )
                with Vertical():
                    yield Label("Date")
                    yield Input(value=self.day.isoformat() if self.day else "", placeholder="YYYY-MM-DD", id="day")
                for field, label in self.FIELDS:
                    with Vertical():
                        yield Label(label)
                        yield Input(placeholder="0.00", id=field)
                with Vertical():
                    yield Label("Volume")
                    yield Input(placeholder="shares traded", type="integer", id="volume")
            yield Static("", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save", id="ok", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#open" if self.symbol else "#symbol", Input).focus()

    def on_input_submitted(self) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._submit()
        else:
            self.dismiss(None)

    def _value(self, widget_id):
        return self.query_one(f"#{widget_id}", Input).value.strip()

    def _submit(self) -> None:
        try:
            data = self._validate()
        except ValueError as e:
            self.query_one(".dialog-error", Static).update(str(e))
            return
        self.dismiss(data)

    def _validate(self):
        symbol = self._value("symbol").upper()
        if not SYMBOL_RE.match(symbol):
            raise ValueError("Symbol: 1–5 letters (a dot is allowed, e.g. BRK.B)")
        try:
            day = date.fromisoformat(self._value("day"))
        except ValueError:
            raise ValueError("Date must look like 2018-02-08") from None
        if day > date.today():
            raise ValueError("Date can't be in the future")
        if day.weekday() >= 5:
            raise ValueError("Markets are closed on weekends")

        prices = {}
        for field, label in self.FIELDS:
            try:
                prices[field] = Decimal(self._value(field).replace(",", "").lstrip("$"))
            except InvalidOperation:
                raise ValueError(f"{label}: enter a price, e.g. 159.54") from None
            if prices[field] <= 0:
                raise ValueError(f"{label} must be greater than 0")
        if prices["low"] > min(prices["open"], prices["close"]):
            raise ValueError("Low can't be above the open or close")
        if prices["high"] < max(prices["open"], prices["close"]):
            raise ValueError("High can't be below the open or close")

        volume = self._value("volume")
        if not volume.isdigit() or int(volume) > MAX_VOLUME:
            raise ValueError("Volume must be a whole number (0 or more)")

        return {
            "symbol": symbol, "day": day, **prices, "volume": int(volume),
            "is_new": symbol not in self.known_symbols,
        }


class BuyStockDialog(Dialog):
    """Pick a stock from a searchable list and choose how many shares to buy.

    stocks: rows like query.search_stocks() returns (symbol, latest_date, latest_close, prev_close).
    The highlighted row is the selected stock. Dismisses with {"symbol", "shares", "price"}, or None.
    """

    DEFAULT_CSS = """
    BuyStockDialog > Vertical { width: 76; height: 90%; }
    BuyStockDialog .dialog-title { margin-bottom: 0; }
    BuyStockDialog #buy-search { margin: 1 0 0 0; }
    BuyStockDialog #buy-table { height: 1fr; min-height: 4; margin: 1 0 0 0; }
    BuyStockDialog #buy-selected { text-style: bold; height: auto; }
    BuyStockDialog #buy-fields { height: auto; margin-top: 1; }
    BuyStockDialog #buy-fields Vertical { height: auto; width: 1fr; margin-right: 2; }
    BuyStockDialog #buy-fields Input { margin-bottom: 0; }
    BuyStockDialog #buy-estimate { height: auto; color: $text-muted; }
    BuyStockDialog .dialog-buttons { margin-top: 0; }
    """

    def __init__(self, stocks, cash, initial_symbol=None):
        super().__init__()
        self.stocks = {r["symbol"]: r for r in stocks}
        self.cash = cash
        self.initial_symbol = initial_symbol
        self.selected = None
        self.auto_price = None  # price we filled in, to know if the user typed their own

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(f"Buy stock    [dim]Cash available: {fmt_money(self.cash)}[/dim]", classes="dialog-title")
            yield Input(placeholder="Search symbol, e.g. AAP", id="buy-search")
            yield DataTable(id="buy-table", cursor_type="row", zebra_stripes=True)
            yield Static("Select a stock above", id="buy-selected")
            with Horizontal(id="buy-fields"):
                with Vertical():
                    yield Label("Shares")
                    yield Input(placeholder="Whole number", type="integer", id="buy-shares")
                with Vertical():
                    yield Label("Price per share")
                    yield Input(placeholder="Last close", id="buy-price")
            yield Static("", id="buy-estimate")
            yield Static("", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Buy", id="ok", variant="success")

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Symbol", "Last Close", "Daily Change", "As Of")
        self._fill_table("")
        if self.initial_symbol in self.stocks:
            table = self.query_one(DataTable)
            table.move_cursor(row=table.get_row_index(self.initial_symbol))
            self.query_one("#buy-shares", Input).focus()
        else:
            self.query_one("#buy-search", Input).focus()

    def _fill_table(self, prefix) -> None:
        table = self.query_one(DataTable)
        table.clear()
        prefix = prefix.strip().upper()
        for symbol, r in self.stocks.items():
            if not symbol.startswith(prefix):
                continue
            prev = r["prev_close"]
            if prev:
                pct = (r["latest_close"] - prev) / prev * 100
                change = Text(f"{pct:+.2f}%", style="green" if pct >= 0 else "red", justify="right")
            else:
                change = right("—")
            table.add_row(symbol, right(fmt_money(r["latest_close"])), change, str(r["latest_date"]), key=symbol)
        if table.row_count == 0:
            self._select(None)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        self._select(event.row_key.value if event.row_key else None)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        self.query_one("#buy-shares", Input).focus()

    def _select(self, symbol) -> None:
        self.selected = symbol
        label = self.query_one("#buy-selected", Static)
        price_input = self.query_one("#buy-price", Input)
        if symbol is None:
            label.update("No matching stock")
        else:
            r = self.stocks[symbol]
            label.update(f"Selected: {symbol} — last close {fmt_money(r['latest_close'])} on {r['latest_date']}")
            # Use the latest close as the price unless the user typed their own.
            if price_input.value.strip() in ("", self.auto_price):
                self.auto_price = f"{r['latest_close']:.2f}"
                price_input.value = self.auto_price
        self._update_estimate()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.query_one(".dialog-error", Static).update("")
        if event.input.id == "buy-search":
            self._fill_table(event.value)
        else:
            self._update_estimate()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "buy-search":
            self.query_one(DataTable).focus()
        else:
            self._submit()

    def _values(self):
        """(symbol, shares, price) or raise ValueError with a user-facing message."""
        if self.selected is None:
            raise ValueError("Select a stock to buy")
        shares = self.query_one("#buy-shares", Input).value.strip()
        if not shares.isdigit() or int(shares) <= 0:
            raise ValueError("Shares must be a whole number greater than 0")
        try:
            price = parse_money(self.query_one("#buy-price", Input).value)
        except ValueError as e:
            raise ValueError(f"Price: {e}") from None
        return self.selected, int(shares), price

    def _update_estimate(self) -> None:
        estimate = self.query_one("#buy-estimate", Static)
        try:
            _, shares, price = self._values()
        except ValueError:
            estimate.update("")
            return
        total = shares * price
        left = self.cash - total
        colour = "red" if left < 0 else "green"
        estimate.update(f"Estimated total: {fmt_money(total)}    Cash after: [{colour}]{fmt_money(left)}[/]")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._submit()
        else:
            self.dismiss(None)

    def _submit(self) -> None:
        error = self.query_one(".dialog-error", Static)
        try:
            symbol, shares, price = self._values()
        except ValueError as e:
            error.update(str(e))
            return
        if shares * price > self.cash:
            error.update(f"Insufficient cash: need {fmt_money(shares * price)}, have {fmt_money(self.cash)}")
            return
        self.dismiss({"symbol": symbol, "shares": shares, "price": price})


class ConfirmDialog(Dialog):
    """Yes/No question. Dismisses with True or False."""

    def __init__(self, message):
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.message, classes="dialog-title")
            with Horizontal(classes="dialog-buttons"):
                yield Button("No", id="no")
                yield Button("Yes", id="yes", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_cancel(self) -> None:
        self.dismiss(False)


class StockListItemDialog(Dialog):
    """M4: symbol and shares for a stock list item.

    existing = {symbol: shares} already in the list. When the symbol is already there, the user
    chooses whether to replace its share count or add to it. Dismisses with
    {"symbol", "shares", "add"}, or None if cancelled.
    """

    MODES = [("Replace the share count", "replace"), ("Add to the share count", "add")]

    def __init__(self, symbols, existing, symbol=None, title="Add stock"):
        super().__init__()
        self.symbols = symbols
        self.existing = existing
        self.initial = symbol
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.title_text, classes="dialog-title")
            yield SymbolInput(self.symbols, value=self.initial or "", id="symbol",
                              disabled=self.initial is not None)
            yield Input(placeholder="Shares (whole number)", type="integer", id="shares",
                        value=str(self.existing.get(self.initial, "")))
            yield Static("", id="already")
            yield Select(self.MODES, value="replace", allow_blank=False, id="mode")
            yield Static("", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("OK", id="ok", variant="primary")

    def on_mount(self) -> None:
        self._update_mode()
        self.query_one("#shares" if self.initial else "#symbol", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "symbol":
            self._update_mode()

    def _update_mode(self) -> None:
        symbol = self.query_one("#symbol", SymbolInput).symbol
        held = self.existing.get(symbol)
        adding_new = self.initial is None and held is not None  # editing an item just replaces
        self.query_one("#already", Static).update(
            f"{symbol} is already in this list ({held} shares)" if adding_new else "")
        self.query_one("#mode", Select).display = adding_new

    def on_input_submitted(self) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._submit()
        else:
            self.dismiss(None)

    def _submit(self) -> None:
        error = self.query_one(".dialog-error", Static)
        symbol = self.query_one("#symbol", SymbolInput).symbol
        raw = self.query_one("#shares", Input).value.strip()
        if symbol is None:
            error.update("Enter a known stock symbol")
        elif not raw.isdigit() or int(raw) <= 0:
            error.update("Shares must be a whole number greater than 0")
        else:
            add = self.query_one("#mode", Select).display and self.query_one("#mode", Select).value == "add"
            self.dismiss({"symbol": symbol, "shares": int(raw), "add": add})


class ShareListDialog(Dialog):
    """M5, in one of two modes.

    pick_list: choose one of my lists to share with a friend (from S12).
        lists = [(holding_id, name)]; dismisses with the holding_id.
    pick_friends: choose which friends a list is shared with (from S10).
        friends = [username], shared = already-shared usernames (pre-checked);
        dismisses with the set of checked usernames.
    Dismisses with None if cancelled.
    """

    DEFAULT_CSS = """
    ShareListDialog SelectionList { height: auto; max-height: 12; margin-bottom: 1; }
    """

    def __init__(self, title, lists=None, friends=None, shared=()):
        super().__init__()
        self.title_text = title
        self.lists = lists
        self.friends = friends
        self.shared = set(shared)

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.title_text, classes="dialog-title")
            if self.lists is not None:
                yield Select([(name, hid) for hid, name in self.lists], prompt="Choose a list", id="list")
            else:
                yield SelectionList(*[(f, f, f in self.shared) for f in self.friends], id="friends")
            yield Static("", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save" if self.lists is None else "Share", id="ok", variant="primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "ok":
            self.dismiss(None)
        elif self.lists is not None:
            value = self.query_one("#list", Select).value
            if value is Select.NULL:
                self.query_one(".dialog-error", Static).update("Choose a list")
            else:
                self.dismiss(value)
        else:
            self.dismiss(set(self.query_one("#friends", SelectionList).selected))


class ReviewEditor(Dialog):
    """M6: write or edit a review, with a live character counter. Dismisses with the text or None."""

    DEFAULT_CSS = """
    ReviewEditor > Vertical { width: 80; }
    ReviewEditor TextArea { height: 12; }
    ReviewEditor #review-count { height: auto; text-align: right; color: $text-muted; }
    ReviewEditor #review-count.over { color: $error; text-style: bold; }
    """

    def __init__(self, title, initial=""):
        super().__init__()
        self.title_text = title
        self.initial = initial

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.title_text, classes="dialog-title")
            yield TextArea(self.initial, id="review-text", soft_wrap=True)
            yield Static("", id="review-count")
            yield Static("", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save", id="ok", variant="primary")

    def on_mount(self) -> None:
        self._update_count()
        self.query_one(TextArea).focus()

    def on_text_area_changed(self) -> None:
        self._update_count()

    def _update_count(self) -> None:
        n = len(self.query_one(TextArea).text.strip())
        counter = self.query_one("#review-count", Static)
        counter.update(f"{n} / {MAX_REVIEW}")
        counter.set_class(n > MAX_REVIEW, "over")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "ok":
            self.dismiss(None)
            return
        text = self.query_one(TextArea).text.strip()
        error = self.query_one(".dialog-error", Static)
        if not text:
            error.update("Review cannot be empty")
        elif len(text) > MAX_REVIEW:
            error.update(f"Review must be at most {MAX_REVIEW} characters")
        else:
            self.dismiss(text)

