import json

import pytest

from haas.core.jobs import ContentDelta, Finish, JobRegistry, ToolCallDelta
from haas.gateway.serializer import OpenAIAdapter, sse


@pytest.mark.asyncio
async def test_nonstream_text_and_tool_call_response():
    registry = JobRegistry()
    job = registry.create(
        {
            "model": "requested-model",
            "messages": [{"role": "user", "content": "weather"}],
        },
        "dev",
        stream=False,
    )
    job.append_content("Checking.")
    job.append_tool_call("get_weather", {"city": "上海"})
    job.start_finishing()

    response = OpenAIAdapter().response(job)

    assert response["model"] == "requested-model"
    assert response["choices"][0]["message"]["content"] == "Checking."
    assert response["choices"][0]["finish_reason"] == "tool_calls"
    call = response["choices"][0]["message"]["tool_calls"][0]
    assert json.loads(call["function"]["arguments"]) == {"city": "上海"}
    assert response["usage"]["total_tokens"] >= 1


@pytest.mark.asyncio
async def test_stream_chunk_sequence_and_usage():
    job = JobRegistry().create(
        {
            "model": "haas-1",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
            "stream_options": {"include_usage": True},
        },
        "dev",
        stream=True,
    )
    adapter = OpenAIAdapter()

    first = adapter.first_chunk(job)
    content = adapter.event_chunks(job, ContentDelta("answer"))
    tool_call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "lookup", "arguments": {"q": "x"}},
    }
    tool_chunks = adapter.event_chunks(job, ToolCallDelta(0, tool_call))
    finish = adapter.event_chunks(job, Finish("tool_calls"))
    usage = adapter.usage_chunk(job)

    assert first["choices"][0]["delta"] == {"role": "assistant"}
    assert content[0]["choices"][0]["delta"] == {"content": "answer"}
    assert tool_chunks[0]["choices"][0]["delta"]["tool_calls"][0]["id"] == "call_1"
    arguments = tool_chunks[1]["choices"][0]["delta"]["tool_calls"][0]["function"][
        "arguments"
    ]
    assert json.loads(arguments) == {"q": "x"}
    assert finish[0]["choices"][0]["finish_reason"] == "tool_calls"
    assert usage["choices"] == []
    assert "usage" in usage


def test_sse_is_compact_and_unicode_preserving():
    encoded = sse({"content": "你好"})

    assert encoded == 'data: {"content":"你好"}\n\n'
