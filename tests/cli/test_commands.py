"""End-to-end tests for the `deptree` commands.

These run the real Typer app with Typer's CliRunner, but swap the API client's
factory (`_make_client`) for one wired to the MockTransport fake backend. So a
test invokes `deptree check ...` exactly as a user would and asserts on the text
printed to stdout — given a known backend JSON response. That's the contract,
checked all the way through the command layer.
"""

from __future__ import annotations

from typer.testing import CliRunner

from clients.cli import main

runner = CliRunner()


def _patch_client(monkeypatch, client):
    """Make every command use `client` instead of opening a real connection."""
    monkeypatch.setattr(main, "_make_client", lambda api_url: client)


def test_add_command_prints_confirmation(monkeypatch, fake_backend, component_json):
    created = component_json(id=7, name="payment-service", version="1.2.0")
    client, _ = fake_backend({("POST", "/components"): (201, created)})
    _patch_client(monkeypatch, client)

    result = runner.invoke(
        main.app,
        ["add", "--name", "payment-service", "--version", "1.2.0"],
    )

    assert result.exit_code == 0, result.output
    assert "Added pypi component payment-service@1.2.0 as #7." in result.output


def test_add_command_reports_conflict_with_nonzero_exit(monkeypatch, fake_backend):
    client, _ = fake_backend(
        {("POST", "/components"): (409, {"detail": "component already exists"})}
    )
    _patch_client(monkeypatch, client)

    result = runner.invoke(
        main.app, ["add", "--name", "requests", "--version", "2.28.0"]
    )

    assert result.exit_code == 1
    assert "already exists" in result.output


def test_check_command_renders_impact(monkeypatch, fake_backend, component_json):
    graph = {
        "nodes": [component_json(id=1, name="payment-service", version="1.2.0")],
        "edges": [],
    }
    traversal = {
        "root": component_json(id=1, name="payment-service", version="1.2.0"),
        "direction": "upstream",
        "nodes": [
            {
                **component_json(id=2, name="checkout-service", version="3.1.0"),
                "depth": 1,
            },
            {**component_json(id=3, name="web-frontend", version="8.0.0"), "depth": 2},
        ],
        "edges": [],
    }
    client, requests = fake_backend(
        {
            ("GET", "/graph"): (200, graph),
            ("GET", "/components/1/traverse"): (200, traversal),
        }
    )
    _patch_client(monkeypatch, client)

    result = runner.invoke(main.app, ["check", "--name", "payment-service"])

    assert result.exit_code == 0, result.output
    assert "2 components depend on it" in result.output
    assert "checkout-service@3.1.0" in result.output
    assert "(2 hops)" in result.output
    # The impact view must walk the graph upstream.
    traverse_request = requests[-1]
    assert traverse_request.url.params["direction"] == "upstream"


def test_check_command_ambiguous_name_asks_for_version(
    monkeypatch, fake_backend, component_json
):
    graph = {
        "nodes": [
            component_json(id=1, name="payment-service", version="1.2.0"),
            component_json(id=2, name="payment-service", version="1.3.0"),
        ],
        "edges": [],
    }
    client, _ = fake_backend({("GET", "/graph"): (200, graph)})
    _patch_client(monkeypatch, client)

    result = runner.invoke(main.app, ["check", "--name", "payment-service"])

    assert result.exit_code == 1
    assert "ambiguous" in result.output
    assert "1.2.0" in result.output and "1.3.0" in result.output


def test_check_command_unknown_name_is_clean_error(monkeypatch, fake_backend):
    client, _ = fake_backend({("GET", "/graph"): (200, {"nodes": [], "edges": []})})
    _patch_client(monkeypatch, client)

    result = runner.invoke(main.app, ["check", "--name", "ghost-service"])

    assert result.exit_code == 1
    assert "no component named 'ghost-service'" in result.output


