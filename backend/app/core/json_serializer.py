"""
Safe JSON serialization utility for Redis caching.
Firestore timestamps (DatetimeWithNanoseconds) are not JSON-serializable.
This module provides a drop-in replacement for json.dumps that handles them.
"""
import json
from typing import Any


class SafeEncoder(json.JSONEncoder):
    def default(self, obj):
        try:
            return super().default(obj)
        except TypeError:
            return str(obj)


def safe_json_dumps(data: Any, **kwargs: Any) -> str:
    return json.dumps(data, cls=SafeEncoder, **kwargs)
