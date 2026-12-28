"""Registry for disconnect-safe background asyncio tasks with graceful drain."""

import asyncio
from collections.abc import Coroutine
from typing import Any

from app.core.logging import logger


class BackgroundTaskRegistry:
    """Tracks in-flight background tasks so they are not garbage-collected early."""

    def __init__(self) -> None:
        """Initialize an empty strong-reference task set."""
        self._tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, coro: Coroutine[Any, Any, Any], *, name: str | None = None) -> asyncio.Task[Any]:
        """Schedule ``coro`` as a tracked task with error logging on failure."""
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._on_done)
        return task

    def _on_done(self, task: asyncio.Task[Any]) -> None:
        """Discard finished task reference and log unexpected exceptions."""
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(
                "background_task_failed",
                task_name=task.get_name(),
                error_type=type(exc).__name__,
                error=str(exc),
            )

    @property
    def active_count(self) -> int:
        """Return the number of currently tracked unfinished tasks."""
        return len(self._tasks)

    async def drain(self, max_wait_seconds: float = 10.0) -> None:
        """Wait for all active tasks up to ``max_wait_seconds``, cancelling stragglers."""
        if not self._tasks:
            return
        pending = list(self._tasks)
        logger.info("background_tasks_draining", count=len(pending), max_wait_seconds=max_wait_seconds)
        done, remaining = await asyncio.wait(pending, timeout=max_wait_seconds)
        for task in remaining:
            task.cancel()
        if remaining:
            await asyncio.gather(*remaining, return_exceptions=True)
            logger.warning("background_tasks_cancelled_on_drain", count=len(remaining))
        logger.info("background_tasks_drained", completed=len(done), cancelled=len(remaining))


background_task_registry = BackgroundTaskRegistry()
