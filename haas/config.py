from dataclasses import dataclass, field


@dataclass(slots=True)
class Settings:
    host: str = "0.0.0.0"
    port: int = 8000
    heartbeat_interval: float = 12.0
    nonstream_hold_timeout: float = 300.0
    usage_mode: str = "heuristic"
    api_keys: dict[str, str] = field(default_factory=lambda: {"sk-haas-dev": "dev"})
    model_names: list[str] = field(default_factory=lambda: ["haas-1"])
