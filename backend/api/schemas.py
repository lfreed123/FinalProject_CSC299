"""Request/response models for the REST API.

These Pydantic models are the API's *contract*: they define exactly what the
clients send and receive as JSON. Keeping them here (separate from the route
handlers and the storage layer) means the shape of the API is documented in one
place — and FastAPI uses them to validate input and generate the /docs page.

The `*Create` models are inputs (what a client POSTs); the others are outputs
(what the API returns).
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

# Dependency kinds accepted by the schema's CHECK constraint. Mirrored here so a
# bad value is rejected at the API boundary with a clear 422, rather than
# slipping through to a database IntegrityError.
DepType = Literal["runtime", "dev", "optional", "build"]

# Input string fields are bounded at the API boundary (audit finding M1): the
# write routes are unauthenticated, so an empty/whitespace value must not create
# a junk node, and an unbounded one must not become a storage/memory amplifier.
# strip_whitespace + min_length=1 reject blanks; max_length caps the size. A
# violation is a clean 422 before the value ever reaches the storage layer.
#   * RequiredText — identifier-ish fields (ecosystem, name, version).
#   * OptionalText — free-form, may be omitted/null, but still length-capped.
RequiredText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
]
OptionalText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)
]


class ComponentCreate(BaseModel):
    """Body of POST /components — one package at one version."""

    ecosystem: RequiredText
    name: RequiredText
    version: RequiredText
    purl: OptionalText | None = None
    is_root: bool = False


class Component(BaseModel):
    """A component as returned by the API (a node in the graph)."""

    id: int
    ecosystem: str
    name: str
    version: str
    purl: str | None = None
    is_root: bool


class DependencyCreate(BaseModel):
    """Body of POST /dependencies — an edge: parent depends on child."""

    parent_id: int
    child_id: int
    dep_type: DepType = "runtime"
    version_constraint: OptionalText | None = None


class Dependency(BaseModel):
    """A dependency edge as returned by the API."""

    id: int
    parent_id: int
    child_id: int
    dep_type: str
    version_constraint: str | None = None


class Graph(BaseModel):
    """The whole dependency graph: every node plus every edge."""

    nodes: list[Component]
    edges: list[Dependency]


class Direction(str, Enum):
    """Which way to walk the graph from a starting component.

    downstream = its dependencies (what it depends on);
    upstream   = its impacts (what depends on it).
    """

    downstream = "downstream"
    upstream = "upstream"


class ReachableComponent(Component):
    """A component reached during a traversal, tagged with its distance (in
    hops) from the starting component."""

    depth: int


class TraversalResult(BaseModel):
    """The result of tracing the graph from one component in one direction."""

    root: Component
    direction: Direction
    nodes: list[ReachableComponent]
    edges: list[Dependency]
