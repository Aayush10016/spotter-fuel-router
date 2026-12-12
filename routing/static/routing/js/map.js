/**
 * MapLibre GL JS cartographic renderer supporting OpenFreeMap Positron (Day) and Dark (Night).
 */
import { escapeHtml, formatDetour, formatPrice } from "./utils.js";

const MAP_STYLES = {
  light: "https://tiles.openfreemap.org/styles/positron",
  dark: "https://tiles.openfreemap.org/styles/dark",
};

export class DispatchMap {
  constructor(containerId, { theme = "light", onStopMarkerClick = null } = {}) {
    this.containerId = containerId;
    this.theme = theme === "dark" ? "dark" : "light";
    this.onStopMarkerClick = onStopMarkerClick;
    this.markers = [];
    this.stopMarkers = new Map();
    this.stopCoords = new Map();
    this.isReady = false;
    this.pendingRoute = null;
    this.currentRoute = null;
    this.activeStopNumber = null;

    this.map = new maplibregl.Map({
      container: containerId,
      style: MAP_STYLES[this.theme],
      center: [-98.5795, 39.8283],
      zoom: 3.6,
      attributionControl: { compact: true },
    });

    this.map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");

    const containerEl = document.getElementById(containerId);
    let prevWidth = containerEl ? containerEl.clientWidth : 0;
    if (containerEl && typeof ResizeObserver !== "undefined") {
      this._resizeObserver = new ResizeObserver(() => {
        const w = containerEl.clientWidth;
        const h = containerEl.clientHeight;
        if (w > 0 && h > 0) {
          this.map.resize();
          if (Math.abs(w - prevWidth) > 100 && this.currentRoute && this.activeStopNumber == null) {
            this.fitRoute({ duration: 0, clearPopups: false });
          }
          prevWidth = w;
        }
      });
      this._resizeObserver.observe(containerEl);
    }

    // Handles both initial map load and full style swaps (Day <-> Night) deterministically.
    this.map.on("style.load", () => {
      this.isReady = true;
      this.map.resize();
      this._ensureRouteLayers();

      const routeToDraw = this.pendingRoute || this.currentRoute;
      if (routeToDraw) {
        const isFreshRoute = Boolean(this.pendingRoute);
        const savedActive = this.activeStopNumber;
        this.pendingRoute = null;
        this.renderRoute(routeToDraw, { skipFit: !isFreshRoute });
        if (!isFreshRoute && savedActive != null) {
          this._setActiveMarker(savedActive);
        }
      }
    });
  }

