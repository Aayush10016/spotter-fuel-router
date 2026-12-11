/**
 * API client helpers for the Spotter Highway Fuel Router.
 */
export async function optimizeRoute(payload, { signal } = {}) {
  const response = await fetch("/api/v1/routes/optimize/", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
    signal,
  });

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail =
      data.error ||
      (data.start && data.start[0]) ||
      (data.finish && data.finish[0]) ||
      (data.reserve_miles && data.reserve_miles[0]) ||
      (data.initial_fuel_gallons && data.initial_fuel_gallons[0]) ||
      `Request failed (${response.status})`;
    throw new Error(detail);
  }
  return data;
}

export async function fetchRecentRoutes() {
  const response = await fetch("/api/v1/routes/", {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) return [];
  const data = await response.json().catch(() => ({}));
  return Array.isArray(data.routes) ? data.routes : [];
}

export async function fetchSavedRoute(routeId) {
  const response = await fetch(`/api/v1/routes/${routeId}/`, {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(`Could not load route ${routeId} (${response.status})`);
  }
  return response.json();
}

export function buildCurlCommand(requestBody) {
  const origin = window.location.origin;
  const serialized = JSON.stringify(requestBody);
  return `curl -X POST "${origin}/api/v1/routes/optimize/" -H "Content-Type: application/json" -d '${serialized}'`;
}
