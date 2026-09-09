import html
from typing import Any


def sanitize_text(value: str | None) -> str | None:
    if value is None:
        return None
    return html.escape(value, quote=True)


def sanitize_dict(data: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    result = data.copy()
    for field in fields:
        if field in result and isinstance(result[field], str):
            result[field] = sanitize_text(result[field])
    return result


def sanitize_all_strings(data: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, str):
            result[key] = sanitize_text(value)
        elif isinstance(value, dict):
            result[key] = sanitize_all_strings(value)
        elif isinstance(value, list):
            result[key] = [
                sanitize_all_strings(item)
                if isinstance(item, dict)
                else sanitize_text(item)
                if isinstance(item, str)
                else item
                for item in value
            ]
        else:
            result[key] = value
    return result
