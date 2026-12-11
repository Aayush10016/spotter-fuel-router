"""Tests for the exact O(N) monotonic-deque minimum-cost refueling solver."""
from __future__ import annotations

import random
from decimal import Decimal

import numpy as np
import pytest
from scipy.optimize import linprog

from routing.services.optimizer import CorridorStation, optimize_fuel_stops
from routing.services.providers import UnreachableFuelGapError


def _make_station(
    idx: int,
    milepost: float,
    price: str,
    detour: float = 0.5,
) -> CorridorStation:
    return CorridorStation(
        opis_id=1000 + idx,
        name=f"Station {idx}",
        address=f"I-40 EXIT {idx}",
        city="Testville",
        state="TX",
        latitude=35.0,
        longitude=-100.0 + idx * 0.1,
        milepost=milepost,
        detour_miles=detour,
        retail_price=Decimal(price),
    )


def _lp_reference_min_cost(
    stations: list[CorridorStation],
    total_miles: float,
    initial_gal: float,
    reserve_gal: float = 0.0,
    cap_gal: float = 50.0,
    mpg: float = 10.0,
) -> float:
    """Exact Linear Programming reference oracle for minimum fuel cost."""
    n = len(stations)
    c = np.array([float(s.retail_price) for s in stations], dtype=np.float64)
    # Inequality constraints A_ub @ x <= b_ub:
    # At each station k (before buying) and after buying, and at destination:
    # Let B_k = sum_{i < k} x_i, A_k = sum_{i <= k} x_i.
    # Before buying at station k: initial + B_k - m_k / mpg >= reserve_gal  => -B_k <= initial - reserve_gal - m_k/mpg
    # After buying at station k:  initial + A_k - m_k / mpg <= cap_gal      =>  A_k <= cap_gal - initial + m_k/mpg
    # At destination:             initial + A_{n-1} - D/mpg >= reserve_gal  => -A_{n-1} <= initial - reserve_gal - D/mpg
    rows = []
    rhs = []
    for k, st in enumerate(stations):
        need_k = st.milepost / mpg
        row_before = np.zeros(n)
        row_before[:k] = -1.0
        rows.append(row_before)
        rhs.append(initial_gal - reserve_gal - need_k)

        row_after = np.zeros(n)
        row_after[: k + 1] = 1.0
        rows.append(row_after)
        rhs.append(cap_gal - initial_gal + need_k)

    row_dest = np.ones(n) * -1.0
    rows.append(row_dest)
    rhs.append(initial_gal - reserve_gal - (total_miles / mpg))

    res = linprog(c, A_ub=np.array(rows), b_ub=np.array(rhs), bounds=(0, None), method="highs")
    assert res.success, f"LP failed: {res.message}"
    return float(res.fun)


