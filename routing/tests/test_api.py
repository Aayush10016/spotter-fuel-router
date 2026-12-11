"""End-to-end API integration tests with mocked OSRM/Nominatim responses."""
from __future__ import annotations

import re
from decimal import Decimal

import pytest
import responses
from django.core.cache import cache
from rest_framework.test import APIClient

from routing.models import FuelStation
from routing.services.providers import encode_polyline
from routing.services.spatial_index import StationSpatialIndex


def _seed_i40_corridor_stations() -> None:
    """Seed deterministic stations along a synthetic Los Angeles -> New York corridor."""
    FuelStation.objects.bulk_create(
        [
            FuelStation(
                opis_id=5001,
                name="Flagstaff Stop",
                address="I-40 EXIT 198",
                city="Flagstaff",
                state="AZ",
                rack_id=930,
                retail_price=Decimal("3.4990"),
                latitude=35.1983,
                longitude=-111.6513,
            ),
            FuelStation(
                opis_id=5007,
                name="Gallup Stop",
                address="I-40 EXIT 16",
                city="Gallup",
                state="NM",
                rack_id=580,
                retail_price=Decimal("3.2990"),
                latitude=35.5281,
                longitude=-108.7426,
            ),
            FuelStation(
                opis_id=5008,
                name="Tucumcari Stop",
                address="I-40 EXIT 333",
                city="Tucumcari",
                state="NM",
                rack_id=585,
                retail_price=Decimal("3.1990"),
                latitude=35.1717,
                longitude=-103.7250,
            ),
            FuelStation(
                opis_id=5002,
                name="Amarillo Cheap Stop",
                address="I-40 EXIT 74",
                city="Amarillo",
                state="TX",
                rack_id=585,
                retail_price=Decimal("2.8490"),
                latitude=35.2220,
                longitude=-101.8313,
            ),
            FuelStation(
                opis_id=5003,
                name="Oklahoma City Stop",
                address="I-40 EXIT 140",
                city="Oklahoma City",
                state="OK",
                rack_id=483,
                retail_price=Decimal("2.9990"),
                latitude=35.4676,
                longitude=-97.5164,
            ),
            FuelStation(
                opis_id=5010,
                name="Springfield Stop",
                address="I-44 EXIT 80",
                city="Springfield",
                state="MO",
                rack_id=535,
                retail_price=Decimal("2.8990"),
                latitude=37.2090,
                longitude=-93.2923,
            ),
            FuelStation(
                opis_id=5004,
                name="St Louis Stop",
                address="I-70 EXIT 247",
                city="Saint Louis",
                state="MO",
                rack_id=540,
                retail_price=Decimal("2.9090"),
                latitude=38.6270,
                longitude=-90.1994,
            ),
            FuelStation(
                opis_id=5009,
                name="Indianapolis Stop",
                address="I-70 EXIT 77",
                city="Indianapolis",
                state="IN",
                rack_id=375,
                retail_price=Decimal("3.1590"),
                latitude=39.7684,
                longitude=-86.1581,
            ),
            FuelStation(
                opis_id=5005,
                name="Columbus Stop",
                address="I-70 EXIT 94",
                city="Columbus",
                state="OH",
                rack_id=315,
                retail_price=Decimal("3.2090"),
                latitude=39.9612,
                longitude=-82.9988,
            ),
            FuelStation(
                opis_id=5006,
                name="Harrisburg Stop",
                address="I-81 EXIT 77",
                city="Harrisburg",
                state="PA",
                rack_id=70,
                retail_price=Decimal("3.4990"),
                latitude=40.2732,
                longitude=-76.8867,
            ),
        ]
    )
    StationSpatialIndex.invalidate()


