"""Registry of models the engine knows about and their load state.

`/health` reports `ready` only once every *resident* model is warmed up.
M0 has no models, so the engine is ready as soon as startup completes.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from kutoon_engine.schemas import ModelInfo, ModelState


@dataclass
class _Entry:
    name: str
    device: str
    resident: bool
    state: ModelState = ModelState.UNLOADED


class ModelRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._startup_complete = False

    def register(self, name: str, device: str, *, resident: bool) -> None:
        with self._lock:
            self._entries[name] = _Entry(name=name, device=device, resident=resident)

    def set_state(self, name: str, state: ModelState) -> None:
        with self._lock:
            self._entries[name].state = state

    def mark_startup_complete(self) -> None:
        with self._lock:
            self._startup_complete = True

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._startup_complete and all(
                e.state is ModelState.READY for e in self._entries.values() if e.resident
            )

    def snapshot(self) -> list[ModelInfo]:
        with self._lock:
            return [ModelInfo(name=e.name, device=e.device, state=e.state) for e in self._entries.values()]
