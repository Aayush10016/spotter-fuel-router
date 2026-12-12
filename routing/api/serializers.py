"""DRF serializers for strict request validation."""
from __future__ import annotations

from math import isfinite
from typing import Any

from rest_framework import serializers


class LocationInputField(serializers.Field):
    """Accepts a US place/ZIP/address/coord string or a {'lat': float, 'lon': float} object."""

    def to_internal_value(self, data: Any) -> str | dict[str, float]:
        if isinstance(data, str):
            cleaned = data.strip()
            if not cleaned:
                raise serializers.ValidationError("Location string must not be empty.")
            if len(cleaned) > 255:
                raise serializers.ValidationError("Location string must be at most 255 characters.")
            return cleaned

        if isinstance(data, dict):
            if "lat" not in data or "lon" not in data:
                raise serializers.ValidationError(
                    "Coordinate object must include both 'lat' and 'lon'."
                )
            try:
                lat = float(data["lat"])
                lon = float(data["lon"])
            except (TypeError, ValueError) as exc:
                raise serializers.ValidationError("'lat' and 'lon' must be numeric.") from exc

            if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
                raise serializers.ValidationError(
                    "'lat' must be in [-90, 90] and 'lon' in [-180, 180]."
                )
            return {"lat": lat, "lon": lon}

        raise serializers.ValidationError(
            "Location must be a string or a {'lat': ..., 'lon': ...} object."
        )

    def to_representation(self, value: Any) -> Any:
        return value


class OptimizeRouteRequestSerializer(serializers.Serializer):
    """Input contract for POST /api/v1/routes/optimize/."""

    start = LocationInputField(required=True)
    finish = LocationInputField(required=True)
    route_only = serializers.BooleanField(required=False, default=False)
    initial_fuel_gallons = serializers.FloatField(
        required=False,
        default=50.0,
        min_value=0.0,
        max_value=50.0,
    )
    reserve_miles = serializers.FloatField(
        required=False,
        default=0.0,
        min_value=0.0,
        max_value=499.0,
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        for field in ("initial_fuel_gallons", "reserve_miles"):
            if not isfinite(attrs[field]):
                raise serializers.ValidationError({field: "Enter a finite number."})
        return attrs