@pytest.mark.django_db
class TestRoutingAPI:
    def setup_method(self) -> None:
        cache.clear()
        StationSpatialIndex.invalidate()
        self.client = APIClient()

    @responses.activate
    def test_optimize_coast_to_coast_single_osrm_call_and_cache_hit(self) -> None:
        _seed_i40_corridor_stations()

        route_pts = [
            (34.0522, -118.2437),  # Los Angeles, CA
            (35.1983, -111.6513),  # Flagstaff, AZ
            (35.5281, -108.7426),  # Gallup, NM
            (35.1717, -103.7250),  # Tucumcari, NM
            (35.2220, -101.8313),  # Amarillo, TX
            (35.4676, -97.5164),   # Oklahoma City, OK
            (37.2090, -93.2923),   # Springfield, MO
            (38.6270, -90.1994),   # Saint Louis, MO
            (39.7684, -86.1581),   # Indianapolis, IN
            (39.9612, -82.9988),   # Columbus, OH
            (40.2732, -76.8867),   # Harrisburg, PA
            (40.7128, -74.0060),   # New York, NY
        ]
        # Interpolate intermediate vertices so 5-mile resampling has clean geometry
        dense_pts: list[tuple[float, float]] = []
        for i in range(len(route_pts) - 1):
            a, b = route_pts[i], route_pts[i + 1]
            for step in range(40):
                t = step / 40.0
                dense_pts.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
        dense_pts.append(route_pts[-1])

        encoded = encode_polyline(dense_pts, precision=5)
        responses.add(
            responses.GET,
            re.compile(r"^https://router\.project-osrm\.org/route/v1/driving/.*"),
            json={
                "code": "Ok",
                "routes": [
                    {
                        "distance": 2789.0 * 1609.344,
                        "duration": 41.5 * 3600.0,
                        "geometry": encoded,
                    }
                ],
            },
            status=200,
        )

        # First call: strictly 1 external OSRM call
        resp = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": "Los Angeles, CA", "finish": "New York, NY"},
            format="json",
        )
        assert resp.status_code == 200, resp.json()
        assert len(responses.calls) == 1
        assert resp["X-External-API-Calls"] == "1"
        assert float(resp["X-Response-Time-Ms"]) >= 0.0

        data = resp.json()
        assert data["meta"]["external_api_calls"] == 1
        assert data["meta"]["cache_hit"] is False
        assert data["route_geojson"]["type"] == "FeatureCollection"
        feature_types = [f["properties"]["feature_type"] for f in data["route_geojson"]["features"]]
        assert "route" in feature_types
        assert "origin" in feature_types
        assert "destination" in feature_types
        assert "fuel_stop" in feature_types

        # Verify exact sum of stop costs equals total_fuel_cost_usd
        stop_sum = round(sum(s["cost_usd"] for s in data["fuel_stops"]), 2)
        assert stop_sum == data["fuel_summary"]["total_fuel_cost_usd"]

        # Second identical call: cache hit -> 0 external API calls
        resp2 = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": "Los Angeles, CA", "finish": "New York, NY"},
            format="json",
        )
        assert resp2.status_code == 200
        assert len(responses.calls) == 1
        assert resp2["X-External-API-Calls"] == "0"
        assert resp2.json()["meta"]["cache_hit"] is True

        # Retrieve saved route via GET /api/v1/routes/<uuid>/ and /map/<uuid>/
        route_id = data["route_id"]
        detail_resp = self.client.get(f"/api/v1/routes/{route_id}/")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["route_id"] == route_id

        map_resp = self.client.get(f"/map/{route_id}/")
        assert map_resp.status_code == 200
        assert b"Freight Dispatch Atlas" in map_resp.content

        list_resp = self.client.get("/api/v1/routes/")
        assert list_resp.status_code == 200
        routes = list_resp.json()["routes"]
        assert any(r["route_id"] == route_id for r in routes)

    def test_non_us_destination_returns_400(self) -> None:
        resp = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": "Detroit, MI", "finish": "Toronto, ON"},
            format="json",
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "route_not_in_usa"

    def test_non_us_coordinates_returns_400(self) -> None:
        resp = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": {"lat": 48.8566, "lon": 2.3522}, "finish": "New York, NY"},
            format="json",
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "route_not_in_usa"

    @responses.activate
    def test_unreachable_fuel_gap_returns_422(self) -> None:
        # No stations seeded in DB -> any route >500 miles is unreachable (422)
        coords = [(34.0522, -118.2437), (37.0, -105.0), (40.7128, -74.0060)]
        responses.add(
            responses.GET,
            re.compile(r"^https://router\.project-osrm\.org/route/v1/driving/.*"),
            json={
                "code": "Ok",
                "routes": [
                    {
                        "distance": 2700.0 * 1609.344,
                        "duration": 40.0 * 3600.0,
                        "geometry": encode_polyline(coords, precision=5),
                    }
                ],
            },
            status=200,
        )

        resp = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": "Los Angeles, CA", "finish": "New York, NY"},
            format="json",
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "unreachable_fuel_gap"

    @responses.activate
    def test_upstream_osrm_failure_returns_502(self) -> None:
        responses.add(
            responses.GET,
            re.compile(r"^https://router\.project-osrm\.org/route/v1/driving/.*"),
            status=503,
        )
        resp = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": "Los Angeles, CA", "finish": "New York, NY"},
            format="json",
        )
        assert resp.status_code == 502
        assert resp.json()["code"] == "routing_service_error"

    def test_health_endpoint(self) -> None:
        resp = self.client.get("/api/v1/health/")
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["status"] == "ok"
        assert body["routing_provider"] == "osrm"

    def test_workbench_home_renders(self) -> None:
        resp = self.client.get("/")
        assert resp.status_code == 200, resp.json()
        assert b"Freight Dispatch Atlas" in resp.content

    @responses.activate
    def test_nominatim_non_us_street_uses_single_http_call(self) -> None:
        responses.add(
            responses.GET,
            re.compile(r"^https://nominatim\.openstreetmap\.org/search.*"),
            json=[
                {
                    "lat": "51.5033966",
                    "lon": "-0.1277640",
                    "display_name": "10 Downing Street, London, United Kingdom",
                    "address": {"country_code": "gb"},
                }
            ],
            status=200,
        )
        resp = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": "10 Downing Street, Westminster", "finish": "New York, NY"},
            format="json",
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "route_not_in_usa"
        assert len(responses.calls) == 1

    @responses.activate
    def test_nominatim_unknown_street_uses_single_http_call(self) -> None:
        responses.add(
            responses.GET,
            re.compile(r"^https://nominatim\.openstreetmap\.org/search.*"),
            json=[],
            status=200,
        )
        resp = self.client.post(
            "/api/v1/routes/optimize/",
            data={"start": "999 Nonexistent Road Nowhere", "finish": "New York, NY"},
            format="json",
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "location_not_found"
        assert len(responses.calls) == 1
