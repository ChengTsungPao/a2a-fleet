from __future__ import annotations

from pydantic import BaseModel

FEATURES = ("status", "actions", "clipboard", "files", "screenshot", "media", "power")
POWER_ACTIONS = ("lock", "sleep", "restart", "shutdown")


class RemoteConfig(BaseModel):
    enabled: bool = True
    # Read-only status is on by default; everything that changes the machine is opt-in.
    features: list[str] = ["status"]
    # name -> argv. The phone picks a name; it can never send a command line.
    actions: dict[str, list[str]] = {}
    action_timeout_s: int = 60
    # Directories the phone may browse and download from (absolute paths).
    file_roots: list[str] = []
    # Where files sent from the phone land.
    inbox_dir: str | None = None
    max_upload_mb: int = 200
    # Subset of POWER_ACTIONS that may be triggered.
    power: list[str] = []

    def has(self, feature: str) -> bool:
        return self.enabled and feature in self.features
