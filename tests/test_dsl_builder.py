"""
Tests for the DSL flow patterns: how nets are defined and what schemas they produce.

Grouped by pattern type (sequence, fan-out, merge, special arcs) - each test
verifies that the DSL produces a schema that, when executed, behaves correctly.
"""

# Pip imports
import pytest

# Internal imports
from petrus.dsl import Net
from petrus.schema import FlatNet, FlatNetFile, FlatSchema, PlaceDef, TransitionDef
from petrus.types import ArcKind, NetPath


# flake8: noqa: F841


def arc(src: str, tgt: str, opts: dict | None = None) -> dict:
    """Helper to build arc in V2 format: {"source": ..., "target": ..., ...opts}"""
    return {"source": src, "target": tgt, **(opts or {})}


def make_schema(name: str, places: dict, transitions: dict, arcs: list) -> FlatSchema:
    """Helper to build expected FlatSchema for a flat (no-subnet) net."""
    return FlatNet(
        net=name,
        places=places,
        transitions=transitions,
        arcs=arcs,
    ).to_schema()


def _build_sample_net() -> Net:
    """
    Build a self-contained hierarchical net for roundtrip tests.

    Structure: root > {sn1 > sn1_1, sn2}

    Each net has 2-3 places, 2 transitions (1 handler, 1 guard), and internal arcs.
    Cross-net arcs cover all 6 pair combinations using all 3 arc kinds (normal, inhibitor, read).

    Pairs and arc kinds:
      1. root  → sn1    : normal   (root.p.r_out > sn1.t.s1_recv)
      2. sn1   → root   : inhibitor (root.inhibit(sn1.p.s1_flag, root.t.r_check))
      3. root  → sn2    : read     (root.read(root.p.r_cfg, sn2.t.s2_recv))
      4. sn2   → root   : normal   (sn2.t.s2_send > root.p.r_in)
      5. sn1   → sn2    : inhibitor (root.inhibit(sn1.p.s1_lock, sn2.t.s2_go))
      6. sn2   → sn1_1  : read     (root.read(sn2.p.s2_cfg, sn1_1.t.s11_recv))
      7. root  → sn1_1  : normal   (root.t.r_push > sn1_1.p.s11_in)
      8. sn1_1 → sn1    : normal   (sn1_1.t.s11_send > sn1.p.s1_done)
    """
    # -- root net: 3 places, 2 transitions ---
    root = Net("root")
    p, t = root.p, root.t
    p.r_start(initial=1) > t.r_check(handler="h_root") > p.r_out
    p.r_cfg(initial=1) > t.r_push(guard="g_root") > p.r_in

    # -- sn1: 3 places, 2 transitions ---
    sn1 = root.s.sn1
    p1, t1 = sn1.p, sn1.t
    p1.s1_idle(initial=1) > t1.s1_recv(handler="h_sn1") > p1.s1_flag
    p1.s1_lock(initial=1) > t1.s1_work(guard="g_sn1") > p1.s1_done

    # -- sn1_1: 2 places, 2 transitions ---
    sn1_1 = sn1.s.sn1_1
    p11, t11 = sn1_1.p, sn1_1.t
    p11.s11_in > t11.s11_recv(handler="h_sn1_1") > p11.s11_out
    p11.s11_out > t11.s11_send(guard="g_sn1_1")

    # -- sn2: 3 places, 2 transitions ---
    sn2 = root.s.sn2
    p2, t2 = sn2.p, sn2.t
    p2.s2_idle(initial=1) > t2.s2_recv(handler="h_sn2") > p2.s2_cfg
    p2.s2_cfg > t2.s2_go(guard="g_sn2") > p2.s2_done
    p2.s2_done > t2.s2_send

    # -- cross-net arcs (6 pairs, all 3 arc kinds) ---
    # 1. root → sn1 (normal)
    root.p.r_out > sn1.t.s1_recv

    # 2. sn1 → root (inhibitor)
    root.inhibit(sn1.p.s1_flag, root.t.r_check)

    # 3. root → sn2 (read)
    root.read(root.p.r_cfg, sn2.t.s2_recv)

    # 4. sn2 → root (normal)
    sn2.t.s2_send > root.p.r_in

    # 5. sn1 → sn2 (inhibitor)
    root.inhibit(sn1.p.s1_lock, sn2.t.s2_go)

    # 6. sn2 → sn1_1 (read)
    root.read(sn2.p.s2_cfg, sn1_1.t.s11_recv)

    # 7. root → sn1_1 (normal)
    root.t.r_push > sn1_1.p.s11_in

    # 8. sn1_1 → sn1 (normal)
    sn1_1.t.s11_send > sn1.p.s1_done

    return root


