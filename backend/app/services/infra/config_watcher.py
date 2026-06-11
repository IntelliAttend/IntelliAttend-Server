"""
Config Watcher — live-reloads trust engine parameters from Firestore.

Uses Firestore on_snapshot for instant config updates (no polling lag).
The server picks up changes within milliseconds — no restart required.

Config document lives at: configs/trust_engine
"""

import asyncio
import logging

import firebase_admin
from firebase_admin import firestore

logger = logging.getLogger(__name__)

_trust_config: dict = {}
_config_lock = asyncio.Lock()
_watch = None

DEFAULT_TRUST_CONFIG = {
    "gps_geofence_radius_meters": 200,
    "gps_max_accuracy_meters": 200,
    "trust_score_accept": 60,
    "trust_score_flag": 40,
    "require_gps": True,
    "play_integrity_required": False,
    "defcon_level": 5,
    "config_version": 0,
}


def _on_snapshot(doc_snapshot, changes, read_time):
    """Firestore snapshot callback — fires on every config change."""
    global _trust_config
    if doc_snapshot:
        data = doc_snapshot[0].to_dict() or {}
        merged = {**DEFAULT_TRUST_CONFIG, **data}
        _trust_config = merged
        version = merged.get("config_version", 0)
        logger.info(
            "Trust config live-updated (version=%s, radius=%sm, accept=%s, defcon=%s)",
            version,
            merged.get("gps_geofence_radius_meters"),
            merged.get("trust_score_accept"),
            merged.get("defcon_level"),
        )


async def get_trust_config() -> dict:
    async with _config_lock:
        return dict(_trust_config) if _trust_config else dict(DEFAULT_TRUST_CONFIG)


async def start_config_watcher():
    global _watch
    if _watch is not None:
        return

    sync_db = firestore.client()
    doc_ref = sync_db.collection("configs").document("trust_engine")
    _watch = doc_ref.on_snapshot(_on_snapshot)
    logger.info("Config watcher started — listening to configs/trust_engine")


async def stop_config_watcher():
    global _watch
    if _watch is None:
        return
    _watch.close()
    _watch = None
    logger.info("Config watcher stopped")
