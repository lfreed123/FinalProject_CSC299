import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, fetchGraph } from "../api";

describe("fetchGraph", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns the parsed graph on success", async () => {
    const graph = { nodes: [{ id: 1 }], edges: [] };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: true, json: () => Promise.resolve(graph) }),
    );

    await expect(fetchGraph("/api")).resolves.toEqual(graph);
    expect(fetch).toHaveBeenCalledWith("/api/graph");
  });

  it("throws ApiError when the backend cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("network")));

    await expect(fetchGraph("/api")).rejects.toBeInstanceOf(ApiError);
  });

  it("throws ApiError on a non-OK HTTP status", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 500 }));

    await expect(fetchGraph("/api")).rejects.toThrow(/HTTP 500/);
  });

  it("throws ApiError when the body is not valid JSON", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.reject(new SyntaxError("bad json")),
      }),
    );

    await expect(fetchGraph("/api")).rejects.toBeInstanceOf(ApiError);
  });
});
