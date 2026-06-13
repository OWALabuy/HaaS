from fastapi import Request

from haas.config import Settings


def authenticate(request: Request, settings: Settings) -> str | None:
    value = request.headers.get("authorization", "")
    scheme, separator, key = value.partition(" ")
    if separator != " " or scheme.lower() != "bearer" or not key:
        return None
    return settings.api_keys.get(key)
