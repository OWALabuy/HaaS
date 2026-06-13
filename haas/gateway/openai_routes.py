from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from haas.config import Settings
from haas.core.jobs import Finish, Job, JobRegistry, JobState
from haas.gateway.auth import authenticate
from haas.gateway.schemas import parse_chat_payload
from haas.gateway.serializer import OpenAIAdapter, error_body, sse
from haas.panel.messages import job_cancelled, job_completed, job_new
from haas.panel.ws import PanelHub


def _error(status: int, message: str, error_type: str, code: str) -> JSONResponse:
    return JSONResponse(error_body(message, error_type, code), status_code=status)


async def _wait_for_disconnect(request: Request) -> None:
    while not await request.is_disconnected():
        await asyncio.sleep(0.1)


async def cancel_job(job: Job, reason: str, hub: PanelHub) -> None:
    if job.cancel():
        await hub.broadcast(job_cancelled(job, reason))


async def complete_job(job: Job, hub: PanelHub) -> None:
    if job.complete():
        await hub.broadcast(job_completed(job))


async def stream_job(
    job: Job,
    settings: Settings,
    registry: JobRegistry,
    hub: PanelHub,
    adapter: OpenAIAdapter,
) -> AsyncIterator[str]:
    completed = False
    try:
        yield sse(adapter.first_chunk(job))
        while True:
            try:
                event = await asyncio.wait_for(
                    job.events.get(),
                    timeout=settings.heartbeat_interval,
                )
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                continue

            for chunk in adapter.event_chunks(job, event):
                yield sse(chunk)
            if isinstance(event, Finish):
                if job.include_usage:
                    yield sse(adapter.usage_chunk(job))
                yield "data: [DONE]\n\n"
                completed = True
                break
        await complete_job(job, hub)
    except (asyncio.CancelledError, GeneratorExit):
        await cancel_job(job, "client_disconnected", hub)
        raise
    except Exception:
        await cancel_job(job, "internal_error", hub)
        raise
    finally:
        if not completed and job.state not in {
            JobState.COMPLETED,
            JobState.CANCELLED,
        }:
            await cancel_job(job, "client_disconnected", hub)
        registry.remove(job.id)


def create_openai_router(
    settings: Settings,
    registry: JobRegistry,
    hub: PanelHub,
    adapter: OpenAIAdapter,
) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/models")
    async def models(request: Request) -> JSONResponse:
        if authenticate(request, settings) is None:
            return _error(
                401,
                "Invalid authentication credentials.",
                "invalid_request_error",
                "invalid_api_key",
            )
        return JSONResponse(
            {
                "object": "list",
                "data": [
                    {
                        "id": name,
                        "object": "model",
                        "created": 0,
                        "owned_by": "haas",
                    }
                    for name in settings.model_names
                ],
            }
        )

    @router.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        caller = authenticate(request, settings)
        if caller is None:
            return _error(
                401,
                "Invalid authentication credentials.",
                "invalid_request_error",
                "invalid_api_key",
            )
        try:
            raw_payload = await request.json()
        except Exception:
            return _error(
                400,
                "Request body must be valid JSON.",
                "invalid_request_error",
                "invalid_request",
            )
        payload, validation_error = parse_chat_payload(raw_payload)
        if validation_error is not None:
            return _error(
                400,
                validation_error,
                "invalid_request_error",
                "invalid_request",
            )
        assert payload is not None
        stream = payload.get("stream") is True
        job = registry.create(payload, caller, stream=stream)
        await hub.broadcast(job_new(job))

        if stream:
            return StreamingResponse(
                stream_job(job, settings, registry, hub, adapter),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                },
            )

        assert job.result is not None
        result_task = asyncio.ensure_future(job.result)
        disconnect_task = asyncio.create_task(_wait_for_disconnect(request))
        try:
            done, _ = await asyncio.wait(
                {result_task, disconnect_task},
                timeout=settings.nonstream_hold_timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if result_task in done and not result_task.cancelled():
                payload = result_task.result()
                await complete_job(job, hub)
                return JSONResponse(payload)
            if disconnect_task in done:
                await cancel_job(job, "client_disconnected", hub)
                return _error(
                    499,
                    "Client disconnected while waiting for the operator.",
                    "timeout",
                    "client_disconnected",
                )
            await cancel_job(job, "timeout", hub)
            return _error(
                504,
                "The operator did not finish before the hold timeout.",
                "timeout",
                "operator_timeout",
            )
        except asyncio.CancelledError:
            await cancel_job(job, "client_disconnected", hub)
            raise
        except Exception:
            await cancel_job(job, "internal_error", hub)
            raise
        finally:
            disconnect_task.cancel()
            with suppress(asyncio.CancelledError):
                await disconnect_task
            registry.remove(job.id)

    return router
