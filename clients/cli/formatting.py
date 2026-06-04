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
