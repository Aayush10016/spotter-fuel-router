"""API v1 URL routing."""
from __future__ import annotations

from django.urls import path

from routing.api.views import HealthCheckView, OptimizeRouteView, RouteDetailView, RouteListView

app_name = "routing_api"

urlpatterns = [
    path("routes/", RouteListView.as_view(), name="route-list"),
    path("routes/optimize/", OptimizeRouteView.as_view(), name="route-optimize"),
    path("routes/<uuid:route_id>/", RouteDetailView.as_view(), name="route-detail"),
    path("health/", HealthCheckView.as_view(), name="health"),
]
