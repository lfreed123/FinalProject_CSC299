// A tiny, dependency-free force-directed layout (Fruchterman–Reingold).
//
// It is a *pure function*: same nodes/edges in -> same positions out, with no
// randomness (initial positions are placed deterministically on a circle). That
// makes the node-link diagram reproducible and unit-testable, and keeps the web
// client lightweight (no D3 / graph library).

/**
 * Compute screen positions for a set of graph nodes.
 *
 * @param {Array<{id:number}>} nodes
 * @param {Array<{parent_id:number, child_id:number}>} edges
 * @param {{width?:number, height?:number, iterations?:number, padding?:number}} options
 * @returns {Map<number, {x:number, y:number}>} id -> position
 */
export function computeLayout(nodes, edges, options = {}) {
  const { width = 900, height = 600, iterations = 300, padding = 60 } = options;
  const count = nodes.length;

  if (count === 0) return new Map();

  const centerX = width / 2;
  const centerY = height / 2;

  if (count === 1) {
    return new Map([[nodes[0].id, { x: centerX, y: centerY }]]);
  }

  // Deterministic starting positions: evenly spaced on a circle.
  const positions = new Map();
  const startRadius = Math.min(width, height) / 3;
  nodes.forEach((node, index) => {
    const angle = (2 * Math.PI * index) / count;
    positions.set(node.id, {
      x: centerX + startRadius * Math.cos(angle),
      y: centerY + startRadius * Math.sin(angle),
    });
  });

  // Ideal edge length; repulsion and attraction are balanced around it.
  const k = Math.sqrt((width * height) / count);
  const repulsionForce = (distance) => (k * k) / distance;
  const attractionForce = (distance) => (distance * distance) / k;

  // Only keep edges whose endpoints both exist, so a stray edge can't crash us.
  const validEdges = edges
    .map((edge) => [edge.parent_id, edge.child_id])
    .filter(([a, b]) => positions.has(a) && positions.has(b));

  let temperature = width / 10;
  for (let step = 0; step < iterations; step++) {
    const displacement = new Map();
    nodes.forEach((node) => displacement.set(node.id, { x: 0, y: 0 }));

    // Repulsion: every pair of nodes pushes apart.
    for (let i = 0; i < count; i++) {
      for (let j = i + 1; j < count; j++) {
        const idA = nodes[i].id;
        const idB = nodes[j].id;
        const pa = positions.get(idA);
        const pb = positions.get(idB);
        const dx = pa.x - pb.x;
        const dy = pa.y - pb.y;
        const distance = Math.hypot(dx, dy) || 0.01;
        const force = repulsionForce(distance);
        const ux = dx / distance;
        const uy = dy / distance;
        const da = displacement.get(idA);
        const db = displacement.get(idB);
        da.x += ux * force;
        da.y += uy * force;
        db.x -= ux * force;
        db.y -= uy * force;
      }
    }

    // Attraction: connected nodes pull together.
    for (const [idA, idB] of validEdges) {
      const pa = positions.get(idA);
      const pb = positions.get(idB);
      const dx = pa.x - pb.x;
      const dy = pa.y - pb.y;
      const distance = Math.hypot(dx, dy) || 0.01;
      const force = attractionForce(distance);
      const ux = dx / distance;
      const uy = dy / distance;
      const da = displacement.get(idA);
      const db = displacement.get(idB);
      da.x -= ux * force;
      da.y -= uy * force;
      db.x += ux * force;
      db.y += uy * force;
    }

    // Move each node, but no further than the current temperature (simulated
    // annealing: large early moves settle into small late adjustments).
    nodes.forEach((node) => {
      const disp = displacement.get(node.id);
      const pos = positions.get(node.id);
      const length = Math.hypot(disp.x, disp.y) || 0.01;
      pos.x += (disp.x / length) * Math.min(length, temperature);
      pos.y += (disp.y / length) * Math.min(length, temperature);
    });

    temperature *= 0.95;
  }

  return fitToBox(positions, width, height, padding);
}

/** Rescale/translate all positions to fit neatly inside the drawing area. */
function fitToBox(positions, width, height, padding) {
  const values = [...positions.values()];
  const xs = values.map((p) => p.x);
  const ys = values.map((p) => p.y);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys);
  const maxY = Math.max(...ys);

  const spanX = maxX - minX || 1;
  const spanY = maxY - minY || 1;
  const scale = Math.min((width - 2 * padding) / spanX, (height - 2 * padding) / spanY);

  const fitted = new Map();
  for (const [id, pos] of positions) {
    fitted.set(id, {
      x: padding + (pos.x - minX) * scale,
      y: padding + (pos.y - minY) * scale,
    });
  }
  return fitted;
}
