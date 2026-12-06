"""Exit the engine when the app that launched it goes away.

If the app crashes or is force-quit, macOS reparents us to launchd; without
this watchdog the engine would linger holding several GB of model memory.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)

#: Grace period between asking the server to stop and forcing the process out.
FORCE_EXIT_AFTER_SECONDS = 3.0


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists but owned by someone else
        return True
    return True


class ParentWatchdog:
    def __init__(self, parent_pid: int, on_parent_exit: Callable[[], None], interval: float = 0.5) -> None:
        self._parent_pid = parent_pid
        self._on_parent_exit = on_parent_exit
        self._interval = interval
        self._stop = threading.Event()
        # Only trust getppid() when the parent really is our direct parent
        # (the app launches the venv python directly, not through a wrapper).
        self._direct_child = os.getppid() == parent_pid
        self._thread = threading.Thread(target=self._run, name="parent-watchdog", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def parent_gone(self) -> bool:
        if self._direct_child and os.getppid() != self._parent_pid:
            return True
        return not _pid_alive(self._parent_pid)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            if self.parent_gone():
                log.warning("parent process %d is gone; shutting down", self._parent_pid)
                self._on_parent_exit()
                # If graceful shutdown hangs (e.g. a model call that never returns), force it.
                if not self._stop.wait(FORCE_EXIT_AFTER_SECONDS):
                    log.error("graceful shutdown timed out; forcing exit")
                    os._exit(1)
                return
