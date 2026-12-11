import { buildCurlCommand, optimizeRoute } from "./api.js";
import { renderTankChart } from "./chart.js";
import { DispatchMap } from "./map.js";

const form = document.getElementById("route-form");
const startInput = document.getElementById("input-start");
const finishInput = document.getElementById("input-finish");
const initialFuelInput = document.getElementById("input-initial-fuel");
const reserveMilesInput = document.getElementById("input-reserve-miles");
const optimizeBtn = document.getElementById("btn-optimize");
const errorBanner = document.getElementById("error-banner");
const resultsContainer = document.getElementById("results-container");
const emptyState = document.getElementById("empty-state");

const valTotalCost = document.getElementById("val-total-cost");
const valDistance = document.getElementById("val-distance");
const valGalAvg = document.getElementById("val-gal-avg");
const valSavings = document.getElementById("val-savings");
const ledgerRouteTag = document.getElementById("ledger-route-tag");
const manifestCount = document.getElementById("manifest-count");
const stopManifest = document.getElementById("stop-manifest");
const chartMount = document.getElementById("tank-chart-mount");

const telApiCalls = document.getElementById("tel-api-calls");
const telLatency = document.getElementById("tel-latency");
const telStations = document.getElementById("tel-stations");

const btnCopyCurl = document.getElementById("btn-copy-curl");
const btnViewJson = document.getElementById("btn-view-json");
const jsonModal = document.getElementById("json-modal");
const jsonPreview = document.getElementById("json-preview");
const btnCopyJson = document.getElementById("btn-copy-json");
const btnCloseModal = document.getElementById("btn-close-modal");

const dispatchMap = new DispatchMap("map-canvas");
let lastPayload = null;
let lastRequest = null;

function setLoading(loading) {
  optimizeBtn.disabled = loading;
  optimizeBtn.querySelector(".btn-label").textContent = loading
    ? "Computing Optimal Corridor..."
    : "Compute Optimal Fuel Plan";
}

function showError(message) {
  errorBanner.textContent = message;
  errorBanner.hidden = false;
}

function clearError() {
  errorBanner.textContent = "";
  errorBanner.hidden = true;
}

function renderResults(data) {
  lastPayload = data;
  emptyState.hidden = true;
  resultsContainer.hidden = false;

  const s = data.fuel_summary;
  ledgerRouteTag.textContent = `${data.start.state || "US"} → ${data.finish.state || "US"}`;
  valTotalCost.textContent = `$${s.total_fuel_cost_usd.toFixed(2)}`;
  valDistance.textContent = `${data.route.total_distance_miles.toLocaleString()} mi (${data.route.estimated_duration_hours.toFixed(1)}h)`;
  valGalAvg.textContent =
    s.gallons_purchased_en_route > 0
      ? `${s.gallons_purchased_en_route.toFixed(1)} gal @ $${s.average_price_per_gallon.toFixed(3)}`
      : `0.0 gal (initial tank)`;
  valSavings.textContent = `$${s.estimated_savings_usd.toFixed(2)}`;

  renderTankChart(chartMount, data);

  const stops = data.fuel_stops || [];
  manifestCount.textContent = `${stops.length} ${stops.length === 1 ? "stop" : "stops"}`;
  stopManifest.innerHTML = "";

  if (stops.length === 0) {
    const note = document.createElement("p");
    note.className = "empty-copy";
    note.textContent = "No en-route refueling stops required — reachable on initial fuel.";
    stopManifest.appendChild(note);
  } else {
    for (const stop of stops) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "stop-card";
      card.innerHTML = `
        <span class="stop-badge">#${stop.stop_number}</span>
        <div class="stop-body">
          <div class="stop-top">
            <span class="stop-name">${escapeHtml(stop.station_name)}</span>
            <span class="stop-cost">$${stop.cost_usd.toFixed(2)}</span>
          </div>
          <div class="stop-address">${escapeHtml(stop.address)} · ${escapeHtml(stop.city)}, ${escapeHtml(stop.state)}</div>
          <div class="stop-metrics">
            <span>$${stop.retail_price_per_gallon.toFixed(3)}/gal</span>
            <span>+${stop.gallons_purchased.toFixed(1)} gal</span>
            <span>Mile ${stop.milepost.toFixed(1)}</span>
            <span>${stop.detour_miles.toFixed(1)} mi detour</span>
          </div>
        </div>
      `;
      card.addEventListener("click", () => {
        document.querySelectorAll(".stop-card.is-active").forEach((el) => el.classList.remove("is-active"));
        card.classList.add("is-active");
        dispatchMap.focusStop(stop.stop_number);
      });
      stopManifest.appendChild(card);
    }
  }

  telApiCalls.textContent = String(data.meta.external_api_calls);
  telLatency.textContent = `${Math.round(data.meta.total_ms)} ms${data.meta.cache_hit ? " (cache)" : ""}`;
  telStations.textContent = String(data.meta.stations_evaluated);

  dispatchMap.renderRoute(data);
}

