"""Entry point for `python -m clients.tui` — launches the dashboard.

Kept tiny so the app itself (app.py) can be imported and driven headlessly by
the tests without starting a real terminal session.
"""

from clients.tui.app import DashboardApp


def main() -> None:
    DashboardApp().run()


if __name__ == "__main__":
    main()
