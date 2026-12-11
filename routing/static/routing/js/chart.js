/**
 * Crisp inline SVG Fuel Tank Telemetry sawtooth chart (Gallons 0-50 vs Trip Miles).
 */
export function renderTankChart(mountEl, routeData) {
  if (!mountEl || !routeData) return;

  const totalMiles = Math.max(1, routeData.route.total_distance_miles);
  const mpg = routeData.fuel_summary.vehicle_mpg || 10;
  const maxCap = (routeData.fuel_summary.max_range_miles || 500) / mpg;
  const initialGal = routeData.fuel_summary.initial_fuel_gallons;
  const endingGal = routeData.fuel_summary.ending_fuel_gallons;
  const stops = routeData.fuel_stops || [];

  const points = [{ mile: 0, gal: initialGal, label: null }];
  for (const stop of stops) {
    points.push({ mile: stop.milepost, gal: stop.tank_before_gallons, label: null });
    points.push({
      mile: stop.milepost,
      gal: stop.tank_after_gallons,
      label: `#${stop.stop_number}`,
      price: stop.retail_price_per_gallon,
    });
  }
  points.push({ mile: totalMiles, gal: endingGal, label: null });

  const W = 380;
  const H = 152;
  const padL = 34;
  const padR = 14;
  const padT = 18;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const xOf = (m) => padL + (m / totalMiles) * plotW;
  const yOf = (g) => padT + plotH - (Math.max(0, Math.min(maxCap, g)) / maxCap) * plotH;

  const polyPoints = points.map((p) => `${xOf(p.mile).toFixed(1)},${yOf(p.gal).toFixed(1)}`).join(" ");
  const areaPoints = `${xOf(0).toFixed(1)},${yOf(0).toFixed(1)} ${polyPoints} ${xOf(totalMiles).toFixed(1)},${yOf(0).toFixed(1)}`;

  const gridLines = [0, 25, 50].map((g) => {
    const y = yOf(g).toFixed(1);
    return `
      <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#DCD6C8" stroke-width="1" stroke-dasharray="${g === 0 ? "" : "3,3"}" />
      <text x="${padL - 5}" y="${Number(y) + 3}" text-anchor="end" font-family="IBM Plex Mono, monospace" font-size="9.5" fill="#596168">${g}</text>
    `;
  }).join("");

  const xTicks = [0, Math.round(totalMiles / 2), Math.round(totalMiles)].map((m) => {
    const x = xOf(m).toFixed(1);
    const anchor = m === 0 ? "start" : m === Math.round(totalMiles) ? "end" : "middle";
    return `<text x="${x}" y="${H - 6}" text-anchor="${anchor}" font-family="IBM Plex Mono, monospace" font-size="9.5" fill="#596168">${m} mi</text>`;
  }).join("");

  const spikes = points
    .filter((p) => p.label)
    .map((p) => {
      const cx = xOf(p.mile).toFixed(1);
      const cy = yOf(p.gal).toFixed(1);
      return `
        <circle cx="${cx}" cy="${cy}" r="3.5" fill="#C96A1B" stroke="#FDFBF7" stroke-width="1.2" />
        <text x="${cx}" y="${Math.max(10, Number(cy) - 6)}" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="9" font-weight="600" fill="#C96A1B">${p.label}</text>
      `;
    })
    .join("");

  mountEl.innerHTML = `
    <svg class="tank-chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Fuel tank level across route miles">
      ${gridLines}
      <polygon points="${areaPoints}" fill="rgba(27, 94, 63, 0.10)" />
      <polyline points="${polyPoints}" fill="none" stroke="#1B5E3F" stroke-width="2" stroke-linejoin="round" />
      ${spikes}
      ${xTicks}
    </svg>
  `;
}