async function runOptimization(requestPayload) {
  clearError();
  setLoading(true);
  lastRequest = requestPayload;
  try {
    const data = await optimizeRoute(requestPayload);
    renderResults(data);
    if (data.route_id) {
      window.history.replaceState({}, "", `/map/${data.route_id}/`);
    }
  } catch (err) {
    showError(err.message || "Failed to compute optimal route.");
  } finally {
    setLoading(false);
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const payload = {
    start: startInput.value.trim(),
    finish: finishInput.value.trim(),
    initial_fuel_gallons: Number(initialFuelInput.value || 50),
    reserve_miles: Number(reserveMilesInput.value || 0),
  };
  runOptimization(payload);
});

document.querySelectorAll(".preset-chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    startInput.value = chip.dataset.start;
    finishInput.value = chip.dataset.finish;
    form.requestSubmit();
  });
});

btnCopyCurl.addEventListener("click", async () => {
  const req = lastRequest || {
    start: startInput.value.trim(),
    finish: finishInput.value.trim(),
    initial_fuel_gallons: Number(initialFuelInput.value || 50),
    reserve_miles: Number(reserveMilesInput.value || 0),
  };
  await navigator.clipboard.writeText(buildCurlCommand(req));
  btnCopyCurl.textContent = "Copied!";
  setTimeout(() => {
    btnCopyCurl.textContent = "Copy cURL";
  }, 1400);
});

btnViewJson.addEventListener("click", () => {
  if (!lastPayload) return;
  jsonPreview.textContent = JSON.stringify(lastPayload, null, 2);
  jsonModal.hidden = false;
});

btnCloseModal.addEventListener("click", () => {
  jsonModal.hidden = true;
});

jsonModal.addEventListener("click", (e) => {
  if (e.target === jsonModal) {
    jsonModal.hidden = true;
  }
});

btnCopyJson.addEventListener("click", async () => {
  if (!lastPayload) return;
  await navigator.clipboard.writeText(JSON.stringify(lastPayload, null, 2));
  btnCopyJson.textContent = "Copied!";
  setTimeout(() => {
    btnCopyJson.textContent = "Copy JSON";
  }, 1400);
});

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Hydrate directly when opened via /map/<uuid>/
const initialEl = document.getElementById("initial-route-data");
if (initialEl && initialEl.textContent) {
  try {
    const initialRoute = JSON.parse(initialEl.textContent);
    if (initialRoute && initialRoute.route_id) {
      startInput.value = initialRoute.start.query || initialRoute.start.resolved_name;
      finishInput.value = initialRoute.finish.query || initialRoute.finish.resolved_name;
      initialFuelInput.value = initialRoute.fuel_summary.initial_fuel_gallons;
      lastRequest = {
        start: startInput.value,
        finish: finishInput.value,
        initial_fuel_gallons: initialRoute.fuel_summary.initial_fuel_gallons,
      };
      renderResults(initialRoute);
    }
  } catch {
    // Ignore malformed embedded payload
  }
}
