import { useCallback, useEffect, useState } from "react";

import { ApiError, fetchGraph } from "./api";
import GraphView from "./GraphView";
import { EmptyState, ErrorState, LoadingState, Summary } from "./states";
import "./App.css";

// The whole app is a four-state machine: loading -> (loaded | empty | error).
// "empty" and "loaded" are distinct on purpose so an empty graph reads as a
// deliberate state, not a broken render.
const LOADING = "loading";
const LOADED = "loaded";
const EMPTY = "empty";
const ERROR = "error";

export default function App() {
  const [status, setStatus] = useState(LOADING);
  const [graph, setGraph] = useState({ nodes: [], edges: [] });
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setStatus(LOADING);
    setError("");
    try {
      const data = await fetchGraph();
      setGraph(data);
      setStatus(data.nodes.length === 0 ? EMPTY : LOADED);
    } catch (caught) {
      setError(
        caught instanceof ApiError ? caught.message : "An unexpected error occurred.",
      );
      setStatus(ERROR);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="app">
      <header className="app__header">
        <div className="app__brand">
          <h1 className="app__title">DependenTree</h1>
          <span className="app__subtitle">component map</span>
        </div>
        <button className="app__refresh" onClick={load} disabled={status === LOADING}>
          Refresh
        </button>
      </header>

      <main className="app__main">
        {status === LOADING && <LoadingState />}
        {status === ERROR && <ErrorState message={error} onRetry={load} />}
        {status === EMPTY && <EmptyState />}
        {status === LOADED && <GraphView graph={graph} />}
      </main>

      <footer className="app__footer">
        {status === LOADED && <Summary graph={graph} />}
      </footer>
    </div>
  );
}
