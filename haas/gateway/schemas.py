from __future__ import annotations

from typing import Any


def parse_chat_payload(value: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(value, dict):
        return None, "Request body must be a JSON object."
    model = value.get("model")
    if not isinstance(model, str) or not model.strip():
        return None, "Field 'model' must be a non-empty string."
    messages = value.get("messages")
    if not isinstance(messages, list) or not messages:
        return None, "Field 'messages' must be a non-empty array."
    return value, None
