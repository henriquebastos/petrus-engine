"""
Tests for subnet namespace support in the Petri net DSL.

Covers:
- ``net.s`` subnet namespace cursors
- Cross-subnet arcs in one root schema
- FlatSchema snapshots and copying
"""

# Pip imports
import pytest

# Internal imports
from petrus.dsl import Net
from petrus.types import NetPath


class TestSubnetProxy:
    """Tests for subnet namespace cursors created through ``net.s``."""

    def test_root_path(self):
        root = Net("root")

        assert root.name == "root"
        assert root.path == NetPath("root")

    def test_single_subnet_path(self):
        root = Net("root")
        sub = root.s.sn1

        assert sub.name == "sn1"
        assert sub.path == NetPath("root", "sn1")

    def test_nested_subnet_path(self):
        root = Net("root")
        child = root.s.sn1.s.sn1_1

        assert child.name == "sn1_1"
        assert child.path == NetPath("root", "sn1", "sn1_1")

    def test_subnet_cursors_are_views_into_root_schema(self):
        root = Net("root")
        root.s.sn1.p.p1
        root.s.sn1.t.t1

        assert NetPath("root", "sn1", "p1") in root.schema.places
        assert NetPath("root", "sn1", "t1") in root.schema.transitions

    def test_repeated_subnet_access_targets_same_schema_path(self):
        root = Net("root")
        root.s.sn1.p.p1(initial=3)

        assert abs(root.s.sn1.p.p1) == NetPath("root", "sn1", "p1")
        assert root.schema.places[NetPath("root", "sn1", "p1")].initial == 3

    def test_underscore_subnet_names_are_rejected_for_introspection(self):
        root = Net("root")

        with pytest.raises(AttributeError):
            root.s._private


class TestResolvePath:
    """Tests for resolving paths to node cursors."""

    def test_resolve_local_place(self):
        root = Net("root")
        place = root.p.p1

        resolved = root.resolve_path(NetPath("p1"))

        assert type(resolved) is type(place)
        assert abs(resolved) == abs(place)

    def test_resolve_local_transition(self):
        root = Net("root")
        transition = root.t.t1

        resolved = root.resolve_path(NetPath("t1"))

        assert type(resolved) is type(transition)
        assert abs(resolved) == abs(transition)

    def test_resolve_subnet_node(self):
        root = Net("root")
        place = root.s.sn1.p.p1

        resolved = root.resolve_path(NetPath("sn1", "p1"))

        assert type(resolved) is type(place)
        assert abs(resolved) == abs(place)

    def test_resolve_from_subnet(self):
        root = Net("root")
        subnet = root.s.sn1
        transition = subnet.s.sn1_1.t.t1

        resolved = subnet.resolve_path(NetPath("sn1_1", "t1"))

        assert type(resolved) is type(transition)
        assert abs(resolved) == abs(transition)

    def test_resolve_unknown_path_raises_without_creating_node(self):
        root = Net("root")

        with pytest.raises(KeyError):
            root.resolve_path(NetPath("ghost"))

        assert NetPath("root", "ghost") not in root.schema.places
        assert NetPath("root", "ghost") not in root.schema.transitions


class TestCrossSubnetArcs:
    """Tests for arcs connecting nodes across subnet namespaces."""

    def test_arc_from_root_to_subnet(self):
        root = Net("root")
        sub = root.s.sn1

        root.p.p1 > sub.t.t1

        assert set(root.schema.arcs) == {(NetPath("root", "p1"), NetPath("root", "sn1", "t1"))}

    def test_arc_from_subnet_to_root(self):
        root = Net("root")
        sub = root.s.sn1

        sub.t.t1 > root.p.p1

        assert set(root.schema.arcs) == {(NetPath("root", "sn1", "t1"), NetPath("root", "p1"))}

    def test_arc_between_sibling_subnets(self):
        root = Net("root")

        root.s.sn1.t.t1 > root.s.sn2.p.p1

        assert set(root.schema.arcs) == {(NetPath("root", "sn1", "t1"), NetPath("root", "sn2", "p1"))}

    def test_arc_between_nested_subnets(self):
        root = Net("root")

        root.s.sn1.s.sn1_1.t.t1 > root.s.sn2.s.sn2_1.p.p1

        assert set(root.schema.arcs) == {
            (
                NetPath("root", "sn1", "sn1_1", "t1"),
                NetPath("root", "sn2", "sn2_1", "p1"),
            )
        }

    def test_local_subnet_arc_is_stored_in_root_schema(self):
        root = Net("root")
        sub = root.s.sn1

        sub.p.p1 > sub.t.t1

        assert set(root.schema.arcs) == {(NetPath("root", "sn1", "p1"), NetPath("root", "sn1", "t1"))}

    def test_cross_subnet_inhibit(self):
        root = Net("root")

        root.inhibit(root.s.sn1.p.flag, root.s.sn2.t.go)

        key = (NetPath("root", "sn1", "flag"), NetPath("root", "sn2", "go"))
        assert set(root.schema.arcs) == {key}
        assert root.schema.arcs[key].kind.value == "inhibitor"

    def test_cross_subnet_read(self):
        root = Net("root")

        root.read(root.s.sn1.p.config, root.s.sn2.t.process)

        key = (NetPath("root", "sn1", "config"), NetPath("root", "sn2", "process"))
        assert set(root.schema.arcs) == {key}
        assert root.schema.arcs[key].kind.value == "read"

    def test_cross_subnet_inhibit_inline(self):
        root = Net("root")

        root.s.sn1.p.flag(inhibit=True) >> root.s.sn2.t.go

        key = (NetPath("root", "sn1", "flag"), NetPath("root", "sn2", "go"))
        assert set(root.schema.arcs) == {key}
        assert root.schema.arcs[key].kind.value == "inhibitor"


