"""External routing provider protocol, implementations, and domain exceptions."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol, Sequence, runtime_checkable

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

METERS_PER_MILE = 1609.344
SECONDS_PER_HOUR = 3600.0


class RoutingServiceError(Exception):
    """Raised when an upstream routing or geocoding service fails."""


class LocationNotFoundError(Exception):
    """Raised when an origin or destination cannot be resolved to coordinates."""


class RouteNotInUSAError(Exception):
    """Raised when origin, destination, or route geometry falls outside the USA."""


class UnreachableFuelGapError(Exception):
    """Raised when a route segment exceeds the vehicle's maximum range without a station."""

    def __init__(self, message: str, gap_miles: float | None = None) -> None:
        super().__init__(message)
        self.gap_miles = gap_miles


@dataclass(frozen=True, slots=True)
class RouteGeometry:
    """Normalized driving route returned by a RoutingProvider."""

    total_distance_miles: float
    estimated_duration_hours: float
    encoded_polyline: str
    coordinates: tuple[tuple[float, float], ...]
    bounding_box: tuple[float, float, float, float]  # [min_lon, min_lat, max_lon, max_lat]
    provider: str


@runtime_checkable
class RoutingProvider(Protocol):
    """Protocol implemented by highway routing backends (OSRM, OpenRouteService)."""

    name: str

    def fetch_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
    ) -> RouteGeometry:
        """Fetch a single driving route between origin and destination."""


def decode_polyline(encoded: str, precision: int = 5) -> list[tuple[float, float]]:
    """Decode a Google-encoded polyline string into (lat, lon) tuples."""
    if not encoded:
        return []
    scale = 10.0**precision
    coords: list[tuple[float, float]] = []
    index = 0
    lat = 0
    lon = 0
    length = len(encoded)

    while index < length:
        for is_lon in (False, True):
            shift = 0
            result = 0
            while True:
                if index >= length:
                    raise ValueError("Malformed encoded polyline string.")
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            if is_lon:
                lon += delta
            else:
                lat += delta
        coords.append((lat / scale, lon / scale))
    return coords


def encode_polyline(coords: Sequence[tuple[float, float]], precision: int = 5) -> str:
    """Encode (lat, lon) tuples into a Google-encoded polyline string."""
    scale = 10**precision
    output: list[str] = []
    prev_lat = 0
    prev_lon = 0

    for lat, lon in coords:
        ilat = round(lat * scale)
        ilon = round(lon * scale)
        for val in (ilat - prev_lat, ilon - prev_lon):
            shifted = ~(val << 1) if val < 0 else (val << 1)
            while shifted >= 0x20:
                output.append(chr((0x20 | (shifted & 0x1F)) + 63))
                shifted >>= 5
            output.append(chr(shifted + 63))
        prev_lat, prev_lon = ilat, ilon

    return "".join(output)


def _compute_bbox(coords: Sequence[tuple[float, float]]) -> tuple[float, float, float, float]:
    lats = [c[0] for c in coords]
    lons = [c[1] for c in coords]
    return (
        round(min(lons), 6),
        round(min(lats), 6),
        round(max(lons), 6),
        round(max(lats), 6),
    )


