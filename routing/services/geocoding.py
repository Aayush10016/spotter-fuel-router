"""Offline US place/ZIP/coordinate resolver with cached Nominatim fallback."""
from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache
from scipy.spatial import cKDTree

from routing.services.providers import (
    LocationNotFoundError,
    RouteNotInUSAError,
    RoutingServiceError,
)

logger = logging.getLogger(__name__)

US_STATE_CODES: frozenset[str] = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
        "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
        "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
        "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
        "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
        "DC",
    }
)

CANADIAN_PROVINCE_CODES: frozenset[str] = frozenset(
    {"ON", "AB", "BC", "MB", "SK", "YT", "QC", "NS", "NB", "PE", "NL", "NT", "NU"}
)

STATE_NAME_TO_CODE: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY", "district of columbia": "DC",
    "washington dc": "DC", "washington d.c.": "DC", "d.c.": "DC",
}

CODE_TO_STATE_NAME: dict[str, str] = {
    code: name.title()
    for name, code in STATE_NAME_TO_CODE.items()
    if name not in ("washington dc", "washington d.c.", "d.c.")
}

_COORD_STR_RE = re.compile(
    r"^\s*([-+]?\d+(?:\.\d+)?)\s*,\s*([-+]?\d+(?:\.\d+)?)\s*$"
)
_ZIP_RE = re.compile(r"^\s*(\d{5})(?:-\d{4})?\s*(?:,?\s*(?:US|USA|United States))?\s*$", re.IGNORECASE)
_CITY_STATE_RE = re.compile(
    r"^\s*([^,]+?)\s*,\s*([A-Za-z.\s]+?)(?:\s*,\s*(?:US|USA|United States(?:\s+of\s+America)?))?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ResolvedLocation:
    """Geocoded US location used as route origin or destination."""

    query: str
    resolved_name: str
    lat: float
    lon: float
    state: str
    external_api_called: bool = False


def normalize_city_key(city: str) -> str:
    """Normalize US city names consistently with scripts/build_us_gazetteer.py."""
    s = city.strip().lower()
    s = re.sub(r"^st\.?\s+", "saint ", s)
    s = re.sub(r"^ste\.?\s+", "sainte ", s)
    s = re.sub(r"^mt\.?\s+", "mount ", s)
    s = re.sub(r"^ft\.?\s+", "fort ", s)
    s = re.sub(r"[.\'\-\s]+", "", s)
    return s


def is_us_coordinate(lat: float, lon: float) -> bool:
    """Validate that (lat, lon) lies within US states + DC (CONUS, AK, HI)."""
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False

    # Reject Southern Ontario / Quebec corridors that overlap CONUS lat/lon bounding box.
    if 43.25 <= lat <= 46.5 and -82.3 <= lon <= -79.1:
        return False
    if 45.02 <= lat <= 49.5 and -79.1 <= lon <= -70.6:
        return False

    in_conus = 24.4 <= lat <= 49.4 and -124.8 <= lon <= -66.9
    in_ak = 51.2 <= lat <= 71.5 and -179.2 <= lon <= -129.9
    in_hi = 18.8 <= lat <= 22.3 and -160.3 <= lon <= -154.7
    return in_conus or in_ak or in_hi


class USGazetteer:
    """Thread-safe offline US places & ZIP lookup backed by committed JSON files."""

    _instance: USGazetteer | None = None
    _lock = threading.Lock()

    def __init__(self, places_path: Path, zips_path: Path) -> None:
        self.places: dict[str, dict[str, Any]] = {}
        self.zips: dict[str, dict[str, Any]] = {}
        self._place_states: list[str] = []
        self._place_names: list[str] = []
        self._place_tree: cKDTree | None = None

        if places_path.exists():
            with places_path.open("r", encoding="utf-8") as f:
                self.places = json.load(f)
        if zips_path.exists():
            with zips_path.open("r", encoding="utf-8") as f:
                self.zips = json.load(f)

        if self.places:
            lats = np.array([v["lat"] for v in self.places.values()], dtype=np.float64)
            lons = np.array([v["lon"] for v in self.places.values()], dtype=np.float64)
            lat_rad = np.radians(lats)
            lon_rad = np.radians(lons)
            ecef = np.column_stack(
                (
                    np.cos(lat_rad) * np.cos(lon_rad),
                    np.cos(lat_rad) * np.sin(lon_rad),
                    np.sin(lat_rad),
                )
            )
            self._place_tree = cKDTree(ecef)
            self._place_states = [str(v["state"]) for v in self.places.values()]
            self._place_names = [f"{v['city']}, {v['state']}" for v in self.places.values()]

        logger.info(
            "Loaded offline US gazetteer (%d places, %d ZIPs).",
            len(self.places),
            len(self.zips),
        )

    @classmethod
    def get_instance(cls) -> USGazetteer:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls(
                        Path(settings.US_PLACE_COORDS_PATH),
                        Path(settings.US_ZIP_COORDS_PATH),
                    )
        return cls._instance

    def lookup_place(self, city: str, state_code: str) -> dict[str, Any] | None:
        key = f"{normalize_city_key(city)}|{state_code.strip().upper()}"
        return self.places.get(key)

    def lookup_zip(self, zip_code: str) -> dict[str, Any] | None:
        return self.zips.get(zip_code.strip()[:5])

    def nearest_place_info(self, lat: float, lon: float) -> tuple[str, str]:
        """Return (nearest_city_state, state_code) for a US coordinate."""
        if self._place_tree is None:
            return f"{lat:.4f}, {lon:.4f}", ""
        lat_r = np.radians(lat)
        lon_r = np.radians(lon)
        vec = np.array(
            [
                np.cos(lat_r) * np.cos(lon_r),
                np.cos(lat_r) * np.sin(lon_r),
                np.sin(lat_r),
            ],
            dtype=np.float64,
        )
        _, idx = self._place_tree.query(vec)
        return self._place_names[int(idx)], self._place_states[int(idx)]


def _parse_state_token(token: str) -> str | None:
    cleaned = token.strip()
    upper = cleaned.upper()
    if upper in US_STATE_CODES:
        return upper
    return STATE_NAME_TO_CODE.get(cleaned.lower())


def _nominatim_geocode(query: str) -> ResolvedLocation:
    """Resolve a free-form US street address via Nominatim with persistent cache."""
    cache_key = f"geocode:nominatim:{query.strip().lower()}"
    cached = cache.get(cache_key)
    if cached is not None:
        if cached.get("error") == "not_usa":
            raise RouteNotInUSAError(f"Location '{query}' is outside the United States.")
        if cached.get("error") == "not_found":
            raise LocationNotFoundError(f"Could not geocode location '{query}'.")
        return ResolvedLocation(
            query=query,
            resolved_name=cached["resolved_name"],
            lat=cached["lat"],
            lon=cached["lon"],
            state=cached["state"],
            external_api_called=False,
        )

    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": query,
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": 1,
                "countrycodes": "us",
            },
            headers={"User-Agent": settings.NOMINATIM_USER_AGENT},
            timeout=float(settings.REQUEST_TIMEOUT_SECONDS),
        )
        resp.raise_for_status()
        results = resp.json()
    except requests.RequestException as exc:
        raise RoutingServiceError(f"Geocoding service error for '{query}': {exc}") from exc
    except ValueError as exc:
        raise RoutingServiceError(f"Invalid response from geocoder for '{query}': {exc}") from exc

    if not results:
        # Check globally without countrycodes to distinguish non-US vs unknown.
        try:
            global_resp = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": query, "format": "jsonv2", "addressdetails": 1, "limit": 1},
                headers={"User-Agent": settings.NOMINATIM_USER_AGENT},
                timeout=float(settings.REQUEST_TIMEOUT_SECONDS),
            )
            global_resp.raise_for_status()
            global_hits = global_resp.json()
        except requests.RequestException:
            global_hits = []

        if global_hits:
            cc = str(global_hits[0].get("address", {}).get("country_code", "")).lower()
            if cc and cc != "us":
                cache.set(cache_key, {"error": "not_usa"}, timeout=86400)
                raise RouteNotInUSAError(f"Location '{query}' is outside the United States.")

        cache.set(cache_key, {"error": "not_found"}, timeout=3600)
        raise LocationNotFoundError(f"Could not resolve location '{query}'.")

    hit = results[0]
    lat = float(hit["lat"])
    lon = float(hit["lon"])
    addr = hit.get("address", {})
    cc = str(addr.get("country_code", "us")).lower()
    if cc != "us" or not is_us_coordinate(lat, lon):
        cache.set(cache_key, {"error": "not_usa"}, timeout=86400)
        raise RouteNotInUSAError(f"Location '{query}' resolves outside the United States.")

    state_name = str(addr.get("state", "")).strip()
    state_code = _parse_state_token(state_name) or ""
    if not state_code:
        _, state_code = USGazetteer.get_instance().nearest_place_info(lat, lon)

    city_label = (
        addr.get("city")
        or addr.get("town")
        or addr.get("village")
        or addr.get("hamlet")
        or hit.get("display_name", query).split(",")[0]
    )
    resolved_name = f"{city_label}, {state_code}" if state_code else str(hit.get("display_name", query))

    payload = {
        "resolved_name": resolved_name,
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "state": state_code,
    }
    cache.set(cache_key, payload, timeout=86400)
    return ResolvedLocation(
        query=query,
        resolved_name=payload["resolved_name"],
        lat=payload["lat"],
        lon=payload["lon"],
        state=payload["state"],
        external_api_called=True,
    )