@pytest.fixture
def net():
    return Net("test")


@pytest.fixture
def p(net):
    return net.p


@pytest.fixture
def t(net):
    return net.t


class TestSequenceFlow:
    """A sequence is the simplest pattern: p.a > t.x > p.b"""

    def test_place_configuration_is_keyword_only(self, net, p, t):
        with pytest.raises(TypeError):
            p.a(1)

        p.a(initial=1) > t.x > p.b

        assert net.build() == make_schema(
            "test",
            {"a": {"initial": 1}, "b": {}},
            {"x": {}},
            [arc("a", "x"), arc("x", "b")],
        )

    def test_sequence_produces_connected_places_and_transitions(self, net, p, t):
        p.a(initial=1) > t.x > p.b

        assert net.build() == make_schema(
            "test",
            {"a": {"initial": 1}, "b": {}},
            {"x": {}},
            [arc("a", "x"), arc("x", "b")],
        )

    def test_multi_step_sequence(self, net, p, t):
        p.start(initial=1) > t.step1 > p.middle > t.step2 > p.end

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "middle": {}, "end": {}},
            {"step1": {}, "step2": {}},
            [arc("start", "step1"), arc("step1", "middle"), arc("middle", "step2"), arc("step2", "end")],
        )

    def test_transition_to_place(self, net, p, t):
        t.x > p.b

        assert net.build() == make_schema("test", {"b": {}}, {"x": {}}, [arc("x", "b")])

    def test_place_to_transition(self, net, p, t):
        p.a > t.x

        assert net.build() == make_schema("test", {"a": {}}, {"x": {}}, [arc("a", "x")])

    def test_to_dict_exposes_compact_built_schema(self, net, p, t):
        p.start(initial=1) > t.process(handler="do_it") > p.done

        assert net.to_dict() == {
            "net": "test",
            "places": {
                "test.start": {"initial": 1},
                "test.done": {},
            },
            "transitions": {
                "test.process": {"handler": "do_it"},
            },
            "arcs": [
                {"source": "test.start", "target": "test.process"},
                {"source": "test.process", "target": "test.done"},
            ],
        }


class TestFanoutPattern:
    """Tuple fan-out from places and transitions."""

    def test_place_tuple_creates_arcs_to_all_output_transitions(self, net, p, t):
        p.pending(initial=1) >> (t.approve, t.reject)

        assert net.build() == make_schema(
            "test",
            {"pending": {"initial": 1}},
            {"approve": {}, "reject": {}},
            [arc("pending", "approve"), arc("pending", "reject")],
        )

    def test_tuple_creates_arcs_to_all_output_places(self, net, p, t):
        p.start(initial=1) >> t.split >> (p.branch_a, p.branch_b)

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "branch_a": {}, "branch_b": {}},
            {"split": {}},
            [arc("split", "branch_a"), arc("split", "branch_b"), arc("start", "split")],
        )

    def test_tuple_fanout_with_place_refs(self, net, p, t):
        p.start(initial=1) >> t.split >> (p.left, p.right)

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "left": {}, "right": {}},
            {"split": {}},
            [arc("split", "left"), arc("split", "right"), arc("start", "split")],
        )


class TestMergePattern:
    """Merge/fan-in helpers from places and transitions."""

    def test_transition_merge_creates_arcs_from_all_input_transitions(self, net, p, t):
        t.approve.merge(t.reject) > p.done

        assert net.build() == make_schema(
            "test",
            {"done": {}},
            {"approve": {}, "reject": {}},
            [arc("approve", "done"), arc("reject", "done")],
        )

    def test_merge_creates_arcs_from_all_input_places(self, net, p, t):
        p.done_a(initial=1).merge(p.done_b(initial=1)) > t.sync > p.complete

        assert net.build() == make_schema(
            "test",
            {"done_a": {"initial": 1}, "done_b": {"initial": 1}, "complete": {}},
            {"sync": {}},
            [arc("done_a", "sync"), arc("done_b", "sync"), arc("sync", "complete")],
        )


