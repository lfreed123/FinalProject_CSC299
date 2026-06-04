// The non-graph views: loading, empty, and error. Kept as small standalone
// components so each is easy to test in isolation and the App stays a clean
// state machine.

export function LoadingState() {
  return (
    <div className="state" role="status" aria-live="polite">
      <div className="state__spinner" aria-hidden="true" />
      <p className="state__text">Loading the component map…</p>
    </div>
  );
}

export function EmptyState() {
  return (
    <div className="state">
      <h2 className="state__title">No components yet</h2>
      <p className="state__text">
        The backend is running, but nothing has been added to the graph.
      </p>
      <p className="state__hint">
        Add one from a terminal, then press <strong>Refresh</strong>:
      </p>
      <pre className="state__code">
        python -m clients.cli add --name payment-service --version 1.2.0
      </pre>
    </div>
  );
}

export function ErrorState({ message, onRetry }) {
  return (
    <div className="state state--error" role="alert">
      <h2 className="state__title">Couldn’t load the component map</h2>
      <p className="state__text">{message}</p>
      <button className="state__retry" onClick={onRetry}>
        Retry
      </button>
    </div>
  );
}

export function Summary({ graph }) {
  const componentCount = graph.nodes.length;
  const dependencyCount = graph.edges.length;
  const components = componentCount === 1 ? "component" : "components";
  const dependencies = dependencyCount === 1 ? "dependency" : "dependencies";
  return (
    <span className="summary">
      <strong>{componentCount}</strong> {components} ·{" "}
      <strong>{dependencyCount}</strong> {dependencies}
    </span>
  );
}
