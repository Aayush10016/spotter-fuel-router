"""Tests for the 3D ECEF cKDTree spatial corridor index and progressive gap widening."""
from __future__ import annotations

from decimal import Decimal

import pytest

from routing.models import FuelStation
from routing.services.spatial_index import StationSpatialIndex, haversine_miles


@pytest.mark.django_db
def test_spatial_index_corridor_matching_and_progressive_widening() -> None:
    StationSpatialIndex.invalidate()

    # Straight east-west corridor along lat=35.0 from lon=-102.0 to lon=-90.0 (~675 miles)
    # Station 1: right on highway at lon=-100.0 (lat=35.0)
    # Station 2: ~18 miles north of highway at lon=-96.0 (needs tier-2 20-mile widening!)
    # Station 3: ~45 miles north at lon=-98.0 (outside 35-mile max radius)
    FuelStation.objects.create(
        opis_id=101,
        name="On-Route Station",
        address="I-40 EXIT 1",
        city="Amarillo",
        state="TX",
        rack_id=1,
        retail_price=Decimal("3.0500"),
        latitude=35.0,
        longitude=-100.0,
    )
    FuelStation.objects.create(
        opis_id=102,
        name="Wide-Gap Station",
        address="US-69",
        city="Okemah",
        state="OK",
        rack_id=2,
        retail_price=Decimal("2.9900"),
        latitude=35.26,  # ~18 miles north of lat=35.0
        longitude=-96.0,
    )
    FuelStation.objects.create(
        opis_id=103,
        name="Too-Far Station",
        address="CR-10",
        city="Farville",
        state="OK",
        rack_id=3,
        retail_price=Decimal("2.5000"),
        latitude=35.75,  # ~52 miles north
        longitude=-98.0,
    )

    coords = [(35.0, -102.0 + i * 0.5) for i in range(25)]  # -102.0 to -90.0
    total_miles = haversine_miles(35.0, -102.0, 35.0, -90.0)
    assert total_miles > 600.0

    index = StationSpatialIndex.get_instance(force_reload=True)
    matched = index.match_corridor(
        coords,
        total_miles,
        first_leg_limit_miles=500.0,
        usable_range_miles=500.0,
    )

    matched_ids = [m.opis_id for m in matched]
    assert 101 in matched_ids
    # Because remaining distance after 101 (~560 mi) > 500 mi, tier 2 widens and captures 102!
    assert 102 in matched_ids
    assert 103 not in matched_ids

    st101 = next(m for m in matched if m.opis_id == 101)
    assert st101.detour_miles == pytest.approx(0.0, abs=0.2)
    assert matched[0].milepost < matched[1].milepost
