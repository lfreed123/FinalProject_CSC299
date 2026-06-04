import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";

// Helpers that build fetch mocks for each scenario.
const ok = (graph) => ({ ok: true, json: () => Promise.resolve(graph) });

const sampleGraph = {
  nodes: [
    { id: 1, name: "payment-service", version: "1.2.0", is_root: false },
    { id: 2, name: "checkout-service", version: "3.1.0", is_root: true },
  ],
  edges: [{ id: 1, parent_id: 2, child_id: 1, dep_type: "runtime" }],
};

describe("App state rendering", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows the loading state while the request is in flight", () => {
    // A fetch that never resolves keeps the app in the loading state.
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise(() => {})));

    render(<App />);

    expect(screen.getByRole("status")).toHaveTextContent(/loading/i);
  });

  it("renders the node-link graph when components exist", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(ok(sampleGraph)));

    render(<App />);

    // The graph is an SVG with an accessible role/label.
    expect(await screen.findByRole("img", { name: /dependency graph/i })).toBeInTheDocument();
    expect(screen.getByText("payment-service@1.2.0")).toBeInTheDocument();
    expect(screen.getByText("checkout-service@3.1.0")).toBeInTheDocument();
    // Footer summary reflects the data (matched on the whole summary line).
    expect(
      screen.getByText((_content, el) => el?.className === "summary"),
    ).toHaveTextContent("2 components · 1 dependency");
  });

  it("shows the empty state when there are no components", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(ok({ nodes: [], edges: [] })));

    render(<App />);

    expect(await screen.findByText(/no components yet/i)).toBeInTheDocument();
    // It must NOT draw an (empty) graph.
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("shows the error state and recovers on Retry", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("network down"))
      .mockResolvedValueOnce(ok(sampleGraph));
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

    // First load fails -> error state with a retry control.
    expect(await screen.findByRole("alert")).toHaveTextContent(/could.?n.?t load/i);
    const retry = screen.getByRole("button", { name: /retry/i });

    // Backend recovers; retry re-fetches and the graph appears.
    fireEvent.click(retry);
    expect(await screen.findByRole("img", { name: /dependency graph/i })).toBeInTheDocument();
  });
});
