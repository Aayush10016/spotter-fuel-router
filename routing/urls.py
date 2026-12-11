"""Frontend URL patterns for the cartographic workbench."""
from __future__ import annotations

from django.urls import path

from routing.views import workbench_view

app_name = "routing"

urlpatterns = [
    path("", workbench_view, name="workbench"),
    path("map/<uuid:route_id>/", workbench_view, name="workbench-route"),
]
