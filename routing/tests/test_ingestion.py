"""Tests for CSV cleaning, deduplication, Canadian row filtering, and idempotent ingestion."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from django.core.management import call_command

from routing.models import FuelStation


@pytest.mark.django_db
def test_load_fuel_stations_cleans_filters_deduplicates_and_is_idempotent(tmp_path: Path) -> None:
    csv_content = "\n".join(
        [
            "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price",
            '7,"  WOODSHED OF BIG CABIN  ","  I-44, EXIT 283  ","Big Cabin   ",OK,307,3.1000',
            '7,"WOODSHED OF BIG CABIN","I-44, EXIT 283","Big Cabin",OK,305,2.9500',
            '7,"WOODSHED ALT","I-44, EXIT 283","Big Cabin",OK,301,2.9500',
            '629,"FLYING J #850","TCH-16","Edmonton",AB,80,4.3994',
            '65463,"FLYING J #825","HWY 403","Brantford",ON,430,4.5921',
            '20,"PILOT #1243","I-8, EXIT 119","Gila Bend",AZ,930,3.8990',
        ]
    )
    csv_file = tmp_path / "test_fuel.csv"
    csv_file.write_text(csv_content, encoding="utf-8")

    call_command("load_fuel_stations", csv_path=str(csv_file))

    assert FuelStation.objects.count() == 2
    st7 = FuelStation.objects.get(opis_id=7)
    # Tie-break on minimum price 2.9500 selects lowest Rack ID (301 < 305)
    assert st7.retail_price == Decimal("2.9500")
    assert st7.rack_id == 301
    assert st7.name == "WOODSHED ALT"
    assert st7.city == "Big Cabin"
    assert st7.address == "I-44, EXIT 283"
    assert st7.price_variants_count == 3

    # Canadian rows (AB, ON) must be excluded
    assert not FuelStation.objects.filter(opis_id__in=[629, 65463]).exists()

    # Re-running ingestion must be strictly idempotent
    call_command("load_fuel_stations", csv_path=str(csv_file))
    assert FuelStation.objects.count() == 2
