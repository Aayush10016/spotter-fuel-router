from __future__ import annotations

import uuid

from django.db import models


class FuelStation(models.Model):
    """Cleaned, deduplicated US truckstop fuel station with offline coordinates."""

    opis_id = models.PositiveIntegerField(unique=True, db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=128, db_index=True)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.PositiveIntegerField()
    retail_price = models.DecimalField(max_digits=7, decimal_places=4, db_index=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    price_variants_count = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["opis_id"]
        indexes = [
            models.Index(fields=["state", "city"], name="idx_station_state_city"),
            models.Index(fields=["latitude", "longitude"], name="idx_station_coords"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) - ${self.retail_price}"


class PlannedRoute(models.Model):
    """Persisted route optimization payload for map_url and GET retrieval."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    start_query = models.CharField(max_length=255)
    finish_query = models.CharField(max_length=255)
    provider = models.CharField(max_length=32)
    total_distance_miles = models.FloatField()
    total_fuel_cost_usd = models.DecimalField(max_digits=10, decimal_places=2)
    stops_count = models.PositiveIntegerField()
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.start_query} -> {self.finish_query} ({self.id})"
