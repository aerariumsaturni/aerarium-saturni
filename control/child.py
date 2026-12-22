"""Runs `python -m control.worker <task>`: a process that lives as long as one task.

The HTTP client, the cryptography and the statement importer take more memory than the service
may keep on a 1 GB machine, so only the child loads them. One child at a time. Its input goes
through stdin, never through the command line, which other processes can read."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, AsyncIterator

from control.errors import STATUS, ApiError
from core import overrides

log = logging.getLogger("control")

COMMAND = (sys.executable, "-m", "control.worker")
ROOT = str(Path(__file__).resolve().parents[1])
WAIT_SECONDS = 60.0        # for the child of another request to finish


class Child:
    def __init__(self) -> None:
        self._one = asyncio.Lock()

    async def run(self, task: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        """The task's result. Every failure is an `ApiError`."""
        async with self.slot():
            return await self.run_in_slot(task, payload, timeout)

    @contextlib.asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """The right to start the one child, for who must know it before doing something else."""
        try:
            async with asyncio.timeout(WAIT_SECONDS):
                await self._one.acquire()
        except TimeoutError:
            raise ApiError("busy") from None
        try:
            yield
        finally:
            self._one.release()

    async def run_in_slot(self, task: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        answer = await self.spawn(task, payload, timeout)
        if "ok" in answer:
            return answer["ok"]
        code = answer.get("error")
        if code not in STATUS:
            code = "internal"
        if code == "internal":
            log.error("task %s failed: %s", task, answer.get("where", "unknown"))
        raise ApiError(code)

    async def spawn(self, task: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        env = overrides.child_environment()
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (ROOT, env.get("PYTHONPATH"))))
        # Its stderr is dropped: a library's message can quote an address or a file.
        process = await asyncio.create_subprocess_exec(
            *COMMAND, task, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            async with asyncio.timeout(timeout):
                out, _ = await process.communicate(json.dumps(payload).encode())
        except TimeoutError:
            log.error("task %s stopped after %d seconds", task, timeout)
            return {"error": "timeout"}
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        try:
            answer = json.loads(out)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            return {"error": "internal", "where": f"no result, exit code {process.returncode}"}
        return answer
