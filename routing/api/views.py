"""Thin DRF API views with zero business logic."""
from __future__ import annotations

import time
import uuid

from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from routing.api.serializers import OptimizeRouteRequestSerializer
from routing.models import FuelStation, PlannedRoute
from routing.services.planner import plan_optimal_route, plan_worldwide_route
from routing.services.providers import (
    LocationNotFoundError,
    RouteNotInUSAError,
    RoutingServiceError,
    UnreachableFuelGapError,
)
from routing.services.spatial_index import StationSpatialIndex


class OptimizeRouteView(APIView):
    """POST /api/v1/routes/optimize/"""

    def post(self, request: Request) -> Response:
        serializer = OptimizeRouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        def _build_map_url(route_id: uuid.UUID) -> str:
            return request.build_absolute_uri(f"/map/{route_id}/")

        try:
            if validated["route_only"]:
                payload = plan_worldwide_route(validated["start"], validated["finish"])
            else:
                payload = plan_optimal_route(
                    start_input=validated["start"],
                    finish_input=validated["finish"],
                    initial_fuel_gallons=validated["initial_fuel_gallons"],
                    reserve_miles=validated["reserve_miles"],
                    build_map_url=_build_map_url,
                )
        except LocationNotFoundError as exc:
            return Response(
                {"error": str(exc), "code": "location_not_found"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except RouteNotInUSAError as exc:
            return Response(
                {"error": str(exc), "code": "route_not_in_usa"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except UnreachableFuelGapError as exc:
            return Response(
                {
                    "error": str(exc),
                    "code": "unreachable_fuel_gap",
                    "gap_miles": exc.gap_miles,
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        except RoutingServiceError as exc:
            return Response(
                {"error": str(exc), "code": "routing_service_error"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        response = Response(payload, status=status.HTTP_200_OK)
        response["X-External-API-Calls"] = str(payload["meta"]["external_api_calls"])
        response["X-Response-Time-Ms"] = str(payload["meta"]["total_ms"])
        return response


class RouteDetailView(APIView):
    """GET /api/v1/routes/<uuid:route_id>/"""

    def get(self, request: Request, route_id: uuid.UUID) -> Response:
        t0 = time.perf_counter()
        planned = get_object_or_404(PlannedRoute, id=route_id)
        payload = dict(planned.payload)
        payload["map_url"] = request.build_absolute_uri(f"/map/{planned.id}/")
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        response = Response(payload, status=status.HTTP_200_OK)
        response["X-External-API-Calls"] = "0"
        response["X-Response-Time-Ms"] = str(elapsed_ms)
        return response


class RouteListView(APIView):
    """GET /api/v1/routes/ — recent unique saved corridor optimizations."""

    def get(self, request: Request) -> Response:
        rows = PlannedRoute.objects.only(
            "id",
            "start_query",
            "finish_query",
            "provider",
            "total_distance_miles",
            "total_fuel_cost_usd",
            "stops_count",
            "created_at",
        )[:40]

        results = []
        seen_keys: set[tuple[str, str, int, float]] = set()
        for row in rows:
            key = (
                row.start_query.strip().lower(),
                row.finish_query.strip().lower(),
                row.stops_count,
                float(row.total_fuel_cost_usd),
            )
            if key in seen_keys:
                continue
            seen_keys.add(key)
            results.append(
                {
                    "route_id": str(row.id),
                    "start_query": row.start_query,
                    "finish_query": row.finish_query,
                    "provider": row.provider,
                    "total_distance_miles": round(float(row.total_distance_miles), 2),
                    "total_fuel_cost_usd": float(row.total_fuel_cost_usd),
                    "stops_count": row.stops_count,
                    "map_url": request.build_absolute_uri(f"/map/{row.id}/"),
                    "created_at": row.created_at.isoformat(),
                }
            )
            if len(results) >= 8:
                break

        return Response({"routes": results}, status=status.HTTP_200_OK)


class HealthCheckView(APIView):
    """GET /api/v1/health/"""

    def get(self, request: Request) -> Response:
        db_count = FuelStation.objects.count()
        index_loaded = StationSpatialIndex._instance is not None
        index_count = StationSpatialIndex._instance.count if StationSpatialIndex._instance else 0
        return Response(
            {
                "status": "ok",
                "stations_in_db": db_count,
                "spatial_index": {
                    "loaded": index_loaded,
                    "station_count": index_count,
                },
                "routing_provider": settings.ROUTING_PROVIDER,
            },
            status=status.HTTP_200_OK,
        )
