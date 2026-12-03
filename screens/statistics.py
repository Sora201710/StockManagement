"""S7 — Statistics: COV, Beta and the covariance/correlation matrix of a portfolio or stock list."""

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Footer, Label, Select, Static

import query
from components import AppScreen, IntervalPicker, NavBar, right

MATRIX_KINDS = [("Correlation", "correlation"), ("Covariance", "covariance")]


def _strength_style(corr):
    """Colour for a matrix cell by correlation strength: strong positive red, strong negative green."""
    if corr >= 0.6:
        return "bold red"
    if corr >= 0.3:
        return "red"
    if corr <= -0.6:
        return "bold green"
    if corr <= -0.3:
        return "green"
    return ""


def _fmt(value, pattern):
    """Format a statistic; "—" when there wasn't enough data to compute it."""
    return "—" if value is None else pattern.format(value)


class StatisticsScreen(AppScreen):
    """subject_type is "portfolio" or "stock_list"."""

    DEFAULT_CSS = """
    #stats-status { height: auto; margin: 1 2 0 2; color: $text-muted; }
    #stats-results { height: 1fr; margin: 0 2; }
    .stats-heading { height: auto; margin-top: 1; text-style: bold; }
    #stats-stocks { height: auto; max-height: 12; }
    #matrix-header { height: auto; margin-top: 1; }
    #matrix-header Label { width: 1fr; height: 3; content-align: left middle; text-style: bold; }
    #matrix-kind { width: 22; }
    #stats-matrix { height: 1fr; }
    #matrix-note { height: auto; color: $text-muted; }
    #stats-actions { height: auto; margin: 1 2; }
    #stats-actions Button { margin-right: 1; }
    """

    def __init__(self, subject_type, subject_id):
        super().__init__()
        self.subject_type = subject_type
        self.subject_id = subject_id
        self.interval = None
        self.result = None

    def compose(self) -> ComposeResult:
        yield NavBar("Statistics")
        yield IntervalPicker(query.get_latest_date(), query.get_earliest_date(), default="1Y")
        yield Static("", id="stats-status")
        with Vertical(id="stats-results"):
            yield Static("Per-stock statistics (close prices; Beta vs. equal-weighted market)", classes="stats-heading")
            yield DataTable(id="stats-stocks", zebra_stripes=True)
            with Horizontal(id="matrix-header"):
                yield Label("Matrix of daily returns")
                yield Select(MATRIX_KINDS, allow_blank=False, id="matrix-kind")
            yield DataTable(id="stats-matrix")
            yield Static("", id="matrix-note")
        with Horizontal(id="stats-actions"):
            yield Button("Compute / Refresh", id="compute", variant="primary")
            yield Button("Force Recompute", id="force", variant="warning")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#stats-stocks", DataTable).add_columns(
            "Symbol", "Shares", "Mean Close", "Std Dev", "Coeff. of Variation", "Beta", "# Obs"
        )

    # -- computing ----------------------------------------------------------

    def load_data(self) -> None:
        if self.interval:
            self.compute()

    def on_interval_picker_changed(self, event: IntervalPicker.Changed) -> None:
        self.interval = (event.start, event.end)
        self.compute()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id in ("compute", "force") and self.interval:
            self.compute(force=event.button.id == "force")

    def compute(self, force=False) -> None:
        self.query_one("#stats-results").loading = True
        self.query_one("#stats-status", Static).update("Computing…")
        self._compute_worker(*self.interval, force)

    @work(thread=True, exclusive=True)
    def _compute_worker(self, start, end, force) -> None:
        try:
            result = query.get_statistics(
                self.app.user["username"], self.subject_type, self.subject_id, start, end, force
            )
        except (ValueError, query.DBError) as e:
            self.app.call_from_thread(self._show_error, str(e))
            return
        self.app.call_from_thread(self._show_result, result, start, end)

    def _show_error(self, message) -> None:
        self.query_one("#stats-results").loading = False
        self.query_one("#stats-status", Static).update(f"[red]{message}[/red]")
        self.query_one("#stats-stocks", DataTable).clear()
        self.query_one("#stats-matrix", DataTable).clear(columns=True)
        self.query_one("#matrix-note", Static).update("")

    def _show_result(self, result, start, end) -> None:
        self.result = result
        self.query_one("#stats-results").loading = False
        self.query_one(NavBar).set_title(f"Statistics — {result['name']}")
        origin = "cached" if result["cached"] else "freshly computed"
        self.query_one("#stats-status", Static).update(
            f"{start} → {end}    Computed at {result['computed_at']:%Y-%m-%d %H:%M:%S} ({origin})"
        )

        table = self.query_one("#stats-stocks", DataTable)
        table.clear()
        for s in result["stocks"]:
            table.add_row(
                s["symbol"],
                right(s["shares"]),
                right(_fmt(s["mean_close"], "${:,.2f}")),
                right(_fmt(s["std_dev"], "${:,.2f}")),
                right(_fmt(s["cov"], "{:.4f}")),
                right(_fmt(s["beta"], "{:.3f}")),
                right(s["observations"]),
            )
        self._show_matrix()

    # -- matrix -------------------------------------------------------------

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "matrix-kind" and self.result:
            self._show_matrix()

    def _show_matrix(self) -> None:
        kind = self.query_one("#matrix-kind", Select).value
        symbols = self.result["symbols"]
        matrix = self.query_one("#stats-matrix", DataTable)
        note = self.query_one("#matrix-note", Static)
        matrix.clear(columns=True)
        if not symbols:
            subject = "portfolio" if self.subject_type == "portfolio" else "list"
            note.update(f"This {subject} has no stocks yet, so there is nothing to compare.")
            return
        matrix.add_columns("", *symbols)
        for a in symbols:
            cells = []
            for b in symbols:
                value = self.result[kind].get((a, b))
                text = _fmt(value, "{:+.3f}" if kind == "correlation" else "{:.2e}")
                corr = self.result["correlation"].get((a, b))
                style = "dim" if a == b or corr is None else _strength_style(corr)
                cells.append(Text(text, style=style, justify="right"))
            matrix.add_row(Text(a, style="bold"), *cells)
        note.update(
            "Only one stock: the matrix is just its own value." if len(symbols) == 1
            else "Colour shows correlation strength: red = move together, green = move opposite."
        )
