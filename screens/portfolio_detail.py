"""Portfolio detail: cash, holdings and market value, plus cash, trading, statistics and stock views."""

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Footer, Static

import query
from components import (EXTERNAL, AppScreen, BuyStockDialog, CashDialog, HoldingsTable, NavBar,
                        SellStockDialog, fmt_money)
from screens.statistics import StatisticsScreen
from screens.stock_detail import StockDetailScreen
from screens.transactions import TransactionsScreen


class PortfolioDetailScreen(AppScreen):
    DEFAULT_CSS = """
    #detail-summary {
        height: auto;
        border: round $primary;
        margin: 1 2 0 2;
        padding: 0 2;
    }
    #detail-holdings { height: 1fr; margin: 1 2 0 2; }
    #detail-actions { height: auto; margin: 1 2; }
    #detail-actions Button { margin-right: 1; min-width: 12; }
    """

    def __init__(self, portfolio_id):
        super().__init__()
        self.portfolio_id = portfolio_id
        self.portfolio = None

    def compose(self) -> ComposeResult:
        yield NavBar("Portfolio")
        yield Static("", id="detail-summary")
        yield HoldingsTable(id="detail-holdings")
        with Horizontal(id="detail-actions"):
            yield Button("Deposit", id="deposit", variant="success")
            yield Button("Withdraw", id="withdraw", variant="warning")
            yield Button("Transfer", id="transfer")
            yield Button("Buy Stock", id="buy", variant="primary")
            yield Button("Sell Stock", id="sell", variant="error")
            yield Button("Transactions", id="transactions")
            yield Button("Statistics", id="statistics")
            yield Button("View Stock", id="view-stock")
        yield Footer()

    @property
    def username(self):
        return self.app.user["username"]

    def load_data(self) -> None:
        self.portfolio = query.get_portfolio(self.username, self.portfolio_id)
        if self.portfolio is None:
            self.notify("Portfolio not found", severity="error")
            self.app.pop_screen()
            return
        p = self.portfolio
        self.query_one(NavBar).set_title(f"Portfolio — {p['name']}")
        as_of = f"Prices as of {p['prices_as_of']}" if p["prices_as_of"] else "No holdings yet"
        self.query_one("#detail-summary", Static).update(
            f"[b]Cash:[/b] {fmt_money(p['cash'])}    "
            f"[b]Holdings:[/b] {fmt_money(p['holdings_value'])}    "
            f"[b]Total market value:[/b] {fmt_money(p['total_value'])}\n"
            f"[dim]{as_of}[/dim]"
        )
        self.query_one(HoldingsTable).load(query.get_holdings(self.username, self.portfolio_id))

    def on_data_table_row_selected(self) -> None:
        self._view_stock()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "deposit" | "withdraw" | "transfer" as mode:
                others = [
                    (p["portfolio_id"], p["name"])
                    for p in query.get_portfolios(self.username)
                    if p["portfolio_id"] != self.portfolio_id
                ]
                self.app.push_screen(
                    CashDialog(mode, others, self.portfolio["cash"]),
                    lambda result: self._move_cash(mode, result),
                )
            case "buy":
                self._open_buy_dialog()
            case "sell":
                self._open_sell_dialog()
            case "view-stock":
                self._view_stock()
            case "transactions":
                self.app.push_screen(TransactionsScreen(self.portfolio_id))
            case "statistics":
                self.app.push_screen(StatisticsScreen("portfolio", self.portfolio_id))

    def _open_buy_dialog(self) -> None:
        stocks = self.safe(query.search_stocks, "")
        if stocks is None:
            return
        # Start on the highlighted holding, so buying more of it is quick.
        initial = self.query_one(HoldingsTable).selected_symbol()
        self.app.push_screen(BuyStockDialog(stocks, self.portfolio["cash"], initial), self._buy)

    def _open_sell_dialog(self) -> None:
        holdings = self.safe(query.get_holdings, self.username, self.portfolio_id)
        if holdings is None:
            return
        if not holdings:
            self.notify("This portfolio has no stocks to sell", severity="warning")
            return
        stocks = self.safe(query.search_stocks, "")
        if stocks is None:
            return
        held = {h["symbol"]: h["shares"] for h in holdings}
        initial = self.query_one(HoldingsTable).selected_symbol()
        self.app.push_screen(SellStockDialog(stocks, self.portfolio["cash"], held, initial), self._sell)

    def _sell(self, order) -> None:
        if order is None:
            return
        symbol, shares, price = order["symbol"], order["shares"], order["price"]
        try:
            query.sell_stock(self.username, self.portfolio_id, symbol, shares, price)
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify(f"Sold {shares} {symbol} for {fmt_money(shares * price)}")
        self.load_data()

    def _buy(self, order) -> None:
        if order is None:
            return
        symbol, shares, price = order["symbol"], order["shares"], order["price"]
        try:
            query.buy_stock(self.username, self.portfolio_id, symbol, shares, price)
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify(f"Bought {shares} {symbol} for {fmt_money(shares * price)}")
        self.load_data()

    def _view_stock(self) -> None:
        symbol = self.query_one(HoldingsTable).selected_symbol()
        if symbol is None:
            self.notify("This portfolio has no holdings", severity="warning")
        else:
            self.app.push_screen(StockDetailScreen(symbol))

    def _move_cash(self, mode, result) -> None:
        if result is None:
            return
        amount, other = result["amount"], result["other"]
        try:
            if mode == "deposit" and other == EXTERNAL:
                query.deposit(self.username, self.portfolio_id, amount)
            elif mode == "deposit":
                query.transfer(self.username, other, self.portfolio_id, amount)
            elif other == EXTERNAL:
                query.withdraw(self.username, self.portfolio_id, amount)
            else:
                query.transfer(self.username, self.portfolio_id, other, amount)
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify(f"{mode.capitalize()} of {fmt_money(amount)} done")
        self.load_data()
