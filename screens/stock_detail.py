"""Stock detail: price history (chart + table) and future price predictions for one stock."""

import statistics
from datetime import timedelta

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Footer, Input, Static, TabbedContent, TabPane

import query
from components import AppScreen, IntervalPicker, NavBar, PriceChart, fmt_money, right


class StockDetailScreen(AppScreen):
    DEFAULT_CSS = """
    #stock-header { height: auto; margin: 1 2 0 2; padding: 0 1; border: round $primary; }
    #stock-error { margin: 1 2; color: $error; }
    #stock-tabs { height: 1fr; margin: 0 1; }
    #history-summary, #prediction-summary { height: auto; margin: 0 2; color: $text-muted; }
    #history-chart, #prediction-chart { height: 1fr; min-height: 10; margin: 0 1; }
    #history-table, #prediction-table { height: 10; margin: 0 1; }
    #prediction-notice { height: auto; margin: 0 2; color: $warning; text-style: italic; }
    #prediction-controls { height: auto; margin: 1 2 0 2; }
    #prediction-controls Static { width: auto; height: 3; content-align: left middle; margin-right: 1; }
    #prediction-days { width: 10; margin-right: 1; }
    """

    def __init__(self, symbol):
        super().__init__()
        self.symbol = symbol
        self.interval = None  # set once the user applies a date range
        self.ready = False  # False if the screen could not load (database down or unknown symbol)

    def compose(self) -> ComposeResult:
        yield NavBar(f"Stock — {self.symbol}")
        try:
            latest = query.get_latest_date()
            earliest = query.get_earliest_date(self.symbol)
        except query.DBError as e:
            yield Static(str(e), id="stock-error")
            yield Footer()
            return
        if earliest is None:
            yield Static(f"No data for {self.symbol}.", id="stock-error")
            yield Footer()
            return

        self.ready = True
        yield Static("", id="stock-header")
        with TabbedContent(id="stock-tabs"):
            with TabPane("History", id="tab-history"):
                yield IntervalPicker(latest, earliest)
                yield Static("Enter a date range and press Apply to see the price history.",
                             id="history-summary")
                yield PriceChart(id="history-chart")
                yield DataTable(id="history-table", zebra_stripes=True)
            with TabPane("Prediction", id="tab-prediction"):
                with Horizontal(id="prediction-controls"):
                    yield Static("Predict the next")
                    yield Input(str(query.PREDICTION_DAYS), type="integer", id="prediction-days")
                    yield Static("trading days")
                    yield Button("Predict", id="predict", variant="primary")
                yield Static("", id="prediction-summary")
                yield PriceChart(id="prediction-chart")
                yield DataTable(id="prediction-table", zebra_stripes=True)
                yield Static("For academic purposes only — not investment advice.", id="prediction-notice")
        yield Footer()

    def on_mount(self) -> None:
        if not self.ready:
            return
        self.query_one("#history-chart").display = False  # until a range is applied
        self.query_one("#history-table", DataTable).add_columns(
            "Date", "Open", "High", "Low", "Close", "Volume"
        )
        self.query_one("#prediction-table", DataTable).add_columns(
            "Date", "Predicted Close"
        )

    def load_data(self) -> None:
        if not self.ready:
            return
        latest = query.get_latest_price(self.symbol)
        header = f"[b]{self.symbol}[/b]    Last close [b]{fmt_money(latest['close'])}[/b] on {latest['date']}"
        if latest["prev_close"]:
            change = latest["close"] - latest["prev_close"]
            pct = change / latest["prev_close"] * 100
            colour, arrow = ("green", "▲") if change >= 0 else ("red", "▼")
            header += f"    [{colour}]{arrow} {change:+,.2f} ({pct:+.2f}%)[/] vs previous close"
        self.query_one("#stock-header", Static).update(header)
        if self.interval:
            self._show_history(*self.interval)
        self._predict()

    # -- history ------------------------------------------------------------

    def on_interval_picker_changed(self, event: IntervalPicker.Changed) -> None:
        self.interval = (event.start, event.end)
        self.safe(self._show_history, event.start, event.end)

    def _show_history(self, start, end) -> None:
        rows = query.get_stock_history(self.symbol, start, end)
        summary = self.query_one("#history-summary", Static)
        chart = self.query_one("#history-chart", PriceChart)
        table = self.query_one("#history-table", DataTable)
        table.clear()
        chart.display = True
        chart.show(
            [("Close", [r["date"] for r in rows], [r["close"] for r in rows], "cyan")],
            title=f"{self.symbol} close price, {start} → {end}",
        )
        if not rows:
            summary.update("No data in this range")
            return
        closes = [r["close"] for r in rows]
        first, last = closes[0], closes[-1]
        summary.update(
            f"{len(rows)} trading days    Min {fmt_money(min(closes))}    Max {fmt_money(max(closes))}    "
            f"Change {(last - first) / first * 100:+.2f}%    "
            f"Avg volume {statistics.mean(r['volume'] or 0 for r in rows):,.0f}"
        )
        for r in reversed(rows):  # newest first
            table.add_row(
                str(r["date"]),
                right(fmt_money(r["open"])),
                right(fmt_money(r["high"])),
                right(fmt_money(r["low"])),
                right(fmt_money(r["close"])),
                right(f"{r['volume']:,}" if r["volume"] is not None else "—"),
            )

    # -- prediction ---------------------------------------------------------

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "predict":
            self._predict()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "prediction-days":
            self._predict()

    def _predict(self) -> None:
        """Predict the number of trading days in the input (regression on the last 3 months)."""
        raw = self.query_one("#prediction-days", Input).value.strip()
        if not raw.isdigit() or not 1 <= int(raw) <= query.MAX_PREDICTION_DAYS:
            self.notify(f"Enter between 1 and {query.MAX_PREDICTION_DAYS} trading days", severity="error")
            return
        self.query_one("#prediction-chart").loading = True
        self._predict_worker(int(raw))

    @work(thread=True, exclusive=True)
    def _predict_worker(self, days) -> None:
        try:
            predictions = query.predict_prices(self.symbol, days)
            # Recent actual closes to draw before the prediction.
            lookback = min(252, max(60, 3 * days))
            end = query.get_latest_date()
            start = end - timedelta(days=lookback * 3 // 2)  # enough calendar days to cover `lookback` trading days
            history = query.get_stock_history(self.symbol, start, end)[-lookback:]
        except query.DBError as e:
            self.app.call_from_thread(self._prediction_failed, str(e))
            return
        self.app.call_from_thread(self._show_prediction, predictions, history)

    def _prediction_failed(self, message) -> None:
        self.query_one("#prediction-chart").loading = False
        self.notify(message, title="Database error", severity="error", timeout=8)

    def _show_prediction(self, predictions, history) -> None:
        self.query_one("#prediction-chart").loading = False
        chart = self.query_one("#prediction-chart", PriceChart)
        summary = self.query_one("#prediction-summary", Static)
        table = self.query_one("#prediction-table", DataTable)
        table.clear()
        if not predictions:
            chart.show([], empty_message="Not enough data to predict")
            summary.update(f"{self.symbol} has too little price history to make a prediction.")
            return

        dates = [p["date"] for p in predictions]
        chart.show(
            [
                ("Actual close", [r["date"] for r in history], [r["close"] for r in history], "cyan"),
                ("Predicted", dates, [p["predicted"] for p in predictions], "orange"),
            ],
            title=f"{self.symbol}: next {len(predictions)} trading days",
        )
        final = predictions[-1]
        summary.update(
            "Linear regression on the last 3 months    "
            f"Predicted close on {final['date']}: {fmt_money(final['predicted'])}"
        )
        for p in predictions:
            table.add_row(str(p["date"]), right(fmt_money(p["predicted"])))
