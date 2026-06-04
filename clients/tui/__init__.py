"""The DependenTree TUI (`python -m clients.tui`) — a Textual dashboard.

Like every DependenTree client it is *thin*: it makes HTTP requests and renders
the JSON it gets back. It reuses the CLI's DepTreeClient (the HTTP/contract
layer) and the CLI's pure formatting helpers, so there is exactly one place that
knows the REST contract and one place that knows how a component reads as text.
"""
