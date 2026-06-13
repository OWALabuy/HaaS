import threading
import time

import pytest
from fastapi.testclient import TestClient

from haas.app import create_app
from haas.config import Settings
from haas.core.jobs import JobRegistry, JobState
from haas.gateway.openai_routes import stream_job
from haas.gateway.serializer import OpenAIAdapter
from haas.panel.ws import PanelHub


AUTH = {"Authorization": "Bearer sk-haas-dev"}


def test_nonstream_manual_round_trip():
    app = create_app(Settings(nonstream_hold_timeout=2))

    with TestClient(app) as client:
        result = {}

        def call_api():
            result["response"] = client.post(
                "/v1/chat/completions",
                headers=AUTH,
                json={
                    "model": "custom-name",
                    "messages": [{"role": "user", "content": "hello"}],
                },
            )

        with client.websocket_connect("/panel/ws") as websocket:
            websocket.receive_json()
            thread = threading.Thread(target=call_api)
            thread.start()
            new_job = websocket.receive_json()
            assert new_job["type"] == "job.new"
            websocket.send_json(
                {
                    "type": "job.append",
                    "job_id": new_job["job_id"],
                    "text": "human answer",
                }
            )
            websocket.send_json({"type": "job.finish", "job_id": new_job["job_id"]})
            completed = websocket.receive_json()
            assert completed["type"] == "job.completed"
            thread.join(timeout=2)

        response = result["response"]
        assert response.status_code == 200
        body = response.json()
        assert body["model"] == "custom-name"
        assert body["choices"][0]["message"]["content"] == "human answer"
        assert body["choices"][0]["finish_reason"] == "stop"
        assert app.state.registry.list_active() == []


def test_nonstream_timeout_cancels_and_removes_job():
    app = create_app(Settings(nonstream_hold_timeout=0.05))

    with TestClient(app) as client:
        with client.websocket_connect("/panel/ws") as websocket:
            websocket.receive_json()
            response = client.post(
                "/v1/chat/completions",
                headers=AUTH,
                json={
                    "model": "haas-1",
                    "messages": [{"role": "user", "content": "hello"}],
                },
            )
            messages = [websocket.receive_json(), websocket.receive_json()]

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "operator_timeout"
    assert [message["type"] for message in messages] == [
        "job.new",
        "job.cancelled",
    ]
    assert app.state.registry.list_active() == []


def test_stream_manual_round_trip_with_tool_call_and_usage():
    app = create_app(Settings(heartbeat_interval=0.01))

    with TestClient(app) as client:
        lines = []

        def call_api():
            with client.stream(
                "POST",
                "/v1/chat/completions",
                headers=AUTH,
                json={
                    "model": "haas-1",
                    "messages": [{"role": "user", "content": "weather"}],
                    "stream": True,
                    "stream_options": {"include_usage": True},
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "get_weather",
                                "parameters": {"type": "object"},
                            },
                        }
                    ],
                },
            ) as response:
                lines.extend(response.iter_lines())

        with client.websocket_connect("/panel/ws") as websocket:
            websocket.receive_json()
            thread = threading.Thread(target=call_api)
            thread.start()
            new_job = websocket.receive_json()
            time.sleep(0.03)
            websocket.send_json(
                {
                    "type": "job.append",
                    "job_id": new_job["job_id"],
                    "text": "Calling tool.",
                }
            )
            websocket.send_json(
                {
                    "type": "job.tool_call",
                    "job_id": new_job["job_id"],
                    "name": "get_weather",
                    "arguments": {"city": "Shanghai"},
                }
            )
            websocket.send_json({"type": "job.finish", "job_id": new_job["job_id"]})
            assert websocket.receive_json()["type"] == "job.completed"
            thread.join(timeout=2)

    data_lines = [line for line in lines if line.startswith("data: ")]
    assert any('"role":"assistant"' in line for line in data_lines)
    assert any('"content":"Calling tool."' in line for line in data_lines)
    assert any('"tool_calls"' in line for line in data_lines)
    assert any('"choices":[]' in line and '"usage"' in line for line in data_lines)
    assert data_lines[-1] == "data: [DONE]"
    assert app.state.registry.list_active() == []


@pytest.mark.asyncio
async def test_stream_disconnect_during_response_cancels_job():
    registry = JobRegistry()
    hub = PanelHub()
    job = registry.create(
        {
            "model": "haas-1",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
        },
        "dev",
        stream=True,
    )
    generator = stream_job(job, Settings(), registry, hub, OpenAIAdapter())

    assert '"role":"assistant"' in await anext(generator)
    job.append_content("partial")
    assert '"content":"partial"' in await anext(generator)
    await generator.aclose()

    assert job.state is JobState.CANCELLED
    assert registry.get(job.id) is None


@pytest.mark.asyncio
async def test_disconnect_after_done_yield_before_resume_is_cancelled():
    registry = JobRegistry()
    hub = PanelHub()
    job = registry.create(
        {
            "model": "haas-1",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
        },
        "dev",
        stream=True,
    )
    generator = stream_job(job, Settings(), registry, hub, OpenAIAdapter())

    await anext(generator)
    job.start_finishing()
    assert '"finish_reason":"stop"' in await anext(generator)
    assert await anext(generator) == "data: [DONE]\n\n"
    await generator.aclose()

    assert job.state is JobState.CANCELLED
    assert registry.get(job.id) is None
