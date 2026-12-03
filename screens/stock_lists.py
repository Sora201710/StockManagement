"""S9 — Stock lists: every list the user can access (own, shared with them, public)."""

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Footer, Input, Select

import query
from components import AppScreen, ConfirmDialog, NameDialog, NavBar, fmt_money, right, visibility_badge
from screens.stock_list_detail import StockListDetailScreen


class StockListsScreen(AppScreen):
    DEFAULT_CSS = """
    #lists-filters { height: auto; margin: 1 2 0 2; }
    #lists-show { width: 26; }
    #lists-search { width: 40; margin-left: 1; }
    #lists-table { height: 1fr; margin: 1 2 0 2; }
    #lists-actions { height: auto; margin: 1 2; }
    #lists-actions Button { margin-right: 1; }
    """

    def compose(self) -> ComposeResult:
        yield NavBar("Stock Lists")
        with Horizontal(id="lists-filters"):
            yield Select([(label, key) for key, label in query.STOCK_LIST_FILTERS.items()],
                         value="all", allow_blank=False, id="lists-show")
            yield Input(placeholder="Search list names", id="lists-search")
        yield DataTable(id="lists-table", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="lists-actions"):
            yield Button("Open", id="open", variant="primary")
            yield Button("New List", id="new", variant="success")
            yield Button("Delete", id="delete", variant="error")
        yield Footer()

    def on_mount(self) -> None:
        self.rows = {}
        self.query_one(DataTable).add_columns(
            "Name", "Creator", "Visibility", "# Stocks", "Market Value", "# Reviews")

    @property
    def username(self):
        return self.app.user["username"]

    def load_data(self) -> None:
        show = self.query_one("#lists-show", Select).value
        search = self.query_one("#lists-search", Input).value
        lists = query.get_stock_lists(self.username, show, search)
        self.rows = {str(l["holding_id"]): l for l in lists}
        table = self.query_one(DataTable)
        cursor = table.cursor_row
        table.clear()
        for l in lists:
            table.add_row(
                l["name"],
                "you" if l["is_owner"] else l["owner"],
                visibility_badge(l["visibility"]),
                right(l["stock_count"]),
                right(fmt_money(l["market_value"])),
                right(l["review_count"]),
                key=str(l["holding_id"]),
            )
        if lists:
            table.move_cursor(row=min(cursor, len(lists) - 1))

    def on_select_changed(self, event: Select.Changed) -> None:
        self.safe(self.load_data)

    def on_input_changed(self, event: Input.Changed) -> None:
        self.safe(self.load_data)

    def _selected(self):
        table = self.query_one(DataTable)
        if table.row_count == 0:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return self.rows.get(key)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.app.push_screen(StockListDetailScreen(int(event.row_key.value)))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "new":
            self.app.push_screen(NameDialog("New stock list"), self._create)
            return
        selected = self._selected()
        if selected is None:
            self.notify("Select a list first", severity="warning")
            return
        if event.button.id == "open":
            self.app.push_screen(StockListDetailScreen(selected["holding_id"]))
        elif event.button.id == "delete":
            if not selected["is_owner"]:
                self.notify("You can only delete lists you created", severity="warning")
                return
            reviews = selected["review_count"]
            extra = f" This also deletes {reviews} review(s) and all shares." if reviews else ""
            self.app.push_screen(
                ConfirmDialog(f'Delete "{selected["name"]}"?{extra}'),
                lambda ok: ok and self._delete(selected),
            )

    def _create(self, name) -> None:
        if not name:
            return
        try:
            holding_id = query.create_stock_list(self.username, name)
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify(f'Created "{name}"')
        self.app.push_screen(StockListDetailScreen(holding_id))

    def _delete(self, selected) -> None:
        try:
            query.delete_stock_list(self.username, selected["holding_id"])
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify("Stock list deleted")
        self.safe(self.load_data)
