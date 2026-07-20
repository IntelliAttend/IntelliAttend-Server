"""
Safe JSON serialization utility for Redis caching.
Drop-in replacement for json.dumps that handles non-serializable types.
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
