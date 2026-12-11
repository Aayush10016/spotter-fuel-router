"""Exact O(N) monotonic-deque minimum-cost refueling optimizer (pure Python, zero Django imports)."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Sequence

from routing.services.providers import UnreachableFuelGapError

EPS = 1e-9
CENT = Decimal("0.01")
GAL_QUANT = Decimal("0.0001")


@dataclass(frozen=True, slots=True)
class CorridorStation:
    """Candidate fuel station projected onto a highway corridor."""

    opis_id: int
    name: str
    address: str
    city: str
    state: str
    latitude: float
    longitude: float
    milepost: float
    detour_miles: float
    retail_price: Decimal


@dataclass(frozen=True, slots=True)
class FuelStopPlan:
    """Optimal refueling stop action and telemetry."""

    stop_number: int
    opis_id: int
    station_name: str
    address: str
    city: str
    state: str
    lat: float
    lon: float
    milepost: float
    detour_miles: float
    retail_price_per_gallon: float
    gallons_purchased: float
    cost_usd: float
    tank_before_gallons: float
    tank_after_gallons: float


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    """Complete optimal refueling schedule and summary metrics."""

    fuel_stops: tuple[FuelStopPlan, ...]
    total_fuel_cost_usd: float
    total_gallons_consumed: float
    gallons_purchased_en_route: float
    initial_fuel_gallons: float
    ending_fuel_gallons: float
    average_price_per_gallon: float
    corridor_average_price_per_gallon: float
    estimated_savings_usd: float
    estimated_full_trip_fuel_cost_usd: float
    vehicle_mpg: float
    max_range_miles: float


@dataclass(slots=True)
class _TankLot:
    price: Decimal
    detour_miles: float
    gallons: float
    station_idx: int  # -1 represents pre-owned initial fuel


def _round_cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def optimize_fuel_stops(
    stations: Sequence[CorridorStation],
    total_distance_miles: float,
    *,
    initial_fuel_gallons: float = 50.0,
    reserve_miles: float = 0.0,
    max_range_miles: float = 500.0,
    mpg: float = 10.0,
) -> OptimizationResult:
    """
    Solve the continuous minimum-cost highway refueling problem in exact O(N) time.

    Algorithm:
    Maintain a price-ordered `collections.deque` of fuel lots currently in the tank
    up to `usable_capacity = tank_capacity_gal - reserve_gal`.
    - Pre-owned initial fuel sits at the front with `station_idx = -1` (never evicted).
    - As the vehicle drives `leg_miles`, burn `leg_miles / mpg` from the cheapest front
      (`popleft`), committing only burned station fuel to actual purchases.
    - Upon arriving at station `i`, evict any uncommitted fuel at the expensive back
      (`pop`) whose `(retail_price, detour_miles)` is strictly worse than station `i`,
      then top up to `usable_capacity`.
    - Finally, run a deterministic forward verification pass asserting tank bounds
      and computing exact stop-level costs summing identically to `total_fuel_cost_usd`.
    """
    if total_distance_miles < 0:
        raise ValueError("total_distance_miles must be non-negative.")
    if mpg <= 0 or max_range_miles <= 0:
        raise ValueError("mpg and max_range_miles must be positive.")

    tank_capacity_gal = max_range_miles / mpg
    reserve_gal = reserve_miles / mpg
    if reserve_miles < 0 or reserve_miles >= max_range_miles:
        raise ValueError("reserve_miles must be in [0, max_range_miles).")
    if initial_fuel_gallons < 0 or initial_fuel_gallons > tank_capacity_gal + EPS:
        raise ValueError(f"initial_fuel_gallons must be in [0, {tank_capacity_gal}].")

    usable_capacity = tank_capacity_gal - reserve_gal
    usable_initial = initial_fuel_gallons - reserve_gal

    ordered = sorted(
        (
            s
            for s in stations
            if -EPS <= s.milepost <= total_distance_miles + EPS
        ),
        key=lambda s: (s.milepost, s.detour_miles, s.retail_price, s.opis_id),
    )

    corridor_avg_dec = (
        sum((s.retail_price for s in ordered), Decimal("0")) / Decimal(len(ordered))
        if ordered
        else Decimal("0")
    )

    total_gallons_consumed = total_distance_miles / mpg

    if total_distance_miles <= EPS:
        return OptimizationResult(
            fuel_stops=(),
            total_fuel_cost_usd=0.0,
            total_gallons_consumed=0.0,
            gallons_purchased_en_route=0.0,
            initial_fuel_gallons=round(initial_fuel_gallons, 4),
            ending_fuel_gallons=round(initial_fuel_gallons, 4),
            average_price_per_gallon=0.0,
            corridor_average_price_per_gallon=float(round(corridor_avg_dec, 4)),
            estimated_savings_usd=0.0,
            estimated_full_trip_fuel_cost_usd=0.0,
            vehicle_mpg=mpg,
            max_range_miles=max_range_miles,
        )

    # Fast path when initial fuel above reserve covers the entire trip without stopping.
    if total_gallons_consumed <= usable_initial + EPS:
        ending = max(0.0, initial_fuel_gallons - total_gallons_consumed)
        full_cost = float(
            _round_cents(Decimal(str(total_gallons_consumed)) * corridor_avg_dec)
        )
        return OptimizationResult(
            fuel_stops=(),
            total_fuel_cost_usd=0.0,
            total_gallons_consumed=round(total_gallons_consumed, 4),
            gallons_purchased_en_route=0.0,
            initial_fuel_gallons=round(initial_fuel_gallons, 4),
            ending_fuel_gallons=round(ending, 4),
            average_price_per_gallon=0.0,
            corridor_average_price_per_gallon=float(round(corridor_avg_dec, 4)),
            estimated_savings_usd=0.0,
            estimated_full_trip_fuel_cost_usd=full_cost,
            vehicle_mpg=mpg,
            max_range_miles=max_range_miles,
        )

    if usable_initial < -EPS and (not ordered or ordered[0].milepost > EPS):
        raise UnreachableFuelGapError(
            "Initial fuel is below required reserve before reaching the first fuel station.",
            gap_miles=ordered[0].milepost if ordered else total_distance_miles,
        )

    tank: deque[_TankLot] = deque()
    tank_total = 0.0
    if usable_initial > EPS:
        tank.append(
            _TankLot(
                price=Decimal("-1"),
                detour_miles=0.0,
                gallons=usable_initial,
                station_idx=-1,
            )
        )
        tank_total = usable_initial

    purchased = [0.0] * len(ordered)
    current_milepost = 0.0

    # Iterate through all candidate stations plus the final destination sentinel.
    waypoints: list[tuple[float, int]] = [
        (max(0.0, min(total_distance_miles, s.milepost)), idx)
        for idx, s in enumerate(ordered)
    ]
    waypoints.append((total_distance_miles, -2))

    for target_milepost, station_idx in waypoints:
        leg_miles = max(0.0, target_milepost - current_milepost)
        need_gal = leg_miles / mpg

        if need_gal > tank_total + 1e-6:
            raise UnreachableFuelGapError(
                f"Unreachable fuel gap of {leg_miles:.1f} miles between milepost "
                f"{current_milepost:.1f} and {target_milepost:.1f} "
                f"(usable range: {usable_capacity * mpg:.1f} miles).",
                gap_miles=round(leg_miles, 2),
            )

        remaining_burn = need_gal
        while remaining_burn > EPS and tank:
            front = tank[0]
            take = min(front.gallons, remaining_burn)
            front.gallons -= take
            tank_total -= take
            remaining_burn -= take
            if front.station_idx >= 0:
                purchased[front.station_idx] += take
            if front.gallons <= EPS:
                tank.popleft()

        current_milepost = target_milepost
        if station_idx == -2:
            break

        station = ordered[station_idx]
        new_key = (station.retail_price, station.detour_miles)
        while tank and tank[-1].station_idx >= 0:
            back = tank[-1]
            if (back.price, back.detour_miles) > new_key:
                evicted = tank.pop()
                tank_total -= evicted.gallons
            else:
                break

        fill_gal = usable_capacity - tank_total
        if fill_gal > EPS:
            tank.append(
                _TankLot(
                    price=station.retail_price,
                    detour_miles=station.detour_miles,
                    gallons=fill_gal,
                    station_idx=station_idx,
                )
            )
            tank_total += fill_gal

    # Deterministic forward verification pass and boundary rounding.
    fuel = initial_fuel_gallons
    pos = 0.0
    stops: list[FuelStopPlan] = []
    total_cost_dec = Decimal("0.00")
    total_purchased_dec = Decimal("0.0000")

    for idx, station in enumerate(ordered):
        milepost = max(0.0, min(total_distance_miles, station.milepost))
        leg_miles = max(0.0, milepost - pos)
        fuel -= leg_miles / mpg
        assert fuel >= reserve_gal - 1e-5, (
            f"Tank fell below reserve ({fuel:.4f} < {reserve_gal:.4f}) at station {station.opis_id}"
        )
        pos = milepost

        raw_buy = purchased[idx]
        if raw_buy <= 1e-5:
            continue

        tank_before = max(reserve_gal, fuel)
        buy_gal_dec = Decimal(str(raw_buy)).quantize(GAL_QUANT, rounding=ROUND_HALF_UP)
        buy_gal = float(buy_gal_dec)
        if buy_gal <= 0.0:
            continue

        fuel += raw_buy
        assert fuel <= tank_capacity_gal + 1e-5, (
            f"Tank exceeded capacity ({fuel:.4f} > {tank_capacity_gal:.4f}) at station {station.opis_id}"
        )
        tank_after = min(tank_capacity_gal, float(Decimal(str(round(tank_before, 4))) + buy_gal_dec))

        stop_cost_dec = _round_cents(buy_gal_dec * station.retail_price)
        total_cost_dec += stop_cost_dec
        total_purchased_dec += buy_gal_dec

        stops.append(
            FuelStopPlan(
                stop_number=len(stops) + 1,
                opis_id=station.opis_id,
                station_name=station.name,
                address=station.address,
                city=station.city,
                state=station.state,
                lat=station.latitude,
                lon=station.longitude,
                milepost=round(milepost, 2),
                detour_miles=round(station.detour_miles, 2),
                retail_price_per_gallon=float(station.retail_price),
                gallons_purchased=buy_gal,
                cost_usd=float(stop_cost_dec),
                tank_before_gallons=round(tank_before, 4),
                tank_after_gallons=round(tank_after, 4),
            )
        )

    final_leg = max(0.0, total_distance_miles - pos)
    fuel -= final_leg / mpg
    assert fuel >= reserve_gal - 1e-5, (
        f"Tank fell below reserve at destination ({fuel:.4f} < {reserve_gal:.4f})"
    )
    ending_fuel = max(0.0, round(fuel, 4))

    total_purchased_dec = total_purchased_dec.quantize(GAL_QUANT, rounding=ROUND_HALF_UP)
    total_purchased_rounded = float(total_purchased_dec)
    avg_price_dec = (
        (total_cost_dec / total_purchased_dec).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if total_purchased_dec > 0
        else Decimal("0.0000")
    )
    corridor_avg_float = float(round(corridor_avg_dec, 4))

    unoptimized_en_route = _round_cents(total_purchased_dec * corridor_avg_dec)
    savings_dec = max(Decimal("0.00"), unoptimized_en_route - total_cost_dec)
    full_trip_dec = _round_cents(
        Decimal(str(round(total_gallons_consumed, 4)))
        * (avg_price_dec if avg_price_dec > 0 else corridor_avg_dec)
    )

    return OptimizationResult(
        fuel_stops=tuple(stops),
        total_fuel_cost_usd=float(total_cost_dec),
        total_gallons_consumed=round(total_gallons_consumed, 4),
        gallons_purchased_en_route=total_purchased_rounded,
        initial_fuel_gallons=round(initial_fuel_gallons, 4),
        ending_fuel_gallons=ending_fuel,
        average_price_per_gallon=float(avg_price_dec),
        corridor_average_price_per_gallon=corridor_avg_float,
        estimated_savings_usd=float(savings_dec),
        estimated_full_trip_fuel_cost_usd=float(full_trip_dec),
        vehicle_mpg=mpg,
        max_range_miles=max_range_miles,
    )
