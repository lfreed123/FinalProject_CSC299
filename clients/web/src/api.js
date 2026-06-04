// The only module that talks to the backend. Like the CLI's api_client.py, it
// turns HTTP into either plain data or a single typed error, so the React
// components never deal with status codes or fetch internals.

export class ApiError extends Error {}

// Default to the dev-server proxy prefix (see vite.config.js). Overridable at
// build time with VITE_API_BASE for other deployments.
const API_BASE = import.meta.env?.VITE_API_BASE ?? "/api";

/**
 * Fetch the whole component graph: { nodes: [...], edges: [...] }.
 * Throws ApiError (with a human-readable message) on any failure.
 */
export async function fetchGraph(base = API_BASE) {
  let response;
  try {
    response = await fetch(`${base}/graph`);
  } catch {
    // A rejected fetch means the request never completed — backend down, wrong
    // URL, DNS, etc. The status-code path below handles requests that *did*
    // reach a server.
    throw new ApiError(
      "Could not reach the backend. Is it running on http://127.0.0.1:8000?",
    );
  }

  if (!response.ok) {
    throw new ApiError(`The backend returned an error (HTTP ${response.status}).`);
  }

  try {
    return await response.json();
  } catch {
    throw new ApiError("The backend returned a response that was not valid JSON.");
  }
}