class TestTransitionTuplePattern:
    """Transition tuples: one place feeds multiple transitions (XOR-split shorthand)."""

    def test_place_to_transition_tuple_creates_arcs_to_each(self, net, p, t):
        p.start(initial=1) > (t.approve, t.reject)

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}},
            {"approve": {}, "reject": {}},
            [arc("start", "approve"), arc("start", "reject")],
        )

    def test_transition_tuple_with_rshift(self, net, p, t):
        p.start(initial=1) >> (t.approve, t.reject)

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}},
            {"approve": {}, "reject": {}},
            [arc("start", "approve"), arc("start", "reject")],
        )

    def test_transition_tuple_in_chain(self, net, p, t):
        """Place > transition tuple after a sequence step."""
        p.start(initial=1) > t.validate > p.validated > (t.approve, t.reject)

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "validated": {}},
            {"validate": {}, "approve": {}, "reject": {}},
            [
                arc("start", "validate"),
                arc("validate", "validated"),
                arc("validated", "approve"),
                arc("validated", "reject"),
            ],
        )

    def test_transition_tuple_with_guards(self, net, p, t):
        p.start(initial=1) > (t.approve(guard="is_approved"), t.reject(guard="is_rejected"))

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}},
            {"approve": {"guard": "is_approved"}, "reject": {"guard": "is_rejected"}},
            [arc("start", "approve"), arc("start", "reject")],
        )

    def test_transition_tuple_with_three_transitions(self, net, p, t):
        p.start(initial=1) > (t.a, t.b, t.c)

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}},
            {"a": {}, "b": {}, "c": {}},
            [arc("start", "a"), arc("start", "b"), arc("start", "c")],
        )


class TestSpecialArcs:
    """Inhibitor and read arcs."""

    def test_inhibitor_arc_appears_in_schema(self, net, p, t):
        p.idle(initial=1) > t.start > p.busy
        net.inhibit(p.busy, t.start)

        assert net.build() == make_schema(
            "test",
            {"idle": {"initial": 1}, "busy": {}},
            {"start": {}},
            [arc("idle", "start"), arc("start", "busy"), arc("busy", "start", {"kind": "inhibitor"})],
        )

    def test_read_arc_appears_in_schema(self, net, p, t):
        p.config(initial=1) > t.process > p.done
        net.read(p.config, t.process)

        assert net.build() == make_schema(
            "test",
            {"config": {"initial": 1}, "done": {}},
            {"process": {}},
            [arc("config", "process", {"kind": "read"}), arc("process", "done")],
        )

    def test_inhibitor_arc_via_inline_syntax(self, net, p, t):
        p.idle(initial=1) > t.start > p.busy
        p.busy(inhibit=True) > t.start

        assert net.build() == make_schema(
            "test",
            {"idle": {"initial": 1}, "busy": {}},
            {"start": {}},
            [arc("idle", "start"), arc("start", "busy"), arc("busy", "start", {"kind": "inhibitor"})],
        )

    def test_read_arc_via_inline_syntax(self, net, p, t):
        p.ready(initial=1) > t.process > p.done
        p.config(initial=1, read=True) > t.process

        assert net.build() == make_schema(
            "test",
            {"ready": {"initial": 1}, "config": {"initial": 1}, "done": {}},
            {"process": {}},
            [arc("ready", "process"), arc("process", "done"), arc("config", "process", {"kind": "read"})],
        )

    def test_inline_arc_type_resets_after_use(self, net, p, t):
        p.lock(inhibit=True) > t.acquire
        p.lock > t.release  # should be a normal arc

        assert net.build() == make_schema(
            "test",
            {"lock": {}},
            {"acquire": {}, "release": {}},
            [arc("lock", "acquire", {"kind": "inhibitor"}), arc("lock", "release")],
        )

    def test_weighted_arc_appears_in_schema(self, net, p, t):
        p.buffer(initial=3, weight=3) > t.batch > p.done

        assert net.build() == make_schema(
            "test",
            {"buffer": {"initial": 3}, "done": {}},
            {"batch": {}},
            [arc("buffer", "batch", {"weight": 3}), arc("batch", "done")],
        )

    def test_weighted_arc_via_inline_syntax(self, net, p, t):
        p.buffer(initial=3, weight=3) > t.batch > p.done

        assert net.build() == make_schema(
            "test",
            {"buffer": {"initial": 3}, "done": {}},
            {"batch": {}},
            [arc("buffer", "batch", {"weight": 3}), arc("batch", "done")],
        )

    def test_weighted_output_arc_via_inline_syntax(self, net, p, t):
        p.start(initial=1) > t.split(weight=2) > p.done

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "done": {}},
            {"split": {}},
            [arc("start", "split"), arc("split", "done", {"weight": 2})],
        )

    def test_weighted_output_arc_resets_after_use(self, net, p, t):
        t.split(weight=2) > p.heavy
        t.split > p.light

        assert net.build() == make_schema(
            "test",
            {"heavy": {}, "light": {}},
            {"split": {}},
            [arc("split", "heavy", {"weight": 2}), arc("split", "light")],
        )

    def test_inline_weight_resets_after_use(self, net, p, t):
        p.a(initial=3, weight=3) > t.heavy
        p.a > t.light  # should be weight=1

        assert net.build() == make_schema(
            "test",
            {"a": {"initial": 3}},
            {"heavy": {}, "light": {}},
            [arc("a", "heavy", {"weight": 3}), arc("a", "light")],
        )


