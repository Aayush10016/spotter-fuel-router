"""Regenerate offline US gazetteer JSON files (data/us_place_coords.json and data/us_zip_coords.json).

Sources:
- pgeocode ('us' GeoNames postal gazetteer, ~41k ZIPs -> place centroids + ZIP centroids)
- geonamescache (GeoNames US cities, overriding major city centers accurately)

Usage:
    python scripts/build_us_gazetteer.py
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import geonamescache
import pgeocode

BASE_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = BASE_DIR / "fuel-prices-for-be-assessment.csv"
PLACES_OUT = BASE_DIR / "data" / "us_place_coords.json"
ZIPS_OUT = BASE_DIR / "data" / "us_zip_coords.json"

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "DC",
}


def normalize_city(name: str) -> str:
    """Normalize a US city/place name for deterministic dictionary lookup."""
    s = name.strip().lower()
    s = re.sub(r"^st\.?\s+", "saint ", s)
    s = re.sub(r"^ste\.?\s+", "sainte ", s)
    s = re.sub(r"^mt\.?\s+", "mount ", s)
    s = re.sub(r"^ft\.?\s+", "fort ", s)
    s = re.sub(r"[.\'\-\s]+", "", s)
    return s


def build_gazetteer() -> None:
    PLACES_OUT.parent.mkdir(parents=True, exist_ok=True)

    nomi = pgeocode.Nominatim("us")
    df = nomi._data

    place_acc: dict[str, list[tuple[float, float, str]]] = {}
    zips_map: dict[str, dict[str, object]] = {}

    for _, row in df.iterrows():
        state = str(row["state_code"]).strip().upper()
        place = str(row["place_name"]).strip()
        postal = str(row["postal_code"]).strip().zfill(5)
        lat, lon = row["latitude"], row["longitude"]
        if state not in US_STATES or not place:
            continue
        if lat != lat or lon != lon:  # NaN check
            continue
        f_lat = round(float(lat), 5)
        f_lon = round(float(lon), 5)

        if len(postal) == 5 and postal.isdigit():
            zips_map[postal] = {
                "city": place,
                "state": state,
                "lat": f_lat,
                "lon": f_lon,
            }

        key = f"{normalize_city(place)}|{state}"
        place_acc.setdefault(key, []).append((f_lat, f_lon, place))

    places_map: dict[str, dict[str, object]] = {}
    for key, pts in place_acc.items():
        state = key.split("|", 1)[1]
        avg_lat = round(sum(p[0] for p in pts) / len(pts), 5)
        avg_lon = round(sum(p[1] for p in pts) / len(pts), 5)
        places_map[key] = {
            "city": pts[0][2],
            "state": state,
            "lat": avg_lat,
            "lon": avg_lon,
        }

    # Overlay exact GeoNames city centers for major cities.
    gc = geonamescache.GeonamesCache()
    for city_obj in gc.get_cities().values():
        if city_obj.get("countrycode") != "US":
            continue
        state = str(city_obj.get("admin1code", "")).strip().upper()
        if state not in US_STATES:
            continue
        name = str(city_obj.get("name", "")).strip()
        if not name:
            continue
        key = f"{normalize_city(name)}|{state}"
        places_map[key] = {
            "city": name,
            "state": state,
            "lat": round(float(city_obj["latitude"]), 5),
            "lon": round(float(city_obj["longitude"]), 5),
        }

    # Verify 100% coverage of CSV US (City, State) pairs.
    if CSV_PATH.exists():
        with CSV_PATH.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            csv_keys = {
                (r["City"].strip(), r["State"].strip().upper())
                for r in reader
                if r["State"].strip().upper() in US_STATES
            }
        missing = [
            f"{city}, {state}"
            for city, state in sorted(csv_keys)
            if f"{normalize_city(city)}|{state}" not in places_map
        ]
        if missing:
            raise RuntimeError(f"Unresolved CSV places ({len(missing)}): {missing[:10]}")
        print(f"Verified 100% coverage of all {len(csv_keys)} unique CSV (City, State) pairs.")

    with PLACES_OUT.open("w", encoding="utf-8") as f:
        json.dump(places_map, f, separators=(",", ":"), sort_keys=True)

    with ZIPS_OUT.open("w", encoding="utf-8") as f:
        json.dump(zips_map, f, separators=(",", ":"), sort_keys=True)

    print(
        f"Wrote {len(places_map)} places to {PLACES_OUT} ({PLACES_OUT.stat().st_size / 1024:.1f} KB) "
        f"and {len(zips_map)} ZIPs to {ZIPS_OUT} ({ZIPS_OUT.stat().st_size / 1024:.1f} KB)."
    )


if __name__ == "__main__":
    build_gazetteer()
