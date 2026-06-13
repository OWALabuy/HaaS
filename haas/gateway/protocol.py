from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from haas.core.jobs import Job, JobEvent


class ProtocolAdapter(ABC):
    @abstractmethod
    def first_chunk(self, job: Job) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def event_chunks(self, job: Job, event: JobEvent) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def response(self, job: Job) -> dict[str, Any]:
        raise NotImplementedError
