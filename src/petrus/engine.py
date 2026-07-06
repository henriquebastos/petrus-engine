"""
Runtime engine that executes a Petri net defined by a FlatSchema.

The engine manages:

- **Marking** -- colored tokens (``Token`` objects) distributed across places.
- **State history** -- a full trace of every state the net has been in,
  enabling time travel (undo, redo, branch from past).

Typed tokens replace the mutable context dict: guards and handlers receive
typed payloads extracted from consumed tokens via annotations. The engine
auto-propagates data by merging consumed tokens when no explicit output token
is provided.


Separation of structure and behavior
-------------------------------------

The FlatSchema contains only structure: places, transitions, arcs with absolute
paths. Guards and handlers are provided separately as callables with type
annotations that the engine uses to extract the right payload from tokens::

    from petrus.dsl import Net
    from petrus.engine import PetriNetRuntime

    net = Net("approval")
    p, t = net.p, net.t
    p.pending(initial=1) > t.validate > p.validated
    p.validated > t.approve(guard="is_approved") > p.approved
    p.validated > t.reject(guard="is_rejected") > p.rejected

    guards = {
        "is_approved": lambda d: d.value == "approve",
        "is_rejected": lambda d: d.value == "reject",
    }

    rt = PetriNetRuntime.from_schema(net.build(), guards=guards)


Firing semantics
----------------

A transition **fires** when:

1. All input places have enough tokens (structural enabling).
2. Inhibitor arcs are satisfied (input place has FEWER tokens than weight).
3. Read arcs are satisfied (input place has enough tokens, not consumed).
4. The guard (if any) returns ``True`` with kwargs extracted from peeked tokens.

When a transition fires:

1. Input tokens are **consumed** (normal arcs only; read arcs keep tokens).
2. An output ``Token`` is deposited to all output places:
   - If an explicit ``token`` arg is given, it is wrapped in ``Token(token)``.
   - Otherwise, consumed tokens are merged via ``Token.merge()``.
   - If nothing was consumed, an empty ``Token()`` (black token) is deposited.
3. A state snapshot is recorded in the history.
"""

from __future__ import annotations

# Python imports
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

# Internal imports
from petrus.schema import FlatSchema, NetState
from petrus.tokens import ArcIndex, CallableMap, Marking, Token
from petrus.types import NetPath


class HandlerFiring:
    """
    Handle for a handler transition mid-fire.

    Returned by ``PetriNetRuntime.begin_handler_fire()``. Exposes the handler,
    kwargs, and transition path so the caller can inspect or modify them before
    awaiting the handler and completing the fire.

    Typical usage::

        firing = rt.begin_handler_fire(t)
        # escape hatch: modify firing.kwargs here if needed
        token = await firing.handler(**firing.kwargs)
        # escape hatch: modify token here if needed
        firing.complete(token)
    """

    def __init__(self, runtime: PetriNetRuntime, path: NetPath, handler: Any, kwargs: dict, consumed: list[Token]):
        self.runtime = runtime
        self.path = path
        self.handler = handler
        self.kwargs = kwargs
        self.consumed = consumed

    def complete(self, token=None) -> None:
        """Deposit the output token and record state."""
        self.runtime.complete_fire(self.path, token=token, consumed=self.consumed)


