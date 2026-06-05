"""Tests for input bounds on the write routes (audit finding M1).

The POST routes are unauthenticated, so the schema must reject empty, blank, and
oversized string fields with a clean 422 instead of storing a junk or unbounded
node. These pin that boundary down; the toxic suite covers malformed/typed input
and SQL-injection inertness separately.
"""

from __future__ import annotations

import pytest

# Field bounds, mirrored from backend/api/schemas.py.
REQUIRED_MAX = 256
OPTIONAL_MAX = 512


def _component(**overrides) -> dict:
    payload = {"ecosystem": "pypi", "name": "requests", "version": "2.28.0"}
    payload.update(overrides)
    return payload


@pytest.mark.parametrize("field", ["ecosystem", "name", "version"])
@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_blank_required_field_is_rejected(client, field, value):
    """Empty or whitespace-only required fields are a clean 422, not a junk row."""
    response = client.post("/components", json=_component(**{field: value}))
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("field", ["ecosystem", "name", "version"])
def test_oversized_required_field_is_rejected(client, field):
    response = client.post(
        "/components", json=_component(**{field: "x" * (REQUIRED_MAX + 1)})
    )
    assert response.status_code == 422, response.text


def test_oversized_optional_purl_is_rejected(client):
    response = client.post(
        "/components", json=_component(purl="p" * (OPTIONAL_MAX + 1))
    )
    assert response.status_code == 422, response.text


def test_surrounding_whitespace_is_trimmed_before_storage(client):
    """A valid-but-padded value is accepted and stored trimmed."""
    response = client.post("/components", json=_component(name="  requests  "))
    assert response.status_code == 201, response.text
    assert response.json()["name"] == "requests"


def test_oversized_dependency_constraint_is_rejected(client):
    parent = client.post("/components", json=_component(name="parent")).json()
    child = client.post("/components", json=_component(name="child")).json()
    response = client.post(
        "/dependencies",
        json={
            "parent_id": parent["id"],
            "child_id": child["id"],
            "version_constraint": "v" * (OPTIONAL_MAX + 1),
        },
    )
    assert response.status_code == 422, response.text
