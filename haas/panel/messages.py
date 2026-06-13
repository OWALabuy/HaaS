from __future__ import annotations

from typing import Any

from haas.core.jobs import Job


def job_payload(job: Job) -> dict[str, Any]:
    return {
        "job_id": job.id,
        "mode": job.mode,
        "caller": job.caller,
        "stream": job.stream,
        "model": job.model,
        "messages": job.messages,
        "tools": job.tools,
        "tool_choice": job.tool_choice,
        "params": job.params,
        "created_at": job.created_at,
    }


def job_new(job: Job) -> dict[str, Any]:
    return {"type": "job.new", **job_payload(job)}


def job_cancelled(job: Job, reason: str) -> dict[str, Any]:
    return {"type": "job.cancelled", "job_id": job.id, "reason": reason}


def job_completed(job: Job) -> dict[str, Any]:
    return {"type": "job.completed", "job_id": job.id}


def sync_active(jobs: list[Job]) -> dict[str, Any]:
    return {
        "type": "sync.active",
        "jobs": [job_payload(job) for job in jobs],
    }


def panel_notice(message: str, job_id: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"type": "panel.notice", "message": message}
    if job_id is not None:
        payload["job_id"] = job_id
    return payload
