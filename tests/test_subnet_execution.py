"""
Tests for executing subnet-namespaced nets through the engine.

These tests verify that:
1. Transitions in subnets can be fired
2. Cross-subnet arcs work correctly
3. Token flow works across namespace boundaries
"""

# Internal imports
from petrus.dsl import Net
from petrus.engine import PetriNetRuntime


class TestSubnetExecution:
    """Test firing transitions that are defined in subnets."""

    def test_fire_transition_in_subnet(self):
        root = Net("root")
        sub = root.s.sub

        sub.p.start(initial=1) > sub.t.step > sub.p.end

        rt = PetriNetRuntime.from_schema(root.build())

        rt.fire(abs(sub.t.step))

        assert len(rt.marking.get(abs(sub.p.start))) == 0
        assert len(rt.marking.get(abs(sub.p.end))) == 1

    def test_enabled_transitions_includes_subnet_transitions(self):
        root = Net("root")
        sub = root.s.sub

        root.p.root_start(initial=1) > root.t.root_step > root.p.root_end
        sub.p.sub_start(initial=1) > sub.t.sub_step > sub.p.sub_end

        rt = PetriNetRuntime.from_schema(root.build())

        enabled = rt.enabled_transitions()
        assert abs(root.t.root_step) in enabled
        assert abs(sub.t.sub_step) in enabled

    def test_nested_subnet_execution(self):
        root = Net("root")
        level2 = root.s.level1.s.level2

        level2.p.deep_start(initial=1) > level2.t.deep_step > level2.p.deep_end

        rt = PetriNetRuntime.from_schema(root.build())
        rt.fire(abs(level2.t.deep_step))

        assert len(rt.marking.get(abs(level2.p.deep_end))) == 1


class TestCrossSubnetArcs:
    """Test arcs that connect nodes in different subnet namespaces."""

    def test_arc_from_root_to_subnet(self):
        root = Net("root")
        sub = root.s.sub

        root.p.start(initial=1) > root.t.enter > sub.p.inside

        rt = PetriNetRuntime.from_schema(root.build())
        rt.fire(abs(root.t.enter))

        assert len(rt.marking.get(abs(root.p.start))) == 0
        assert len(rt.marking.get(abs(sub.p.inside))) == 1

    def test_arc_from_subnet_to_root(self):
        root = Net("root")
        sub = root.s.sub

        sub.p.inside(initial=1) > sub.t.exit > root.p.outside

        rt = PetriNetRuntime.from_schema(root.build())
        rt.fire(abs(sub.t.exit))

        assert len(rt.marking.get(abs(sub.p.inside))) == 0
        assert len(rt.marking.get(abs(root.p.outside))) == 1

    def test_arc_between_sibling_subnets(self):
        root = Net("root")
        sub_a = root.s.sub_a
        sub_b = root.s.sub_b

        sub_a.p.source(initial=1) > root.t.transfer > sub_b.p.dest

        rt = PetriNetRuntime.from_schema(root.build())
        rt.fire(abs(root.t.transfer))

        assert len(rt.marking.get(abs(sub_a.p.source))) == 0
        assert len(rt.marking.get(abs(sub_b.p.dest))) == 1


class TestHierarchicalWorkflow:
    """End-to-end tests for complex subnet workflows."""

    def test_subprocess_pattern(self):
        """
        Main process calls a subprocess, subprocess completes, control returns.

        root:
            pending -> [start_subprocess] -> (subprocess runs) -> completed

        subprocess:
            entry -> [do_work] -> exit
        """
        root = Net("root")
        subprocess = root.s.subprocess

        root.p.pending(initial=1) > root.t.start_subprocess > subprocess.p.entry
        subprocess.p.exit > root.t.complete_subprocess > root.p.completed
        subprocess.p.entry > subprocess.t.do_work > subprocess.p.exit

        rt = PetriNetRuntime.from_schema(root.build())

        rt.fire(abs(root.t.start_subprocess))
        assert len(rt.marking.get(abs(subprocess.p.entry))) == 1

        rt.fire(abs(subprocess.t.do_work))
        assert len(rt.marking.get(abs(subprocess.p.exit))) == 1

        rt.fire(abs(root.t.complete_subprocess))
        assert len(rt.marking.get(abs(root.p.completed))) == 1

    def test_parallel_subprocesses(self):
        """
        Fork into two parallel subprocesses, each does work, merge back.

        root: start -> [fork] -> (sub_a and sub_b run in parallel) -> [join] -> done
        """
        root = Net("root")
        sub_a = root.s.sub_a
        sub_b = root.s.sub_b

        root.p.start(initial=1) >> root.t.fork >> (sub_a.p.entry, sub_b.p.entry)
        sub_a.p.entry > sub_a.t.work_a > sub_a.p.done_a
        sub_b.p.entry > sub_b.t.work_b > sub_b.p.done_b
        sub_a.p.done_a.merge(sub_b.p.done_b) > root.t.join > root.p.complete

        rt = PetriNetRuntime.from_schema(root.build())

        rt.fire(abs(root.t.fork))
        assert len(rt.marking.get(abs(sub_a.p.entry))) == 1
        assert len(rt.marking.get(abs(sub_b.p.entry))) == 1

        rt.fire(abs(sub_a.t.work_a))
        rt.fire(abs(sub_b.t.work_b))

        rt.fire(abs(root.t.join))
        assert len(rt.marking.get(abs(root.p.complete))) == 1

    def test_run_until_blocked_with_subnets(self):
        """run_until_blocked works correctly with subnet paths."""
        root = Net("root")
        sub = root.s.sub

        root.p.a(initial=1) > root.t.enter > sub.p.b > sub.t.work > sub.p.c > root.t.exit > root.p.d

        rt = PetriNetRuntime.from_schema(root.build())
        fired = rt.run_until_blocked()

        assert len(fired) == 3
        assert len(rt.marking.get(abs(root.p.d))) == 1
