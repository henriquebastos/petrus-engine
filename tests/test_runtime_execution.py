"""
Tests for the Petri net runtime engine: firing semantics, guard/handler behavior,
token flow, and execution patterns.

Tests verify observable behavior (marking changes, enabled transitions, token payloads)
rather than internal data structures.
"""

from __future__ import annotations

# Python imports
from dataclasses import dataclass

# Pip imports
import pytest

# Internal imports
from petrus.dsl import Net
from petrus.engine import PetriNetRuntime
from petrus.schema import FlatArc, FlatNet, FlatSchema
from petrus.tokens import Token
from petrus.types import NetPath


# Module-level types for guards
@dataclass(frozen=True)
class Decision:
    value: str


def _is_approved(d: Decision) -> bool:
    return isinstance(d, Decision) and d.value == "approve"


def _is_rejected(d: Decision) -> bool:
    return isinstance(d, Decision) and d.value == "reject"


def _build_sequence_net():
    """Helper: p.start(initial=1) > t.step > p.end"""
    net = Net("seq")
    p, t = net.p, net.t
    p.start(initial=1) > t.step > p.end
    return net


def _build_branch_net():
    """
    Helper: p.pending(initial=1) branches into approve/reject based on guards.

        pending -> [approve] -> approved
               -> [reject]  -> rejected
    """
    net = Net("branch")
    p, t = net.p, net.t
    p.pending(initial=1) > t.approve(guard="is_approved") > p.approved
    p.pending > t.reject(guard="is_rejected") > p.rejected
    return net


def _build_awaiting_net() -> FlatSchema:
    """Net: start(1) -> begin -> waiting(awaiting) -> proceed -> done(output)."""
    return FlatNet(
        net="test",
        places={
            "start": {"initial": 1},
            "waiting": {"interface": "awaiting"},
            "done": {"interface": "output"},
        },
        transitions={"begin": {}, "proceed": {}},
        arcs=[
            FlatArc(source="start", target="begin"),
            FlatArc(source="begin", target="waiting"),
            FlatArc(source="waiting", target="proceed"),
            FlatArc(source="proceed", target="done"),
        ],
    ).to_schema()