class TestTransitionHandlersAndGuards:
    """Transitions can reference handlers and guards by name."""

    def test_transition_configuration_is_keyword_only(self, net, p, t):
        with pytest.raises(TypeError):
            t.process("do_process")

        p.start(initial=1) > t.process(handler="do_process") > p.done

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "done": {}},
            {"process": {"handler": "do_process"}},
            [arc("start", "process"), arc("process", "done")],
        )

    def test_handler_name_stored_in_schema(self, net, p, t):
        p.start(initial=1) > t.process(handler="do_process") > p.done

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "done": {}},
            {"process": {"handler": "do_process"}},
            [arc("start", "process"), arc("process", "done")],
        )

    def test_guard_name_stored_in_schema(self, net, p, t):
        p.start(initial=1) > t.check(guard="is_ready") > p.done

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "done": {}},
            {"check": {"guard": "is_ready"}},
            [arc("start", "check"), arc("check", "done")],
        )


class TestSchemaRoundTrip:
    """A net built via DSL can be serialized and deserialized."""

    def test_dict_roundtrip_preserves_structure(self, net, p, t):
        p.start(initial=1) > t.process(handler="do_it") > p.done
        net.inhibit(p.lock, t.process)

        expected = make_schema(
            "test",
            {"start": {"initial": 1}, "done": {}, "lock": {}},
            {"process": {"handler": "do_it"}},
            [arc("start", "process"), arc("process", "done"), arc("lock", "process", {"kind": "inhibitor"})],
        )

        assert net.build() == expected
        assert Net.from_schema(net.build()).build() == expected

    def test_from_schema_restores_arc_types(self):
        schema = make_schema(
            "test",
            {"a": {"initial": 1}, "lock": {}},
            {"go": {}},
            [arc("a", "go"), arc("lock", "go", {"kind": "inhibitor"})],
        )

        assert Net.from_schema(schema).build() == schema

    def test_net_to_build_to_net_to_build(self):
        """Net -> build -> from_schema -> build: schema preserved."""
        schema1 = _build_sample_net().build()
        net2 = Net.from_schema(schema1)
        assert net2.build() == schema1

    def test_flat_net_file_roundtrip_preserves_view_state(self):
        """FlatNetFile roundtrip through JSON preserves V2 schema and viewState."""
        # Python imports
        import json

        # Internal imports
        from petrus.schema import ViewState
        from petrus.types import NetPath

        view_state = ViewState(
            layout={
                NetPath("sample", "start"): (100.0, 200.0),
                NetPath("sample", "end"): (400.0, 200.0),
            },
            zoom=1.5,
            pan=(50.0, -30.0),
        )

        original = FlatNetFile(
            net="sample",
            places={"start": {"initial": 1}, "end": {}},
            transitions={"go": {}},
            arcs=[arc("start", "go"), arc("go", "end")],
            viewState=view_state,
        )

        dumped = json.loads(json.dumps(original.model_dump(mode="json")))
        restored = FlatNetFile.model_validate(dumped)

        assert restored == original
        assert restored.viewState.layout == view_state.layout
        assert restored.viewState.zoom == 1.5
        assert restored.viewState.pan == (50.0, -30.0)


