from __future__ import annotations

import json
from typing import Any

from haas.core.jobs import ContentDelta, Finish, Job, JobEvent, ToolCallDelta
from haas.core.tokens import usage
from haas.gateway.protocol import ProtocolAdapter


def _message_tool_calls(job: Job) -> list[dict[str, Any]]:
    return [
        {
            **call,
            "function": {
                **call["function"],
                "arguments": json.dumps(
                    call["function"]["arguments"],
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            },
        }
        for call in job.tool_calls
    ]


class OpenAIAdapter(ProtocolAdapter):
    def __init__(self, usage_mode: str = "heuristic") -> None:
        self.usage_mode = usage_mode

    def _chunk(
        self,
        job: Job,
        *,
        delta: dict[str, Any],
        finish_reason: str | None = None,
    ) -> dict[str, Any]:
        return {
            "id": job.id,
            "object": "chat.completion.chunk",
            "created": job.created_at,
            "model": job.model,
            "choices": [
                {
                    "index": 0,
                    "delta": delta,
                    "finish_reason": finish_reason,
                }
            ],
        }

    def first_chunk(self, job: Job) -> dict[str, Any]:
        return self._chunk(job, delta={"role": "assistant"})

    def event_chunks(self, job: Job, event: JobEvent) -> list[dict[str, Any]]:
        if isinstance(event, ContentDelta):
            return [self._chunk(job, delta={"content": event.text})]
        if isinstance(event, ToolCallDelta):
            function = event.tool_call["function"]
            arguments = json.dumps(
                function["arguments"],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            return [
                self._chunk(
                    job,
                    delta={
                        "tool_calls": [
                            {
                                "index": event.index,
                                "id": event.tool_call["id"],
                                "type": "function",
                                "function": {
                                    "name": function["name"],
                                    "arguments": "",
                                },
                            }
                        ]
                    },
                ),
                self._chunk(
                    job,
                    delta={
                        "tool_calls": [
                            {
                                "index": event.index,
                                "function": {"arguments": arguments},
                            }
                        ]
                    },
                ),
            ]
        if isinstance(event, Finish):
            return [self._chunk(job, delta={}, finish_reason=event.reason)]
        raise TypeError(f"Unsupported event: {type(event)!r}")

    def usage(self, job: Job) -> dict[str, int]:
        return usage(
            job.messages,
            job.content_parts,
            job.tool_calls,
            self.usage_mode,
        )

    def usage_chunk(self, job: Job) -> dict[str, Any]:
        return {
            "id": job.id,
            "object": "chat.completion.chunk",
            "created": job.created_at,
            "model": job.model,
            "choices": [],
            "usage": self.usage(job),
        }

    def response(self, job: Job) -> dict[str, Any]:
        message: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(job.content_parts) if job.content_parts else None,
        }
        if job.tool_calls:
            message["tool_calls"] = _message_tool_calls(job)
        return {
            "id": job.id,
            "object": "chat.completion",
            "created": job.created_at,
            "model": job.model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": job.finish_reason
                    or ("tool_calls" if job.tool_calls else "stop"),
                }
            ],
            "usage": self.usage(job),
        }


def sse(payload: dict[str, Any]) -> str:
    return (
        "data: "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + "\n\n"
    )


def error_body(message: str, error_type: str, code: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": error_type, "code": code}}