class OSRMProvider:
    """Zero-config public OSRM driving route provider (1 HTTP call per route)."""

    name = "osrm"

    def __init__(self, base_url: str | None = None, timeout: float | None = None) -> None:
        self.base_url = (base_url or settings.OSRM_BASE_URL).rstrip("/")
        self.timeout = timeout if timeout is not None else float(settings.REQUEST_TIMEOUT_SECONDS)

    def fetch_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
    ) -> RouteGeometry:
        url = (
            f"{self.base_url}/route/v1/driving/"
            f"{origin_lon:.6f},{origin_lat:.6f};{dest_lon:.6f},{dest_lat:.6f}"
        )
        params = {
            "overview": "full",
            "geometries": "polyline",
            "steps": "false",
        }
        try:
            response = requests.get(
                url,
                params=params,
                headers={"User-Agent": settings.NOMINATIM_USER_AGENT},
                timeout=self.timeout,
            )
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as exc:
            logger.warning("OSRM request failed: %s", exc)
            raise RoutingServiceError(f"OSRM routing service error: {exc}") from exc
        except ValueError as exc:
            raise RoutingServiceError(f"Invalid JSON from OSRM: {exc}") from exc

        if data.get("code") != "Ok" or not data.get("routes"):
            code = data.get("code", "Unknown")
            msg = data.get("message", "No drivable route found")
            if code in ("NoRoute", "NoSegment"):
                raise LocationNotFoundError(f"OSRM could not find a drivable route: {msg}")
            raise RoutingServiceError(f"OSRM returned error code '{code}': {msg}")

        route = data["routes"][0]
        encoded = route.get("geometry", "")
        coords = tuple(decode_polyline(encoded, precision=5))
        if len(coords) < 2:
            raise RoutingServiceError("OSRM returned an empty route geometry.")

        distance_miles = float(route["distance"]) / METERS_PER_MILE
        duration_hours = float(route["duration"]) / SECONDS_PER_HOUR

        return RouteGeometry(
            total_distance_miles=distance_miles,
            estimated_duration_hours=duration_hours,
            encoded_polyline=encoded,
            coordinates=coords,
            bounding_box=_compute_bbox(coords),
            provider=self.name,
        )


class OpenRouteServiceProvider:
    """OpenRouteService driving route provider configured via ROUTING_PROVIDER=ors."""

    name = "ors"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.ORS_API_KEY
        self.base_url = (base_url or settings.ORS_BASE_URL).rstrip("/")
        self.timeout = timeout if timeout is not None else float(settings.REQUEST_TIMEOUT_SECONDS)
        if not self.api_key:
            raise RoutingServiceError(
                "ORS_API_KEY must be set when ROUTING_PROVIDER=ors."
            )

    def fetch_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
    ) -> RouteGeometry:
        url = f"{self.base_url}/v2/directions/driving-car"
        payload = {
            "coordinates": [
                [origin_lon, origin_lat],
                [dest_lon, dest_lat],
            ],
            "instructions": False,
        }
        headers = {
            "Authorization": self.api_key,
            "Content-Type": "application/json",
            "User-Agent": settings.NOMINATIM_USER_AGENT,
        }
        try:
            response = requests.post(
                url,
                json=payload,
                headers=headers,
                timeout=self.timeout,
            )
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as exc:
            logger.warning("OpenRouteService request failed: %s", exc)
            raise RoutingServiceError(f"OpenRouteService error: {exc}") from exc
        except ValueError as exc:
            raise RoutingServiceError(f"Invalid JSON from OpenRouteService: {exc}") from exc

        routes = data.get("routes") or []
        if not routes:
            raise LocationNotFoundError("OpenRouteService could not find a drivable route.")

        route = routes[0]
        encoded = route.get("geometry", "")
        coords = tuple(decode_polyline(encoded, precision=5))
        if len(coords) < 2:
            raise RoutingServiceError("OpenRouteService returned an empty route geometry.")

        summary = route.get("summary", {})
        distance_miles = float(summary["distance"]) / METERS_PER_MILE
        duration_hours = float(summary["duration"]) / SECONDS_PER_HOUR

        return RouteGeometry(
            total_distance_miles=distance_miles,
            estimated_duration_hours=duration_hours,
            encoded_polyline=encoded,
            coordinates=coords,
            bounding_box=_compute_bbox(coords),
            provider=self.name,
        )


def get_routing_provider() -> RoutingProvider:
    """Return the active RoutingProvider configured by environment/settings."""
    provider_name = (settings.ROUTING_PROVIDER or "osrm").strip().lower()
    if provider_name == "ors":
        return OpenRouteServiceProvider()
    if provider_name == "osrm":
        return OSRMProvider()
    raise RoutingServiceError(f"Unsupported ROUTING_PROVIDER: '{provider_name}'")
