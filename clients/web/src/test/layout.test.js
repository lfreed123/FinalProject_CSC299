import { describe, expect, it } from "vitest";

import { computeLayout } from "../layout";

const node = (id) => ({ id, name: `pkg-${id}`, version: "1.0.0", is_root: false });

describe("computeLayout", () => {
  it("returns no positions for an empty graph", () => {
    const positions = computeLayout([], []);
    expect(positions.size).toBe(0);
  });

  it("centers a single node", () => {
    const positions = computeLayout([node(1)], [], { width: 900, height: 600 });
    expect(positions.get(1)).toEqual({ x: 450, y: 300 });
  });

  it("places every node within the padded drawing area", () => {
    const nodes = [node(1), node(2), node(3), node(4)];
    const edges = [
      { id: 1, parent_id: 1, child_id: 2 },
      { id: 2, parent_id: 2, child_id: 3 },
      { id: 3, parent_id: 3, child_id: 4 },
    ];
    const width = 900;
    const height = 600;
    const padding = 60;

    const positions = computeLayout(nodes, edges, { width, height, padding });

    expect(positions.size).toBe(4);
    for (const { x, y } of positions.values()) {
      expect(x).toBeGreaterThanOrEqual(padding - 0.001);
      expect(x).toBeLessThanOrEqual(width - padding + 0.001);
      expect(y).toBeGreaterThanOrEqual(padding - 0.001);
      expect(y).toBeLessThanOrEqual(height - padding + 0.001);
      expect(Number.isFinite(x)).toBe(true);
      expect(Number.isFinite(y)).toBe(true);
    }
  });

  it("is deterministic — same input gives same output", () => {
    const nodes = [node(1), node(2), node(3)];
    const edges = [{ id: 1, parent_id: 1, child_id: 2 }];

    const first = computeLayout(nodes, edges);
    const second = computeLayout(nodes, edges);

    for (const id of [1, 2, 3]) {
      expect(second.get(id)).toEqual(first.get(id));
    }
  });

  it("separates unconnected nodes (repulsion spreads them out)", () => {
    const nodes = [node(1), node(2)];
    const positions = computeLayout(nodes, []);
    const a = positions.get(1);
    const b = positions.get(2);
    expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(1);
  });

  it("ignores edges that reference a missing node", () => {
    const nodes = [node(1), node(2)];
    const edges = [{ id: 1, parent_id: 1, child_id: 999 }];
    // Should not throw and should still position the real nodes.
    const positions = computeLayout(nodes, edges);
    expect(positions.size).toBe(2);
  });
});
