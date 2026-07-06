from __future__ import annotations

# Python imports
from datetime import datetime, timedelta

# Internal imports
from petrus.dsl import Net
from petrus.engine import PetriNetRuntime


def _build_runtime_with_timed_transition() -> tuple[PetriNetRuntime, Net]:
    net = Net("timed")
    p, t = net.p, net.t
    p.start(initial=1) > t.wait > p.done
    p.start > t.fast > p.fast_done

    rt = PetriNetRuntime.from_schema(net.build())
    rt.flat.transitions[abs(net.t.wait)].delay = timedelta(minutes=30)
    return rt, net


class TestTimedTransitions:
    def test_is_timed_with_static_delay(self) -> None:
        rt, net = _build_runtime_with_timed_transition()
        assert rt.is_timed(abs(net.t.wait)) is True
        assert rt.is_timed(abs(net.t.fast)) is False

    def test_is_timed_with_runtime_deadline(self) -> None:
        rt, net = _build_runtime_with_timed_transition()
        rt.set_deadline(abs(net.t.fast), datetime(2026, 1, 1, 12, 0, 0))
        assert rt.is_timed(abs(net.t.fast)) is True

    def test_is_timed_with_runtime_delay_override(self) -> None:
        rt, net = _build_runtime_with_timed_transition()
        rt.set_delay(abs(net.t.fast), timedelta(seconds=45))
        assert rt.is_timed(abs(net.t.fast)) is True

    def test_enabled_timed_prefers_deadline_and_clamps_past(self) -> None:
        rt, net = _build_runtime_with_timed_transition()
        now = datetime(2026, 1, 1, 12, 0, 0)

        rt.set_deadline(abs(net.t.wait), now - timedelta(minutes=1))
        delays = rt.enabled_timed(now=now)

        assert delays[abs(net.t.wait)] == timedelta(0)

    def test_effective_delay_prefers_runtime_delay_over_schema_delay(self) -> None:
        rt, net = _build_runtime_with_timed_transition()
        now = datetime(2026, 1, 1, 12, 0, 0)

        rt.set_delay(abs(net.t.wait), timedelta(seconds=10))
        delays = rt.enabled_timed(now=now)

        assert delays[abs(net.t.wait)] == timedelta(seconds=10)

    def test_clear_delay_restores_schema_delay(self) -> None:
        rt, net = _build_runtime_with_timed_transition()
        now = datetime(2026, 1, 1, 12, 0, 0)

        rt.set_delay(abs(net.t.wait), timedelta(seconds=10))
        rt.clear_delay(abs(net.t.wait))
        delays = rt.enabled_timed(now=now)

        assert delays[abs(net.t.wait)] == timedelta(minutes=30)

    def test_next_fireable_skips_timed_transitions(self) -> None:
        rt, net = _build_runtime_with_timed_transition()

        # Both transitions are enabled from start place; timed one should be skipped.
        assert rt.next_fireable() == abs(net.t.fast)

    def test_deadline_is_cleared_when_transition_fires(self) -> None:
        net = Net("deadline_clear")
        p, t = net.p, net.t
        p.start(initial=1) > t.step > p.done

        rt = PetriNetRuntime.from_schema(net.build())
        rt.set_deadline(abs(net.t.step), datetime(2026, 1, 1, 12, 0, 0))
        rt.fire(abs(net.t.step))

        assert abs(net.t.step) not in rt.deadlines
