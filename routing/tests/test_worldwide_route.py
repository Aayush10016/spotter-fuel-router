from unittest.mock import Mock

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from routing.services.providers import RouteGeometry


@pytest.fixture
def worldwide_provider(monkeypatch):
    cache.clear()
    provider = Mock(name="worldwide_provider")
    provider.name = "test"
    provider.fetch_route.return_value = RouteGeometry(
        total_distance_miles=175.0,
        estimated_duration_hours=4.0,
        encoded_polyline="example",
        coordinates=((26.91, 75.79), (28.61, 77.21)),
        bounding_box=(75.79, 26.91, 77.21, 28.61),
        provider="test",
    )
    monkeypatch.setattr("routing.services.planner.get_routing_provider", lambda: provider)
    yield provider
    cache.clear()


def test_worldwide_coordinates_return_map_without_fabricated_prices(worldwide_provider):
    client = APIClient()
    payload = {
        "start": {"lat": 26.91, "lon": 75.79},
        "finish": "28.61, 77.21",
        "route_only": True,
    }
    endpoint = "/api/v1/routes/optimize/"
    response = client.post(endpoint, payload, format="json")
    assert response.status_code == 200
    assert response["X-External-API-Calls"] == "1"
    result = response.json()
    assert result["fuel_summary"]["total_fuel_cost_usd"] is None
    assert result["fuel_summary"]["total_gallons_consumed"] == 17.5
    assert result["fuel_stops"] == []
    assert result["route_geojson"]["features"][0]["geometry"]["coordinates"][0] == [75.79, 26.91]

    repeat = client.post(endpoint, payload, format="json")
    assert repeat.status_code == 200
    assert repeat["X-External-API-Calls"] == "0"
    worldwide_provider.fetch_route.assert_called_once()


def test_worldwide_rejects_invalid_coordinates_before_routing(worldwide_provider):
    response = APIClient().post(
        "/api/v1/routes/optimize/",
        {"start": "95, 75", "finish": "28, 77", "route_only": True},
        format="json",
    )
    assert response.status_code == 400
    worldwide_provider.fetch_route.assert_not_called()
