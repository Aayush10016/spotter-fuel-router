import { buildCurlCommand, optimizeRoute } from "./api.js";
import { highlightChartStop, renderTankChart } from "./chart.js";
import { DispatchMap } from "./map.js";
import { copyText, escapeHtml, formatDetour, formatPrice } from "./utils.js";

const form = document.getElementById("route-form");
const startInput = document.getElementById("input-start");
const finishInput = document.getElementById("input-finish");
const initialFuelInput = document.getElementById("input-initial-fuel");
const reserveMilesInput = document.getElementById("input-reserve-miles");
const optimizeBtn = document.getElementById("btn-optimize");
const swapBtn = document.getElementById("btn-swap-locations");
const presetChips = Array.from(document.querySelectorAll(".preset-chip"));

const errorBanner = document.getElementById("error-banner");
const errorBannerText = document.getElementById("error-banner-text");
const btnDismissError = document.getElementById("btn-dismiss-error");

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
const chartReadout = document.getElementById("tank-chart-readout");

const telApiCalls = document.getElementById("tel-api-calls");
const telLatency = document.getElementById("tel-latency");
const telStations = document.getElementById("tel-stations");

const btnCopyShare = document.getElementById("btn-copy-share");
const btnCopyCurl = document.getElementById("btn-copy-curl");
const btnViewJson = document.getElementById("btn-view-json");
const jsonModal = document.getElementById("json-modal");
const jsonPreview = document.getElementById("json-preview");
const btnCopyJson = document.getElementById("btn-copy-json");
const btnCloseModal = document.getElementById("btn-close-modal");

let lastPayload = null;
let lastRequest = null;
let activeController = null;
let isSubmitting = false;

const dispatchMap = new DispatchMap("map-canvas", {
  onStopMarkerClick: (stopNumber) => {
    selectStopUI(stopNumber, { scrollCard: true, focusMap: false });
  },
});

function setLoading(loading) {
  isSubmitting = loading;
  optimizeBtn.disabled = loading;
  presetChips.forEach((chip) => {
    chip.disabled = loading;
  });
  optimizeBtn.querySelector(".btn-label").textContent = loading
    ? "Computing Optimal Corridor..."
    : "Compute Optimal Fuel Plan";
}

function showError(message) {
  errorBannerText.textContent = message;
  errorBanner.hidden = false;
  if (!resultsContainer.hidden) {
    resultsContainer.classList.add("is-stale");
  }
}

function clearError() {
  errorBannerText.textContent = "";
  errorBanner.hidden = true;
  resultsContainer.classList.remove("is-stale");
}

