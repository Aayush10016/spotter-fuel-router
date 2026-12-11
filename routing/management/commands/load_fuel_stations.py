"""Idempotent CSV fuel station ingestion using offline US gazetteer."""
from __future__ import annotations

import csv
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from routing.models import FuelStation
from routing.services.geocoding import US_STATE_CODES, USGazetteer
from routing.services.spatial_index import StationSpatialIndex


@dataclass(slots=True)
class _CleanedStation:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    rack_id: int
    retail_price: Decimal
    latitude: float
    longitude: float
    price_variants_count: int


class Command(BaseCommand):
    help = "Load and deduplicate US fuel stations from CSV using offline city/state coordinates."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--csv-path",
            type=str,
            default=str(settings.FUEL_CSV_PATH),
            help="Path to fuel-prices-for-be-assessment.csv",
        )

    def handle(self, *args, **options) -> None:
        t0 = time.perf_counter()
        csv_path = Path(options["csv_path"])
        if not csv_path.exists():
            raise CommandError(f"CSV file not found: {csv_path}")

        gazetteer = USGazetteer.get_instance()
        if not gazetteer.places:
            raise CommandError(
                f"Offline US gazetteer missing or empty at {settings.US_PLACE_COORDS_PATH}"
            )

        total_rows = 0
        non_us_dropped = 0
        invalid_rows = 0
        grouped: dict[int, list[tuple[Decimal, int, str, str, str, str]]] = {}

        with csv_path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                total_rows += 1
                state = (row.get("State") or "").strip().upper()
                if state not in US_STATE_CODES:
                    non_us_dropped += 1
                    continue

                try:
                    opis_id = int((row.get("OPIS Truckstop ID") or "").strip())
                    rack_id = int((row.get("Rack ID") or "").strip())
                    price = Decimal((row.get("Retail Price") or "").strip())
                except (ValueError, InvalidOperation):
                    invalid_rows += 1
                    continue

                name = (row.get("Truckstop Name") or "").strip()
                address = (row.get("Address") or "").strip()
                city = (row.get("City") or "").strip()
                grouped.setdefault(opis_id, []).append(
                    (price, rack_id, name, address, city, state)
                )

        us_rows_total = total_rows - non_us_dropped - invalid_rows
        duplicates_merged = us_rows_total - len(grouped)
        multi_price_ids = sum(1 for variants in grouped.values() if len(variants) > 1)

        cleaned: list[_CleanedStation] = []
        unresolved_places: list[str] = []

        for opis_id, variants in grouped.items():
            # Deterministic minimum-price selection: lowest price, then rack_id, then name.
            variants.sort(key=lambda v: (v[0], v[1], v[2]))
            best_price, rack_id, name, address, city, state = variants[0]
            best_price = best_price.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

            geo = gazetteer.lookup_place(city, state)
            if geo is None:
                unresolved_places.append(f"{city}, {state}")
                continue

            cleaned.append(
                _CleanedStation(
                    opis_id=opis_id,
                    name=name,
                    address=address,
                    city=city,
                    state=state,
                    rack_id=rack_id,
                    retail_price=best_price,
                    latitude=float(geo["lat"]),
                    longitude=float(geo["lon"]),
                    price_variants_count=len(variants),
                )
            )

        with transaction.atomic():
            existing = {
                s.opis_id: s
                for s in FuelStation.objects.filter(
                    opis_id__in=[c.opis_id for c in cleaned]
                )
            }
            to_create: list[FuelStation] = []
            to_update: list[FuelStation] = []

            for c in cleaned:
                obj = existing.get(c.opis_id)
                if obj is None:
                    to_create.append(
                        FuelStation(
                            opis_id=c.opis_id,
                            name=c.name,
                            address=c.address,
                            city=c.city,
                            state=c.state,
                            rack_id=c.rack_id,
                            retail_price=c.retail_price,
                            latitude=c.latitude,
                            longitude=c.longitude,
                            price_variants_count=c.price_variants_count,
                        )
                    )
                else:
                    changed = (
                        obj.name != c.name
                        or obj.address != c.address
                        or obj.city != c.city
                        or obj.state != c.state
                        or obj.rack_id != c.rack_id
                        or obj.retail_price != c.retail_price
                        or obj.latitude != c.latitude
                        or obj.longitude != c.longitude
                        or obj.price_variants_count != c.price_variants_count
                    )
                    if changed:
                        obj.name = c.name
                        obj.address = c.address
                        obj.city = c.city
                        obj.state = c.state
                        obj.rack_id = c.rack_id
                        obj.retail_price = c.retail_price
                        obj.latitude = c.latitude
                        obj.longitude = c.longitude
                        obj.price_variants_count = c.price_variants_count
                        to_update.append(obj)

            if to_create:
                FuelStation.objects.bulk_create(to_create, batch_size=1000)
            if to_update:
                FuelStation.objects.bulk_update(
                    to_update,
                    fields=[
                        "name",
                        "address",
                        "city",
                        "state",
                        "rack_id",
                        "retail_price",
                        "latitude",
                        "longitude",
                        "price_variants_count",
                    ],
                    batch_size=1000,
                )

        StationSpatialIndex.invalidate()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        match_rate = (len(cleaned) / len(grouped) * 100.0) if grouped else 0.0

        self.stdout.write(
            self.style.SUCCESS(
                f"Fuel station ingestion complete in {elapsed_ms:.0f} ms:\n"
                f"  Total CSV rows read:      {total_rows}\n"
                f"  Non-US rows dropped:      {non_us_dropped}\n"
                f"  US rows processed:        {us_rows_total}\n"
                f"  Unique US OPIS IDs:       {len(grouped)} "
                f"({multi_price_ids} IDs had multiple prices; {duplicates_merged} duplicate rows merged)\n"
                f"  Geocoded offline:         {len(cleaned)}/{len(grouped)} ({match_rate:.2f}%)\n"
                f"  DB created / updated:     {len(to_create)} / {len(to_update)}"
            )
        )
        if unresolved_places:
            self.stdout.write(
                self.style.WARNING(
                    f"  Unresolved places ({len(unresolved_places)}): {unresolved_places[:10]}"
                )
            )
