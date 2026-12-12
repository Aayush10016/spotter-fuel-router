import { buildCurlCommand, fetchRecentRoutes, fetchSavedRoute, optimizeRoute } from "./api.js";
import { highlightChartStop, renderTankChart } from "./chart.js";
import { DispatchMap } from "./map.js";
import { copyText, escapeHtml, formatDetour, formatPrice } from "./utils.js";

const routeOnlyInput = document.getElementById("input-route-only");
const form = document.getElementById("route-form");
const startInput = document.getElementById("input-start");
const finishInput = document.getElementById("input-finish");
const initialFuelInput = document.getElementById("input-initial-fuel");
const reserveMilesInput = document.getElementById("input-reserve-miles");
const tankRangePreview = document.getElementById("tank-range-preview");
const optimizeBtn = document.getElementById("btn-optimize");
const swapBtn = document.getElementById("btn-swap-locations");
const presetChips = Array.from(document.querySelectorAll(".preset-chip"));

const btnThemeToggle = document.getElementById("btn-theme-toggle");
const themeIcon = document.getElementById("theme-icon");
const themeLabel = document.getElementById("theme-label");

const btnHistoryToggle = document.getElementById("btn-history-toggle");
const historyCountBadge = document.getElementById("history-count-badge");
const historyDrawer = document.getElementById("history-drawer");
const historyList = document.getElementById("history-list");

const errorBanner = document.getElementById("error-banner");
const errorBannerText = document.getElementById("error-banner-text");
const btnDismissError = document.getElementById("btn-dismiss-error");

const loadingSkeleton = document.getElementById("loading-skeleton");
const resultsContainer = document.getElementById("results-container");
const emptyState = document.getElementById("empty-state");

const valTotalCost = document.getElementById("val-total-cost");
const valFullTrip = document.getElementById("val-full-trip");
const valDistance = document.getElementById("val-distance");
const valEndingFuel = document.getElementById("val-ending-fuel");
const valGalAvg = document.getElementById("val-gal-avg");
const valCorridorAvg = document.getElementById("val-corridor-avg");
const valSavings = document.getElementById("val-savings");
const valSavingsPct = document.getElementById("val-savings-pct");
const ledgerRouteTag = document.getElementById("ledger-route-tag");
const manifestCount = document.getElementById("manifest-count");
const stopManifest = document.getElementById("stop-manifest");
const chartMount = document.getElementById("tank-chart-mount");
const chartReadout = document.getElementById("tank-chart-readout");

const mapHud = document.getElementById("map-hud");
const mapHudRoute = document.getElementById("map-hud-route");
const mapHudMeta = document.getElementById("map-hud-meta");
const btnFitRoute = document.getElementById("btn-fit-route");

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
let activeStopNumber = null;

function getCurrentTheme() {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

function syncThemeUI(theme) {
  const isDark = theme === "dark";
  themeIcon.textContent = isDark ? "🌙" : "☀";
  themeLabel.textContent = isDark ? "Night" : "Day";
  btnThemeToggle.setAttribute("aria-pressed", String(isDark));
}

const dispatchMap = new DispatchMap("map-canvas", {
  theme: getCurrentTheme(),
  onStopMarkerClick: (stopNumber) => {
    selectStopUI(stopNumber, { scrollCard: true, focusMap: false });
  },
});

syncThemeUI(getCurrentTheme());

btnThemeToggle.addEventListener("click", () => {
  const next = getCurrentTheme() === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("spotter-theme", next);
  } catch {
    // Ignore storage restriction
  }
  syncThemeUI(next);
  dispatchMap.setTheme(next);
  if (lastPayload && lastPayload.fuel_summary.status !== "unavailable") {
    renderTankChart(chartMount, lastPayload, {
      readoutEl: chartReadout,
      onSelectStop: (stopNumber) => selectStopUI(stopNumber, { scrollCard: true, focusMap: true }),
      activeStopNumber,
    });
  }
});

