/**
 * Theme-reactive interactive Fuel Tank Telemetry sawtooth SVG chart (Gallons 0-50 vs Trip Miles).
 * Uses two-lane collision avoidance so stop labels never overlap.
 */
import { escapeHtml, formatPrice } from "./utils.js";

const DEFAULT_READOUT = "Click or hover any stop node to inspect tank & price telemetry.";

function getChartPalette() {
  const styles = getComputedStyle(document.documentElement);
  return {
    grid: styles.getPropertyValue("--chart-grid").trim() || "#DCD6C8",
    line: styles.getPropertyValue("--chart-line").trim() || "#1B5E3F",
    area: styles.getPropertyValue("--chart-area").trim() || "rgba(27, 94, 63, 0.11)",
    axis: styles.getPropertyValue("--chart-axis").trim() || "#596168",
    amber: styles.getPropertyValue("--chart-amber").trim() || "#C96A1B",
    reserve: styles.getPropertyValue("--chart-reserve").trim() || "#B43B2E",
    dotStroke: styles.getPropertyValue("--surface").trim() || "#FDFBF7",
  };
}

function formatStopReadout(stop) {
  return `#${stop.stop_number} · ${stop.station_name} (${stop.city}, ${stop.state}) · ${formatPrice(stop.retail_price_per_gallon)} · +${stop.gallons_purchased.toFixed(1)} gal · Tank ${stop.tank_before_gallons.toFixed(1)}→${stop.tank_after_gallons.toFixed(1)} gal · Mi ${stop.milepost.toFixed(1)}`;
}

