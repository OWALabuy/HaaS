from fastapi.testclient import TestClient

from haas.app import create_app
from haas.core.jobs import JobState


def test_panel_sync_and_defensive_message_handling():
    app = create_app()
    registry = app.state.registry

    with TestClient(app) as client:
        with client.websocket_connect("/panel/ws") as websocket:
            assert websocket.receive_json() == {"type": "sync.active", "jobs": []}

            websocket.send_json({"type": "job.finish", "job_id": "missing"})
            notice = websocket.receive_json()
            assert notice["type"] == "panel.notice"
            assert notice["job_id"] == "missing"

            websocket.send_json({"bad": "message"})
            assert websocket.receive_json()["type"] == "panel.notice"

    assert registry.list_active() == []


def test_duplicate_finish_and_append_after_finish_are_ignored():
    app = create_app()
    registry = app.state.registry

    with TestClient(app) as client:
        with client.websocket_connect("/panel/ws") as websocket:
            websocket.receive_json()
            job = client.portal.call(
                lambda: registry.create(
                    {
                        "model": "haas-1",
                        "messages": [{"role": "user", "content": "hello"}],
                        "stream": True,
                    },
                    "dev",
                    stream=True,
                )
            )
            websocket.send_json({"type": "job.finish", "job_id": job.id})
            websocket.send_json({"type": "job.finish", "job_id": job.id})
            assert websocket.receive_json()["type"] == "panel.notice"
            websocket.send_json(
                {"type": "job.append", "job_id": job.id, "text": "late"}
            )
            assert websocket.receive_json()["type"] == "panel.notice"

    assert job.state is JobState.FINISHING
    assert job.content_parts == []