function selectStopUI(stopNumber, { scrollCard = false, focusMap = true } = {}) {
  const cardEls = stopManifest.querySelectorAll(".stop-card");
  let activeCard = null;
  cardEls.forEach((el) => {
    const match = Number(el.dataset.stop) === stopNumber;
    el.classList.toggle("is-active", match);
    if (match) activeCard = el;
  });

  if (scrollCard && activeCard) {
    activeCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  highlightChartStop(chartMount, chartReadout, lastPayload, stopNumber);
  if (focusMap) {
    dispatchMap.focusStop(stopNumber);
  }
}

function renderResults(data, reserveMiles = 0) {
  lastPayload = { ...data, reserve_miles: reserveMiles };
  emptyState.hidden = true;
  resultsContainer.hidden = false;
  resultsContainer.classList.remove("is-stale");

  const s = data.fuel_summary;
  ledgerRouteTag.textContent = `${data.start.state || "US"} → ${data.finish.state || "US"}`;
  valTotalCost.textContent = `$${s.total_fuel_cost_usd.toFixed(2)}`;
  valDistance.textContent = `${data.route.total_distance_miles.toLocaleString()} mi (${data.route.estimated_duration_hours.toFixed(1)}h)`;
  valGalAvg.textContent =
    s.gallons_purchased_en_route > 0
      ? `${s.gallons_purchased_en_route.toFixed(1)} gal @ ${formatPrice(s.average_price_per_gallon)}`
      : `0.0 gal (initial tank)`;
  valSavings.textContent = `$${s.estimated_savings_usd.toFixed(2)}`;

  renderTankChart(chartMount, lastPayload, {
    readoutEl: chartReadout,
    onSelectStop: (stopNumber) => selectStopUI(stopNumber, { scrollCard: true, focusMap: true }),
  });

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
      card.dataset.stop = String(stop.stop_number);
      card.innerHTML = `
        <span class="stop-badge">#${stop.stop_number}</span>
        <div class="stop-body">
          <div class="stop-top">
            <span class="stop-name">${escapeHtml(stop.station_name)}</span>
            <span class="stop-cost">$${stop.cost_usd.toFixed(2)}</span>
          </div>
          <div class="stop-address">${escapeHtml(stop.address)} · ${escapeHtml(stop.city)}, ${escapeHtml(stop.state)}</div>
          <div class="stop-metrics">
            <span>${formatPrice(stop.retail_price_per_gallon)}</span>
            <span>+${stop.gallons_purchased.toFixed(1)} gal</span>
            <span>Tank ${stop.tank_before_gallons.toFixed(1)}→${stop.tank_after_gallons.toFixed(1)}</span>
            <span>Mile ${stop.milepost.toFixed(1)}</span>
            <span>${formatDetour(stop.detour_miles)}</span>
          </div>
        </div>
      `;
      card.addEventListener("click", () => {
        selectStopUI(stop.stop_number, { scrollCard: false, focusMap: true });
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
  if (isSubmitting) return;

  if (!requestPayload.start || !requestPayload.finish) {
    showError("Please enter both an origin and a destination.");
    return;
  }

  clearError();
  setLoading(true);
  lastRequest = requestPayload;

  if (activeController) {
    activeController.abort();
  }
  activeController = new AbortController();

  try {
    const data = await optimizeRoute(requestPayload, { signal: activeController.signal });
    renderResults(data, requestPayload.reserve_miles || 0);
    if (data.route_id) {
      window.history.replaceState({}, "", `/map/${data.route_id}/`);
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    showError(err.message || "Failed to compute optimal route.");
  } finally {
    setLoading(false);
    activeController = null;
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const payload = {
    start: startInput.value.trim(),
    finish: finishInput.value.trim(),
    initial_fuel_gallons: initialFuelInput.value === "" ? 50 : Number(initialFuelInput.value),
    reserve_miles: reserveMilesInput.value === "" ? 0 : Number(reserveMilesInput.value),
  };
  runOptimization(payload);
});

[startInput, finishInput, initialFuelInput, reserveMilesInput].forEach((inputEl) => {
  inputEl.addEventListener("input", () => {
    if (!errorBanner.hidden) {
      clearError();
    }
  });
});

btnDismissError.addEventListener("click", clearError);

swapBtn.addEventListener("click", () => {
  const prevStart = startInput.value;
  startInput.value = finishInput.value;
  finishInput.value = prevStart;
  clearError();
});

presetChips.forEach((chip) => {
  chip.addEventListener("click", () => {
    if (isSubmitting) return;
    startInput.value = chip.dataset.start;
    finishInput.value = chip.dataset.finish;
    form.requestSubmit();
  });
});

function flashButtonLabel(buttonEl, labelText) {
  const original = buttonEl.textContent;
  buttonEl.textContent = labelText;
  setTimeout(() => {
    buttonEl.textContent = original;
  }, 1400);
}

btnCopyShare.addEventListener("click", async () => {
  const shareUrl = (lastPayload && lastPayload.map_url) || window.location.href;
  await copyText(shareUrl);
  flashButtonLabel(btnCopyShare, "Copied!");
});

btnCopyCurl.addEventListener("click", async () => {
  const req = lastRequest || {
    start: startInput.value.trim(),
    finish: finishInput.value.trim(),
    initial_fuel_gallons: initialFuelInput.value === "" ? 50 : Number(initialFuelInput.value),
    reserve_miles: reserveMilesInput.value === "" ? 0 : Number(reserveMilesInput.value),
  };
  await copyText(buildCurlCommand(req));
  flashButtonLabel(btnCopyCurl, "Copied!");
});

btnViewJson.addEventListener("click", () => {
  if (!lastPayload) return;
  const cleanPayload = { ...lastPayload };
  delete cleanPayload.reserve_miles;
  jsonPreview.textContent = JSON.stringify(cleanPayload, null, 2);
  jsonModal.hidden = false;
});

function closeModal() {
  jsonModal.hidden = true;
}

btnCloseModal.addEventListener("click", closeModal);

jsonModal.addEventListener("click", (e) => {
  if (e.target === jsonModal) closeModal();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !jsonModal.hidden) {
    closeModal();
  }
});

btnCopyJson.addEventListener("click", async () => {
  if (!lastPayload) return;
  const cleanPayload = { ...lastPayload };
  delete cleanPayload.reserve_miles;
  await copyText(JSON.stringify(cleanPayload, null, 2));
  flashButtonLabel(btnCopyJson, "Copied!");
});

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
      renderResults(initialRoute, 0);
    }
  } catch {
    // Ignore malformed embedded payload
  }
}
