"""Entry point for `python -m clients.cli`.

Keeping this tiny (it just runs the Typer app) means the command surface lives
in main.py, where it can be imported and tested without launching a process.
"""

from clients.cli.main import app

if __name__ == "__main__":
    app()
