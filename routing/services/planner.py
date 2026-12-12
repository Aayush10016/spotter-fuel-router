"""Route planning orchestrator coordinating geocoding, routing, spatial matching, optimization, and caching."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
import logging
import time
import uuid
from dataclasses import asdict
from decimal import Decimal
from typing import Any, Callable

from django.core.cache import cache

from routing.models import PlannedRoute
from routing.services.geocoding import (
    ResolvedLocation,
    is_us_coordinate,
    resolve_location,
    resolve_worldwide_location,
)
from routing.services.optimizer import FuelStopPlan, optimize_fuel_stops
from routing.services.providers import (
    RouteGeometry,
    RouteNotInUSAError,
    RoutingProvider,
    get_routing_provider,
)
from routing.services.spatial_index import StationSpatialIndex

logger = logging.getLogger(__name__)

DEFAULT_MPG = 10.0
DEFAULT_MAX_RANGE_MILES = 500.0
ROUTE_CACHE_TTL_SECONDS = 3600


def _cache_key_for_request(
    provider_name: str,
    start: ResolvedLocation,
    finish: ResolvedLocation,
    initial_fuel_gallons: float,
    reserve_miles: float,
) -> str:
    raw = json.dumps(
        {
            "provider": provider_name,
            "s": [round(start.lat, 5), round(start.lon, 5)],
            "f": [round(finish.lat, 5), round(finish.lon, 5)],
            "init": round(initial_fuel_gallons, 4),
            "res": round(reserve_miles, 2),
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"planned_route:v1:{digest}"


def _geometry_cache_key(
    provider_name: str,
    start: ResolvedLocation,
    finish: ResolvedLocation,
) -> str:
    return (
        f"route_geom:v1:{provider_name}:"
        f"{start.lat:.5f},{start.lon:.5f}->{finish.lat:.5f},{finish.lon:.5f}"
    )


def _build_geojson(
    start: ResolvedLocation,
    finish: ResolvedLocation,
    route_geom: RouteGeometry,
    fuel_stops: Sequence[FuelStopPlan],
) -> dict[str, Any]:
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[round(lon, 6), round(lat, 6)] for lat, lon in route_geom.coordinates],
            },
            "properties": {
                "feature_type": "route",
                "total_distance_miles": round(route_geom.total_distance_miles, 2),
                "estimated_duration_hours": round(route_geom.estimated_duration_hours, 2),
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [start.lon, start.lat],
            },
            "properties": {
                "feature_type": "origin",
                "query": start.query,
                "resolved_name": start.resolved_name,
                "state": start.state,
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [finish.lon, finish.lat],
            },
            "properties": {
                "feature_type": "destination",
                "query": finish.query,
                "resolved_name": finish.resolved_name,
                "state": finish.state,
            },
        },
    ]

    for stop in fuel_stops:
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [stop.lon, stop.lat],
                },
                "properties": {
                    "feature_type": "fuel_stop",
                    **asdict(stop),
                },
            }
        )

    return {
        "type": "FeatureCollection",
        "features": features,
    }


def _validate_route_in_usa(route_geom: RouteGeometry) -> None:
    """Verify sampled points along the route remain within US boundaries."""
    coords = route_geom.coordinates
    if not coords:
        return
    step = max(1, len(coords) // 40)
    for lat, lon in coords[::step]:
        if not is_us_coordinate(lat, lon):
            raise RouteNotInUSAError(
                "Computed driving route passes outside the United States."
            )


def plan_optimal_route(
    *,
    start_input: str | dict[str, Any],
    finish_input: str | dict[str, Any],
    initial_fuel_gallons: float = 50.0,
    reserve_miles: float = 0.0,
    build_map_url: Callable[[uuid.UUID], str] | None = None,
    provider: RoutingProvider | None = None,
) -> dict[str, Any]:
    """Plan an optimal US highway fuel route and persist it as a PlannedRoute."""
    t_start = time.perf_counter()
    external_api_calls = 0

    start_loc = resolve_location(start_input)
    if start_loc.external_api_called:
        external_api_calls += 1

    finish_loc = resolve_location(finish_input)
    if finish_loc.external_api_called:
        external_api_calls += 1

    active_provider = provider or get_routing_provider()
    full_cache_key = _cache_key_for_request(
        active_provider.name,
        start_loc,
        finish_loc,
        initial_fuel_gallons,
        reserve_miles,
    )
    cached_payload = cache.get(full_cache_key)
    if cached_payload is not None:
        total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        payload = json.loads(json.dumps(cached_payload))
        route_uuid = uuid.UUID(payload["route_id"])
        if not PlannedRoute.objects.filter(id=route_uuid).exists():
            PlannedRoute.objects.get_or_create(
                id=route_uuid,
                defaults={
                    "start_query": start_loc.resolved_name,
                    "finish_query": finish_loc.resolved_name,
                    "provider": active_provider.name,
                    "total_distance_miles": payload["route"]["total_distance_miles"],
                    "total_fuel_cost_usd": Decimal(str(payload["fuel_summary"]["total_fuel_cost_usd"])),
                    "stops_count": len(payload["fuel_stops"]),
                    "payload": payload,
                },
            )
        if build_map_url is not None:
            payload["map_url"] = build_map_url(route_uuid)
        payload["start"]["query"] = start_loc.query
        payload["finish"]["query"] = finish_loc.query
        payload["meta"] = {
            **payload["meta"],
            "external_api_calls": external_api_calls,
            "cache_hit": True,
            "compute_ms": total_ms,
            "total_ms": total_ms,
        }
        return payload

    geom_cache_key = _geometry_cache_key(active_provider.name, start_loc, finish_loc)
    route_geom: RouteGeometry | None = cache.get(geom_cache_key)
    if route_geom is None:
        route_geom = active_provider.fetch_route(
            start_loc.lat,
            start_loc.lon,
            finish_loc.lat,
            finish_loc.lon,
        )
        external_api_calls += 1
        _validate_route_in_usa(route_geom)
        cache.set(geom_cache_key, route_geom, timeout=ROUTE_CACHE_TTL_SECONDS)

    t_compute_start = time.perf_counter()

    spatial_index = StationSpatialIndex.get_instance()
    first_leg_limit = max(0.0, initial_fuel_gallons * DEFAULT_MPG - reserve_miles)
    usable_range = DEFAULT_MAX_RANGE_MILES - reserve_miles

    corridor_stations = spatial_index.match_corridor(
        route_geom.coordinates,
        route_geom.total_distance_miles,
        first_leg_limit_miles=first_leg_limit,
        usable_range_miles=usable_range,
    )

    optimization = optimize_fuel_stops(
        corridor_stations,
        route_geom.total_distance_miles,
        initial_fuel_gallons=initial_fuel_gallons,
        reserve_miles=reserve_miles,
        max_range_miles=DEFAULT_MAX_RANGE_MILES,
        mpg=DEFAULT_MPG,
    )

    compute_ms = round((time.perf_counter() - t_compute_start) * 1000.0, 2)
    total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

    route_id = uuid.uuid4()
    map_url = (
        build_map_url(route_id)
        if build_map_url is not None
        else f"/map/{route_id}/"
    )

    payload: dict[str, Any] = {
        "route_id": str(route_id),
        "map_url": map_url,
        "start": {
            "query": start_loc.query,
            "resolved_name": start_loc.resolved_name,
            "lat": start_loc.lat,
            "lon": start_loc.lon,
            "state": start_loc.state,
        },
        "finish": {
            "query": finish_loc.query,
            "resolved_name": finish_loc.resolved_name,
            "lat": finish_loc.lat,
            "lon": finish_loc.lon,
            "state": finish_loc.state,
        },
        "route": {
            "total_distance_miles": round(route_geom.total_distance_miles, 2),
            "estimated_duration_hours": round(route_geom.estimated_duration_hours, 2),
            "encoded_polyline": route_geom.encoded_polyline,
            "bounding_box": list(route_geom.bounding_box),
        },
        "fuel_stops": [asdict(stop) for stop in optimization.fuel_stops],
        "fuel_summary": {
            "total_fuel_cost_usd": optimization.total_fuel_cost_usd,
            "total_gallons_consumed": optimization.total_gallons_consumed,
            "gallons_purchased_en_route": optimization.gallons_purchased_en_route,
            "initial_fuel_gallons": optimization.initial_fuel_gallons,
            "ending_fuel_gallons": optimization.ending_fuel_gallons,
            "average_price_per_gallon": optimization.average_price_per_gallon,
            "corridor_average_price_per_gallon": optimization.corridor_average_price_per_gallon,
            "estimated_savings_usd": optimization.estimated_savings_usd,
            "estimated_full_trip_fuel_cost_usd": optimization.estimated_full_trip_fuel_cost_usd,
            "vehicle_mpg": int(optimization.vehicle_mpg),
            "max_range_miles": int(optimization.max_range_miles),
        },
        "route_geojson": _build_geojson(start_loc, finish_loc, route_geom, optimization.fuel_stops),
        "meta": {
            "external_api_calls": external_api_calls,
            "provider": route_geom.provider,
            "cache_hit": False,
            "compute_ms": compute_ms,
            "total_ms": total_ms,
            "stations_evaluated": len(corridor_stations),
        },
    }

    PlannedRoute.objects.create(
        id=route_id,
        start_query=start_loc.resolved_name,
        finish_query=finish_loc.resolved_name,
        provider=route_geom.provider,
        total_distance_miles=payload["route"]["total_distance_miles"],
        total_fuel_cost_usd=Decimal(str(optimization.total_fuel_cost_usd)),
        stops_count=len(optimization.fuel_stops),
        payload=payload,
    )
    cache.set(full_cache_key, payload, timeout=ROUTE_CACHE_TTL_SECONDS)

    return payload


def plan_worldwide_route(
    start_input: str | dict[str, Any], finish_input: str | dict[str, Any]
) -> dict[str, Any]:
    """Return driving geometry and fuel consumption using the assessment MPG."""
    started = time.perf_counter()
    start = resolve_worldwide_location(start_input)
    finish = resolve_worldwide_location(finish_input)
    provider = get_routing_provider()
    key = _geometry_cache_key(f"world:{provider.name}", start, finish)
    geometry = cache.get(key)
    cache_hit = geometry is not None
    if geometry is None:
        geometry = provider.fetch_route(start.lat, start.lon, finish.lat, finish.lon)
        cache.set(key, geometry, timeout=ROUTE_CACHE_TTL_SECONDS)

    return {
        "start": asdict(start),
        "finish": asdict(finish),
        "route": {
            "total_distance_miles": round(geometry.total_distance_miles, 2),
            "estimated_duration_hours": round(geometry.estimated_duration_hours, 2),
            "encoded_polyline": geometry.encoded_polyline,
            "bounding_box": list(geometry.bounding_box),
        },
        "fuel_stops": [],
        "fuel_summary": {
            "status": "unavailable",
            "reason": "Fuel pricing and stops are available in U.S. fuel plan mode.",
            "total_fuel_cost_usd": None,
            "total_gallons_consumed": round(geometry.total_distance_miles / DEFAULT_MPG, 2),
            "vehicle_mpg": DEFAULT_MPG,
            "max_range_miles": DEFAULT_MAX_RANGE_MILES,
        },
        "route_geojson": _build_geojson(start, finish, geometry, []),
        "meta": {
            "provider": geometry.provider,
            "external_api_calls": int(start.external_api_called) + int(finish.external_api_called) + int(not cache_hit),
            "cache_hit": cache_hit,
            "total_ms": round((time.perf_counter() - started) * 1000, 2),
            "stations_evaluated": 0,
        },
    }
