"""S11 — Reviews of a stock list: read the ones you may see, and write, edit or delete your own."""

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Footer, Static

import query
from components import AppScreen, ConfirmDialog, NavBar, ReviewEditor


def _stamp(review):
    text = f"{review['created_at']:%Y-%m-%d %H:%M}"
    if review["updated_at"]:
        text += f"  (edited {review['updated_at']:%Y-%m-%d %H:%M})"
    return text


class ReviewCard(Vertical):
    """One review: author, timestamps and text, with Delete when the viewer may delete it."""

    DEFAULT_CSS = """
    ReviewCard { height: auto; border: round $panel-lighten-2; padding: 0 1; margin-bottom: 1; }
    ReviewCard .review-head { height: auto; }
    ReviewCard .review-meta { width: 1fr; height: auto; }
    ReviewCard .review-head Button { min-width: 10; }
    ReviewCard .review-body { height: auto; margin-top: 1; }
    """

    def __init__(self, review, viewer):
        super().__init__()
        self.review = review
        self.viewer = viewer

    def compose(self) -> ComposeResult:
        r = self.review
        who = f"[b]{escape(r['author'])}[/b]" + (" [dim](you)[/dim]" if r["author"] == self.viewer else "")
        with Horizontal(classes="review-head"):
            yield Static(f"{who}   [dim]{_stamp(r)}[/dim]", classes="review-meta")
            if r["can_delete"]:
                yield Button("Delete", classes="delete-review", variant="error", compact=True)
        yield Static(escape(r["content"]), classes="review-body")


class ReviewsScreen(AppScreen):
    DEFAULT_CSS = """
    #reviews-note { height: auto; margin: 1 2 0 2; color: $text-muted; }
    #reviews-list { height: 1fr; margin: 1 2 0 2; }
    #my-review { height: auto; border: round $primary; margin: 1 2; padding: 0 1; }
    #my-review-text { height: auto; max-height: 6; }
    #my-review-actions { height: auto; margin-top: 1; }
    #my-review-actions Button { margin-right: 1; }
    """

    def __init__(self, holding_id):
        super().__init__()
        self.holding_id = holding_id
        self.info = None
        self.mine = None

    def compose(self) -> ComposeResult:
        yield NavBar("Reviews")
        yield Static("", id="reviews-note")
        yield VerticalScroll(id="reviews-list")
        with Vertical(id="my-review"):
            yield Static("", id="my-review-text")
            with Horizontal(id="my-review-actions"):
                yield Button("Write Review", id="write", variant="primary")
                yield Button("Edit", id="edit", variant="primary")
                yield Button("Delete", id="delete-mine", variant="error")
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
        reviews = query.get_reviews(self.username, self.holding_id)
        self.mine = query.get_my_review(self.username, self.holding_id)
        self.query_one(NavBar).set_title(f"Reviews — {info['name']}")

        if info["is_public"] or info["is_owner"]:
            note = f"{len(reviews)} review(s)."
        else:
            note = "This list isn't public, so you only see your own review."
        self.query_one("#reviews-note", Static).update(note)

        # Rebuilt in one exclusive worker: a reload that starts while the previous one is still
        # swapping cards replaces it, so cards are never mounted twice.
        self.run_worker(self._show_cards(reviews), group="review-cards", exclusive=True)

        text = self.query_one("#my-review-text", Static)
        if self.mine:
            text.update(f"[b]My review[/b]  [dim]{_stamp(self.mine)}[/dim]\n{escape(self.mine['content'])}")
        else:
            text.update("[b]My review[/b]\n[dim]You haven't reviewed this list yet.[/dim]")
        self.query_one("#write").display = self.mine is None
        self.query_one("#edit").display = self.mine is not None
        self.query_one("#delete-mine").display = self.mine is not None

    async def _show_cards(self, reviews) -> None:
        box = self.query_one("#reviews-list", VerticalScroll)
        await box.remove_children()
        if reviews:
            await box.mount_all([ReviewCard(r, self.username) for r in reviews])
        else:
            await box.mount(Static("[dim]No reviews yet.[/dim]"))

    def _run(self, action, success) -> None:
        try:
            action()
        except (ValueError, query.DBError) as e:
            self.notify(str(e), severity="error")
        else:
            self.notify(success)
        self.safe(self.load_data)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.has_class("delete-review"):
            card = next(a for a in event.button.ancestors if isinstance(a, ReviewCard))
            self._confirm_delete(card.review)
            return
        match event.button.id:
            case "write":
                self.app.push_screen(ReviewEditor(f"Review “{self.info['name']}”"), self._save)
            case "edit":
                self.app.push_screen(ReviewEditor("Edit your review", self.mine["content"]), self._save)
            case "delete-mine":
                self._confirm_delete({**self.mine, "author": self.username})

    def _save(self, text) -> None:
        if text is not None:
            verb = "updated" if self.mine else "posted"
            self._run(lambda: query.save_review(self.username, self.holding_id, text), f"Review {verb}")

    def _confirm_delete(self, review) -> None:
        whose = "your review" if review["author"] == self.username else f"{review['author']}'s review"
        self.app.push_screen(
            ConfirmDialog(f"Delete {whose}?"),
            lambda ok: ok and self._run(lambda: query.delete_review(self.username, review["review_id"]),
                                        "Review deleted"),
        )
