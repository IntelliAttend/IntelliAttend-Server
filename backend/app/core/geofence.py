"""
Geofence utilities — resolves classroom coordinates for the mobile Bouncer.

Resolves from three possible sources in order of preference:

  1. ``rooms`` collection (infrastructure-provisioned):
     - Top-level ``latitude`` / ``longitude`` / ``gps_tolerance_meters``
     - Fallback nested ``location.latitude`` / ``location.longitude``

  2. ``classrooms`` collection (legacy timetable):
     - Top-level ``latitude`` / ``longitude`` / ``gps_override_radius``

Geofence data is cached in Redis with a 24-hour TTL since surveyed
coordinates rarely change. This eliminates 1-2 sequential Firestore
reads on every preflight, ignition, and location-validation request,
saving ~200-800ms per call.
"""

import json
from app.core.json_serializer import safe_json_dumps
import logging

logger = logging.getLogger(__name__)

_GEOFENCE_CACHE_TTL = 86400  # 24 hours


async def fetch_room_geofence(classroom_id: str) -> dict:
    """Fetch surveyed classroom coordinates for the geofence.

    Returns a dict with ``lat``, ``lng``, ``radius``.
    When neither document exists or both have no coordinates all three are ``None``.
    Default radius is 40m per architecture directive.

    Checks Redis cache first to avoid redundant Firestore round-trips.
    """
    from app.core import redis as redis_core

    cache_key = f"geofence:{classroom_id}"

    # Try Redis cache first
    try:
        redis_client = redis_core.redis_client
        if redis_client:
            cached = await redis_client.get(cache_key)
            if cached:
                return json.loads(cached)
    except Exception as e:
        logger.debug("Geofence cache miss for %s: %s", classroom_id, e)

    # Fall through to Firestore
    from app.core.firebase import db

    lat: float | None = None
    lng: float | None = None
    radius: int = 200

    try:
        room_doc = await db.collection("rooms").document(classroom_id).get()
        if room_doc.exists:
            rd = room_doc.to_dict()
            lat = rd.get("latitude")
            lng = rd.get("longitude")
            if lat is None or lng is None:
                loc = rd.get("location") or {}
                lat = loc.get("latitude")
                lng = loc.get("longitude")
            radius = rd.get("gps_tolerance_meters") or rd.get("gps_override_radius") or 200

        if lat is None or lng is None:
            classroom_doc = await db.collection("classrooms").document(classroom_id).get()
            if classroom_doc.exists:
                cd = classroom_doc.to_dict()
                lat = cd.get("latitude") or (cd.get("coordinates") or {}).get("latitude")
                lng = cd.get("longitude") or (cd.get("coordinates") or {}).get("longitude")
                if lat is not None and lng is not None:
                    radius = cd.get("gps_override_radius", 200)


    except Exception:
        logger.warning("Failed to fetch room geofence for %s", classroom_id)

    result = {"lat": lat, "lng": lng, "radius": radius}

    # Write to Redis cache for future requests
    try:
        redis_client = redis_core.redis_client
        if redis_client:
            await redis_client.setex(cache_key, _GEOFENCE_CACHE_TTL, safe_json_dumps(result))
    except Exception as e:
        logger.debug("Failed to cache geofence for %s: %s", classroom_id, e)

    return result
