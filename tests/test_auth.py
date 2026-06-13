from fastapi.testclient import TestClient

from haas.app import create_app


def test_missing_and_wrong_api_key_return_openai_error():
    client = TestClient(create_app())

    for headers in ({}, {"Authorization": "Bearer wrong"}):
        response = client.get("/v1/models", headers=headers)
        assert response.status_code == 401
        assert response.json() == {
            "error": {
                "message": "Invalid authentication credentials.",
                "type": "invalid_request_error",
                "code": "invalid_api_key",
            }
        }


def test_models_lists_configured_names():
    client = TestClient(create_app())

    response = client.get("/v1/models", headers={"Authorization": "Bearer sk-haas-dev"})

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["data"]] == ["haas-1"]


def test_invalid_chat_body_returns_400_not_422():
    client = TestClient(create_app())
    headers = {"Authorization": "Bearer sk-haas-dev"}

    response = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "haas-1", "messages": []},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
