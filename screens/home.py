"""S2 — Home screen: summary of the user's account and navigation to every section."""

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Vertical
from textual.widgets import Button, Footer, Static

import query
from components import AppScreen, NavBar, fmt_money
from screens.friends import FriendsScreen
from screens.portfolios import PortfoliosScreen
from screens.stock_lists import StockListsScreen
from screens.stocks import StockBrowserScreen


class HomeScreen(AppScreen):
    # Home is the root after login: no Back, and "q" quits.
    BINDINGS = [
        Binding("escape", "noop", show=False),
        Binding("q", "app.quit", "Quit"),
    ]

    DEFAULT_CSS = """
    #home-body {
        align: center top;
        padding: 1 2;
    }
    #home-summary {
        width: 70;
        height: auto;
        border: round $primary;
        padding: 1 2;
        margin-bottom: 1;
    }
    #home-nav {
        width: 70;
        height: auto;
        grid-size: 2;
        grid-gutter: 1 2;
    }
    #home-nav Button { width: 100%; }
    """

    def compose(self) -> ComposeResult:
        yield NavBar(f"Welcome, {self.app.user['username']}", show_back=False)
        with Vertical(id="home-body"):
            yield Static("", id="home-summary")
            with Grid(id="home-nav"):
                yield Button("Portfolios", id="portfolios", variant="primary")
                yield Button("Stock Lists", id="lists")
                yield Button("Friends", id="friends")
                yield Button("Stocks", id="stocks")
                yield Button("Log out", id="logout", variant="error")
        yield Footer()

    def load_data(self) -> None:
        s = query.get_home_summary(self.app.user["username"])
        requests = s["pending_requests"]
        requests_line = (
            f"[b yellow]Pending friend requests: {requests}[/]" if requests else "Pending friend requests: 0"
        )
        self.query_one("#home-summary", Static).update(
            f"[b]Total net worth:[/b] {fmt_money(s['net_worth'])}\n"
            f"Portfolios: {s['portfolio_count']}    Stock lists: {s['stock_list_count']}\n"
            f"{requests_line}"
        )

    def action_noop(self) -> None:
        pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "portfolios":
                self.app.push_screen(PortfoliosScreen())
            case "logout":
                self.app.logout()
            case "stocks":
                self.app.push_screen(StockBrowserScreen())
            case "friends":
                self.app.push_screen(FriendsScreen())
            case "lists":
                self.app.push_screen(StockListsScreen())
