"""Django template views for the cartographic freight dispatch workbench."""
from __future__ import annotations

import uuid

from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render

from routing.models import FuelStation, PlannedRoute


def workbench_view(request: HttpRequest, route_id: uuid.UUID | None = None) -> HttpResponse:
    """Render the interactive MapLibre freight dispatch workbench."""
    initial_route = None
    if route_id is not None:
        planned = get_object_or_404(PlannedRoute, id=route_id)
        initial_route = dict(planned.payload)
        initial_route["map_url"] = request.build_absolute_uri(f"/map/{planned.id}/")

    return render(
        request,
        "routing/workbench.html",
        {
            "initial_route": initial_route,
            "station_count": FuelStation.objects.count(),
        },
    )
