"""Entry point: python main.py"""

from textual.app import App

from screens.home import HomeScreen
from screens.login import LoginScreen


class StockApp(App):
    TITLE = "Stock Social Network"

    def __init__(self):
        super().__init__()
        self.user = None  # {"user_id", "username"} once logged in

    def on_mount(self) -> None:
        self.push_screen(LoginScreen())

    def go_home(self) -> None:
        """Pop back to the Home screen."""
        if not any(isinstance(s, HomeScreen) for s in self.screen_stack):
            return
        while not isinstance(self.screen, HomeScreen):
            self.pop_screen()

    def logout(self) -> None:
        """Clear the session and return to the Login screen."""
        self.user = None
        while len(self.screen_stack) > 2:  # keep the default screen + Home
            self.pop_screen()
        self.switch_screen(LoginScreen())


if __name__ == "__main__":
    StockApp().run()