class TestFlatSchemaStorage:
    """Tests for single-schema storage and build() snapshots."""

    def test_empty_subnet_does_not_create_schema_entries(self):
        root = Net("root")
        root.s.sn1

        assert root.schema.places == {}
        assert root.schema.transitions == {}
        assert root.schema.arcs == {}

    def test_subnet_nodes_are_immediately_in_root_schema(self):
        root = Net("root")
        root.p.p1
        root.s.sn1.p.p2
        root.s.sn1.t.t1

        assert NetPath("root", "p1") in root.schema.places
        assert NetPath("root", "sn1", "p2") in root.schema.places
        assert NetPath("root", "sn1", "t1") in root.schema.transitions

    def test_build_returns_schema_snapshot(self):
        root = Net("root")
        root.p.p1 > root.t.t1 > root.p.p2

        flat = root.build()
        root.p.p3

        assert flat.name == "root"
        assert set(flat.places) == {NetPath("root", "p1"), NetPath("root", "p2")}
        assert NetPath("root", "p3") not in flat.places

    def test_initial_marking_includes_subnet_places(self):
        root = Net("root")
        root.p.outer(initial=1)
        root.s.sub.p.inner(initial=2)

        assert root.build().initial_marking() == {
            NetPath("root", "outer"): 1,
            NetPath("root", "sub", "inner"): 2,
        }

    def test_build_arc_options_preserved(self):
        root = Net("root")
        root.p.buffer(weight=3) >> root.s.sn1.t.batch

        flat = root.build()

        arc = flat.arcs[(NetPath("root", "buffer"), NetPath("root", "sn1", "batch"))]
        assert arc.source == NetPath("root", "buffer")
        assert arc.target == NetPath("root", "sn1", "batch")
        assert arc.weight == 3


class TestNetCopy:
    """Tests for Net.copy() - creating independent copies of nets."""

    def test_copy_creates_independent_net(self):
        """Modifying the original net does not affect the copy."""
        original = Net("original")
        original.p.p1(initial=1) > original.t.t1 > original.p.p2

        copied = original.copy()

        original.p.p3

        assert NetPath("original", "p3") not in copied.schema.places
        assert len(copied.schema.places) == 2
        assert len(copied.schema.transitions) == 1

    def test_copy_without_new_name(self):
        """Copy without name argument keeps the original name."""
        original = Net("original")

        copied = original.copy()

        assert copied.name == "original"

    def test_copy_preserves_places_and_transitions(self):
        """All places and transitions are copied with their properties."""
        original = Net("original")
        original.s.sn1.p.p1(initial=3, label="Start")
        original.s.sn1.p.p2
        original.s.sn1.t.t1(handler="do_stuff", guard="can_do")

        copied = original.copy()

        assert NetPath("original", "sn1", "p1") in copied.schema.places
        assert NetPath("original", "sn1", "p2") in copied.schema.places
        assert copied.schema.places[NetPath("original", "sn1", "p1")].initial == 3
        assert copied.schema.places[NetPath("original", "sn1", "p1")].label == "Start"
        assert NetPath("original", "sn1", "t1") in copied.schema.transitions
        assert copied.schema.transitions[NetPath("original", "sn1", "t1")].handler == "do_stuff"
        assert copied.schema.transitions[NetPath("original", "sn1", "t1")].guard == "can_do"

    def test_copy_preserves_arcs(self):
        """Arcs are copied correctly."""
        original = Net("original")
        original.s.sn1.p.p1(initial=1) > original.s.sn1.t.t1 > original.s.sn1.p.p2
        original.s.sn1.p.p3(inhibit=True) > original.s.sn1.t.t1

        copied = original.copy()

        assert set(copied.schema.arcs) == set(original.schema.arcs)

    def test_copy_no_shared_node_metadata(self):
        """Node metadata is deep copied, not shared."""
        original = Net("original")
        original.s.sn1.p.p1.metadata["place_data"] = {"inner": "data"}

        copied = original.copy()

        original.s.sn1.p.p1.metadata["place_data"]["inner"] = "modified"

        assert copied.schema.places[NetPath("original", "sn1", "p1")].metadata["place_data"]["inner"] == "data"

    def test_copy_subnet_cursor_points_to_new_net(self):
        """Copied subnet cursors write to the copied root schema."""
        original = Net("original")
        original.s.sn1.p.p1

        copied = original.copy()
        copied.s.sn1.p.p2

        assert NetPath("original", "sn1", "p2") in copied.schema.places
        assert NetPath("original", "sn1", "p2") not in original.schema.places
