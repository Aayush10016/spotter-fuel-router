"""Thread-safe cKDTree spatial index in 3D ECEF unit-sphere coordinates."""
from __future__ import annotations

import logging
import math
import threading
from decimal import Decimal
from typing import Sequence

import numpy as np
from scipy.spatial import cKDTree

from routing.models import FuelStation
from routing.services.optimizer import CorridorStation

logger = logging.getLogger(__name__)

EARTH_RADIUS_MILES = 3958.7613
RESAMPLE_STEP_MILES = 5.0
CORRIDOR_RADII_MILES = (10.0, 20.0, 35.0)


def _latlon_to_ecef(lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """Convert (lat, lon) degree arrays to 3D unit-sphere ECEF (x, y, z) coordinates."""
    lat_rad = np.radians(lats)
    lon_rad = np.radians(lons)
    cos_lat = np.cos(lat_rad)
    return np.column_stack(
        (
            cos_lat * np.cos(lon_rad),
            cos_lat * np.sin(lon_rad),
            np.sin(lat_rad),
        )
    )


def _miles_to_unit_chord(miles: float) -> float:
    """Convert great-circle distance in miles to Euclidean chord length on the unit sphere."""
    theta = min(math.pi, max(0.0, miles / EARTH_RADIUS_MILES))
    return 2.0 * math.sin(theta * 0.5)


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute exact great-circle distance between two (lat, lon) points in statute miles."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi * 0.5) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda * 0.5) ** 2
    return 2.0 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def resample_polyline(
    coords: Sequence[tuple[float, float]],
    total_distance_miles: float,
    step_miles: float = RESAMPLE_STEP_MILES,
) -> tuple[list[tuple[float, float]], list[float]]:
    """
    Resample a route polyline at uniform `step_miles` intervals.

    Returns (sampled_coords, sampled_mileposts) calibrated to `total_distance_miles`.
    """
    if not coords:
        return [], []
    if len(coords) == 1:
        return [coords[0]], [0.0]

    raw_cum = [0.0]
    for idx in range(len(coords) - 1):
        seg = haversine_miles(
            coords[idx][0],
            coords[idx][1],
            coords[idx + 1][0],
            coords[idx + 1][1],
        )
        raw_cum.append(raw_cum[-1] + seg)

    raw_total = raw_cum[-1]
    if raw_total <= 1e-9:
        return [coords[0], coords[-1]], [0.0, total_distance_miles]

    scale = total_distance_miles / raw_total if total_distance_miles > 0 else 1.0
    cum_miles = [m * scale for m in raw_cum]

    sampled_coords: list[tuple[float, float]] = [coords[0]]
    sampled_miles: list[float] = [0.0]

    target = step_miles
    seg_idx = 0
    num_segs = len(coords) - 1

    while target < total_distance_miles - 1e-6 and seg_idx < num_segs:
        seg_start_m = cum_miles[seg_idx]
        seg_end_m = cum_miles[seg_idx + 1]
        if seg_end_m < target:
            seg_idx += 1
            continue
        seg_len = seg_end_m - seg_start_m
        t = (target - seg_start_m) / seg_len if seg_len > 1e-9 else 0.0
        t = max(0.0, min(1.0, t))
        lat = coords[seg_idx][0] + t * (coords[seg_idx + 1][0] - coords[seg_idx][0])
        lon = coords[seg_idx][1] + t * (coords[seg_idx + 1][1] - coords[seg_idx][1])
        sampled_coords.append((lat, lon))
        sampled_miles.append(target)
        target += step_miles

    if sampled_miles[-1] < total_distance_miles - 1e-6:
        sampled_coords.append(coords[-1])
        sampled_miles.append(total_distance_miles)

    return sampled_coords, sampled_miles


def _find_uncovered_gaps(
    mileposts: Sequence[float],
    total_distance_miles: float,
    first_leg_limit: float,
    usable_range_miles: float,
) -> list[tuple[float, float]]:
    """Return intervals [start_mile, end_mile] where consecutive station spacing exceeds range."""
    gaps: list[tuple[float, float]] = []
    if not mileposts:
        if total_distance_miles > first_leg_limit + 1e-6:
            return [(0.0, total_distance_miles)]
        return []

    sorted_m = sorted(mileposts)
    if sorted_m[0] > first_leg_limit + 1e-6:
        gaps.append((0.0, sorted_m[0]))

    for idx in range(len(sorted_m) - 1):
        if sorted_m[idx + 1] - sorted_m[idx] > usable_range_miles + 1e-6:
            gaps.append((sorted_m[idx], sorted_m[idx + 1]))

    if total_distance_miles - sorted_m[-1] > usable_range_miles + 1e-6:
        gaps.append((sorted_m[-1], total_distance_miles))

    return gaps


class StationSpatialIndex:
    """Thread-safe singleton cKDTree spatial index over all FuelStation records."""

    _instance: StationSpatialIndex | None = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self._load_stations()

    def _load_stations(self) -> None:
        rows = list(
            FuelStation.objects.order_by("opis_id").values_list(
                "opis_id",
                "name",
                "address",
                "city",
                "state",
                "latitude",
                "longitude",
                "retail_price",
            )
        )
        self.count = len(rows)
        if not rows:
            self._records: list[tuple[int, str, str, str, str, float, float, Decimal]] = []
            self._ecef = np.empty((0, 3), dtype=np.float64)
            self._tree: cKDTree | None = None
            return

        self._records = [
            (
                int(r[0]),
                str(r[1]),
                str(r[2]),
                str(r[3]),
                str(r[4]),
                float(r[5]),
                float(r[6]),
                Decimal(str(r[7])),
            )
            for r in rows
        ]
        lats = np.array([r[5] for r in self._records], dtype=np.float64)
        lons = np.array([r[6] for r in self._records], dtype=np.float64)
        self._ecef = _latlon_to_ecef(lats, lons)
        self._tree = cKDTree(self._ecef)
        logger.info("Initialized StationSpatialIndex with %d stations.", self.count)

    @classmethod
    def get_instance(cls, *, force_reload: bool = False) -> StationSpatialIndex:
        if force_reload:
            with cls._lock:
                cls._instance = cls()
                return cls._instance
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def invalidate(cls) -> None:
        with cls._lock:
            cls._instance = None

    def match_corridor(
        self,
        route_coords: Sequence[tuple[float, float]],
        total_distance_miles: float,
        *,
        first_leg_limit_miles: float = 500.0,
        usable_range_miles: float = 500.0,
    ) -> list[CorridorStation]:
        """
        Match stations along the route corridor, progressively widening search radius
        from 10 -> 20 -> 35 miles ONLY on segments exhibiting a >range gap.
        """
        if self._tree is None or self.count == 0 or len(route_coords) < 2:
            return []

        sampled_coords, sampled_miles = resample_polyline(
            route_coords, total_distance_miles, step_miles=RESAMPLE_STEP_MILES
        )
        if not sampled_coords:
            return []

        s_lats = np.array([c[0] for c in sampled_coords], dtype=np.float64)
        s_lons = np.array([c[1] for c in sampled_coords], dtype=np.float64)
        route_ecef = _latlon_to_ecef(s_lats, s_lons)
        route_tree = cKDTree(route_ecef)

        matched_by_idx: dict[int, CorridorStation] = {}

        def _query_subset(point_indices: Sequence[int], radius_miles: float) -> None:
            if not point_indices:
                return
            chord = _miles_to_unit_chord(radius_miles)
            sub_points = route_ecef[list(point_indices)]
            hits = self._tree.query_ball_point(sub_points, r=chord)
            candidate_indices: set[int] = set()
            for bucket in hits:
                candidate_indices.update(bucket)

            new_indices = [idx for idx in candidate_indices if idx not in matched_by_idx]
            if not new_indices:
                return

            cand_ecef = self._ecef[new_indices]
            _, nearest_route_pts = route_tree.query(cand_ecef)

            for st_idx, nearest_pt_idx in zip(new_indices, nearest_route_pts):
                rec = self._records[st_idx]
                st_vec = self._ecef[st_idx]
                milepost, perp_miles = self._project_station_to_route(
                    station_lat=rec[5],
                    station_lon=rec[6],
                    station_ecef=st_vec,
                    nearest_pt_idx=int(nearest_pt_idx),
                    sampled_coords=sampled_coords,
                    sampled_miles=sampled_miles,
                    route_ecef=route_ecef,
                )
                if perp_miles <= radius_miles + 0.5:
                    matched_by_idx[st_idx] = CorridorStation(
                        opis_id=rec[0],
                        name=rec[1],
                        address=rec[2],
                        city=rec[3],
                        state=rec[4],
                        latitude=rec[5],
                        longitude=rec[6],
                        milepost=round(milepost, 3),
                        detour_miles=round(2.0 * perp_miles, 2),
                        retail_price=rec[7],
                    )

        # Tier 1: standard 10-mile highway corridor across full route.
        _query_subset(range(len(sampled_coords)), CORRIDOR_RADII_MILES[0])

        # Tiers 2 & 3: widen only along segments with a >usable_range gap.
        for wider_radius in CORRIDOR_RADII_MILES[1:]:
            gaps = _find_uncovered_gaps(
                [st.milepost for st in matched_by_idx.values()],
                total_distance_miles,
                first_leg_limit=first_leg_limit_miles,
                usable_range_miles=usable_range_miles,
            )
            if not gaps:
                break

            gap_pt_indices = [
                pt_idx
                for pt_idx, m in enumerate(sampled_miles)
                if any(g_start - 10.0 <= m <= g_end + 10.0 for g_start, g_end in gaps)
            ]
            _query_subset(gap_pt_indices, wider_radius)

        result = sorted(
            matched_by_idx.values(),
            key=lambda s: (s.milepost, s.detour_miles, s.retail_price, s.opis_id),
        )
        return result

    @staticmethod
    def _project_station_to_route(
        *,
        station_lat: float,
        station_lon: float,
        station_ecef: np.ndarray,
        nearest_pt_idx: int,
        sampled_coords: Sequence[tuple[float, float]],
        sampled_miles: Sequence[float],
        route_ecef: np.ndarray,
    ) -> tuple[float, float]:
        """Project station onto adjacent route segments around nearest_pt_idx."""
        num_pts = len(sampled_coords)
        best_milepost = sampled_miles[nearest_pt_idx]
        best_perp_miles = haversine_miles(
            station_lat,
            station_lon,
            sampled_coords[nearest_pt_idx][0],
            sampled_coords[nearest_pt_idx][1],
        )

        seg_start = max(0, nearest_pt_idx - 2)
        seg_end = min(num_pts - 2, nearest_pt_idx + 1)

        for j in range(seg_start, seg_end + 1):
            a_vec = route_ecef[j]
            b_vec = route_ecef[j + 1]
            ab = b_vec - a_vec
            denom = float(np.dot(ab, ab))
            if denom <= 1e-14:
                continue
            t = float(np.dot(station_ecef - a_vec, ab)) / denom
            t = max(0.0, min(1.0, t))

            proj_lat = sampled_coords[j][0] + t * (sampled_coords[j + 1][0] - sampled_coords[j][0])
            proj_lon = sampled_coords[j][1] + t * (sampled_coords[j + 1][1] - sampled_coords[j][1])
            perp_miles = haversine_miles(station_lat, station_lon, proj_lat, proj_lon)

            if perp_miles < best_perp_miles:
                best_perp_miles = perp_miles
                best_milepost = sampled_miles[j] + t * (sampled_miles[j + 1] - sampled_miles[j])

        return best_milepost, best_perp_miles
