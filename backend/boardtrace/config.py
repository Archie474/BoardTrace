from dataclasses import dataclass, field
import os
from pathlib import Path


def data_directory() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / ".local" / "share") / "BoardTrace"


@dataclass(frozen=True)
class Settings:
    database: Path
    agent_token: str = field(repr=False)
    port: int = 8765
    dist: Path | None = None
    upload_limit: int = 4 * 1024 * 1024
    json_limit: int = 512 * 1024
    browser_ticket_sec: float = 120
    browser_session_sec: float = 8 * 3600
    wait_default_sec: float = 20
    wait_limit_sec: float = 45
    host_margin_sec: float = 10
    claim_sec: float = 30
    analysis_sec: float = 120
    lease_limit_sec: float = 300
    eda_executable: Path | None = None
    eda_sources: Path | None = None
    serial_enabled: bool = False
    firmware_enabled: bool = False

    def __post_init__(self) -> None:
        if self.serial_enabled or self.firmware_enabled:
            raise ValueError("Serial and firmware adapters are not implemented")
        if len(self.agent_token) < 32 or not self.agent_token.isascii() or not 1 <= self.port <= 65535:
            raise ValueError("Invalid loopback port or credential")
        if not (0 < self.claim_sec <= self.lease_limit_sec and 0 < self.analysis_sec <= self.lease_limit_sec
                and 0 < self.wait_default_sec <= self.wait_limit_sec <= 90 and self.host_margin_sec >= 10):
            raise ValueError("Invalid wait or lease budget")

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def origin(self) -> str:
        return f"http://{self.host}"
