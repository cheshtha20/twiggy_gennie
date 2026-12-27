"""Distance and ETA calculations (Haversine distance at 20 km/h assumed speed)."""
from __future__ import annotations

import math

from app.config import get_settings

EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def travel_minutes(distance_km: float, speed_kmh: float | None = None) -> int:
    speed = speed_kmh if speed_kmh is not None else get_settings().delivery_speed_kmh
    if speed <= 0:
        raise ValueError("Delivery speed must be positive.")
    if distance_km <= 0:
        return 1
    return max(1, math.ceil((distance_km / speed) * 60.0))


def delivery_eta_minutes(
    prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
    speed_kmh: float | None = None,
) -> tuple[int, float]:
    """Return (total_eta_minutes, distance_km)."""
    dist_km = haversine_km(restaurant_lat, restaurant_lng, user_lat, user_lng)
    t_min = travel_minutes(dist_km, speed_kmh=speed_kmh)
    return int(prep_minutes) + t_min, round(dist_km, 2)
