# Spotter Freight Dispatch Atlas — Optimal US Highway Fuel Router

**Django 6.1.4 + DRF 3.18.3** backend API and cartographic MapLibre workbench for computing minimum-cost US highway refueling schedules with **strictly 1 external routing API call** per uncached U.S. route.

---

Live Site - https://spotter-fuel-router-three.vercel.app/

## Quick Start (3 Commands)

```bash
pip install -r requirements.txt
python manage.py migrate && python manage.py load_fuel_stations
python manage.py runserver
```

- Interactive Dispatch Workbench: `http://127.0.0.1:8000/`
- Optimize API: `POST http://127.0.0.1:8000/api/v1/routes/optimize/`
- Health Check: `GET http://127.0.0.1:8000/api/v1/health/`

> To switch from the zero-config OSRM provider to OpenRouteService, set `ROUTING_PROVIDER=ors` and `ORS_API_KEY=<your-key>`.

---

## Architecture

```
POST /api/v1/routes/optimize/
  │
  ▼
OptimizeRouteRequestSerializer (DRF 3.18)
  │
  ▼
routing/services/planner.py (Orchestrator + Cache + Telemetry)
  ├──► routing/services/geocoding.py       ──► Offline US Gazetteer (30,392 places, 40,977 ZIPs)
  │                                            (Nominatim fallback only on street-address miss)
  ├──► routing/services/providers.py       ──► 1 HTTP call: OSRMProvider (default) / ORSProvider
  ├──► routing/services/spatial_index.py   ──► Thread-safe 3D ECEF cKDTree (6,626 stations)
  │                                            5-mi polyline resample; 10 -> 20 -> 35 mi gap widening
  └──► routing/services/optimizer.py       ──► Pure-Python O(N) Monotonic-Deque Refueling Solver
        │
        ▼
  PlannedRoute (UUID) ──► JSON + GeoJSON FeatureCollection + /map/<uuid>/
```

### Project Layout

- `config/` — Django 6.1 settings, WhiteNoise static middleware, root URL routing
- `routing/models.py` — `FuelStation` (indexed by `(state, city)` and `(latitude, longitude)`) and `PlannedRoute` (UUID payload store)
- `routing/management/commands/load_fuel_stations.py` — Idempotent bulk CSV ingestion (< 1s, zero network calls)
- `routing/services/geocoding.py` — Offline US place, ZIP, and coordinate resolver with non-US rejection
- `routing/services/providers.py` — `RoutingProvider` protocol, `OSRMProvider`, `OpenRouteServiceProvider`, domain exceptions
- `routing/services/spatial_index.py` — Thread-safe `cKDTree` over 3D unit-sphere `(x, y, z)` coordinates
- `routing/services/optimizer.py` — Pure-Python $O(N)$ monotonic-deque solver + deterministic forward verifier
- `routing/api/` — Thin DRF views & serializers
- `routing/templates/` & `routing/static/` — Django-served MapLibre GL JS + OpenFreeMap Positron workbench
- `scripts/build_us_gazetteer.py` — Reproducible generator for `data/us_place_coords.json` & `data/us_zip_coords.json`
- `postman/spotter_fuel_router.postman_collection.json` — Ready-to-run collection with Postman MapLibre Visualizer

---

## CSV Data-Cleaning Decisions

`fuel-prices-for-be-assessment.csv` contains **8,151** raw rows with no latitude/longitude columns:

1. **Whitespace normalization**: Stripped leading/trailing whitespace on all string fields (`City` had 1,256 padded entries, `Address` had 97, `Truckstop Name` had 3).
2. **US-only filtering**: Filtered strictly to the 50 US states + `DC`, dropping **620** Canadian rows (`ON, AB, BC, MB, SK, YT, QC, NS, NB`).
3. **Deduplication by `OPIS Truckstop ID`**: **7,531** US rows collapsed to **6,626** unique OPIS IDs (**568** US IDs had multiple price rows; **905** duplicate rows merged). Retained the minimum `Retail Price` per station with deterministic tie-break on `(retail_price, rack_id, name)` and stored `price_variants_count`.
4. **Offline `(City, State)` geocoding**: Because 97.1% of `Address` values are highway exit descriptors (e.g., `I-44, EXIT 283 & US-69`), `scripts/build_us_gazetteer.py` pre-builds `data/us_place_coords.json` from `pgeocode` + `geonamescache`. Ingestion resolves **6,626 / 6,626 (100.00%)** stations offline in **977 ms** with zero network calls.

---

## Proof Sketch: Exact $O(N)$ Monotonic-Deque Refueling Algorithm