class PetriNetRuntime:
    """
    Executes a Petri net with typed colored tokens, guards, and handlers.

    Construct via :meth:`from_schema`.

    Args:
        flat: Executable flat schema projection.
        guards: Map of guard name -> callable with typed params -> bool.
        handlers: Map of handler name -> callable with typed params.

    Raises:
        ValueError: If a transition references a handler or guard name
            that is not present in the provided maps.

    Attributes:
        marking: Current token distribution (:class:`Marking`).
        state: Full execution trace (:class:`~schema.NetState`).
    """

    def __init__(
        self,
        flat: FlatSchema,
        guards: dict[str, Any] | None = None,
        handlers: dict[str, Any] | None = None,
        now: Callable[[], datetime] = datetime.now,
    ):
        self.flat = flat
        self.now = now
        self.marking = Marking.from_counts(flat.initial_marking())
        self.deadlines: dict[NetPath, datetime] = {}
        self.delays: dict[NetPath, timedelta] = {}
        self.labels: dict[NetPath, str] = {}

        resolved_handlers = flat.resolve_bindings(handlers, "handler")
        resolved_guards = flat.resolve_bindings(guards, "guard")

        # Fail fast: validate all declared bindings are provided
        errors = self._check_resolved_bindings(flat, resolved_handlers, resolved_guards)
        if errors:
            raise ValueError("\n".join(errors))

        self.guards = CallableMap(resolved_guards)
        self.handlers = CallableMap(resolved_handlers)

        # Build input/output arc indices
        self.input_arcs = ArcIndex()
        self.output_arcs = ArcIndex()

        for (src, tgt), arc in flat.arcs.items():
            if src in flat.places:
                self.input_arcs.setdefault(tgt, []).append((src, arc))
            else:
                self.output_arcs.setdefault(src, []).append((tgt, arc))

        # State recording
        self.state = NetState(net=flat.name, net_version=flat.version)
        self.state.record(
            fired=None,
            marking=self.marking.token_counts(),
            enabled=self.enabled_transitions(),
            ts=self.now(),
        )

    def seed(self, place: NetPath, *objects) -> None:
        """Seed a place with a colored token and record the new state."""
        self.marking.seed(place, *objects)
        self.state.record(
            fired=None,
            marking=self.marking.token_counts(),
            enabled=self.enabled_transitions(),
            produced={str(place): 1},
            ts=self.now(),
        )

    @staticmethod
    def validate_bindings(
        flat: FlatSchema,
        guards: dict[str, Any] | None = None,
        handlers: dict[str, Any] | None = None,
    ) -> list[str]:
        """
        Check that every guard/handler referenced in the schema is provided.

        Returns list of error strings (empty = valid).
        Callable without instantiating a runtime -- use during design/dev.
        """
        resolved_handlers = flat.resolve_bindings(handlers, "handler")
        resolved_guards = flat.resolve_bindings(guards, "guard")
        return PetriNetRuntime._check_resolved_bindings(flat, resolved_handlers, resolved_guards)

    @staticmethod
    def _check_resolved_bindings(
        flat: FlatSchema,
        resolved_handlers: dict[str, Any],
        resolved_guards: dict[str, Any],
    ) -> list[str]:
        """Check that every handler/guard transition has a resolved binding."""
        errors = []
        for path, tdef in flat.transitions.items():
            full_path = str(path)
            if tdef.handler and full_path not in resolved_handlers:
                errors.append(
                    f"Transition '{path}' references handler '{tdef.handler}' but no binding resolves to '{full_path}'"
                )
            if tdef.guard and full_path not in resolved_guards:
                errors.append(
                    f"Transition '{path}' references guard '{tdef.guard}' but no binding resolves to '{full_path}'"
                )
        return errors

    def is_immediate(self, transition: NetPath) -> bool:
        """True if the transition has input arcs but no handler (free routing)."""
        return transition in self.input_arcs and str(transition) not in self.handlers

    def is_handler(self, transition: NetPath) -> bool:
        """True if the transition has input arcs and a handler (activity round-trip)."""
        return transition in self.input_arcs and str(transition) in self.handlers

    def is_environment(self, transition: NetPath) -> bool:
        """True if the transition has no input arcs (externally triggered by signals)."""
        return transition in self.flat.transitions and transition not in self.input_arcs

    def set_deadline(self, transition: NetPath, when: datetime, *, label: str | None = None) -> None:
        """Set an absolute runtime deadline override for a transition."""
        self.deadlines[transition] = when
        if label is not None:
            self.labels[transition] = label

    def clear_deadline(self, transition: NetPath) -> None:
        """Clear runtime deadline override for a transition, if present."""
        self.deadlines.pop(transition, None)
        self.labels.pop(transition, None)

    def set_delay(self, transition: NetPath, delay: timedelta, *, label: str | None = None) -> None:
        """Set a runtime delay override for a transition."""
        self.delays[transition] = delay
        if label is not None:
            self.labels[transition] = label

    def clear_delay(self, transition: NetPath) -> None:
        """Clear runtime delay override for a transition, if present."""
        self.delays.pop(transition, None)
        self.labels.pop(transition, None)

    def is_timed(self, transition: NetPath) -> bool:
        """True if transition has schema delay, runtime delay, or runtime deadline."""
        tdef = self.flat.transitions.get(transition)
        return (
            (tdef is not None and tdef.delay is not None)
            or (transition in self.delays)
            or (transition in self.deadlines)
        )

    def effective_delay(self, transition: NetPath, now: datetime) -> timedelta | None:
        """
        Resolve effective timing delay for a transition at runtime.

        Timed semantics contract:

        - Runtime deadline override (``set_deadline``) takes precedence over
          runtime delay override (``set_delay``), which takes precedence over
          static schema delay (``TransitionDef.delay``).
        - Deadlines are absolute not-before times, resolved as
          ``max(deadline - now, 0)``.
        - Runtime and static delays are recurring per enablement epoch; when a
          transition is disabled and later enabled again, ``TimerManager``
          starts a fresh delay interval.
        - ``None`` means transition is not timed.

        Note:
            Runtime resolves delay values. Timer execution/cancellation is
            coordinated by :class:`petrus.timers.TimerManager`.
        """
        if (deadline := self.deadlines.get(transition)) is not None:
            return max(deadline - now, timedelta(0))
        if (delay := self.delays.get(transition)) is not None:
            return delay
        tdef = self.flat.transitions.get(transition)
        if tdef is None:
            return None
        return tdef.delay

    def enabled_timed(self, now: datetime) -> dict[NetPath, timedelta]:
        """
        Return currently enabled timed transitions with resolved delays.

        Contract:

        - Includes only transitions that are enabled *now*.
        - Delay source priority is deadline override, then runtime delay
          override, then static delay.
        - Past deadlines are clamped to zero delay.
        """
        return {t: delay for t in self.enabled_transitions() if (delay := self.effective_delay(t, now)) is not None}

    def is_enabled(self, transition: NetPath) -> bool:
        """
        Check if a transition can fire given the current marking.

        A transition is enabled when:

        - Every normal/read input arc has enough tokens in its source place.
        - Every inhibitor input arc has FEWER tokens than its weight.
        - The guard (if any) returns True with typed kwargs from peeked tokens.
        """
        tdef = self.flat.transitions.get(transition)
        if tdef is None:
            return False

        if not self.input_arcs.all_satisfied(transition, self.marking):
            return False

        if tdef.guard:
            peeked = self.input_arcs.peek_tokens(transition, self.marking)
            try:
                guard_fn, kwargs = self.guards.resolve(str(transition), peeked)
                if not guard_fn(**kwargs):
                    return False
            except TypeError:
                return False  # guard args not satisfiable from tokens
        return True

    def enabled_transitions(self) -> list[NetPath]:
        """Enabled non-environment transitions (those with input arcs)."""
        return [path for path in self.flat.transitions if not self.is_environment(path) and self.is_enabled(path)]

    def enabled_immediate(self) -> list[NetPath]:
        """Enabled transitions with no handler binding."""
        return [path for path in self.enabled_transitions() if self.is_immediate(path)]

    def fire_immediate(self) -> None:
        """Fire all enabled immediate transitions until none remain."""
        while immediate := self.enabled_immediate():
            first, *_ = immediate
            self.fire(first)

    def begin_fire(self, transition: NetPath) -> tuple[NetPath, list[Token]]:
        """
        Phase 1 of split firing: verify enabled and consume input tokens.

        Returns:
            ``(transition, consumed)`` -- pass both to ``complete_fire``.

        Raises:
            ValueError: If the transition is not currently enabled.
        """
        if not self.is_enabled(transition):
            raise ValueError(f"Transition '{transition}' is not enabled")

        consumed = self.input_arcs.consume(transition, self.marking)
        return transition, consumed

    def complete_fire(self, transition: NetPath, token=None, consumed=()) -> None:
        """
        Phase 2 of split firing: deposit output token and record state.

        Args:
            transition: The transition NetPath.
            token: Optional domain object, merged with consumed tokens. If None,
                consumed tokens are propagated through (non-handler passthrough).
            consumed: Consumed tokens from ``begin_fire`` (used for auto-merge).
        """
        consumed_dump = Token.merge(*consumed).dump() if consumed else {}

        if token is not None:
            output = Token.merge(*consumed, Token(token))
        elif consumed:
            output = Token.merge(*consumed)
        else:
            output = Token()

        self.output_arcs.deposit(transition, self.marking, output)
        self.clear_deadline(transition)

        self.state.record(
            fired=transition,
            marking=self.marking.token_counts(),
            enabled=self.enabled_transitions(),
            consumed=consumed_dump,
            produced=output.dump(),
            ts=self.now(),
        )

    def fire(self, transition: NetPath, token=None) -> None:
        """
        Fire a transition atomically: consume, deposit, record.

        Raises:
            ValueError: If the transition is not currently enabled.
        """
        path, consumed = self.begin_fire(transition)
        self.complete_fire(path, token=token, consumed=consumed)

    def try_fire(self, transition: NetPath, token=None) -> bool:
        """Fire if enabled, return True. Otherwise return False."""
        if not self.is_enabled(transition):
            return False
        self.fire(transition, token=token)
        return True

    def run_until_blocked(self) -> list[NetPath]:
        """
        Auto-fire transitions as long as exactly one is enabled.

        Stops when zero are enabled (deadlock/completion) or when multiple
        are enabled (choice required).

        Returns:
            List of transition paths that were fired, in order.
        """
        fired = []
        while True:
            enabled = self.enabled_transitions()
            if len(enabled) != 1:
                break
            self.fire(enabled[0])
            fired.append(enabled[0])
        return fired

    def sink_places(self) -> set[NetPath]:
        """Sink places: no outgoing arcs, tokens can never leave."""
        has_outgoing = {place_path for arcs in self.input_arcs.values() for place_path, _ in arcs}
        return set(self.flat.places) - has_outgoing

    def is_awaiting(self) -> bool:
        """True if any awaiting place holds at least one token."""
        return any(
            self.marking.get(p) for p, place_def in self.flat.places.items() if place_def.interface == "awaiting"
        )

    def is_terminated(self) -> bool:
        """True if any sink place holds a token, no awaiting place holds a token, and no transitions are fireable."""
        return (
            any(self.marking.get(p) for p in self.sink_places())
            and not self.is_awaiting()
            and not self.enabled_transitions()
        )

    def terminated_place(self) -> NetPath | None:
        """Return the first sink place that holds a token, or None."""
        for p in self.sink_places():
            if self.marking.get(p):
                return p
        return None

    def next_fireable(self) -> NetPath | None:
        """
        Return the next enabled, non-timed transition, prioritizing immediates over handlers.

        Immediates are free routing decisions (guards, merges). Handlers schedule
        activities (server round-trip). Resolving all routing before committing to
        an activity ensures the marking is stable. Timed transitions are excluded —
        they fire only when their timer matures via TimerManager, and only if they
        are still enabled when matured transitions are popped.

        Returns None when nothing is fireable.
        """
        for t in self.enabled_transitions():
            if self.is_immediate(t) and not self.is_timed(t):
                return t
        for t in self.enabled_transitions():
            if self.is_handler(t) and not self.is_timed(t):
                return t
        return None

    def begin_handler_fire(self, transition: NetPath) -> HandlerFiring:
        """
        Begin firing a handler transition. Returns a ``HandlerFiring`` handle.

        The caller can inspect/modify ``firing.kwargs`` before awaiting, and
        inspect/modify the result token before calling ``firing.complete(token)``.

        Raises:
            ValueError: If the transition is not enabled or not a handler.
        """
        if not self.is_handler(transition):
            raise ValueError(f"Transition '{transition}' is not a handler transition")
        path, consumed = self.begin_fire(transition)
        handler_fn, kwargs = self.handlers.resolve(str(transition), consumed)
        return HandlerFiring(self, path, handler_fn, kwargs, consumed)

    def begin_handler(self):
        """
        Find next enabled handler transition, consume inputs, extract kwargs.

        Returns (path, handler_fn, kwargs, consumed) or None.
        """
        for t in self.enabled_transitions():
            if not self.is_handler(t):
                continue
            path, consumed = self.begin_fire(t)
            handler_fn, kwargs = self.handlers.resolve(str(t), consumed)
            return path, handler_fn, kwargs, consumed
        return None

    def get_state(self) -> NetState:
        """Return the full state history object."""
        return self.state

    @classmethod
    def from_schema(
        cls,
        schema: FlatSchema,
        guards: dict[str, Any] | None = None,
        handlers: dict[str, Any] | None = None,
        now: Callable[[], datetime] = datetime.now,
    ) -> PetriNetRuntime:
        """Build a runtime from a :class:`~schema.FlatSchema`."""
        return cls(schema, guards=guards, handlers=handlers, now=now)
