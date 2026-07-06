"""
Tests for state tracking and time travel: undo, redo, goto, state history,
and branching from past states.

Note: restore_state() functionality has been deferred. Tests for it are skipped.
"""

# Pip imports
import pytest

# Internal imports
from petrus.dsl import Net
from petrus.engine import PetriNetRuntime
from petrus.schema import NetState
from petrus.types import NetPath


class TestStateRecording:
    """Each firing records a state entry with marking, context, and enabled transitions."""

    def test_initial_state_recorded_on_construction(self):
        net = Net("rec")
        p, t = net.p, net.t
        p.start(initial=1) > t.go > p.end

        rt = PetriNetRuntime.from_schema(net.build())

        assert len(rt.state.states) == 1
        assert rt.state.states[0].fired is None
        assert rt.state.states[0].marking == {NetPath("rec", "start"): 1}

    def test_fire_records_new_state(self):
        net = Net("rec")
        p, t = net.p, net.t
        p.start(initial=1) > t.go > p.end

        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.go))

        assert len(rt.state.states) == 2
        assert rt.state.states[1].fired == NetPath("rec", "go")
        assert rt.state.states[1].marking == {NetPath("rec", "end"): 1}

    def test_enabled_transitions_recorded_in_state(self):
        net = Net("rec")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b > t.y > p.c

        rt = PetriNetRuntime.from_schema(net.build())

        assert rt.state.states[0].enabled == [NetPath("rec", "x")]

        rt.fire(abs(net.t.x))
        assert rt.state.states[1].enabled == [NetPath("rec", "y")]

    def test_context_snapshot_in_state(self):
        net = Net("ctx")
        p, t = net.p, net.t
        p.start(initial=1) > t.step(handler="add_data") > p.done

        handlers = {"add_data": lambda: None}
        rt = PetriNetRuntime.from_schema(net.build(), handlers=handlers)

        assert rt.state.states[0].context == {}

        rt.fire(abs(net.t.step))
        # Context is always empty in colored token model
        assert rt.state.states[1].context == {}


class TestUndo:
    """Undo moves to the previous state entry."""

    def test_undo_moves_to_previous_state(self):
        net = Net("undo")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b > t.y > p.c

        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.x))
        rt.fire(abs(net.t.y))

        assert rt.state.current == 2
        assert rt.state.undo() is True
        assert rt.state.current == 1
        assert rt.state.marking == {NetPath("undo", "b"): 1}

    def test_undo_at_initial_returns_false(self):
        net = Net("undo")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b

        rt = PetriNetRuntime.from_schema(net.build())

        assert rt.state.undo() is False
        assert rt.state.current == 0

    def test_can_undo_reflects_position(self):
        net = Net("undo")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b

        rt = PetriNetRuntime.from_schema(net.build())

        assert rt.state.can_undo() is False

        rt.fire(abs(net.t.x))
        assert rt.state.can_undo() is True


class TestRedo:
    """Redo moves forward through previously recorded states."""

    def test_redo_after_undo(self):
        net = Net("redo")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b > t.y > p.c

        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.x))
        rt.fire(abs(net.t.y))
        rt.state.undo()

        assert rt.state.redo() is True
        assert rt.state.current == 2
        assert rt.state.marking == {NetPath("redo", "c"): 1}

    def test_redo_at_head_returns_false(self):
        net = Net("redo")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b

        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.x))

        assert rt.state.redo() is False

    def test_can_redo_reflects_position(self):
        net = Net("redo")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b

        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.x))

        assert rt.state.can_redo() is False

        rt.state.undo()
        assert rt.state.can_redo() is True


class TestGoto:
    """Goto jumps to an arbitrary state index."""

    def test_goto_valid_index(self):
        net = Net("goto")
        p, t = net.p, net.t
        p.a(initial=1) > t.x > p.b > t.y > p.c

        rt = PetriNetRuntime.from_schema(net.build())
        rt.fire(abs(net.t.x))
        rt.fire(abs(net.t.y))

        rt.state.goto(0)
        assert rt.state.marking == {NetPath("goto", "a"): 1}

        rt.state.goto(2)
        assert rt.state.marking == {NetPath("goto", "c"): 1}

    def test_goto_out_of_range_raises(self):
        state = NetState(net="test")
        state.record(
            fired=None,
            marking={NetPath("test", "a"): 1},
            context={},
        )

        with pytest.raises(IndexError):
            state.goto(5)

        with pytest.raises(IndexError):
            state.goto(-1)


class TestBranchFromPast:
    """Firing from a past state truncates future states (branching)."""

    @pytest.mark.skip(reason="restore_state() functionality deferred")
    def test_fire_from_past_truncates_future(self):
        pass


class TestRestoreState:
    """restore_state restores marking and context for re-execution."""

    @pytest.mark.skip(reason="restore_state() functionality deferred")
    def test_restore_marking_from_past(self):
        pass

    @pytest.mark.skip(reason="restore_state() functionality deferred")
    def test_restore_context_from_past(self):
        pass

    @pytest.mark.skip(reason="restore_state() functionality deferred")
    def test_restore_enables_refiring_from_past(self):
        pass


class TestNetStateModel:
    """Direct tests on the NetState model for edge cases."""

    def test_empty_state_has_empty_marking_and_context(self):
        state = NetState(net="test")
        assert state.marking == {}
        assert state.context == {}

    def test_record_stores_sparse_marking(self):
        state = NetState(net="test")
        state.record(
            fired=None,
            marking={
                NetPath("test", "a"): 1,
                NetPath("test", "b"): 0,
                NetPath("test", "c"): 3,
            },
            context={},
        )

        # Zero-token places omitted
        assert state.marking == {
            NetPath("test", "a"): 1,
            NetPath("test", "c"): 3,
        }
        assert NetPath("test", "b") not in state.marking

    def test_record_advances_current(self):
        state = NetState(net="test")

        state.record(
            fired=None,
            marking={NetPath("test", "a"): 1},
            context={},
        )
        assert state.current == 0

        state.record(
            fired=NetPath("test", "t1"),
            marking={NetPath("test", "b"): 1},
            context={},
        )
        assert state.current == 1

    def test_record_from_past_truncates(self):
        state = NetState(net="test")
        state.record(
            fired=None,
            marking={NetPath("test", "a"): 1},
            context={},
        )
        state.record(
            fired=NetPath("test", "t1"),
            marking={NetPath("test", "b"): 1},
            context={},
        )
        state.record(
            fired=NetPath("test", "t2"),
            marking={NetPath("test", "c"): 1},
            context={},
        )

        # Go back to state 1 and record new
        state.goto(1)
        state.record(
            fired=NetPath("test", "t3"),
            marking={NetPath("test", "d"): 1},
            context={},
        )

        assert len(state.states) == 3  # [initial, t1, t3] - t2 truncated
        assert state.states[2].fired == NetPath("test", "t3")
