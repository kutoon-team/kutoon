"""End-to-end: launch the real engine process the way the app does."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import httpx
import psutil
import pytest

from kutoon_engine.cli import HANDSHAKE_PREFIX, TOKEN_ENV

TOKEN = "process-test-token"


def _spawn_parent() -> subprocess.Popen[bytes]:
    """A stand-in for the app: any process whose death the engine must notice."""
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


def _spawn_engine(parent_pid: int) -> tuple[subprocess.Popen[str], int]:
    env = {**os.environ, TOKEN_ENV: TOKEN}
    proc = subprocess.Popen(
        [sys.executable, "-m", "kutoon_engine", "--parent-pid", str(parent_pid), "--log-level", "warning"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    line = proc.stdout.readline()
    assert line.startswith(HANDSHAKE_PREFIX), line
    handshake = json.loads(line.removeprefix(HANDSHAKE_PREFIX))
    assert handshake["event"] == "listening"
    # A Windows venv's python.exe is a launcher that runs the real interpreter as its child.
    assert handshake["pid"] == proc.pid or psutil.Process(handshake["pid"]).ppid() == proc.pid
    return proc, handshake["port"]


def _wait_exit(proc: subprocess.Popen[str], timeout: float) -> int | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if (code := proc.poll()) is not None:
            return code
        time.sleep(0.05)
    return None


@pytest.fixture
def parent():
    p = _spawn_parent()
    yield p
    p.kill()
    p.wait()


def test_engine_serves_health_and_exits_when_parent_dies(parent: subprocess.Popen[bytes]) -> None:
    started = time.monotonic()
    engine, port = _spawn_engine(parent.pid)
    try:
        url = f"http://127.0.0.1:{port}/health"
        assert httpx.get(url).status_code == 401
        res = httpx.get(url, headers={"Authorization": f"Bearer {TOKEN}"})
        assert res.status_code == 200 and res.json()["status"] == "ready"
        assert time.monotonic() - started < 3.0, "M0 acceptance: ready within 3s"

        parent.kill()
        parent.wait()
        assert _wait_exit(engine, timeout=5.0) is not None, "engine outlived its parent"
    finally:
        if engine.poll() is None:
            engine.kill()


def test_engine_refuses_to_start_without_token() -> None:
    env = {k: v for k, v in os.environ.items() if k != TOKEN_ENV}
    res = subprocess.run([sys.executable, "-m", "kutoon_engine"], env=env, capture_output=True, timeout=30)
    assert res.returncode == 2


def test_engine_refuses_dead_parent() -> None:
    p = _spawn_parent()
    p.kill()
    p.wait()
    env = {**os.environ, TOKEN_ENV: TOKEN}
    res = subprocess.run(
        [sys.executable, "-m", "kutoon_engine", "--parent-pid", str(p.pid)], env=env, capture_output=True, timeout=30
    )
    assert res.returncode == 3
