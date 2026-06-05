"""`deptree` — the DependenTree command-line client.

This module only wires command-line options to the API client and the
formatting functions. It contains no business logic and no HTTP details: it
reads options, calls one api_client method, prints one formatted string, and
turns any ApiError into a clean message + non-zero exit code.

Run it with:
    python -m clients.cli --help
    python -m clients.cli add --name payment-service --version 1.2.0
    python -m clients.cli check --name payment-service
"""

from __future__ import annotations

import os
from pathlib import Path

import typer

from clients.cli import formatting
from clients.cli.api_client import (
    DEFAULT_API_URL,
    DEPENDENCIES,
    IMPACT,
    ApiError,
    DepTreeClient,
)

app = typer.Typer(
    name="deptree",
    help="Talk to a running DependenTree backend: add components and trace impact.",
    no_args_is_help=True,
    add_completion=False,
)


def _make_client(api_url: str) -> DepTreeClient:
    """Build the API client. A seam: tests monkeypatch this to inject a mock."""
    return DepTreeClient(base_url=api_url)


def _api_url_from_env() -> str:
    """Default backend URL, overridable via the DEPTREE_API_URL env var."""
    return os.environ.get("DEPTREE_API_URL", DEFAULT_API_URL)


@app.callback()
def main(
    ctx: typer.Context,
    api_url: str = typer.Option(
        _api_url_from_env,
        "--api-url",
        help="Base URL of the backend (or set DEPTREE_API_URL).",
    ),
) -> None:
    """Store shared options so each command can build a client from them."""
    ctx.obj = {"api_url": api_url}


def _fail(message: str) -> None:
    """Print an error to stderr and exit non-zero — the CLI's failure path."""
    typer.secho(f"Error: {message}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


@app.command()
def add(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Component (package) name."),
    version: str = typer.Option(..., "--version", help="Exact version, e.g. 1.2.0."),
    ecosystem: str = typer.Option(
        "pypi", "--ecosystem", help="Ecosystem the component belongs to."
    ),
    purl: str | None = typer.Option(None, "--purl", help="Optional Package URL."),
    is_root: bool = typer.Option(
        False, "--root/--no-root", help="Mark this as the scanned project itself."
    ),
) -> None:
    """Add a component (a package at a specific version) to the graph."""
    with _make_client(ctx.obj["api_url"]) as client:
        try:
            component = client.add_component(
                ecosystem=ecosystem,
                name=name,
                version=version,
                purl=purl,
                is_root=is_root,
            )
        except ApiError as exc:
            _fail(str(exc))
    typer.echo(formatting.format_added_component(component))


@app.command()
def check(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Component name to check."),
    version: str | None = typer.Option(
        None, "--version", help="Pin to one version (needed if the name is ambiguous)."
    ),
    show_dependencies: bool = typer.Option(
        False,
        "--dependencies",
        help="Instead of impact, show what this component depends on.",
    ),
) -> None:
    """Show the downstream impact of a component: everything that depends on it.

    With --dependencies, show the other direction (what it depends on) instead.
    """
    with _make_client(ctx.obj["api_url"]) as client:
        try:
            component = _resolve_one(client, name, version)
            direction = DEPENDENCIES if show_dependencies else IMPACT
            traversal = client.traverse(component["id"], direction)
        except ApiError as exc:
            _fail(str(exc))
    typer.echo(formatting.format_impact(traversal))


@app.command()
def impact(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Core library to assess."),
    version: str | None = typer.Option(
        None, "--version", help="Pin to one version (needed if the name is ambiguous)."
    ),
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write the markdown report to this file instead of printing it.",
    ),
) -> None:
    """Write a markdown impact report for a core library: which dependent
    microservices break if it ships a breaking change.

    Reuses the same upstream blast-radius the `check` command walks, then scores
    the risk and renders it as a developer-facing report.
    """
    with _make_client(ctx.obj["api_url"]) as client:
        try:
            component = _resolve_one(client, name, version)
            traversal = client.traverse(component["id"], IMPACT)
        except ApiError as exc:
            _fail(str(exc))
    report = formatting.format_impact_report(traversal)

    if output is None:
        typer.echo(report)
        return

    try:
        output.write_text(report, encoding="utf-8")
    except OSError as exc:
        _fail(f"could not write report to {output}: {exc}")
    typer.echo(
        f"Wrote impact report for {formatting.component_label(component)} to {output}."
    )


@app.command()
def link(
    ctx: typer.Context,
    parent_name: str = typer.Option(..., "--parent-name", help="Dependent component."),
    child_name: str = typer.Option(..., "--child-name", help="Depended-on component."),
    parent_version: str | None = typer.Option(
        None, "--parent-version", help="Pin the parent if its name is ambiguous."
    ),
    child_version: str | None = typer.Option(
        None, "--child-version", help="Pin the child if its name is ambiguous."
    ),
    dep_type: str = typer.Option(
        "runtime", "--dep-type", help="runtime | dev | optional | build."
    ),
) -> None:
    """Map a dependency edge: parent depends on child."""
    with _make_client(ctx.obj["api_url"]) as client:
        try:
            parent = _resolve_one(client, parent_name, parent_version)
            child = _resolve_one(client, child_name, child_version)
            edge = client.map_dependency(
                parent_id=parent["id"], child_id=child["id"], dep_type=dep_type
            )
        except ApiError as exc:
            _fail(str(exc))
    typer.echo(formatting.format_added_dependency(edge, parent, child))


@app.command(name="list")
def list_graph(ctx: typer.Context) -> None:
    """List every component and dependency currently in the graph."""
    with _make_client(ctx.obj["api_url"]) as client:
        try:
            graph = client.list_graph()
        except ApiError as exc:
            _fail(str(exc))
    typer.echo(formatting.format_graph(graph))


def _resolve_one(client: DepTreeClient, name: str, version: str | None) -> dict:
    """Find exactly one component by name, or fail with a helpful message.

    A bare name can match several stored versions; rather than silently guess,
    we tell the user which versions exist and ask them to pin one with --version.
    """
    matches = client.find_components_by_name(name, version)
    if not matches:
        pinned = f" version {version}" if version else ""
        raise ApiError(f"no component named '{name}'{pinned}")
    if len(matches) > 1:
        versions = ", ".join(sorted(match["version"] for match in matches))
        raise ApiError(
            f"'{name}' is ambiguous — versions found: {versions}. "
            f"Re-run with --version to pick one."
        )
    return matches[0]


if __name__ == "__main__":
    app()
