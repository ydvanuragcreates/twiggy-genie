"""Distance and delivery-time model (pure functions)."""

import math

_EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def travel_minutes(distance_km: float, speed_kmh: float) -> float:
    return distance_km / speed_kmh * 60


def eta_minutes(prep_minutes: int, distance_km: float, speed_kmh: float) -> int:
    """Delivery ETA = preparation time + distance-based travel time, rounded up."""
    return math.ceil(prep_minutes + travel_minutes(distance_km, speed_kmh))