export function renderTankChart(
  mountEl,
  routeData,
  { readoutEl = null, onSelectStop = null, activeStopNumber = null } = {}
) {
  if (!mountEl || !routeData) return;

  const colors = getChartPalette();
  const totalMiles = Math.max(1, routeData.route.total_distance_miles);
  const mpg = routeData.fuel_summary.vehicle_mpg || 10;
  const maxCap = (routeData.fuel_summary.max_range_miles || 500) / mpg;
  const initialGal = routeData.fuel_summary.initial_fuel_gallons;
  const endingGal = routeData.fuel_summary.ending_fuel_gallons;
  const stops = routeData.fuel_stops || [];

  const minBefore = stops.length > 0 ? Math.min(...stops.map((s) => s.tank_before_gallons)) : endingGal;
  const reserveGal = Math.max(0, Math.min(maxCap, Number((routeData.reserve_miles || 0) / mpg)));

  const points = [{ mile: 0, gal: initialGal }];
  for (const stop of stops) {
    points.push({ mile: stop.milepost, gal: stop.tank_before_gallons });
    points.push({ mile: stop.milepost, gal: stop.tank_after_gallons });
  }
  points.push({ mile: totalMiles, gal: endingGal });

  const W = 400;
  const H = 166;
  const padL = 32;
  const padR = 14;
  const padT = 26;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const xOf = (m) => padL + (m / totalMiles) * plotW;
  const yOf = (g) => padT + plotH - (Math.max(0, Math.min(maxCap, g)) / maxCap) * plotH;

  const polyPoints = points.map((p) => `${xOf(p.mile).toFixed(1)},${yOf(p.gal).toFixed(1)}`).join(" ");
  const areaPoints = `${xOf(0).toFixed(1)},${yOf(0).toFixed(1)} ${polyPoints} ${xOf(totalMiles).toFixed(1)},${yOf(0).toFixed(1)}`;

  const gridLines = [0, 25, 50]
    .map((g) => {
      const y = yOf(g).toFixed(1);
      return `
        <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="${colors.grid}" stroke-width="1" stroke-dasharray="${g === 0 ? "" : "3,3"}" />
        <text x="${padL - 5}" y="${Number(y) + 3}" text-anchor="end" font-family="IBM Plex Mono, monospace" font-size="9" fill="${colors.axis}">${g}</text>
      `;
    })
    .join("");

  const reserveLine =
    reserveGal > 0.5 && minBefore >= 0
      ? `<line x1="${padL}" y1="${yOf(reserveGal).toFixed(1)}" x2="${W - padR}" y2="${yOf(reserveGal).toFixed(1)}" stroke="${colors.reserve}" stroke-width="1" stroke-dasharray="4,3" opacity="0.8" />`
      : "";

  const xTicks = [0, Math.round(totalMiles / 2), Math.round(totalMiles)]
    .map((m) => {
      const x = xOf(m).toFixed(1);
      const anchor = m === 0 ? "start" : m === Math.round(totalMiles) ? "end" : "middle";
      return `<text x="${x}" y="${H - 6}" text-anchor="${anchor}" font-family="IBM Plex Mono, monospace" font-size="9" fill="${colors.axis}">${m.toLocaleString()} mi</text>`;
    })
    .join("");

  const placedBoxes = [];
  const laneOffsets = [13, 23];
  const minX = padL + 10;
  const maxX = W - padR - 10;

  const stopNodes = stops
    .map((stop) => {
      const cx = xOf(stop.milepost);
      const cy = yOf(stop.tank_after_gallons);
      const label = `#${stop.stop_number}`;
      const labelWidth = label.length * 6.2 + 6;
      const clampedX = Math.max(minX, Math.min(maxX, cx));

      let chosenY = null;
      for (const offset of laneOffsets) {
        const candidateY = Math.max(10, cy - offset);
        const box = {
          left: clampedX - labelWidth * 0.5,
          right: clampedX + labelWidth * 0.5,
          top: candidateY - 9,
          bottom: candidateY + 2,
        };
        const overlaps = placedBoxes.some(
          (other) =>
            !(
              box.right < other.left ||
              box.left > other.right ||
              box.bottom < other.top ||
              box.top > other.bottom
            )
        );
        if (!overlaps) {
          placedBoxes.push(box);
          chosenY = candidateY;
          break;
        }
      }

      const isActive = activeStopNumber === stop.stop_number;
      const leaderLine =
        chosenY !== null && cy - chosenY > 13
          ? `<line x1="${cx.toFixed(1)}" y1="${(cy - 4).toFixed(1)}" x2="${clampedX.toFixed(1)}" y2="${(chosenY + 2).toFixed(1)}" stroke="${colors.amber}" stroke-width="0.8" opacity="0.65" />`
          : "";
      const labelMarkup =
        chosenY !== null
          ? `<text x="${clampedX.toFixed(1)}" y="${chosenY.toFixed(1)}" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="8.5" font-weight="600" fill="${colors.amber}">${label}</text>`
          : "";

      return `
        <g class="chart-stop-node${isActive ? " is-active" : ""}" data-stop="${stop.stop_number}" tabindex="0" role="button" aria-label="Stop #${stop.stop_number} ${escapeHtml(stop.station_name)}">
          ${leaderLine}
          ${labelMarkup}
          <circle class="stop-dot" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${isActive ? 5.2 : 3.6}" fill="${colors.amber}" stroke="${colors.dotStroke}" stroke-width="1.3" />
          <circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="5.5" fill="transparent" />
        </g>
      `;
    })
    .join("");

  mountEl.innerHTML = `
    <svg class="tank-chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Fuel tank level across route miles">
      ${gridLines}
      ${reserveLine}
      <polygon points="${areaPoints}" fill="${colors.area}" />
      <polyline points="${polyPoints}" fill="none" stroke="${colors.line}" stroke-width="2" stroke-linejoin="round" />
      ${stopNodes}
      ${xTicks}
    </svg>
  `;

  if (readoutEl) {
    if (activeStopNumber != null) {
      const match = stops.find((s) => s.stop_number === activeStopNumber);
      if (match) {
        readoutEl.textContent = formatStopReadout(match);
        readoutEl.classList.add("is-highlighted");
      }
    } else {
      readoutEl.textContent = stops.length > 0 ? DEFAULT_READOUT : "Direct trip — no refueling stops needed.";
      readoutEl.classList.remove("is-highlighted");
    }
  }

  const stopByNumber = new Map(stops.map((s) => [s.stop_number, s]));
  mountEl.querySelectorAll(".chart-stop-node").forEach((nodeEl) => {
    const stopNum = Number(nodeEl.dataset.stop);
    const stop = stopByNumber.get(stopNum);
    if (!stop) return;

    const previewReadout = () => {
      if (readoutEl) {
        readoutEl.textContent = formatStopReadout(stop);
        readoutEl.classList.add("is-highlighted");
      }
    };

    nodeEl.addEventListener("mouseenter", previewReadout);
    nodeEl.addEventListener("focus", previewReadout);
    nodeEl.addEventListener("click", () => {
      highlightChartStop(mountEl, readoutEl, routeData, stopNum);
      if (onSelectStop) onSelectStop(stopNum);
    });
    nodeEl.addEventListener("keydown", (evt) => {
      if (evt.key === "Enter" || evt.key === " ") {
        evt.preventDefault();
        highlightChartStop(mountEl, readoutEl, routeData, stopNum);
        if (onSelectStop) onSelectStop(stopNum);
      }
    });
  });
}

export function highlightChartStop(mountEl, readoutEl, routeData, stopNumber) {
  if (!mountEl) return;
  mountEl.querySelectorAll(".chart-stop-node").forEach((el) => {
    const isMatch = Number(el.dataset.stop) === stopNumber;
    el.classList.toggle("is-active", isMatch);
    const dot = el.querySelector(".stop-dot");
    if (dot) dot.setAttribute("r", isMatch ? "5.2" : "3.6");
  });

  if (readoutEl && routeData && Array.isArray(routeData.fuel_stops)) {
    const match = routeData.fuel_stops.find((s) => s.stop_number === stopNumber);
    if (match) {
      readoutEl.textContent = formatStopReadout(match);
      readoutEl.classList.add("is-highlighted");
    }
  }
}
