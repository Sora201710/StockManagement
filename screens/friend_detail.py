"""S13 — Friend detail: the stock lists a friend shares with me, and the lists I share with them."""

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Footer, Static

import query
from components import AppScreen, ConfirmDialog, NavBar, right, visibility_badge
from screens.reviews import ReviewsScreen
from screens.stock_list_detail import StockListDetailScreen


class FriendDetailScreen(AppScreen):
    DEFAULT_CSS = """
    .friend-heading { height: auto; margin: 1 2 0 2; text-style: bold; }
    #their-lists { height: 1fr; margin: 0 2; }
    #my-lists { height: 1fr; margin: 0 2; }
    .friend-actions { height: auto; margin: 1 2 0 2; }
    .friend-actions Button { margin-right: 1; }
    #my-actions { margin: 1 2 1 2; }
    """

    def __init__(self, friend):
        super().__init__()
        self.friend = friend

    def compose(self) -> ComposeResult:
        yield NavBar(f"Friend — {self.friend}")
        yield Static(f"Lists {self.friend} shares with you", classes="friend-heading")
        yield DataTable(id="their-lists", cursor_type="row", zebra_stripes=True)
        with Horizontal(classes="friend-actions"):
            yield Button("Open", id="open-theirs", variant="primary")
            yield Button("Review", id="review-theirs")
        yield Static(f"Lists you've shared with {self.friend}", classes="friend-heading")
        yield DataTable(id="my-lists", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="my-actions", classes="friend-actions"):
            yield Button("Open", id="open-mine")
            yield Button("Unshare", id="unshare", variant="warning")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#their-lists", DataTable).add_columns("Name", "Visibility", "# Stocks", "My Review")
        self.query_one("#my-lists", DataTable).add_columns("Name", "Visibility", "# Stocks")

    @property
    def username(self):
        return self.app.user["username"]

    def load_data(self) -> None:
        try:
            theirs = query.get_friend_lists(self.username, self.friend)
            mine = query.get_lists_shared_with(self.username, self.friend)
        except ValueError as e:  # no longer friends
            self.notify(str(e), severity="error")
            self.app.pop_screen()
            return
        table = self.query_one("#their-lists", DataTable)
        table.clear()
        for l in theirs:
            table.add_row(l["name"], visibility_badge(l["visibility"]), right(l["stock_count"]),
                          "✓" if l["my_review"] else "—", key=str(l["holding_id"]))
        table = self.query_one("#my-lists", DataTable)
        table.clear()
        for l in mine:
            table.add_row(l["name"], visibility_badge(l["visibility"]), right(l["stock_count"]),
                          key=str(l["holding_id"]))

    def _selected(self, table_id):
        """(holding_id, name) of the highlighted row of a table, or None."""
        table = self.query_one(table_id, DataTable)
        if table.row_count == 0:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        return int(key.value), table.get_row(key)[0]

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.app.push_screen(StockListDetailScreen(int(event.row_key.value)))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        table_id = "#their-lists" if event.button.id in ("open-theirs", "review-theirs") else "#my-lists"
        selected = self._selected(table_id)
        if selected is None:
            self.notify("No list selected", severity="warning")
            return
        holding_id, name = selected
        if event.button.id == "review-theirs":
            self.app.push_screen(ReviewsScreen(holding_id))
        elif event.button.id == "unshare":
            self.app.push_screen(
                ConfirmDialog(f'Stop sharing "{name}" with {self.friend}?'),
                lambda ok: ok and self._unshare(holding_id, name),
            )
        else:
            self.app.push_screen(StockListDetailScreen(holding_id))

    def _unshare(self, holding_id, name) -> None:
        try:
            query.unshare_stock_list(self.username, holding_id, self.friend)
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return
        self.notify(f'"{name}" is no longer shared with {self.friend}')
        self.safe(self.load_data)