def resolve_location(raw_input: str | dict[str, Any]) -> ResolvedLocation:
    """
    Resolve a US location from:
    - {"lat": ..., "lon": ...} dict
    - "lat, lon" string
    - 5-digit US ZIP code
    - "City, ST" or "City, State"
    - Street address (Nominatim fallback, cached)
    """
    gazetteer = USGazetteer.get_instance()

    if isinstance(raw_input, dict):
        try:
            lat = float(raw_input["lat"])
            lon = float(raw_input["lon"])
        except (KeyError, TypeError, ValueError) as exc:
            raise LocationNotFoundError("Coordinate object must contain numeric 'lat' and 'lon'.") from exc

        if not is_us_coordinate(lat, lon):
            raise RouteNotInUSAError(
                f"Coordinates ({lat:.4f}, {lon:.4f}) are outside the United States."
            )
        nearest_name, state = gazetteer.nearest_place_info(lat, lon)
        return ResolvedLocation(
            query=f"{lat:.5f}, {lon:.5f}",
            resolved_name=nearest_name,
            lat=round(lat, 6),
            lon=round(lon, 6),
            state=state,
            external_api_called=False,
        )

    query = str(raw_input).strip()
    if not query:
        raise LocationNotFoundError("Location cannot be empty.")

    # 1. "lat, lon" string
    coord_match = _COORD_STR_RE.match(query)
    if coord_match:
        lat = float(coord_match.group(1))
        lon = float(coord_match.group(2))
        if not is_us_coordinate(lat, lon):
            raise RouteNotInUSAError(
                f"Coordinates ({lat:.4f}, {lon:.4f}) are outside the United States."
            )
        nearest_name, state = gazetteer.nearest_place_info(lat, lon)
        return ResolvedLocation(
            query=query,
            resolved_name=nearest_name,
            lat=round(lat, 6),
            lon=round(lon, 6),
            state=state,
            external_api_called=False,
        )

    # 2. 5-digit US ZIP code
    zip_match = _ZIP_RE.match(query)
    if zip_match:
        zip_code = zip_match.group(1)
        hit = gazetteer.lookup_zip(zip_code)
        if hit:
            return ResolvedLocation(
                query=query,
                resolved_name=f"{hit['city']}, {hit['state']} {zip_code}",
                lat=float(hit["lat"]),
                lon=float(hit["lon"]),
                state=str(hit["state"]),
                external_api_called=False,
            )
        raise LocationNotFoundError(f"Unknown US ZIP code '{zip_code}'.")

    # Reject explicit non-US country suffixes
    lower_q = query.lower()
    if any(
        lower_q.endswith(suffix)
        for suffix in (
            ", canada", ", ca", ", mexico", ", mx", ", uk", ", united kingdom",
            ", france", ", germany", ", india", ", china", ", australia",
        )
    ):
        # Note: ", ca" could be California ("Los Angeles, CA")! Only reject non-US countries above,
        # so do NOT reject ", ca" without checking city/state first!
        if not lower_q.endswith(", ca"):
            raise RouteNotInUSAError(f"Location '{query}' is outside the United States.")

    # 3. "City, ST" or "City, State"
    city_state_match = _CITY_STATE_RE.match(query)
    if city_state_match:
        city_part = city_state_match.group(1).strip()
        state_part = city_state_match.group(2).strip()
        state_upper = state_part.upper()

        if state_upper in CANADIAN_PROVINCE_CODES or state_part.lower() in (
            "ontario", "alberta", "british columbia", "quebec", "manitoba",
            "saskatchewan", "nova scotia", "new brunswick", "yukon",
        ):
            raise RouteNotInUSAError(f"Location '{query}' is in Canada, not the United States.")

        state_code = _parse_state_token(state_part)
        if state_code:
            hit = gazetteer.lookup_place(city_part, state_code)
            if hit:
                return ResolvedLocation(
                    query=query,
                    resolved_name=f"{hit['city']}, {hit['state']}",
                    lat=float(hit["lat"]),
                    lon=float(hit["lon"]),
                    state=str(hit["state"]),
                    external_api_called=False,
                )

    # 4. Street address / landmark fallback via Nominatim
    return _nominatim_geocode(query)
