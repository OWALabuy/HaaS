from __future__ import annotations

import json
import math
from typing import Any


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def heuristic_count(value: Any) -> int:
    text = value if isinstance(value, str) else _text(value)
    ascii_count = sum(ord(char) < 128 for char in text)
    non_ascii_count = len(text) - ascii_count
    return max(0, math.ceil(ascii_count / 4 + non_ascii_count / 2))


def count_tokens(value: Any, mode: str = "heuristic") -> int:
    if mode == "tiktoken":
        try:
            import tiktoken
        except ImportError:
            pass
        else:
            return len(tiktoken.get_encoding("cl100k_base").encode(_text(value)))
    return heuristic_count(value)


def usage(
    messages: list[dict[str, Any]],
    content_parts: list[str],
    tool_calls: list[dict[str, Any]],
    mode: str = "heuristic",
) -> dict[str, int]:
    prompt = count_tokens(messages, mode)
    completion = count_tokens("".join(content_parts), mode)
    if tool_calls:
        completion += count_tokens(tool_calls, mode)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }
