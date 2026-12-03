"""S12 — Friends: friends, incoming and outgoing requests, and sending new requests."""

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Footer, Input, TabbedContent, TabPane

import query
from components import AppScreen, ConfirmDialog, NavBar, ShareListDialog
from screens.friend_detail import FriendDetailScreen


def _when(ts):
    return f"{ts:%Y-%m-%d %H:%M}"


class FriendsScreen(AppScreen):
    DEFAULT_CSS = """
    #friend-send { height: auto; margin: 1 2 0 2; }
    #friend-name { width: 40; }
    #friend-send Button { margin-left: 1; }
    #friend-tabs { height: 1fr; margin: 1 2; }
    .friend-table { height: 1fr; }
    .tab-actions { height: auto; margin-top: 1; }
    .tab-actions Button { margin-right: 1; }
    """

    def compose(self) -> ComposeResult:
        yield NavBar("Friends")
        with Horizontal(id="friend-send"):
            yield Input(placeholder="Username", id="friend-name")
            yield Button("Send Friend Request", id="send", variant="primary")
        with TabbedContent(id="friend-tabs"):
            with TabPane("Friends", id="tab-friends"):
                yield DataTable(id="friends-table", classes="friend-table", cursor_type="row", zebra_stripes=True)
                with Horizontal(classes="tab-actions"):
                    yield Button("View Shared Lists", id="view", variant="primary")
                    yield Button("Share a List", id="share")
                    yield Button("Remove Friend", id="remove", variant="error")
            with TabPane("Incoming", id="tab-incoming"):
                yield DataTable(id="incoming-table", classes="friend-table", cursor_type="row", zebra_stripes=True)
                with Horizontal(classes="tab-actions"):
                    yield Button("Accept", id="accept", variant="success")
                    yield Button("Reject", id="reject", variant="error")
            with TabPane("Outgoing", id="tab-outgoing"):
                yield DataTable(id="outgoing-table", classes="friend-table", cursor_type="row", zebra_stripes=True)
                with Horizontal(classes="tab-actions"):
                    yield Button("Cancel Request", id="cancel", variant="warning")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#friends-table", DataTable).add_columns("Username", "Friends Since")
        self.query_one("#incoming-table", DataTable).add_columns("From", "Sent At")
        self.query_one("#outgoing-table", DataTable).add_columns("To", "Sent At", "Status")

    @property
    def username(self):
        return self.app.user["username"]

    def load_data(self) -> None:
        friends = query.get_friends(self.username)
        incoming = query.get_incoming_requests(self.username)
        outgoing = query.get_outgoing_requests(self.username)
        self._fill("#friends-table", [(f["username"], _when(f["since"])) for f in friends])
        self._fill("#incoming-table", [(r["username"], _when(r["sent_at"])) for r in incoming])
        self._fill("#outgoing-table", [(r["username"], _when(r["sent_at"]), "pending") for r in outgoing])
        tabs = self.query_one(TabbedContent)
        tabs.get_tab("tab-friends").label = f"Friends ({len(friends)})"
        tabs.get_tab("tab-incoming").label = f"Incoming ({len(incoming)})"
        tabs.get_tab("tab-outgoing").label = f"Outgoing ({len(outgoing)})"

    def _fill(self, table_id, rows) -> None:
        table = self.query_one(table_id, DataTable)
        cursor = table.cursor_row
        table.clear()
        for row in rows:
            table.add_row(*row, key=row[0])
        if rows:
            table.move_cursor(row=min(cursor, len(rows) - 1))

    def _selected(self, table_id):
        table = self.query_one(table_id, DataTable)
        if table.row_count == 0:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    def _run(self, action, success) -> bool:
        try:
            action()
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
            return False
        self.notify(success)
        self.safe(self.load_data)
        return True

    # -- sending ------------------------------------------------------------

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "friend-name":
            self._send()

    def _send(self) -> None:
        box = self.query_one("#friend-name", Input)
        name = box.value.strip()
        if not name:
            self.notify("Enter a username", severity="warning")
            return
        if self._run(lambda: query.send_friend_request(self.username, name), "Friend request sent"):
            box.value = ""

    # -- row actions --------------------------------------------------------

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "friends-table":
            self.app.push_screen(FriendDetailScreen(event.row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button = event.button.id
        if button == "send":
            self._send()
            return
        table_id = {"view": "#friends-table", "share": "#friends-table", "remove": "#friends-table",
                    "accept": "#incoming-table", "reject": "#incoming-table",
                    "cancel": "#outgoing-table"}.get(button)
        if table_id is None:
            return
        other = self._selected(table_id)
        if other is None:
            self.notify("Nothing selected", severity="warning")
            return
        match button:
            case "view":
                self.app.push_screen(FriendDetailScreen(other))
            case "share":
                self._open_share_dialog(other)
            case "remove":
                self.app.push_screen(
                    ConfirmDialog(f"Remove {other} as a friend? Lists you share with each other stop being shared."),
                    lambda ok: ok and self._run(lambda: query.remove_friend(self.username, other),
                                                f"{other} removed"),
                )
            case "accept":
                self._run(lambda: query.accept_friend_request(self.username, other),
                          f"You and {other} are now friends")
            case "reject":
                self._run(lambda: query.reject_friend_request(self.username, other),
                          f"Rejected {other}'s request")
            case "cancel":
                self._run(lambda: query.cancel_friend_request(self.username, other),
                          f"Request to {other} cancelled")

    def _open_share_dialog(self, friend) -> None:
        mine = self.safe(query.get_my_stock_lists, self.username)
        shared = self.safe(query.get_lists_shared_with, self.username, friend)
        if mine is None or shared is None:
            return
        shared_ids = {l["holding_id"] for l in shared}
        lists = [(l["holding_id"], l["name"]) for l in mine if l["holding_id"] not in shared_ids]
        if not lists:
            self.notify("You have no stock lists that aren't already shared with " + friend,
                        severity="warning")
            return
        self.app.push_screen(
            ShareListDialog(f"Share a list with {friend}", lists=lists),
            lambda holding_id: holding_id is not None and self._run(
                lambda: query.share_stock_list(self.username, holding_id, friend),
                f"Shared with {friend}"),
        )