class TestMonotonicDequeOptimizer:
    def test_short_route_under_500_miles_requires_zero_stops(self) -> None:
        stations = [_make_station(1, 150.0, "3.1000"), _make_station(2, 300.0, "2.8000")]
        result = optimize_fuel_stops(stations, total_distance_miles=420.0, initial_fuel_gallons=50.0)
        assert result.fuel_stops == ()
        assert result.total_fuel_cost_usd == 0.0
        assert result.gallons_purchased_en_route == 0.0
        assert result.ending_fuel_gallons == pytest.approx(8.0)

    def test_partial_fill_and_full_top_up_before_expensive_zone(self) -> None:
        # 1200 miles, start with 50 gal (500 mi range).
        # Station 1 @ mile 300 ($3.50): buy just enough to reach mile 400? No, $3.50 is needed to get to mile 400?
        # Wait: initial 50 gal reaches mile 500! So we skip mile 300 ($3.50) completely!
        # Station 2 @ mile 400 ($2.80): cheap! Top up to 50 gal (lasts to mile 900).
        # Station 3 @ mile 750 ($4.20): expensive! Don't top up full, wait — at mile 750 we still have 15 gal
        # from mile 400 ($2.80), which gets us to mile 900.
        # Station 4 @ mile 850 ($3.10): cheaper than $4.20, reaches mile 1200 (only 35 gal needed)!
        stations = [
            _make_station(1, 300.0, "3.5000"),
            _make_station(2, 400.0, "2.8000"),
            _make_station(3, 750.0, "4.2000"),
            _make_station(4, 850.0, "3.1000"),
        ]
        result = optimize_fuel_stops(stations, total_distance_miles=1200.0, initial_fuel_gallons=50.0)
        lp_cost = _lp_reference_min_cost(stations, 1200.0, initial_gal=50.0)

        assert result.total_fuel_cost_usd == pytest.approx(lp_cost, abs=0.02)
        assert [s.opis_id for s in result.fuel_stops] == [1002, 1004]
        assert result.fuel_stops[0].gallons_purchased == pytest.approx(40.0, abs=0.01)
        assert result.fuel_stops[1].gallons_purchased == pytest.approx(30.0, abs=0.01)
        assert result.ending_fuel_gallons == pytest.approx(0.0, abs=1e-4)

    def test_initial_fuel_zero_buys_at_mile_zero(self) -> None:
        stations = [
            _make_station(1, 0.0, "3.0000"),
            _make_station(2, 400.0, "2.5000"),
        ]
        result = optimize_fuel_stops(stations, total_distance_miles=700.0, initial_fuel_gallons=0.0)
        lp_cost = _lp_reference_min_cost(stations, 700.0, initial_gal=0.0)
        assert result.total_fuel_cost_usd == pytest.approx(lp_cost, abs=0.02)
        # Should buy exactly 40 gal at mile 0 ($3.00) and 30 gal at mile 400 ($2.50)
        assert result.fuel_stops[0].gallons_purchased == pytest.approx(40.0, abs=1e-3)
        assert result.fuel_stops[1].gallons_purchased == pytest.approx(30.0, abs=1e-3)

    def test_detour_tie_breaker_prefers_closer_station_on_equal_price(self) -> None:
        stations = [
            _make_station(1, 300.0, "3.0000", detour=4.5),
            _make_station(2, 305.0, "3.0000", detour=0.3),
        ]
        result = optimize_fuel_stops(stations, total_distance_miles=700.0, initial_fuel_gallons=50.0)
        # Initial 50 gal reaches mile 500, covering both 300 and 305.
        # On equal price $3.0000, station 2 has smaller detour (0.3 vs 4.5) and is preferred!
        assert len(result.fuel_stops) == 1
        assert result.fuel_stops[0].opis_id == 1002

    def test_unreachable_gap_raises_domain_error(self) -> None:
        stations = [_make_station(1, 200.0, "3.0000"), _make_station(2, 750.0, "3.1000")]
        with pytest.raises(UnreachableFuelGapError):
            optimize_fuel_stops(stations, total_distance_miles=900.0, initial_fuel_gallons=50.0)

    def test_initial_fuel_zero_with_distant_first_station_raises(self) -> None:
        stations = [_make_station(1, 50.0, "3.0000")]
        with pytest.raises(UnreachableFuelGapError):
            optimize_fuel_stops(stations, total_distance_miles=300.0, initial_fuel_gallons=0.0)

    def test_reserve_miles_respected_everywhere(self) -> None:
        stations = [
            _make_station(1, 200.0, "3.2000"),
            _make_station(2, 550.0, "2.9000"),
            _make_station(3, 800.0, "3.4000"),
        ]
        result = optimize_fuel_stops(
            stations,
            total_distance_miles=950.0,
            initial_fuel_gallons=50.0,
            reserve_miles=50.0,
        )
        lp_cost = _lp_reference_min_cost(stations, 950.0, initial_gal=50.0, reserve_gal=5.0)
        assert result.total_fuel_cost_usd == pytest.approx(lp_cost, abs=0.03)
        assert result.ending_fuel_gallons >= 5.0 - 1e-3
        for stop in result.fuel_stops:
            assert stop.tank_before_gallons >= 5.0 - 1e-3
            assert stop.tank_after_gallons <= 50.0 + 1e-3

    def test_randomized_equivalence_against_linear_programming_oracle(self) -> None:
        rng = random.Random(42)
        for trial in range(25):
            total_miles = rng.uniform(600.0, 2800.0)
            init_gal = rng.uniform(15.0, 50.0)
            reserve_miles = rng.choice([0.0, 25.0, 50.0])

            # Generate feasible stations spaced <= 350 miles apart
            mileposts = [rng.uniform(0.0, min(100.0, init_gal * 10.0 - reserve_miles - 5.0))]
            while total_miles - mileposts[-1] > 350.0:
                step = rng.uniform(40.0, 340.0)
                mileposts.append(mileposts[-1] + step)

            stations = [
                _make_station(
                    i,
                    m,
                    f"{rng.uniform(2.65, 4.95):.4f}",
                    detour=round(rng.uniform(0.1, 8.0), 2),
                )
                for i, m in enumerate(mileposts)
            ]
            result = optimize_fuel_stops(
                stations,
                total_distance_miles=total_miles,
                initial_fuel_gallons=init_gal,
                reserve_miles=reserve_miles,
            )
            lp_cost = _lp_reference_min_cost(
                stations,
                total_miles,
                initial_gal=init_gal,
                reserve_gal=reserve_miles / 10.0,
            )
            assert result.total_fuel_cost_usd == pytest.approx(lp_cost, abs=0.05), f"Trial {trial} mismatch"

            # Verify exact penny sum invariant
            stop_sum = round(sum(s.cost_usd for s in result.fuel_stops), 2)
            assert stop_sum == result.total_fuel_cost_usd