def test_check_command_with_dependencies_flag_walks_downstream(
    monkeypatch, fake_backend, component_json
):
    graph = {
        "nodes": [component_json(id=1, name="payment-service", version="1.2.0")],
        "edges": [],
    }
    traversal = {
        "root": component_json(id=1, name="payment-service", version="1.2.0"),
        "direction": "downstream",
        "nodes": [],
        "edges": [],
    }
    client, requests = fake_backend(
        {
            ("GET", "/graph"): (200, graph),
            ("GET", "/components/1/traverse"): (200, traversal),
        }
    )
    _patch_client(monkeypatch, client)

    result = runner.invoke(
        main.app, ["check", "--name", "payment-service", "--dependencies"]
    )

    assert result.exit_code == 0, result.output
    assert requests[-1].url.params["direction"] == "downstream"


def test_impact_command_renders_report(monkeypatch, fake_backend, component_json):
    graph = {
        "nodes": [component_json(id=1, name="libcore", version="2.0.0")],
        "edges": [],
    }
    traversal = {
        "root": component_json(id=1, name="libcore", version="2.0.0"),
        "direction": "upstream",
        "nodes": [
            {
                **component_json(
                    id=2, name="checkout-service", version="3.1.0", is_root=True
                ),
                "depth": 1,
            },
            {**component_json(id=3, name="auth-lib", version="1.0.0"), "depth": 2},
        ],
        "edges": [],
    }
    client, requests = fake_backend(
        {
            ("GET", "/graph"): (200, graph),
            ("GET", "/components/1/traverse"): (200, traversal),
        }
    )
    _patch_client(monkeypatch, client)

    result = runner.invoke(main.app, ["impact", "--name", "libcore"])

    assert result.exit_code == 0, result.output
    assert "# Dependency Impact Report — libcore@2.0.0" in result.output
    assert "**Risk tier:** High" in result.output
    assert "**Microservices affected:** 1" in result.output
    assert "checkout-service@3.1.0` — 1 hop" in result.output
    # Impact is the upstream blast radius, never the library's own dependencies.
    assert requests[-1].url.params["direction"] == "upstream"


def test_impact_command_writes_to_file(
    monkeypatch, fake_backend, component_json, tmp_path
):
    graph = {
        "nodes": [component_json(id=1, name="libcore", version="2.0.0")],
        "edges": [],
    }
    traversal = {
        "root": component_json(id=1, name="libcore", version="2.0.0"),
        "direction": "upstream",
        "nodes": [],
        "edges": [],
    }
    client, _ = fake_backend(
        {
            ("GET", "/graph"): (200, graph),
            ("GET", "/components/1/traverse"): (200, traversal),
        }
    )
    _patch_client(monkeypatch, client)
    report_path = tmp_path / "impact.md"

    result = runner.invoke(
        main.app, ["impact", "--name", "libcore", "--output", str(report_path)]
    )

    assert result.exit_code == 0, result.output
    assert report_path.exists()
    contents = report_path.read_text(encoding="utf-8")
    assert "# Dependency Impact Report — libcore@2.0.0" in contents
    # Nothing depends on it -> the report says so and the tier is the lowest.
    assert "**Risk tier:** Low" in contents
    assert "safe to release in isolation" in contents
    assert f"to {report_path}." in result.output


def test_list_command_renders_graph(monkeypatch, fake_backend, component_json):
    graph = {
        "nodes": [
            component_json(id=1, name="payment-service", version="1.2.0", is_root=True),
            component_json(id=2, name="postgres-driver", version="5.0.0"),
        ],
        "edges": [
            {
                "id": 1,
                "parent_id": 1,
                "child_id": 2,
                "dep_type": "runtime",
                "version_constraint": None,
            }
        ],
    }
    client, _ = fake_backend({("GET", "/graph"): (200, graph)})
    _patch_client(monkeypatch, client)

    result = runner.invoke(main.app, ["list"])

    assert result.exit_code == 0, result.output
    assert "payment-service@1.2.0 (root)" in result.output
    assert "payment-service@1.2.0 -> postgres-driver@5.0.0  (runtime)" in result.output


def test_backend_down_is_reported_cleanly(monkeypatch, fake_backend):
    import httpx

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    client, _ = fake_backend({("GET", "/graph"): refuse})
    _patch_client(monkeypatch, client)

    result = runner.invoke(main.app, ["list"])

    assert result.exit_code == 1
    assert "could not reach the backend" in result.output
