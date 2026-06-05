"""Render backend JSON as human-readable text.

Every function here is pure: it takes plain dicts (already parsed from the
backend's JSON) and returns a string. No HTTP, no I/O, no globals. That makes
the CLI's output trivial to test — feed in a sample backend payload, assert on
the text — which is exactly what the contract tests do.
"""

from __future__ import annotations


def component_label(component: dict) -> str:
    """A short, stable label for a component: 'name@version'."""
    return f"{component['name']}@{component['version']}"


def format_added_component(component: dict) -> str:
    """Confirmation line for `deptree add`."""
    root_note = " (root)" if component.get("is_root") else ""
    return (
        f"Added {component['ecosystem']} component "
        f"{component_label(component)}{root_note} as #{component['id']}."
    )


def format_added_dependency(edge: dict, parent: dict, child: dict) -> str:
    """Confirmation line for `deptree link`."""
    return (
        f"Linked {component_label(parent)} -> {component_label(child)} "
        f"({edge['dep_type']}) as edge #{edge['id']}."
    )


def _hops(depth: int) -> str:
    """'1 hop' / '3 hops' — the distance from the starting component."""
    return f"{depth} hop" if depth == 1 else f"{depth} hops"


def format_impact(traversal: dict) -> str:
    """Render a `deptree check` result: what depends on the named component.

    `traversal` is the backend's TraversalResult. Its `nodes` are the dependent
    components (each tagged with `depth`), already sorted by the backend.
    """
    root_label = component_label(traversal["root"])
    nodes = traversal["nodes"]

    if not nodes:
        return (
            f"Impact of {root_label} — nothing depends on it. "
            f"Safe to change in isolation."
        )

    count = len(nodes)
    noun = "component depends" if count == 1 else "components depend"
    lines = [f"Impact of {root_label} — {count} {noun} on it:", ""]

    # Pad the labels so the "(N hops)" column lines up and stays scannable.
    width = max(len(component_label(node)) for node in nodes)
    for node in nodes:
        label = component_label(node)
        lines.append(f"  {label:<{width}}   ({_hops(node['depth'])})")
    return "\n".join(lines)


def _impact_metrics(nodes: list[dict]) -> dict:
    """Derive the risk metrics for a library from its upstream dependents.

    `nodes` are the components that depend on the library (each tagged with
    `depth` and `is_root` by the backend's traversal). Everything here is a
    count over that list — no graph walking, the backend already did that.
    """
    return {
        # everything that transitively depends on the library
        "blast_radius": len(nodes),
        # immediate dependents (one hop away)
        "direct_dependents": sum(1 for node in nodes if node["depth"] == 1),
        # dependents that are scanned projects — the microservices that break
        "affected_services": sum(1 for node in nodes if node.get("is_root")),
    }


def _risk_score(metrics: dict) -> int:
    """A single comparable number. Weights services heavily, since a broken
    microservice is the outcome developers actually care about."""
    return (
        metrics["affected_services"] * 10
        + metrics["blast_radius"]
        + metrics["direct_dependents"]
    )


def _risk_tier(metrics: dict) -> str:
    """Bucket the risk for an at-a-glance verdict. First match wins."""
    if metrics["affected_services"] >= 3 or metrics["blast_radius"] >= 10:
        return "Critical"
    if metrics["affected_services"] >= 1:
        return "High"
    if metrics["blast_radius"] >= 3:
        return "Medium"
    return "Low"


def _methodology_lines() -> list[str]:
    """The footer that makes the numbers above transparent and reproducible."""
    return [
        "## Methodology",
        "",
        "Blast radius = transitive **upstream** dependents (components that depend "
        "on this one). Risk score = `affected_services * 10 + blast_radius + "
        "direct_dependents`. Tiers: Critical (>=3 services or blast radius >=10), "
        "High (>=1 service), Medium (blast radius >=3), Low otherwise.",
    ]


def format_impact_report(traversal: dict) -> str:
    """Render a markdown impact report for one library (`deptree impact`).

    `traversal` is the backend's upstream TraversalResult: `root` is the library
    under scrutiny and `nodes` are the components that depend on it. The report
    warns which dependent microservices break if the library ships a breaking
    change. Pure: it returns the markdown string; the caller prints or saves it.
    """
    root_label = component_label(traversal["root"])
    nodes = traversal["nodes"]
    metrics = _impact_metrics(nodes)

    lines = [
        f"# Dependency Impact Report — {root_label}",
        "",
        "_Source: DependenTree graph (upstream blast radius)._",
        "",
        "## Risk summary",
        "",
        f"- **Risk tier:** {_risk_tier(metrics)}",
        f"- **Risk score:** {_risk_score(metrics)}",
        f"- **Direct dependents:** {metrics['direct_dependents']}",
        f"- **Blast radius (transitive dependents):** {metrics['blast_radius']}",
        f"- **Microservices affected:** {metrics['affected_services']}",
        "",
    ]

    if not nodes:
        lines += [
            f"Nothing depends on {root_label}. A breaking change here is safe to "
            "release in isolation.",
            "",
        ]
        return "\n".join(lines + _methodology_lines())

    services = [node for node in nodes if node.get("is_root")]
    lines += [
        f"## Microservices that break if {root_label} ships a breaking change",
        "",
    ]
    if services:
        lines += [
            f"- `{component_label(node)}` — {_hops(node['depth'])}" for node in services
        ]
    else:
        lines.append(
            "- None of the dependents are marked as services (`is_root`); "
            "see all transitive dependents below."
        )
    lines.append("")

    lines += [f"## All transitive dependents ({len(nodes)})", ""]
    for node in nodes:
        service_note = " — service" if node.get("is_root") else ""
        lines.append(
            f"- `{component_label(node)}` — {_hops(node['depth'])}{service_note}"
        )
    lines.append("")

    return "\n".join(lines + _methodology_lines())


def format_graph(graph: dict) -> str:
    """Render the whole graph (`deptree list`) as nodes plus edges.

    Edges store integer ids; we resolve them back to 'name@version' labels so a
    human can actually read the relationships.
    """
    nodes = graph["nodes"]
    edges = graph["edges"]

    if not nodes:
        return "The graph is empty. Add a component with: deptree add ..."

    label_by_id = {node["id"]: component_label(node) for node in nodes}

    lines = [f"Components ({len(nodes)}):"]
    for node in nodes:
        root_note = " (root)" if node.get("is_root") else ""
        lines.append(f"  #{node['id']}  {component_label(node)}{root_note}")

    lines.append("")
    if edges:
        lines.append(f"Dependencies ({len(edges)}):")
        for edge in edges:
            parent = label_by_id.get(edge["parent_id"], f"#{edge['parent_id']}")
            child = label_by_id.get(edge["child_id"], f"#{edge['child_id']}")
            lines.append(f"  {parent} -> {child}  ({edge['dep_type']})")
    else:
        lines.append("Dependencies (0): none yet.")

    return "\n".join(lines)