class TestBasicFiring:
    """Firing a transition consumes input tokens and produces output tokens."""

    def test_fire_moves_token_from_input_to_output(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        rt.fire(abs(net.t.step))

        assert len(rt.marking.get(abs(net.p.start))) == 0
        assert len(rt.marking.get(abs(net.p.end))) == 1

    def test_fire_disabled_transition_raises(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        rt.fire(abs(net.t.step))

        with pytest.raises(ValueError, match="not enabled"):
            rt.fire(abs(net.t.step))

    def test_enabled_transitions_reflects_marking(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        assert rt.enabled_transitions() == [abs(net.t.step)]

        rt.fire(abs(net.t.step))

        assert rt.enabled_transitions() == []


class TestSplitFiring:
    """begin_fire + complete_fire split token consumption from production."""

    def test_begin_fire_consumes_input_tokens(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        rt.begin_fire(abs(net.t.step))

        assert len(rt.marking.get(abs(net.p.start))) == 0
        assert len(rt.marking.get(abs(net.p.end))) == 0

    def test_complete_fire_produces_output_tokens(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        path, consumed = rt.begin_fire(abs(net.t.step))
        rt.complete_fire(path, consumed=consumed)

        assert len(rt.marking.get(abs(net.p.start))) == 0
        assert len(rt.marking.get(abs(net.p.end))) == 1

    def test_split_fire_equals_atomic_fire(self):
        """begin_fire + complete_fire produces the same marking as fire."""
        net = _build_sequence_net()

        rt_atomic = PetriNetRuntime.from_schema(net.build())
        rt_atomic.fire(abs(net.t.step))

        rt_split = PetriNetRuntime.from_schema(net.build())
        path, consumed = rt_split.begin_fire(abs(net.t.step))
        rt_split.complete_fire(path, consumed=consumed)

        assert rt_split.marking.token_counts() == rt_atomic.marking.token_counts()

    def test_begin_fire_raises_when_not_enabled(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        rt.fire(abs(net.t.step))

        with pytest.raises(ValueError, match="not enabled"):
            rt.begin_fire(abs(net.t.step))

    def test_complete_fire_with_token(self):
        net = Net("handler_split")
        p, t = net.p, net.t
        p.start(initial=1) > t.process(handler="do_it") > p.done

        handlers = {"do_it": lambda: None}
        rt = PetriNetRuntime.from_schema(net.build(), handlers=handlers)

        path, consumed = rt.begin_fire(abs(net.t.process))
        rt.complete_fire(path, token="result_payload", consumed=consumed)

        queue = rt.marking[abs(net.p.done)]
        assert queue[0].get(str) == "result_payload"

    def test_complete_fire_records_state(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        states_before = len(rt.state.states)
        path, consumed = rt.begin_fire(abs(net.t.step))
        states_mid = len(rt.state.states)
        rt.complete_fire(path, consumed=consumed)
        states_after = len(rt.state.states)

        assert states_mid == states_before  # begin_fire doesn't record
        assert states_after == states_before + 1  # complete_fire records


class TestGuardBehavior:
    """Guards control whether a transition can fire based on token payloads."""

    def test_guard_blocks_transition_when_false(self):
        net = _build_branch_net()
        guards = {"is_approved": _is_approved, "is_rejected": _is_rejected}
        rt = PetriNetRuntime.from_schema(net.build(), guards=guards)

        # Black token in pending — guard receives no kwargs, returns False
        assert rt.enabled_transitions() == []

    def test_guard_enables_matching_transition(self):
        net = _build_branch_net()
        guards = {"is_approved": _is_approved, "is_rejected": _is_rejected}
        rt = PetriNetRuntime.from_schema(net.build(), guards=guards)

        # Inject typed token
        rt.marking[abs(net.p.pending)] = (Token(Decision("approve")),)

        assert rt.enabled_transitions() == [abs(net.t.approve)]

    def test_only_guarded_branch_fires(self):
        net = _build_branch_net()
        guards = {"is_approved": _is_approved, "is_rejected": _is_rejected}
        rt = PetriNetRuntime.from_schema(net.build(), guards=guards)

        # Inject typed token for reject
        rt.marking[abs(net.p.pending)] = (Token(Decision("reject")),)

        rt.fire(abs(net.t.reject))

        assert len(rt.marking.get(abs(net.p.rejected))) == 1
        assert len(rt.marking.get(abs(net.p.approved))) == 0
        assert len(rt.marking.get(abs(net.p.pending))) == 0


class TestHandlerBehavior:
    """Handler transitions produce tokens when fired."""

    def test_fire_with_produced_token(self):
        net = Net("handler_test")
        p, t = net.p, net.t
        p.start(initial=1) > t.process(handler="do_process") > p.done

        handlers = {"do_process": lambda: None}
        rt = PetriNetRuntime.from_schema(net.build(), handlers=handlers)

        rt.fire(abs(net.t.process), token=Decision("result"))

        queue = rt.marking[abs(net.p.done)]
        assert queue[0].get(Decision).value == "result"

    def test_missing_handler_raises_on_construction(self):
        net = Net("missing")
        p, t = net.p, net.t
        p.start(initial=1) > t.step(handler="nonexistent") > p.done

        with pytest.raises(ValueError, match="handler.*nonexistent.*no binding resolves"):
            PetriNetRuntime.from_schema(net.build())

    def test_missing_guard_raises_on_construction(self):
        net = Net("missing_guard")
        p, t = net.p, net.t
        p.start(initial=1) > t.step(guard="nonexistent") > p.done

        with pytest.raises(ValueError, match="guard.*nonexistent.*no binding resolves"):
            PetriNetRuntime.from_schema(net.build())


class TestForkAndMergeExecution:
    """Fork produces tokens in parallel places; merge waits for all."""

    def test_fork_produces_tokens_in_all_output_places(self):
        net = Net("fork")
        p, t = net.p, net.t
        p.start(initial=1) >> t.split >> (p.left, p.right)

        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.split))

        assert len(rt.marking.get(abs(net.p.left))) == 1
        assert len(rt.marking.get(abs(net.p.right))) == 1
        assert len(rt.marking.get(abs(net.p.start))) == 0

    def test_merge_requires_all_input_tokens(self):
        net = Net("merge")
        p, t = net.p, net.t
        p.done_a.merge(p.done_b) > t.sync > p.complete

        rt = PetriNetRuntime.from_schema(net.build())

        # Only one token -> sync not enabled
        rt.marking[abs(net.p.done_a)] = (Token(),)
        assert abs(net.t.sync) not in rt.enabled_transitions()

        # Both tokens -> sync enabled
        rt.marking[abs(net.p.done_b)] = (Token(),)
        assert abs(net.t.sync) in rt.enabled_transitions()

    def test_merge_consumes_all_input_tokens(self):
        net = Net("merge_consume")
        p, t = net.p, net.t
        p.done_a.merge(p.done_b) > t.sync > p.complete

        rt = PetriNetRuntime.from_schema(net.build())
        rt.marking[abs(net.p.done_a)] = (Token(),)
        rt.marking[abs(net.p.done_b)] = (Token(),)

        rt.fire(abs(net.t.sync))

        assert len(rt.marking.get(abs(net.p.done_a))) == 0
        assert len(rt.marking.get(abs(net.p.done_b))) == 0
        assert len(rt.marking.get(abs(net.p.complete))) == 1

    def test_fork_then_merge_full_cycle(self):
        """Fork into parallel branches, work, merge back."""
        net = Net("fork_merge")
        p, t = net.p, net.t

        p.start(initial=1) >> t.split >> (p.left, p.right)
        p.left > t.work_left > p.done_left
        p.right > t.work_right > p.done_right
        p.done_left.merge(p.done_right) > t.join > p.complete

        rt = PetriNetRuntime.from_schema(net.build())

        rt.fire(abs(net.t.split))
        assert len(rt.marking.get(abs(net.p.left))) == 1
        assert len(rt.marking.get(abs(net.p.right))) == 1

        rt.fire(abs(net.t.work_left))
        rt.fire(abs(net.t.work_right))
        assert len(rt.marking.get(abs(net.p.done_left))) == 1
        assert len(rt.marking.get(abs(net.p.done_right))) == 1

        rt.fire(abs(net.t.join))
        assert len(rt.marking.get(abs(net.p.complete))) == 1
        assert rt.enabled_transitions() == []


class TestInhibitorArcExecution:
    """Inhibitor arcs block transitions when a place has tokens."""

    def test_inhibitor_blocks_when_place_has_tokens(self):
        net = Net("inhibit")
        p, t = net.p, net.t
        p.idle(initial=1) > t.start > p.busy
        net.inhibit(p.busy, t.start)

        rt = PetriNetRuntime.from_schema(net.build())

        # First fire succeeds
        rt.fire(abs(net.t.start))
        assert len(rt.marking.get(abs(net.p.busy))) == 1

        # Now busy has a token, inhibitor blocks start
        rt.marking[abs(net.p.idle)] = (Token(),)  # refill
        assert abs(net.t.start) not in rt.enabled_transitions()

    def test_inhibitor_allows_when_place_empty(self):
        net = Net("inhibit_allow")
        p, t = net.p, net.t
        p.idle(initial=1) > t.start > p.busy
        net.inhibit(p.busy, t.start)

        rt = PetriNetRuntime.from_schema(net.build())

        # busy is empty -> start is enabled
        assert abs(net.t.start) in rt.enabled_transitions()


class TestReadArcExecution:
    """Read arcs check tokens without consuming them."""

    def test_read_arc_requires_tokens_but_keeps_them(self):
        """A read arc checks for tokens without consuming."""
        net = Net("read_clean")
        p, t = net.p, net.t

        # process needs: trigger (consumed) + config (read-only)
        p.trigger(initial=1) > t.process > p.done
        net.read(p.config, t.process)

        rt = PetriNetRuntime.from_schema(net.build())

        # No config token -> can't fire
        assert abs(net.t.process) not in rt.enabled_transitions()

        # Add config token
        rt.marking[abs(net.p.config)] = (Token(),)
        assert abs(net.t.process) in rt.enabled_transitions()

        rt.fire(abs(net.t.process))

        # config token preserved (read arc), trigger consumed
        assert len(rt.marking.get(abs(net.p.config))) == 1
        assert len(rt.marking.get(abs(net.p.trigger))) == 0
        assert len(rt.marking.get(abs(net.p.done))) == 1


class TestRunUntilBlocked:
    """run_until_blocked fires deterministic sequences automatically."""

    def test_runs_single_path_to_completion(self):
        net = Net("auto")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b > t.y > p.c

        rt = PetriNetRuntime.from_schema(net.build())
        fired = rt.run_until_blocked()

        assert fired == [abs(net.t.x), abs(net.t.y)]
        assert len(rt.marking.get(abs(net.p.c))) == 1

    def test_stops_at_branch_point(self):
        net = _build_branch_net()
        guards = {
            "is_approved": lambda: True,
            "is_rejected": lambda: True,
        }
        rt = PetriNetRuntime.from_schema(net.build(), guards=guards)

        fired = rt.run_until_blocked()

        # Both transitions enabled -> stops (choice required)
        assert fired == []
        assert len(rt.marking.get(abs(net.p.pending))) == 1

    def test_stops_when_no_transitions_enabled(self):
        net = Net("dead")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b

        rt = PetriNetRuntime.from_schema(net.build())
        fired = rt.run_until_blocked()

        assert fired == [abs(net.t.x)]
        assert rt.enabled_transitions() == []


class TestValidateBindings:
    def test_valid_bindings_returns_empty(self):
        net = _build_branch_net()
        flat = net.build()
        guards = {"is_approved": lambda: True, "is_rejected": lambda: True}
        errors = PetriNetRuntime.validate_bindings(flat, guards=guards)
        assert errors == []

    def test_missing_guard_returns_error(self):
        net = _build_branch_net()
        flat = net.build()
        errors = PetriNetRuntime.validate_bindings(flat, guards={})
        assert any("is_approved" in e for e in errors)

    def test_missing_handler_returns_error(self):
        net = Net("h")
        net.p.start(initial=1) > net.t.step(handler="do_it") > net.p.end
        flat = net.build()
        errors = PetriNetRuntime.validate_bindings(flat, handlers={})
        assert any("do_it" in e for e in errors)

    def test_callable_at_design_time_without_runtime(self):
        net = _build_sequence_net()
        flat = net.build()
        errors = PetriNetRuntime.validate_bindings(flat)
        assert errors == []  # sequence net has no guards/handlers


class TestTryFire:
    def test_returns_true_when_enabled(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())
        assert rt.try_fire(abs(net.t.step)) is True
        assert len(rt.marking.get(abs(net.p.end))) == 1

    def test_returns_false_when_disabled(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.step))  # consume the token
        assert rt.try_fire(abs(net.t.step)) is False  # no token left

    def test_passes_token(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())
        rt.try_fire(abs(net.t.step), token="payload")
        queue = rt.marking[abs(net.p.end)]
        assert queue[0].get(str) == "payload"


class TestNextFireable:
    """next_fireable prioritizes immediates over handler transitions."""

    def test_returns_enabled_immediate(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        result = rt.next_fireable()

        assert result == abs(net.t.step)

    def test_returns_none_when_nothing_enabled(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.step))

        result = rt.next_fireable()

        assert result is None

    def test_prioritizes_immediate_over_handler(self):
        """When both an immediate and a handler are enabled, immediate wins."""
        net = Net("priority")
        p, t = net.p, net.t
        p.a(initial=1) > t.immediate > p.done_imm
        p.b(initial=1) > t.activity(handler="do_it") > p.done_act

        handlers = {"do_it": lambda: None}
        rt = PetriNetRuntime.from_schema(net.build(), handlers=handlers)

        result = rt.next_fireable()

        assert result == abs(net.t.immediate)

    def test_returns_handler_when_no_immediates(self):
        net = Net("handler_only")
        p, t = net.p, net.t
        p.start(initial=1) > t.process(handler="do_it") > p.done

        handlers = {"do_it": lambda: None}
        rt = PetriNetRuntime.from_schema(net.build(), handlers=handlers)

        result = rt.next_fireable()

        assert result == abs(net.t.process)

    def test_returns_one_not_all(self):
        """Multiple enabled immediates -> returns exactly one."""
        net = Net("multi")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.done_x
        p.b(initial=1) > t.y > p.done_y

        rt = PetriNetRuntime.from_schema(net.build())

        result = rt.next_fireable()

        assert result in (abs(net.t.x), abs(net.t.y))


class TestTerminalPlaces:
    def test_sequence_net_end_is_terminal(self):
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())
        terminals = rt.sink_places()
        assert abs(net.p.end) in terminals
        assert abs(net.p.start) not in terminals

    def test_branch_net_both_outcomes_terminal(self):
        net = _build_branch_net()
        guards = {"is_approved": lambda: True, "is_rejected": lambda: True}
        rt = PetriNetRuntime.from_schema(net.build(), guards=guards)
        terminals = rt.sink_places()
        assert abs(net.p.approved) in terminals
        assert abs(net.p.rejected) in terminals
        assert abs(net.p.pending) not in terminals

    def test_loop_net_has_no_terminal(self):
        net = Net("loop")
        net.p.a(initial=1) > net.t.go > net.p.b
        net.p.b > net.t.back > net.p.a
        rt = PetriNetRuntime.from_schema(net.build())
        assert rt.sink_places() == set()


class TestIsTerminated:
    def test_not_terminated_when_transitions_still_enabled(self):
        # given: net with tokens and an enabled transition
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        # then: not terminated — there is still work to do
        assert rt.enabled_transitions()
        assert not rt.is_terminated()

    def test_terminated_when_no_enabled_transitions(self):
        # given: sequence net fired to completion — no transitions left
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.step))

        # then: terminated
        assert not rt.enabled_transitions()
        assert rt.is_terminated()

    def test_not_terminated_when_token_in_awaiting_place(self):
        # given: token has entered the waiting place
        rt = PetriNetRuntime.from_schema(_build_awaiting_net())
        rt.fire(NetPath("test", "begin"))

        # then: not terminated — still awaiting
        assert not rt.is_terminated()
        assert rt.is_awaiting()

    def test_terminated_after_awaiting_place_drained(self):
        # given: net has progressed past the waiting place to the sink
        rt = PetriNetRuntime.from_schema(_build_awaiting_net())
        rt.fire(NetPath("test", "begin"))
        rt.fire(NetPath("test", "proceed"))

        # then: terminated — awaiting place is empty
        assert rt.is_terminated()
        assert not rt.is_awaiting()

    def test_is_awaiting_false_with_no_awaiting_places(self):
        # given: net with no awaiting-interface places
        net = _build_sequence_net()
        rt = PetriNetRuntime.from_schema(net.build())

        # then: is_awaiting is always False
        assert not rt.is_awaiting()


class TestCompleteWorkflowScenario:
    """End-to-end scenarios combining multiple patterns."""

    def test_approval_workflow_approve_path(self):
        net = Net("approval")
        p, t = net.p, net.t

        p.pending(initial=1) > t.validate > p.validated
        p.validated > t.approve(guard="is_approved") > p.approved
        p.validated > t.reject(guard="is_rejected") > p.rejected

        rt = PetriNetRuntime.from_schema(net.build(), guards={"is_approved": _is_approved, "is_rejected": _is_rejected})

        # Step 1: validate (auto-propagates black token)
        rt.fire(abs(net.t.validate))
        assert len(rt.marking.get(abs(net.p.validated))) == 1

        # Step 2: inject decision token and approve
        rt.marking[abs(net.p.validated)] = (Token(Decision("approve")),)
        assert rt.enabled_transitions() == [abs(net.t.approve)]

        rt.fire(abs(net.t.approve))
        assert len(rt.marking.get(abs(net.p.approved))) == 1
        assert rt.enabled_transitions() == []

    def test_approval_workflow_reject_path(self):
        net = Net("approval")
        p, t = net.p, net.t

        p.pending(initial=1) > t.validate > p.validated
        p.validated > t.approve(guard="is_approved") > p.approved
        p.validated > t.reject(guard="is_rejected") > p.rejected

        rt = PetriNetRuntime.from_schema(net.build(), guards={"is_approved": _is_approved, "is_rejected": _is_rejected})

        rt.fire(abs(net.t.validate))
        rt.marking[abs(net.p.validated)] = (Token(Decision("reject")),)
        rt.fire(abs(net.t.reject))

        assert len(rt.marking.get(abs(net.p.rejected))) == 1

    def test_order_fulfillment_workflow(self):
        """Full order workflow: validate -> fork -> merge -> ship -> deliver."""
        net = Net("order")
        p, t = net.p, net.t

        p.new(initial=1) > t.validate > p.validated
        p.validated >> t.dispatch >> (p.prepare, p.notify)
        p.prepare > t.pack > p.packed
        p.notify > t.send_email > p.notified
        p.packed.merge(p.notified) > t.ready > p.awaiting_shipment
        p.awaiting_shipment > t.ship > p.shipped
        p.shipped > t.deliver > p.delivered

        rt = PetriNetRuntime.from_schema(net.build())

        # validate -> dispatch
        rt.fire(abs(net.t.validate))
        rt.fire(abs(net.t.dispatch))

        # Parallel work
        assert len(rt.marking.get(abs(net.p.prepare))) == 1
        assert len(rt.marking.get(abs(net.p.notify))) == 1

        rt.fire(abs(net.t.pack))
        rt.fire(abs(net.t.send_email))

        # Merge
        rt.fire(abs(net.t.ready))
        assert len(rt.marking.get(abs(net.p.awaiting_shipment))) == 1

        # Ship and deliver
        rt.fire(abs(net.t.ship))
        rt.fire(abs(net.t.deliver))

        assert len(rt.marking.get(abs(net.p.delivered))) == 1
