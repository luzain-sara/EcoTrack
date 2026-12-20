"""Travel-time estimates (FR-09). Pure Haversine by default; OSRM optional behind a hard deadline.

ALL-OR-NOTHING: if OSRM fails, times out, answers partially, or any candidate has no route, EVERY
candidate falls back to the straight-line estimate so scores stay comparable. The result says which
method was used and why a fallback happened. Nothing here touches the database.
"""
import math
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

EARTH_RADIUS_KM = 6371.0088
CACHE_SECONDS = 60


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dlmb = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def straight_line_leg(lat1, lon1, lat2, lon2, road_factor: float, speed_kmh: float) -> tuple[float, float]:
    """(road km, minutes)."""
    km = haversine_km(lat1, lon1, lat2, lon2) * road_factor
    return km, km / speed_kmh * 60


@dataclass
class RouteResult:
    legs: dict[str, tuple[float, float]]          # truck code -> (km, minutes)
    method: str                                   # ROAD_OSRM | STRAIGHT_LINE_ESTIMATE
    fallback_reason: str | None = None


@dataclass
class RoutingService:
    osrm_base_url: str = ""
    timeout_seconds: float = 2.0
    road_factor: float = 1.4
    speed_kmh: float = 20.0
    transport: httpx.BaseTransport | None = None            # tests inject httpx.MockTransport
    clock: Callable[[], float] = time.monotonic
    _cache: dict = field(default_factory=dict)

    def route(self, trucks: list[tuple[str, float, float]], dest_lat: float, dest_lon: float) -> RouteResult:
        """trucks: [(code, lat, lon)]. Returns a leg for every truck, all by the same method."""
        if not trucks:
            return RouteResult({}, "STRAIGHT_LINE_ESTIMATE")
        if self.osrm_base_url:
            try:
                return RouteResult(self._osrm(trucks, dest_lat, dest_lon), "ROAD_OSRM")
            except Exception as error:               # any failure -> uniform fallback, never an error to the caller
                reason = f"OSRM unavailable ({type(error).__name__}); straight-line estimate used"
                return RouteResult(self._straight(trucks, dest_lat, dest_lon), "STRAIGHT_LINE_ESTIMATE", reason)
        return RouteResult(self._straight(trucks, dest_lat, dest_lon), "STRAIGHT_LINE_ESTIMATE")

    def _straight(self, trucks, dest_lat, dest_lon):
        return {code: straight_line_leg(lat, lon, dest_lat, dest_lon, self.road_factor, self.speed_kmh)
                for code, lat, lon in trucks}

    def _osrm(self, trucks, dest_lat, dest_lon) -> dict[str, tuple[float, float]]:
        key = (tuple((c, round(la, 4), round(lo, 4)) for c, la, lo in trucks), round(dest_lat, 4), round(dest_lon, 4))
        now = self.clock()
        hit = self._cache.get(key)
        if hit and now - hit[0] <= CACHE_SECONDS:
            return hit[1]
        coords = ";".join([f"{lo},{la}" for _, la, lo in trucks] + [f"{dest_lon},{dest_lat}"])
        url = (f"{self.osrm_base_url.rstrip('/')}/table/v1/driving/{coords}"
               f"?sources={';'.join(str(i) for i in range(len(trucks)))}&destinations={len(trucks)}"
               "&annotations=duration,distance")
        deadline = now + self.timeout_seconds                # one budget for the call AND its single retry
        last: Exception = TimeoutError("no attempt made")
        for _ in range(2):
            remaining = deadline - self.clock()
            if remaining <= 0:
                break
            try:
                with httpx.Client(transport=self.transport, timeout=remaining) as client:
                    response = client.get(url)
                response.raise_for_status()
                body = response.json()
                if body.get("code") != "Ok":
                    raise ValueError("OSRM answered with an error code")
                durations, distances = body["durations"], body["distances"]
                legs = {}
                for i, (code, _, _) in enumerate(trucks):
                    seconds, metres = durations[i][0], distances[i][0]
                    if seconds is None or metres is None:
                        raise ValueError("no route for a candidate")        # partial data = fall back for ALL
                    legs[code] = (metres / 1000, seconds / 60)
                if len(legs) != len(trucks):
                    raise ValueError("partial OSRM answer")
                self._cache[key] = (self.clock(), legs)
                return legs
            except Exception as error:
                last = error
        raise last
