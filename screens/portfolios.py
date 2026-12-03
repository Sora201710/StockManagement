"""S3 — Portfolios screen: all of the user's portfolios with cash and market value."""

from decimal import Decimal

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Footer, Static

import query
from components import AppScreen, ConfirmDialog, NameDialog, NavBar, fmt_money, right
from screens.portfolio_detail import PortfolioDetailScreen


class PortfoliosScreen(AppScreen):
    DEFAULT_CSS = """
    #portfolios-table { height: 1fr; margin: 1 2 0 2; }
    #portfolios-totals { height: auto; margin: 0 2; padding: 0 1; text-style: bold; }
    #portfolios-actions { height: auto; margin: 1 2; }
    #portfolios-actions Button { margin-right: 1; }
    """

    def compose(self) -> ComposeResult:
        yield NavBar("Portfolios")
        yield DataTable(id="portfolios-table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="portfolios-totals")
        with Horizontal(id="portfolios-actions"):
            yield Button("Open", id="open", variant="primary")
            yield Button("New Portfolio", id="new", variant="success")
            yield Button("Rename", id="rename")
            yield Button("Delete", id="delete", variant="error")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Name", "Cash", "Holdings Value", "Total Value", "# Stocks")

    @property
    def username(self):
        return self.app.user["username"]

    def load_data(self) -> None:
        table = self.query_one(DataTable)
        cursor = table.cursor_row
        table.clear()
        portfolios = query.get_portfolios(self.username)
        for p in portfolios:
            table.add_row(
                p["name"],
                right(fmt_money(p["cash"])),
                right(fmt_money(p["holdings_value"])),
                right(fmt_money(p["total_value"])),
                right(p["stock_count"]),
                key=str(p["portfolio_id"]),
            )
        if portfolios:
            table.move_cursor(row=min(cursor, len(portfolios) - 1))

        cash = sum((p["cash"] for p in portfolios), Decimal("0"))
        total = sum((p["total_value"] for p in portfolios), Decimal("0"))
        self.query_one("#portfolios-totals", Static).update(
            f"Total cash: {fmt_money(cash)}    Total value: {fmt_money(total)}"
        )

    def _selected(self):
        """(portfolio_id, name) of the highlighted row, or None."""
        table = self.query_one(DataTable)
        if table.row_count == 0:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        return int(key.value), table.get_row(key)[0]

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.app.push_screen(PortfolioDetailScreen(int(event.row_key.value)))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "new":
            self.app.push_screen(NameDialog("New portfolio"), self._create)
            return

        selected = self._selected()
        if selected is None:
            self.notify("Select a portfolio first", severity="warning")
            return
        pid, name = selected
        match event.button.id:
            case "open":
                self.app.push_screen(PortfolioDetailScreen(pid))
            case "rename":
                self.app.push_screen(NameDialog("Rename portfolio", name), lambda n: self._rename(pid, n))
            case "delete":
                self.app.push_screen(
                    ConfirmDialog(f'Delete portfolio "{name}"?'), lambda ok: self._delete(pid, ok)
                )

    def _run(self, action, success):
        """Call a query.py function, show its error (if any) and refresh."""
        try:
            action()
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify(success)
        self.load_data()

    def _create(self, name):
        if name:
            self._run(lambda: query.create_portfolio(self.username, name), f'Created "{name}"')

    def _rename(self, pid, name):
        if name:
            self._run(lambda: query.rename_portfolio(self.username, pid, name), f'Renamed to "{name}"')

    def _delete(self, pid, confirmed):
        if confirmed:
            self._run(lambda: query.delete_portfolio(self.username, pid), "Portfolio deleted")
