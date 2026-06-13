import asyncio

import pytest

from haas.core.jobs import Finish, JobRegistry, JobState


def payload(**overrides):
    value = {
        "model": "haas-1",
        "messages": [{"role": "user", "content": "hello"}],
    }
    value.update(overrides)
    return value


@pytest.mark.asyncio
async def test_stream_job_buffers_and_emits_events():
    job = JobRegistry().create(payload(stream=True), "dev", stream=True)

    assert job.append_content("first")
    assert job.append_tool_call("lookup", {"query": "x"})
    assert job.start_finishing()
    assert job.state is JobState.FINISHING
    assert job.finish_reason == "tool_calls"
    assert not job.start_finishing()
    assert not job.append_content("too late")

    events = [await job.events.get() for _ in range(3)]
    assert events[-1] == Finish("tool_calls")
    assert job.content_parts == ["first"]
    assert len(job.tool_calls) == 1


@pytest.mark.asyncio
async def test_cancel_can_win_after_finish_before_delivery():
    job = JobRegistry().create(payload(stream=True), "dev", stream=True)
    job.start_finishing()

    assert job.cancel()
    assert job.state is JobState.CANCELLED
    assert not job.complete()


@pytest.mark.asyncio
async def test_complete_and_cancel_are_idempotent():
    job = JobRegistry().create(payload(), "dev", stream=False)

    assert job.complete()
    assert not job.complete()
    assert not job.cancel()
    assert job.state is JobState.COMPLETED


@pytest.mark.asyncio
async def test_registry_lists_and_removes_jobs():
    registry = JobRegistry()
    job = registry.create(payload(), "caller", stream=False)

    assert registry.get(job.id) is job
    assert registry.list_active() == [job]
    assert registry.remove(job.id) is job
    assert registry.get(job.id) is None
    assert registry.remove(job.id) is None


@pytest.mark.asyncio
async def test_nonstream_result_future_exists_on_current_loop():
    job = JobRegistry().create(payload(), "dev", stream=False)

    assert job.result is not None
    assert job.result.get_loop() is asyncio.get_running_loop()
