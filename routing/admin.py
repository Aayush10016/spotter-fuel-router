from __future__ import annotations

from django.contrib import admin

from routing.models import FuelStation, PlannedRoute


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = ("opis_id", "name", "city", "state", "retail_price", "price_variants_count")
    list_filter = ("state",)
    search_fields = ("opis_id", "name", "city", "address")


@admin.register(PlannedRoute)
class PlannedRouteAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "start_query",
        "finish_query",
        "provider",
        "total_distance_miles",
        "total_fuel_cost_usd",
        "stops_count",
        "created_at",
    )
    readonly_fields = ("id", "created_at")