class TestRshiftOperator:
    """The >> operator is an alias for > that avoids Python comparison chaining."""

    def test_sequence_with_rshift(self, net, p, t):
        p.start(initial=1) >> t.step1 >> p.middle >> t.step2 >> p.end

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "middle": {}, "end": {}},
            {"step1": {}, "step2": {}},
            [arc("start", "step1"), arc("step1", "middle"), arc("middle", "step2"), arc("step2", "end")],
        )

    def test_rshift_full_chain(self, net, p, t):
        """>> works identically to > for node ref chains."""
        p.a(initial=1) >> t.x >> p.b >> t.y >> p.c

        assert net.build() == make_schema(
            "test",
            {"a": {"initial": 1}, "b": {}, "c": {}},
            {"x": {}, "y": {}},
            [arc("a", "x"), arc("x", "b"), arc("b", "y"), arc("y", "c")],
        )

    def test_tuple_merge_with_rshift(self, net, p, t):
        (p.done_a(initial=1), p.done_b(initial=1)) >> t.sync >> p.complete

        assert net.build() == make_schema(
            "test",
            {"done_a": {"initial": 1}, "done_b": {"initial": 1}, "complete": {}},
            {"sync": {}},
            [arc("done_a", "sync"), arc("done_b", "sync"), arc("sync", "complete")],
        )

    def test_xor_join_with_rshift(self, net, p, t):
        (t.approve, t.reject) >> p.done

        assert net.build() == make_schema(
            "test",
            {"done": {}},
            {"approve": {}, "reject": {}},
            [arc("approve", "done"), arc("reject", "done")],
        )

    def test_tuple_fanout_with_rshift(self, net, p, t):
        p.start(initial=1) >> t.split >> (p.branch_a, p.branch_b)

        assert net.build() == make_schema(
            "test",
            {"start": {"initial": 1}, "branch_a": {}, "branch_b": {}},
            {"split": {}},
            [arc("split", "branch_a"), arc("split", "branch_b"), arc("start", "split")],
        )

    def test_merge_method_with_rshift(self, net, p, t):
        p.done_a(initial=1).merge(p.done_b(initial=1)) >> t.sync >> p.complete

        assert net.build() == make_schema(
            "test",
            {"done_a": {"initial": 1}, "done_b": {"initial": 1}, "complete": {}},
            {"sync": {}},
            [arc("done_a", "sync"), arc("done_b", "sync"), arc("sync", "complete")],
        )

    def test_transition_to_place_flow_tuple_with_rshift(self, net, p, t):
        t.split >> (
            p.left >> t.work_left,
            p.right >> t.work_right,
        )

        assert net.build() == make_schema(
            "test",
            {"left": {}, "right": {}},
            {"split": {}, "work_left": {}, "work_right": {}},
            [
                arc("left", "work_left"),
                arc("right", "work_right"),
                arc("split", "left"),
                arc("split", "right"),
            ],
        )

    def test_branch_tuple_with_rshift(self, net, p, t):
        p.pending(initial=1) >> (
            t.approve(guard="is_approved") >> p.approved,
            t.reject(guard="is_rejected") >> p.rejected,
        )

        assert net.build() == make_schema(
            "test",
            {"pending": {"initial": 1}, "approved": {}, "rejected": {}},
            {"approve": {"guard": "is_approved"}, "reject": {"guard": "is_rejected"}},
            [
                arc("approve", "approved"),
                arc("reject", "rejected"),
                arc("pending", "approve"),
                arc("pending", "reject"),
            ],
        )


class TestArcMetadata:
    """Tests for arc metadata in the DSL and schema roundtrip."""

    def test_inline_arc_meta_appears_in_schema(self, net, p, t):
        p.idle(initial=1) > t.start > p.busy
        p.busy(inhibit=True, arc_meta={"label": "blocks"}) > t.start

        result = net.build()
        inhibitor_arc = [a for a in result.arcs.values() if a.kind == ArcKind.INHIBITOR][0]
        assert inhibitor_arc.source == NetPath("test", "busy")
        assert inhibitor_arc.target == NetPath("test", "start")
        assert inhibitor_arc.metadata == {"label": "blocks"}

    def test_arc_metadata_roundtrips_through_schema(self):
        schema = make_schema(
            "test",
            {"a": {"initial": 1}, "b": {}},
            {"go": {}},
            [arc("a", "go", {"metadata": {"priority": "high"}}), arc("go", "b")],
        )

        assert Net.from_schema(schema).build() == schema


class TestNodeMetadata:
    """Metadata configured through the DSL is preserved in FlatSchema output."""

    def test_place_metadata_appears_in_schema(self, net, p):
        p.start(initial=1, label="Start", role="entry")

        assert net.build().places[NetPath("test", "start")] == PlaceDef(
            initial=1,
            label="Start",
            metadata={"role": "entry"},
        )

    def test_transition_metadata_appears_in_schema(self, net, t):
        t.process(handler="do_it", label="Process", role="activity")

        assert net.build().transitions[NetPath("test", "process")] == TransitionDef(
            handler="do_it",
            label="Process",
            metadata={"role": "activity"},
        )

    def test_reconfiguring_place_does_not_reset_initial_marking(self, net, p):
        p.start(initial=1)
        p.start(label="Start")

        assert net.build().places[NetPath("test", "start")] == PlaceDef(
            initial=1,
            label="Start",
        )

    def test_explicit_initial_overrides_previous_marking(self, net, p):
        p.start(initial=1)
        p.start(initial=2)

        assert net.build().places[NetPath("test", "start")] == PlaceDef(initial=2)
