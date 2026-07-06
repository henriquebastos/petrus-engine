"""Tests for shared Petrus value types."""

# Pip imports
import pytest

# Internal imports
from petrus.types import NetPath


class TestNetPath:
    """Tests for NetPath tuple subclass."""

    def test_construct_from_tuple(self):
        """NetPath can be constructed from a tuple."""
        p = NetPath(("sn1", "p1"))
        assert p == ("sn1", "p1")
        assert len(p) == 2

    def test_construct_from_varargs(self):
        """NetPath can be constructed from path segments as positional args."""
        p = NetPath("sn1", "p1")
        assert p == ("sn1", "p1")
        assert len(p) == 2

    def test_construct_from_string_splits_dot_path(self):
        """Single string input is treated as a dot-separated whole path."""
        assert NetPath("sn1.p1") == NetPath("sn1", "p1")

    def test_varargs_segment_with_dot_is_rejected(self):
        """A segment containing the separator cannot round-trip through str, so it is rejected."""
        with pytest.raises(ValueError):
            NetPath("sn1.p1", "leaf")

    def test_list_segment_with_dot_is_rejected(self):
        """List/tuple segments are literal, so an embedded separator is rejected."""
        with pytest.raises(ValueError):
            NetPath(["sn1.p1", "leaf"])

    def test_does_not_equal_raw_string(self):
        """String comparison stays explicit to preserve hash/equality semantics."""
        assert NetPath("sn1", "p1") != "sn1.p1"
        assert str(NetPath("sn1", "p1")) == "sn1.p1"

    def test_construct_from_list(self):
        """NetPath can be constructed from a list (JSON deserialization)."""
        p = NetPath(["sn1", "p1"])
        assert p == ("sn1", "p1")
        assert len(p) == 2

    def test_single_element_path(self):
        """Single element path for local nodes."""
        p = NetPath("p1")
        assert p.node_id == "p1"
        assert p.net_path == NetPath()

    def test_str_representation(self):
        """String representation uses . separator."""
        p = NetPath("sn1", "sn1_1", "p1")
        assert str(p) == "sn1.sn1_1.p1"

    def test_str_empty_path(self):
        """Empty path has empty string representation."""
        p = NetPath()
        assert str(p) == ""

    def test_repr(self):
        """repr shows class name and tuple contents."""
        p = NetPath("sn1", "p1")
        assert repr(p) == "NetPath('sn1', 'p1')"

    def test_head_property(self):
        """head returns the first segment."""
        p = NetPath("sn1", "sn1_1", "t1")
        assert p.head == "sn1"

    def test_node_id_property(self):
        """node_id returns the last segment."""
        p = NetPath("sn1", "sn1_1", "t1")
        assert p.node_id == "t1"

    def test_net_path_property(self):
        """net_path returns all but the last segment."""
        p = NetPath("sn1", "sn1_1", "t1")
        assert p.net_path == NetPath("sn1", "sn1_1")

    def test_indexing(self):
        """NetPath supports indexing like tuple."""
        p = NetPath("sn1", "sn1_1", "p1")
        assert p[0] == "sn1"
        assert p[1] == "sn1_1"
        assert p[-1] == "p1"

    def test_slicing(self):
        """NetPath supports slicing."""
        p = NetPath("sn1", "sn1_1", "p1")
        assert p[:-1] == ("sn1", "sn1_1")
        assert p[1:] == ("sn1_1", "p1")

    def test_iteration(self):
        """NetPath supports iteration."""
        p = NetPath("sn1", "sn1_1", "p1")
        assert list(p) == ["sn1", "sn1_1", "p1"]

    def test_hashable(self):
        """NetPath is hashable and can be used as dict key."""
        p1 = NetPath("sn1", "p1")
        p2 = NetPath("sn1", "p1")
        d = {p1: "value"}
        assert d[p2] == "value"

    def test_equality(self):
        """NetPath equality works with tuples and other NetPaths."""
        p = NetPath("sn1", "p1")
        assert p == NetPath("sn1", "p1")
        assert p == ("sn1", "p1")

    def test_to_list_for_json(self):
        """NetPath converts to list for JSON serialization."""
        p = NetPath("sn1", "sn1_1", "p1")
        assert list(p) == ["sn1", "sn1_1", "p1"]


class TestNetPathComposition:
    def test_join_accepts_multiple_path_like_segments(self):
        """join combines multiple path-like values in order."""
        assert NetPath.join("checkout", ("client",), "payment.ready") == NetPath(
            "checkout", "client", "payment", "ready"
        )

    def test_append_accepts_dot_string_suffix(self):
        """append joins path segments after coercing a dot-string suffix."""
        path = NetPath("client", "client_debit")

        assert path.append("payment.ready") == NetPath("client", "client_debit", "payment", "ready")

    def test_prepend_accepts_dot_string_prefix(self):
        """prepend joins path segments before the current path."""
        path = NetPath("payment", "ready")

        assert path.prepend("client.client_debit") == NetPath("client", "client_debit", "payment", "ready")

    def test_coerce_passes_existing_netpath_through_and_accepts_empty_string(self):
        """coerce centralizes path-like conversion rules."""
        path = NetPath("a", "b")

        assert NetPath.coerce(path) is path
        assert NetPath.coerce("") == NetPath()

    def test_startswith_accepts_path_like_prefix(self):
        """startswith compares path segments, not string prefixes."""
        path = NetPath("client", "client_debit", "payment")

        assert path.startswith("client.client_debit")
        assert not path.startswith("client.client")

    def test_relative_to_returns_suffix_after_prefix(self):
        """relative_to returns the remaining path after a matching prefix."""
        path = NetPath("checkout", "client", "client_debit", "payment")

        assert path.relative_to("checkout.client") == NetPath("client_debit", "payment")

    def test_relative_to_raises_when_prefix_does_not_match(self):
        """relative_to fails loud when the path is not under the prefix."""
        with pytest.raises(ValueError, match="is not relative to"):
            NetPath("a", "b").relative_to("x")
