"""S5 — Transactions: buy / sell stocks and view the portfolio's transaction history."""

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Footer, Input, Label, Select, Static

import query
from components import AppScreen, ConfirmDialog, NavBar, SymbolInput, fmt_money, parse_money, right

FILTERS = [("All", "all"), ("Trades only", "trades"), ("Cash only", "cash")]
TRADE_TYPES = {"BUY", "SELL"}


class TransactionsScreen(AppScreen):
    DEFAULT_CSS = """
    #txn-cash {
        height: auto;
        margin: 1 2 0 2;
        padding: 0 1;
        border: round $primary;
    }
    #txn-body { height: 1fr; margin: 1 2; }
    #trade-form {
        width: 44;
        height: auto;
        border: round $secondary;
        padding: 0 1;
        margin-right: 2;
    }
    #trade-form Input { margin-bottom: 1; }
    #trade-form Label { text-style: bold; }
    #symbol-info, #trade-estimate { height: auto; margin-bottom: 1; color: $text-muted; }
    #trade-error { height: auto; color: $error; }
    #trade-buttons { height: auto; margin-top: 1; }
    #trade-buttons Button { width: 1fr; margin-right: 1; }
    #history { width: 1fr; }
    #history-header { height: auto; }
    #history-title { width: 1fr; height: 3; content-align: left middle; text-style: bold; }
    #history-filter { width: 24; }
    #history-table { height: 1fr; }
    """

    def __init__(self, portfolio_id):
        super().__init__()
        self.portfolio_id = portfolio_id
        self.portfolio = None
        self.auto_price = None  # price we filled in from the latest close (to know if the user changed it)

    @property
    def username(self):
        return self.app.user["username"]

    def compose(self) -> ComposeResult:
        yield NavBar("Transactions")
        yield Static("", id="txn-cash")
        with Horizontal(id="txn-body"):
            with Vertical(id="trade-form"):
                yield Label("Symbol")
                yield SymbolInput(self.safe(query.get_stock_symbols) or [], id="symbol")
                yield Static("Enter a symbol to see its last close", id="symbol-info")
                yield Label("Shares")
                yield Input(placeholder="Whole number", type="integer", id="shares")
                yield Label("Price per share")
                yield Input(placeholder="Defaults to last close", id="price")
                yield Static("", id="trade-estimate")
                yield Static("", id="trade-error")
                with Horizontal(id="trade-buttons"):
                    yield Button("Buy", id="buy", variant="success")
                    yield Button("Sell", id="sell", variant="error")
            with Vertical(id="history"):
                with Horizontal(id="history-header"):
                    yield Static("Transaction history", id="history-title")
                    yield Select(FILTERS, allow_blank=False, id="history-filter")
                yield DataTable(id="history-table", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#history-table", DataTable).add_columns(
            "Date/Time", "Type", "Symbol", "Shares", "Price", "Amount", "Cash After"
        )
        self.query_one("#symbol", SymbolInput).focus()

    # -- data ---------------------------------------------------------------

    def load_data(self) -> None:
        self.portfolio = query.get_portfolio(self.username, self.portfolio_id)
        if self.portfolio is None:
            self.notify("Portfolio not found", severity="error")
            self.app.pop_screen()
            return
        self.query_one(NavBar).set_title(f"{self.portfolio['name']} — Transactions")
        self.query_one("#txn-cash", Static).update(f"[b]Cash available:[/b] {fmt_money(self.portfolio['cash'])}")
        self._load_history()
        self._update_estimate()

    def _load_history(self) -> None:
        kind = self.query_one("#history-filter", Select).value
        table = self.query_one("#history-table", DataTable)
        table.clear()
        for t in query.get_transactions(self.username, self.portfolio_id):
            is_trade = t["type"] in TRADE_TYPES
            if (kind == "trades" and not is_trade) or (kind == "cash" and is_trade):
                continue
            label = t["type"]
            if label == "TRANSFER":
                label = "TRANSFER IN" if t["amount"] > 0 else "TRANSFER OUT"
            amount = f"{'+' if t['amount'] > 0 else '−'}{fmt_money(abs(t['amount']))}"
            table.add_row(
                t["timestamp"].strftime("%Y-%m-%d %H:%M"),
                label,
                t["symbol"] or "",
                right(t["shares"] or ""),
                right(fmt_money(t["price"]) if t["price"] is not None else ""),
                right(amount),
                right(fmt_money(t["cash_after"])),
            )

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "history-filter":
            self._load_history()

    # -- trade form ---------------------------------------------------------

    def on_input_changed(self, event: Input.Changed) -> None:
        self.query_one("#trade-error", Static).update("")
        if event.input.id == "symbol":
            self._update_symbol_info()
        self._update_estimate()

    def _update_symbol_info(self) -> None:
        info = self.query_one("#symbol-info", Static)
        price_input = self.query_one("#price", Input)
        symbol = self.query_one("#symbol", SymbolInput).symbol
        if symbol is None:
            raw = self.query_one("#symbol", SymbolInput).value.strip()
            info.update("Unknown symbol" if raw else "Enter a symbol to see its last close")
            return
        latest = self.safe(query.get_latest_price, symbol)
        if latest is None:
            return
        info.update(f"Last close {fmt_money(latest['close'])} on {latest['date']}")
        # Fill the price with the latest close unless the user typed their own price.
        if price_input.value.strip() in ("", self.auto_price):
            self.auto_price = f"{latest['close']:.2f}"
            price_input.value = self.auto_price

    def _form_values(self, show_errors):
        """(symbol, shares, price) if the form is valid, else None (optionally showing the error)."""
        error = self.query_one("#trade-error", Static)
        symbol = self.query_one("#symbol", SymbolInput).symbol
        shares_raw = self.query_one("#shares", Input).value.strip()
        problem = None
        price = None
        if symbol is None:
            problem = "Enter a known stock symbol"
        elif not shares_raw.isdigit() or int(shares_raw) <= 0:
            problem = "Shares must be a whole number greater than 0"
        else:
            try:
                price = parse_money(self.query_one("#price", Input).value)
            except ValueError as e:
                problem = f"Price: {e}"
        if show_errors:
            error.update(problem or "")
        return None if problem else (symbol, int(shares_raw), price)

    def _update_estimate(self) -> None:
        estimate = self.query_one("#trade-estimate", Static)
        symbol = self.query_one("#symbol", SymbolInput).symbol
        if symbol is None:
            estimate.update("")
            return
        held = self.safe(query.get_shares_held, self.username, self.portfolio_id, symbol)
        if held is None:
            return
        lines = [f"You hold {held} shares of {symbol}"]
        values = self._form_values(show_errors=False)
        if values:
            lines.insert(0, f"Estimated total: {fmt_money(values[1] * values[2])}")
        estimate.update("\n".join(lines))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id not in ("buy", "sell"):
            return
        values = self._form_values(show_errors=True)
        if values is None:
            return
        symbol, shares, price = values
        if event.button.id == "sell" and shares == self.safe(query.get_shares_held, self.username, self.portfolio_id, symbol):
            self.app.push_screen(
                ConfirmDialog(f"Sell all {shares} shares of {symbol}?"),
                lambda ok: ok and self._trade("sell", symbol, shares, price),
            )
        else:
            self._trade(event.button.id, symbol, shares, price)

    def _trade(self, side, symbol, shares, price) -> None:
        action = query.buy_stock if side == "buy" else query.sell_stock
        try:
            action(self.username, self.portfolio_id, symbol, shares, price)
        except (ValueError, query.DBError) as e:
            self.query_one("#trade-error", Static).update(str(e))
            return
        verb = "Bought" if side == "buy" else "Sold"
        self.notify(f"{verb} {shares} {symbol} for {fmt_money(shares * price)}")
        self._clear_form()
        self.load_data()

    def _clear_form(self) -> None:
        for widget_id in ("#symbol", "#shares", "#price"):
            self.query_one(widget_id, Input).value = ""
        self.auto_price = None
        self.query_one("#trade-error", Static).update("")
        self.query_one("#symbol", SymbolInput).focus()
