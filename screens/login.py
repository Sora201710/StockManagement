"""S1 — Login / Register screen."""

import re

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Static

import query
from screens.home import HomeScreen

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")
MIN_PASSWORD = 8


class LoginScreen(Screen):
    BINDINGS = [Binding("q", "app.quit", "Quit")]

    DEFAULT_CSS = """
    LoginScreen {
        align: center middle;
    }
    #login-box {
        width: 52;
        height: auto;
        border: round $primary;
        padding: 1 3;
    }
    #login-title {
        width: 100%;
        text-align: center;
        text-style: bold;
        margin-bottom: 1;
    }
    #login-box Input { margin-bottom: 1; }
    #login-buttons {
        height: auto;
        align: center middle;
    }
    #login-buttons Button { margin: 0 1; }
    #login-status {
        width: 100%;
        text-align: center;
        height: auto;
        margin-top: 1;
    }
    #login-hint {
        width: 100%;
        text-align: center;
        color: $text-muted;
        margin-top: 1;
    }
    """

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="login-box"):
            yield Static("Stock Social Network", id="login-title")
            yield Input(placeholder="Username", id="username")
            yield Input(placeholder="Password", password=True, id="password")
            with Horizontal(id="login-buttons"):
                yield Button("Login", id="login", variant="primary")
                yield Button("Register", id="register", variant="success")
            yield Static("", id="login-status")
            yield Static("Demo account: demo / demo1234", id="login-hint")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#username", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "username":
            self.query_one("#password", Input).focus()
        else:
            self.login()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "login":
            self.login()
        elif event.button.id == "register":
            self.register()

    def _credentials(self):
        username = self.query_one("#username", Input).value.strip()
        password = self.query_one("#password", Input).value
        if not username or not password:
            self._status("Fields cannot be empty", error=True)
            return None
        return username, password

    def _status(self, message, error=False):
        status = self.query_one("#login-status", Static)
        status.update(message)
        status.styles.color = "red" if error else "green"

    def login(self) -> None:
        creds = self._credentials()
        if creds is None:
            return
        user = query.authenticate(*creds)
        if user is None:
            self._status("Invalid username or password", error=True)
            return
        self.app.user = user
        self.app.switch_screen(HomeScreen())

    def register(self) -> None:
        creds = self._credentials()
        if creds is None:
            return
        username, password = creds
        if not USERNAME_RE.match(username):
            self._status("Username: 3–30 letters, digits or _", error=True)
            return
        if len(password) < MIN_PASSWORD:
            self._status(f"Password must be at least {MIN_PASSWORD} characters", error=True)
            return
        try:
            query.register_user(username, password)
        except ValueError as e:
            self._status(str(e), error=True)
            return
        self.query_one("#password", Input).value = ""
        self.query_one("#password", Input).focus()
        self._status("Account created, you can now log in")
