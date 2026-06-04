import { useMemo, useState } from "react";

import { computeLayout } from "./layout";

const WIDTH = 900;
const HEIGHT = 600;

// Renders the component graph as an SVG node-link diagram. Edges point from a
// component to the component it depends on (parent -> child). Hovering a node
// highlights the edges touching it, so you can trace relationships.
export default function GraphView({ graph }) {
  const { nodes, edges } = graph;
  const [hoveredId, setHoveredId] = useState(null);

  // Layout is expensive-ish and pure, so memoize on the data it depends on.
  const positions = useMemo(
    () => computeLayout(nodes, edges, { width: WIDTH, height: HEIGHT }),
    [nodes, edges],
  );

  const labelOf = useMemo(() => {
    const labels = new Map();
    for (const node of nodes) labels.set(node.id, `${node.name}@${node.version}`);
    return labels;
  }, [nodes]);

  const isIncident = (edge) =>
    hoveredId !== null &&
    (edge.parent_id === hoveredId || edge.child_id === hoveredId);

  return (
    <svg
      className="graph"
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label="Component dependency graph"
    >
      <defs>
        <marker
          id="arrowhead"
          viewBox="0 0 10 10"
          refX="9"
          refY="5"
          markerWidth="7"
          markerHeight="7"
          orient="auto-start-reverse"
        >
          <path className="graph__arrow" d="M0,0 L10,5 L0,10 z" />
        </marker>
      </defs>

      <g className="graph__edges">
        {edges.map((edge) => {
          const from = positions.get(edge.parent_id);
          const to = positions.get(edge.child_id);
          if (!from || !to) return null;
          return (
            <line
              key={edge.id}
              x1={from.x}
              y1={from.y}
              x2={to.x}
              y2={to.y}
              className={`graph__edge${isIncident(edge) ? " graph__edge--active" : ""}`}
              markerEnd="url(#arrowhead)"
            />
          );
        })}
      </g>

      <g className="graph__nodes">
        {nodes.map((node) => {
          const pos = positions.get(node.id);
          if (!pos) return null;
          return (
            <g
              key={node.id}
              className="graph__node"
              transform={`translate(${pos.x}, ${pos.y})`}
              onMouseEnter={() => setHoveredId(node.id)}
              onMouseLeave={() => setHoveredId(null)}
            >
              <circle
                r={node.is_root ? 12 : 9}
                className={`graph__dot${node.is_root ? " graph__dot--root" : ""}`}
              />
              <text className="graph__label" x={15} y={5}>
                {labelOf.get(node.id)}
              </text>
            </g>
          );
        })}
      </g>
    </svg>
  );
}