function syncPresetHighlight({ forceShow = false } = {}) {
  const showActive = forceShow || Boolean(lastPayload);
  const s = startInput.value.trim().toLowerCase();
  const f = finishInput.value.trim().toLowerCase();
  presetChips.forEach((chip) => {
    const match =
      showActive && chip.dataset.start.toLowerCase() === s && chip.dataset.finish.toLowerCase() === f;
    chip.classList.toggle("is-selected", match);
  });
}

function syncTankPreview() {
  const initGal = initialFuelInput.value === "" ? 50 : Number(initialFuelInput.value);
  const resMi = reserveMilesInput.value === "" ? 0 : Number(reserveMilesInput.value);
  tankRangePreview.textContent = `${initGal.toFixed(1)} gal · ${Math.round(resMi)} mi res`;
}

syncPresetHighlight();
syncTankPreview();

function setLoading(loading) {
  isSubmitting = loading;
  optimizeBtn.disabled = loading;
  optimizeBtn.classList.toggle("is-loading", loading);
  presetChips.forEach((chip) => {
    chip.disabled = loading;
  });
  optimizeBtn.querySelector(".btn-label").textContent = loading
    ? "Computing Optimal Corridor..."
    : "Compute Optimal Fuel Plan";

  if (loading) {
    emptyState.hidden = true;
    loadingSkeleton.hidden = false;
  } else {
    loadingSkeleton.hidden = true;
  }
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
  activeStopNumber = stopNumber;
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
  activeStopNumber = null;
  emptyState.hidden = true;
  loadingSkeleton.hidden = true;
  resultsContainer.hidden = false;
  resultsContainer.classList.remove("is-stale");

  const s = data.fuel_summary;
  btnCopyShare.hidden = !data.map_url;
  if (s.status === "unavailable") {
    resultsContainer.hidden = true;
    mapHud.hidden = false;
    btnFitRoute.hidden = false;
    mapHudRoute.textContent = `${data.start.resolved_name} → ${data.finish.resolved_name}`;
    mapHudMeta.textContent = `${data.route.total_distance_miles.toLocaleString()} mi · ${s.total_gallons_consumed.toLocaleString()} gal estimated · Fuel pricing unavailable`;
    dispatchMap.renderRoute(data);
    return;
  }
  const stops = data.fuel_stops || [];
  const cap = (s.max_range_miles || 500) / (s.vehicle_mpg || 10);

  ledgerRouteTag.textContent = `${data.start.state || "US"} → ${data.finish.state || "US"}`;
  valTotalCost.textContent = `$${s.total_fuel_cost_usd.toFixed(2)}`;
  valFullTrip.textContent = `Full trip est: $${s.estimated_full_trip_fuel_cost_usd.toFixed(2)}`;

  valDistance.textContent = `${data.route.total_distance_miles.toLocaleString()} mi (${data.route.estimated_duration_hours.toFixed(1)}h)`;
  valEndingFuel.textContent = `Arriving w/ ${s.ending_fuel_gallons.toFixed(1)} gal`;

  valGalAvg.textContent =
    s.gallons_purchased_en_route > 0
      ? `${s.gallons_purchased_en_route.toFixed(1)} gal @ ${formatPrice(s.average_price_per_gallon)}`
      : `0.0 gal (initial tank)`;
  valCorridorAvg.textContent = `Corridor avg: ${formatPrice(s.corridor_average_price_per_gallon)}`;

  valSavings.textContent = `$${s.estimated_savings_usd.toFixed(2)}`;
  const baseline = s.total_fuel_cost_usd + s.estimated_savings_usd;
  const pctSaved = baseline > 0 ? (s.estimated_savings_usd / baseline) * 100 : 0;
  valSavingsPct.textContent = pctSaved > 0.1 ? `${pctSaved.toFixed(1)}% below corridor avg` : "Optimal corridor rate";

  // Update floating Map HUD & Fit button
  mapHud.hidden = false;
  btnFitRoute.hidden = false;
  mapHudRoute.textContent = `${data.start.resolved_name} → ${data.finish.resolved_name}`;
  mapHudMeta.textContent = `${data.route.total_distance_miles.toLocaleString()} mi · ${stops.length} ${stops.length === 1 ? "stop" : "stops"} · $${s.total_fuel_cost_usd.toFixed(2)}`;

  renderTankChart(chartMount, lastPayload, {
    readoutEl: chartReadout,
    onSelectStop: (stopNumber) => selectStopUI(stopNumber, { scrollCard: true, focusMap: true }),
    activeStopNumber: null,
  });

  manifestCount.textContent = `${stops.length} ${stops.length === 1 ? "stop" : "stops"}`;
  stopManifest.innerHTML = "";

  if (stops.length === 0) {
    const note = document.createElement("p");
    note.className = "empty-copy";
    note.textContent = "No en-route refueling stops required — reachable on initial fuel.";
    stopManifest.appendChild(note);
  } else {
    const minStopPrice = Math.min(...stops.map((st) => st.retail_price_per_gallon));

    for (const stop of stops) {
      const isCheapest = Math.abs(stop.retail_price_per_gallon - minStopPrice) < 1e-4;
      const beforePct = Math.max(0, Math.min(100, (stop.tank_before_gallons / cap) * 100));
      const fillPct = Math.max(0, Math.min(100 - beforePct, (stop.gallons_purchased / cap) * 100));

      const card = document.createElement("button");
      card.type = "button";
      card.className = "stop-card";
      card.dataset.stop = String(stop.stop_number);
      card.innerHTML = `
        <span class="stop-badge">#${stop.stop_number}</span>
        <div class="stop-body">
          <div class="stop-top">
            <div class="stop-title-wrap">
              <span class="stop-name">${escapeHtml(stop.station_name)}</span>
              ${isCheapest && stops.length > 1 ? '<span class="best-price-tag">★ Best Price</span>' : ""}
            </div>
            <span class="stop-cost">$${stop.cost_usd.toFixed(2)}</span>
          </div>
          <div class="stop-address">${escapeHtml(stop.address)} · ${escapeHtml(stop.city)}, ${escapeHtml(stop.state)}</div>
          <div class="stop-metrics">
            <span>${formatPrice(stop.retail_price_per_gallon)}</span>
            <span>+${stop.gallons_purchased.toFixed(1)} gal</span>
            <span>Mile ${stop.milepost.toFixed(1)}</span>
            <span>${formatDetour(stop.detour_miles)}</span>
          </div>
          <div class="stop-tank-visual" aria-label="Tank refill from ${stop.tank_before_gallons.toFixed(1)} to ${stop.tank_after_gallons.toFixed(1)} gallons">
            <div class="tank-bar-track">
              <div class="tank-bar-before" style="width:${beforePct.toFixed(1)}%"></div>
              <div class="tank-bar-fill" style="width:${fillPct.toFixed(1)}%"></div>
            </div>
            <span class="tank-bar-label">Tank ${stop.tank_before_gallons.toFixed(1)}→${stop.tank_after_gallons.toFixed(1)} gal</span>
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

async function refreshHistory() {
  const routes = await fetchRecentRoutes();
  if (routes.length > 0) {
    historyCountBadge.textContent = String(routes.length);
    historyCountBadge.hidden = false;
  } else {
    historyCountBadge.hidden = true;
  }

  historyList.innerHTML = "";
  if (routes.length === 0) {
    const empty = document.createElement("p");
    empty.className = "empty-copy";
    empty.textContent = "No saved dispatches yet. Run a corridor plan to store it here.";
    historyList.appendChild(empty);
    return;
  }

  for (const r of routes) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "history-item";
    item.innerHTML = `
      <span class="history-route">${escapeHtml(r.start_query)} → ${escapeHtml(r.finish_query)}</span>
      <span class="history-meta">${r.stops_count} stops · $${Number(r.total_fuel_cost_usd).toFixed(2)}</span>
    `;
    item.addEventListener("click", async () => {
      historyDrawer.hidden = true;
      btnHistoryToggle.setAttribute("aria-expanded", "false");
      routeOnlyInput.checked = false;
      clearError();
      try {
        const saved = await fetchSavedRoute(r.route_id);
        startInput.value = saved.start.query || saved.start.resolved_name;
        finishInput.value = saved.finish.query || saved.finish.resolved_name;
        initialFuelInput.value = saved.fuel_summary.initial_fuel_gallons;
        syncPresetHighlight();
        syncTankPreview();
        renderResults(saved, 0);
        window.history.replaceState({}, "", `/map/${saved.route_id}/`);
      } catch (err) {
        showError(err.message || "Failed to load saved dispatch.");
      }
    });
    historyList.appendChild(item);
  }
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
    window.history.replaceState({}, "", data.route_id ? `/map/${data.route_id}/` : "/");
    refreshHistory();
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
    route_only: routeOnlyInput.checked,
    start: startInput.value.trim(),
    finish: finishInput.value.trim(),
    initial_fuel_gallons: initialFuelInput.value === "" ? 50 : Number(initialFuelInput.value),
    reserve_miles: reserveMilesInput.value === "" ? 0 : Number(reserveMilesInput.value),
  };
  runOptimization(payload);
});

[startInput, finishInput, initialFuelInput, reserveMilesInput].forEach((inputEl) => {
  inputEl.addEventListener("input", () => {
    if (!errorBanner.hidden) clearError();
    syncPresetHighlight({ forceShow: true });
    syncTankPreview();
  });
});

btnDismissError.addEventListener("click", clearError);

btnHistoryToggle.addEventListener("click", () => {
  const nextHidden = !historyDrawer.hidden;
  historyDrawer.hidden = nextHidden;
  btnHistoryToggle.setAttribute("aria-expanded", String(!nextHidden));
  if (!nextHidden) refreshHistory();
});

swapBtn.addEventListener("click", () => {
  const prevStart = startInput.value;
  startInput.value = finishInput.value;
  finishInput.value = prevStart;
  clearError();
  syncPresetHighlight();
});

presetChips.forEach((chip) => {
  chip.addEventListener("click", () => {
    if (isSubmitting) return;
    routeOnlyInput.checked = false;
    startInput.value = chip.dataset.start;
    finishInput.value = chip.dataset.finish;
    syncPresetHighlight({ forceShow: true });
    form.requestSubmit();
  });
});

btnFitRoute.addEventListener("click", () => {
  activeStopNumber = null;
  stopManifest.querySelectorAll(".stop-card.is-active").forEach((el) => el.classList.remove("is-active"));
  if (lastPayload && lastPayload.fuel_summary.status !== "unavailable") {
    renderTankChart(chartMount, lastPayload, {
      readoutEl: chartReadout,
      onSelectStop: (stopNumber) => selectStopUI(stopNumber, { scrollCard: true, focusMap: true }),
      activeStopNumber: null,
    });
  }
  dispatchMap.fitRoute({ clearPopups: true });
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
  if (e.key === "Escape") {
    if (!jsonModal.hidden) closeModal();
    if (!historyDrawer.hidden) {
      historyDrawer.hidden = true;
      btnHistoryToggle.setAttribute("aria-expanded", "false");
    }
  } else if (
    e.key === "/" &&
    document.activeElement.tagName !== "INPUT" &&
    document.activeElement.tagName !== "TEXTAREA"
  ) {
    e.preventDefault();
    startInput.focus();
    startInput.select();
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
      syncPresetHighlight();
      syncTankPreview();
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

refreshHistory();
