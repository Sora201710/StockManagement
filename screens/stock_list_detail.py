"""Stock list detail: the list's stocks; its creator can edit, share and change visibility."""

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Footer, Label, Static, Switch

import query
from components import (
    AddListStockDialog, AppScreen, ConfirmDialog, HoldingsTable, NameDialog, NavBar, ShareListDialog,
    StockListItemDialog,
    fmt_money, visibility_badge,
)
from screens.reviews import ReviewsScreen
from screens.statistics import StatisticsScreen
from screens.stock_detail import StockDetailScreen


class StockListDetailScreen(AppScreen):
    DEFAULT_CSS = """
    #list-summary { height: auto; border: round $primary; margin: 1 2 0 2; padding: 0 2; }
    #list-items { height: 1fr; margin: 1 2 0 2; }
    .list-actions { height: auto; margin: 1 2 0 2; }
    .list-actions Button { margin-right: 1; min-width: 12; }
    #public-label { height: 3; content-align: left middle; margin-left: 2; }
    #list-common { margin: 1 2 1 2; }
    """

    def __init__(self, holding_id):
        super().__init__()
        self.holding_id = holding_id
        self.info = None
        self.items = []

    def compose(self) -> ComposeResult:
        yield NavBar("Stock List")
        yield Static("", id="list-summary")
        yield HoldingsTable(id="list-items")
        with Horizontal(id="list-owner", classes="list-actions"):
            yield Button("Add Stock", id="add", variant="success")
            yield Button("Edit Shares", id="edit")
            yield Button("Remove Stock", id="remove", variant="warning")
            yield Button("Share with Friends", id="share", variant="primary")
            yield Button("Rename", id="rename")
            yield Button("Delete List", id="delete", variant="error")
            yield Label("Public", id="public-label")
            yield Switch(id="public")
        with Horizontal(id="list-common", classes="list-actions"):
            yield Button("Statistics", id="statistics")
            yield Button("Reviews", id="reviews")
            yield Button("View Stock", id="view-stock")
        yield Footer()

    @property
    def username(self):
        return self.app.user["username"]

    def load_data(self) -> None:
        self.info = query.get_stock_list(self.username, self.holding_id)
        if self.info is None:
            self.notify("You do not have access to this list", severity="error")
            self.app.pop_screen()
            return
        info = self.info
        self.items = query.get_stock_list_items(self.username, self.holding_id)
        self.query_one(NavBar).set_title(f"Stock List — {info['name']}")

        summary = self.query_one("#list-summary", Static)
        badge = visibility_badge(info["visibility"]).markup
        lines = [
            f"[b]{info['name']}[/b] by {info['owner']}  {badge}",
            f"{info['stock_count']} stocks    [b]Market value:[/b] {fmt_money(info['market_value'])}"
            f"    {info['review_count']} review(s)",
        ]
        if info["is_owner"]:
            shared = ", ".join(info["shared_with"]) or "nobody"
            lines.append(f"[dim]Shared with: {shared}[/dim]")
        summary.update("\n".join(lines))

        self.query_one(HoldingsTable).load(self.items)
        self.query_one("#list-owner").display = info["is_owner"]
        switch = self.query_one("#public", Switch)
        if switch.value != info["is_public"]:
            with switch.prevent(Switch.Changed):
                switch.value = info["is_public"]

    # -- actions ------------------------------------------------------------

    def _run(self, action, success=None) -> bool:
        """Call a query.py function, show its error (if any) and refresh. True if it worked."""
        try:
            action()
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            self.safe(self.load_data)
            return False
        if success:
            self.notify(success)
        self.safe(self.load_data)
        return True

    def on_switch_changed(self, event: Switch.Changed) -> None:
        if self.info and event.value != self.info["is_public"]:
            word = "public" if event.value else "no longer public"
            self._run(lambda: query.set_stock_list_public(self.username, self.holding_id, event.value),
                      f"The list is {word}")

    def on_data_table_row_selected(self) -> None:
        self._view_stock()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "add":
                self._open_item_dialog(None)
            case "edit":
                symbol = self.query_one(HoldingsTable).selected_symbol()
                if symbol is None:
                    self.notify("This list has no stocks", severity="warning")
                else:
                    self._open_item_dialog(symbol)
            case "remove":
                symbol = self.query_one(HoldingsTable).selected_symbol()
                if symbol is None:
                    self.notify("This list has no stocks", severity="warning")
                else:
                    self.app.push_screen(
                        ConfirmDialog(f"Remove {symbol} from this list?"),
                        lambda ok: ok and self._run(
                            lambda: query.remove_stock_list_item(self.username, self.holding_id, symbol),
                            f"Removed {symbol}"),
                    )
            case "share":
                self._open_share_dialog()
            case "rename":
                self.app.push_screen(NameDialog("Rename stock list", self.info["name"]), self._rename)
            case "delete":
                self.app.push_screen(
                    ConfirmDialog(f'Delete "{self.info["name"]}"? This also deletes '
                                  f'{self.info["review_count"]} review(s) and all shares.'),
                    self._delete,
                )
            case "statistics":
                self.app.push_screen(StatisticsScreen("stock_list", self.holding_id))
            case "reviews":
                self.app.push_screen(ReviewsScreen(self.holding_id))
            case "view-stock":
                self._view_stock()

    def _open_item_dialog(self, symbol) -> None:
        """Add stock (symbol None): the searchable stock picker. Edit Shares: just the share count."""
        existing = {i["symbol"]: i["shares"] for i in self.items}
        if symbol is None:
            stocks = self.safe(query.search_stocks, "")
            if stocks is not None:
                self.app.push_screen(AddListStockDialog(stocks, existing), self._save_item)
            return
        symbols = self.safe(query.get_stock_symbols)
        if symbols is None:
            return
        self.app.push_screen(
            StockListItemDialog(symbols, existing, symbol, f"Edit shares of {symbol}"), self._save_item)

    def _save_item(self, item) -> None:
        if item is None:
            return
        verb = "Added" if item["add"] else "Saved"
        self._run(
            lambda: query.set_stock_list_item(
                self.username, self.holding_id, item["symbol"], item["shares"], add=item["add"]),
            f"{verb} {item['shares']} {item['symbol']}",
        )

    def _open_share_dialog(self) -> None:
        friends = self.safe(query.get_friends, self.username)
        if friends is None:
            return
        if not friends:
            self.notify("You have no friends to share with yet — add some on the Friends page",
                        severity="warning")
            return
        self.app.push_screen(
            ShareListDialog(f'Share "{self.info["name"]}" with', friends=[f["username"] for f in friends],
                            shared=self.info["shared_with"]),
            self._save_shares,
        )

    def _save_shares(self, selected) -> None:
        if selected is None:
            return
        before = set(self.info["shared_with"])
        for friend in sorted(selected - before):
            self._run(lambda: query.share_stock_list(self.username, self.holding_id, friend))
        for friend in sorted(before - selected):
            self._run(lambda: query.unshare_stock_list(self.username, self.holding_id, friend))
        if selected != before:
            self.notify("Sharing updated")

    def _rename(self, name) -> None:
        if name:
            self._run(lambda: query.rename_stock_list(self.username, self.holding_id, name),
                      f'Renamed to "{name}"')

    def _delete(self, confirmed) -> None:
        if not confirmed:
            return
        try:
            query.delete_stock_list(self.username, self.holding_id)
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify("Stock list deleted")
        self.app.pop_screen()

    def _view_stock(self) -> None:
        symbol = self.query_one(HoldingsTable).selected_symbol()
        if symbol is None:
            self.notify("This list has no stocks", severity="warning")
        else:
            self.app.push_screen(StockDetailScreen(symbol))
