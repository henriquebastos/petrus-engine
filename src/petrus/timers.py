"""
Timer coordination for Petrus timed transitions.

This module defines the runtime semantics of *timed transitions* used by
:class:`petrus.engine.PetriNetRuntime`.

:class:`TimerManager` is clock- and sleep-agnostic: it receives ``now`` and
``sleep`` callables at construction, defaulting to the system UTC clock and
``asyncio.sleep``. Pass custom callables to integrate with any scheduling
runtime or to control time in tests.

Timed transitions have two supported semantics:

1. **Absolute deadline (not-before time)**
   - Source: ``PetriNetRuntime.set_deadline(transition, when)``.
   - Meaning: if transition is enabled, it can only fire at/after ``when``.
   - Re-enable behavior: timer is recalculated from the same absolute deadline,
     so delay becomes the remaining time (or ``0`` if deadline already passed).

2. **Recurring delay-after-enable**
   - Source: ``PetriNetRuntime.set_delay(transition, delay)`` or
     ``TransitionDef.delay`` in schema.
   - Meaning: each time transition becomes enabled, wait that duration before
     allowing it to fire.
   - Re-enable behavior: delay restarts from full duration on every new
     enablement epoch.

Timer lifecycle rules implemented by :class:`TimerManager`:

- One active timer task per transition path.
- ``sync()`` starts timers for currently enabled timed transitions.
- ``sync()`` cancels timers for transitions that are no longer enabled.
- ``sync()`` reschedules timers for still-enabled transitions when resolved
  delay changes (e.g. runtime delay/deadline updated).
- When a timer matures, transition path is added to ``matured``.
- ``pop_one_matured()`` only returns transitions that are still enabled at pop
  time; matured-but-disabled transitions are discarded safely.

Current model is intentionally keyed by transition path (not by token instance),
so concurrent independent timers for the same transition are out of scope.
"""

from __future__ import annotations

# Python imports
import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    # Internal imports
    from petrus.engine import PetriNetRuntime
    from petrus.types import NetPath


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _asyncio_sleep(seconds: float, label: str) -> None:
    await asyncio.sleep(seconds)


class TimerManager:
    """Sync timer tasks with enabled timed transitions."""

    def __init__(
        self,
        now: Callable[[], datetime] = _utc_now,
        sleep: Callable[[float, str], Awaitable[None]] = _asyncio_sleep,
    ):
        self.now = now
        self.sleep = sleep
        self.tasks: dict[NetPath, asyncio.Task] = {}
        self.scheduled: dict[NetPath, datetime | timedelta] = {}
        self.matured: set[NetPath] = set()

    def sync(self, rt: PetriNetRuntime):
        """Start/cancel timer tasks to match currently enabled timed transitions."""
        enabled = rt.enabled_timed(now=self.now())

        to_cancel = self.tasks.keys() - enabled.keys()
        for transition in to_cancel:
            self.tasks.pop(transition).cancel()
            self.scheduled.pop(transition, None)

        to_start = enabled.keys() - self.tasks.keys()
        for transition in to_start:
            delay = enabled[transition]
            label = rt.labels.get(transition, f"{transition.node_id} ({delay})")
            self.tasks[transition] = asyncio.create_task(self._sleep(transition, delay, label))
            # Store raw deadline (stable across calls) or delay as schedule identity key
            self.scheduled[transition] = rt.deadlines.get(transition) or delay

        to_reschedule = enabled.keys() & self.tasks.keys()
        for transition in to_reschedule:
            key = rt.deadlines.get(transition) or enabled[transition]
            if self.scheduled.get(transition) == key:
                continue
            delay = enabled[transition]
            label = rt.labels.get(transition, f"{transition.node_id} ({delay})")
            self.tasks.pop(transition).cancel()
            self.tasks[transition] = asyncio.create_task(self._sleep(transition, delay, label))
            self.scheduled[transition] = key

    async def _sleep(self, transition: NetPath, delay: timedelta, label: str):
        await self.sleep(delay.total_seconds(), label)
        self.matured.add(transition)

    def pop_one_matured(self, rt: PetriNetRuntime) -> NetPath | None:
        """Return one matured transition that is still enabled, or None."""
        for transition in list(self.matured):
            self.matured.discard(transition)
            self.tasks.pop(transition, None)
            self.scheduled.pop(transition, None)
            if rt.is_enabled(transition):
                return transition
        return None