Let candidate corridor stations sorted by `(milepost, detour_miles, retail_price, opis_id)` be $s_0, \dots, s_{N-1}$ with usable tank capacity $C = \frac{\text{max\_range} - \text{reserve}}{\text{mpg}}$ (default $50.0\text{ gal}$).

We model the fuel currently in the tank as a `collections.deque` of uncommitted fuel lots ordered monotonically from cheapest at the front (`popleft`) to most expensive at the back (`pop`):

1. **Pre-owned initial fuel**: Enters at the front with `station_idx = -1` (never evicted).
2. **Drive leg $\Delta d$**: Burn $\Delta d / \text{mpg}$ gallons from the cheapest front (`popleft`). Fuel is committed to `purchased[lot.station_idx]` **only as it is burned**.
3. **Arrive at station $i$**: Any uncommitted fuel remaining in the tank priced worse than `(s_i.price, s_i.detour_miles)` can be strictly improved by replacing it with fuel bought at $s_i$. Therefore we evict from the back (`pop`) while `(back.price, back.detour_miles) > (s_i.price, s_i.detour_miles)`, then top up the tank to $C$ with fuel from $s_i$.
4. **Optimality & Complexity**: Every lot is pushed onto the deque once and removed at most once (either burned via `popleft` or evicted via `pop`), yielding **$O(N)$ time** and **$O(N)$ space**. By exchange argument, never burning a more-expensive lot when a cheaper reachable replacement exists matches the exact continuous Linear Programming optimum—verified in tests against `scipy.optimize.linprog(method="highs")` across randomized routes.

---

## API Reference

### `POST /api/v1/routes/optimize/`

**Request:**
```json
{
  "start": "Los Angeles, CA",
  "finish": "New York, NY",
  "initial_fuel_gallons": 50.0,
  "reserve_miles": 0.0
}
```
`start` and `finish` accept `"City, ST"`, `"City, State"`, 5-digit US ZIP codes, `"lat, lon"` strings, `{"lat": ..., "lon": ...}` objects, or US street addresses.

**Response (`200 OK`):** Includes `X-External-API-Calls` and `X-Response-Time-Ms` headers, `route_id`, `map_url`, `start`/`finish`, `route`, ordered `fuel_stops`, `fuel_summary`, `route_geojson` (`FeatureCollection`), and `meta`.

**Error Status Codes:**
- `400 Bad Request` — Invalid input, unknown location, or non-US coordinates/route (`route_not_in_usa`)
- `422 Unprocessable Entity` — Segment gap exceeds vehicle range (`unreachable_fuel_gap`)
- `502 Bad Gateway` — Upstream routing provider unavailable (`routing_service_error`)

### Worldwide map mode

Select **Worldwide map only** in the workbench, or pass `"route_only": true` with your start and finish in the same POST request:

```json
{"start": "Jaipur, India", "finish": "New Delhi, India", "route_only": true}
```

The API returns a mapped driving route where the provider has connected road coverage, distance, and gallons at 10 MPG. The supplied fuel-price dataset drives the U.S. assessment workflow. Worldwide mode returns `fuel_summary.status: "unavailable"`, a null cost and no suggested stops, since it cannot price or validate refueling outside the assessment workflow. Worldwide routes are displayed immediately and are not saved to history. Coordinates avoid geocoding calls. Uncached place names can add up to two geocoding calls.

### `GET /api/v1/routes/<uuid:route_id>/`
Returns the persisted route optimization JSON payload (`0` external calls).

### `GET /api/v1/health/`
Returns DB station count, `StationSpatialIndex` readiness, and active `ROUTING_PROVIDER`.

---

## Measured Benchmarks & Verification

Measured locally on Python 3.12.13 / Django 6.1.4 with all 6,626 stations loaded:

| Metric / Route | Distance | Stations Evaluated | Stops | Total Fuel Cost | Compute Time | Total Latency (1 OSRM Call) | Cache Hit Latency (0 Calls) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `load_fuel_stations` | — | 6,626 (100% matched) | — | — | **977 ms** | — | — |
| `Los Angeles, CA → New York, NY` | 2,796.06 mi | 451 | 16 | $693.96 | **88.32 ms** | 1,745.88 ms | **10.27 ms** |
| `Seattle, WA → Miami, FL` | 3,324.19 mi | 451 | 20 | $838.29 | **57.29 ms** | 1,137.72 ms | **9.23 ms** |
| `Chicago, IL → Dallas, TX` | 966.95 mi | 197 | 4 | $134.76 | **19.29 ms** | 771.18 ms | **2.23 ms** |
| `Austin, TX → Dallas, TX` | 195.39 mi | 62 | 0 | $0.00 | **7.77 ms** | 606.51 ms | **1.28 ms** |

Run the test suite:
```bash
pytest
```

