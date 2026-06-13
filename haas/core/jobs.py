from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class JobState(StrEnum):
    PENDING = "pending"
    RESPONDING = "responding"
    FINISHING = "finishing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


TERMINAL_STATES = {JobState.COMPLETED, JobState.CANCELLED}
INACTIVE_STATES = TERMINAL_STATES | {JobState.FINISHING}


@dataclass(frozen=True, slots=True)
class ContentDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ToolCallDelta:
    index: int
    tool_call: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Finish:
    reason: str


JobEvent = ContentDelta | ToolCallDelta | Finish


@dataclass(slots=True)
class Job:
    id: str
    mode: str
    caller: str
    stream: bool
    model: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None
    tool_choice: Any
    params: dict[str, Any]
    include_usage: bool
    created_at: int
    state: JobState = JobState.PENDING
    content_parts: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str | None = None
    events: asyncio.Queue[JobEvent] = field(default_factory=asyncio.Queue)
    result: asyncio.Future[dict[str, Any]] | None = None

    def __post_init__(self) -> None:
        if self.result is None:
            self.result = asyncio.get_running_loop().create_future()

    def append_content(self, text: str) -> bool:
        if self.state in INACTIVE_STATES:
            return False
        self.content_parts.append(text)
        self.state = JobState.RESPONDING
        if self.stream:
            self.events.put_nowait(ContentDelta(text))
        return True

    def append_tool_call(self, name: str, arguments: Any) -> bool:
        if self.state in INACTIVE_STATES:
            return False
        tool_call = {
            "id": f"call_{secrets.token_urlsafe(12)}",
            "type": "function",
            "function": {"name": name, "arguments": arguments},
        }
        self.tool_calls.append(tool_call)
        self.state = JobState.RESPONDING
        if self.stream:
            self.events.put_nowait(ToolCallDelta(len(self.tool_calls) - 1, tool_call))
        return True

    def start_finishing(self, reason: str | None = None) -> bool:
        if self.state in INACTIVE_STATES:
            return False
        self.finish_reason = reason or ("tool_calls" if self.tool_calls else "stop")
        self.state = JobState.FINISHING
        if self.stream:
            self.events.put_nowait(Finish(self.finish_reason))
        return True

    def complete(self) -> bool:
        if self.state in TERMINAL_STATES:
            return False
        self.state = JobState.COMPLETED
        return True

    def cancel(self) -> bool:
        if self.state in TERMINAL_STATES:
            return False
        self.state = JobState.CANCELLED
        if self.result is not None and not self.result.done():
            self.result.cancel()
        return True


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def create(self, payload: dict[str, Any], caller: str, *, stream: bool) -> Job:
        known = {
            "model",
            "messages",
            "tools",
            "tool_choice",
            "stream",
            "stream_options",
        }
        stream_options = payload.get("stream_options")
        include_usage = (
            isinstance(stream_options, dict)
            and stream_options.get("include_usage") is True
        )
        job = Job(
            id=f"chatcmpl-{secrets.token_urlsafe(18)}",
            mode="manual",
            caller=caller,
            stream=stream,
            model=payload["model"],
            messages=payload["messages"],
            tools=payload.get("tools")
            if isinstance(payload.get("tools"), list)
            else None,
            tool_choice=payload.get("tool_choice"),
            params={key: value for key, value in payload.items() if key not in known},
            include_usage=include_usage,
            created_at=int(time.time()),
        )
        self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def remove(self, job_id: str) -> Job | None:
        return self._jobs.pop(job_id, None)

    def list_active(self) -> list[Job]:
        return list(self._jobs.values())