  _ensureRouteLayers() {
    const casingColor = this.theme === "dark" ? "#0E1215" : "#FDFBF7";
    const lineColor = this.theme === "dark" ? "#34A573" : "#1B5E3F";

    if (!this.map.getSource("route-line")) {
      this.map.addSource("route-line", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
    }

    if (!this.map.getLayer("route-casing")) {
      this.map.addLayer({
        id: "route-casing",
        type: "line",
        source: "route-line",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": casingColor,
          "line-width": 7,
          "line-opacity": 0.92,
        },
      });
    } else {
      this.map.setPaintProperty("route-casing", "line-color", casingColor);
    }

    if (!this.map.getLayer("route-corridor")) {
      this.map.addLayer({
        id: "route-corridor",
        type: "line",
        source: "route-line",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": lineColor,
          "line-width": 4,
          "line-opacity": 0.96,
        },
      });
    } else {
      this.map.setPaintProperty("route-corridor", "line-color", lineColor);
    }
  }

  setTheme(nextTheme) {
    const target = nextTheme === "dark" ? "dark" : "light";
    if (target === this.theme) return;
    this.theme = target;
    this.isReady = false;
    this.map.setStyle(MAP_STYLES[target], { diff: false });
  }

  clearMarkers() {
    for (const marker of this.markers) {
      marker.remove();
    }
    this.markers = [];
    this.stopMarkers.clear();
    this.stopCoords.clear();
    this.activeStopNumber = null;
  }

  renderRoute(routeData, { skipFit = false } = {}) {
    this.currentRoute = routeData;
    if (!this.isReady) {
      this.pendingRoute = routeData;
      return;
    }

    this.map.resize();
    this._ensureRouteLayers();

    const lineFeature = routeData.route_geojson.features.find(
      (f) => f.geometry && f.geometry.type === "LineString"
    );
    const source = this.map.getSource("route-line");
    if (source && lineFeature) {
      source.setData({
        type: "FeatureCollection",
        features: [lineFeature],
      });
    }

    this.clearMarkers();

    // Origin marker
    const originEl = document.createElement("div");
    originEl.className = "marker-endpoint marker-origin";
    originEl.textContent = "A";
    const originPopup = new maplibregl.Popup({ offset: 16 }).setHTML(`
      <div class="popup-title">Origin: ${escapeHtml(routeData.start.resolved_name)}</div>
      <div class="popup-mono">
        ${routeData.fuel_summary.status === "unavailable" ? "" : `<div class="popup-row">Initial fuel: ${routeData.fuel_summary.initial_fuel_gallons.toFixed(1)} gal</div>`}
      </div>
    `);
    const originMarker = new maplibregl.Marker({ element: originEl })
      .setLngLat([routeData.start.lon, routeData.start.lat])
      .setPopup(originPopup)
      .addTo(this.map);
    this.markers.push(originMarker);

    // Destination marker
    const destEl = document.createElement("div");
    destEl.className = "marker-endpoint marker-dest";
    destEl.textContent = "B";
    const destPopup = new maplibregl.Popup({ offset: 16 }).setHTML(`
      <div class="popup-title">Destination: ${escapeHtml(routeData.finish.resolved_name)}</div>
      <div class="popup-mono">
        <div class="popup-row">Distance: ${routeData.route.total_distance_miles.toFixed(1)} mi</div>
        ${routeData.fuel_summary.status === "unavailable" ? "" : `<div class="popup-row">Ending fuel: ${routeData.fuel_summary.ending_fuel_gallons.toFixed(2)} gal</div>`}
      </div>
    `);
    const destMarker = new maplibregl.Marker({ element: destEl })
      .setLngLat([routeData.finish.lon, routeData.finish.lat])
      .setPopup(destPopup)
      .addTo(this.map);
    this.markers.push(destMarker);

    // Fuel stop markers
    for (const stop of routeData.fuel_stops || []) {
      const stopEl = document.createElement("div");
      stopEl.className = "marker-stop";
      stopEl.textContent = `#${stop.stop_number}`;
      stopEl.addEventListener("click", () => {
        this._setActiveMarker(stop.stop_number);
        if (this.onStopMarkerClick) {
          this.onStopMarkerClick(stop.stop_number);
        }
      });

      const popup = new maplibregl.Popup({ offset: 16, maxWidth: "260px" }).setHTML(`
        <div class="popup-title">#${stop.stop_number} · ${escapeHtml(stop.station_name)}</div>
        <div class="popup-sub">${escapeHtml(stop.address)} · ${escapeHtml(stop.city)}, ${escapeHtml(stop.state)}</div>
        <div class="popup-mono">
          <div class="popup-row">Price: ${formatPrice(stop.retail_price_per_gallon)}</div>
          <div class="popup-row">Buy: +${stop.gallons_purchased.toFixed(1)} gal ($${stop.cost_usd.toFixed(2)})</div>
          <div class="popup-row">Tank: ${stop.tank_before_gallons.toFixed(1)} → ${stop.tank_after_gallons.toFixed(1)} gal</div>
          <div class="popup-row">Mile ${stop.milepost.toFixed(1)} · ${formatDetour(stop.detour_miles)}</div>
        </div>
      `);

      const marker = new maplibregl.Marker({ element: stopEl })
        .setLngLat([stop.lon, stop.lat])
        .setPopup(popup)
        .addTo(this.map);

      this.markers.push(marker);
      this.stopMarkers.set(stop.stop_number, marker);
      this.stopCoords.set(stop.stop_number, [stop.lon, stop.lat]);
    }

    if (!skipFit) {
      this.fitRoute({ clearPopups: false });
    }
  }

  closeAllPopups() {
    for (const marker of this.markers) {
      const popup = marker.getPopup();
      if (popup && popup.isOpen()) {
        marker.togglePopup();
      }
    }
  }

  fitRoute({ duration = 650, clearPopups = true } = {}) {
    if (!this.currentRoute) return;
    if (clearPopups) {
      this.closeAllPopups();
      this._setActiveMarker(null);
    }
    const bbox = this.currentRoute.route.bounding_box;
    if (Array.isArray(bbox) && bbox.length === 4) {
      this.map.fitBounds(
        [
          [bbox[0], bbox[1]],
          [bbox[2], bbox[3]],
        ],
        { padding: { top: 56, right: 56, bottom: 60, left: 56 }, duration }
      );
    }
  }

  _setActiveMarker(stopNumber) {
    this.activeStopNumber = stopNumber;
    for (const [num, marker] of this.stopMarkers.entries()) {
      marker.getElement().classList.toggle("is-active", stopNumber !== null && num === stopNumber);
    }
  }

  focusStop(stopNumber) {
    const coords = this.stopCoords.get(stopNumber);
    const marker = this.stopMarkers.get(stopNumber);
    if (!coords || !marker) return;

    this._setActiveMarker(stopNumber);
    this.map.flyTo({ center: coords, zoom: 8.5, duration: 750 });

    for (const [num, m] of this.stopMarkers.entries()) {
      const popup = m.getPopup();
      if (!popup) continue;
      if (num === stopNumber && !popup.isOpen()) {
        m.togglePopup();
      } else if (num !== stopNumber && popup.isOpen()) {
        m.togglePopup();
      }
    }
  }
}
