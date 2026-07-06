"""Unit tests for NetNav over resolved FlatNet nets."""

from __future__ import annotations

# Pip imports
import pytest

# Internal imports
from petrus.loader import NetDictSource, NetLoader, NetResolver
from petrus.nav import NetNav
from petrus.schema import FlatArc, FlatNet, FlatNetFile, RefEntry
from petrus.types import NetPath


def _resolve(root: FlatNetFile, deps: dict[str, FlatNetFile]) -> FlatNet:
    """Resolve ref-keyed fixtures through the in-memory dict reader + resolver."""
    root_dict = root.model_dump(mode="json")
    dep_dicts = {ref_filename: dep.model_dump(mode="json") for ref_filename, dep in deps.items()}
    return NetResolver(NetLoader(NetDictSource(root_dict, dep_dicts))).resolve()


class TestNetNavOverFlatNet:
    def test_navigates_top_level_and_inferred_subnets(self):
        """NetNav over a FlatNet exposes top-level nodes and subnets inferred from dotted ids."""
        # given: a flat net with top-level place+transition and a two-level dotted subnet
        resolved = _resolve(
            FlatNetFile(
                net="root",
                places={"start": {}, "sub.inner": {}, "sub.deep.leaf": {}},
                transitions={"begin": {}, "sub.step": {}},
                arcs=[FlatArc(source="sub.inner", target="sub.step")],
            ),
            {},
        )

        # when: navigated
        nav = NetNav(resolved)

        # then: top-level place AND transition resolve to absolute NetPaths
        assert repr(nav) == "NetNav(root)"
        assert nav.p.start == NetPath("root", "start")
        assert nav.t.begin == NetPath("root", "begin")
        # and inferred subnets resolve, including a nested subnet-within-subnet
        assert nav.s.sub.p.inner == NetPath("root", "sub", "inner")
        assert nav.s.sub.t.step == NetPath("root", "sub", "step")
        assert nav.s.sub.s.deep.p.leaf == NetPath("root", "sub", "deep", "leaf")

    def test_missing_node_raises_with_available(self):
        """Navigating to a non-existent node over a FlatNet raises a helpful AttributeError."""
        resolved = _resolve(
            FlatNetFile(net="root", places={"start": {}}, transitions={}, arcs=[]),
            {},
        )
        nav = NetNav(resolved)

        with pytest.raises(AttributeError, match="No place 'nope'.*Available:"):
            nav.p.nope

    def test_navigates_source_ref_mount_paths(self):
        """NetNav over a FlatNetFile exposes ref mount paths as inferred subnets."""
        source = FlatNetFile(net="main", refs={"leg.sub": RefEntry(ref="./lib.json")})

        nav = NetNav(source)

        assert dir(nav.s) == ["leg"]
        assert dir(nav.s.leg.s) == ["sub"]
        assert repr(nav.s.leg.s.sub) == "NetNav(main.leg.sub)"

    def test_navigates_inlined_ref_subnet_paths(self):
        """NetNav over a resolved net reaches nodes inlined from a mounted ref."""
        # given: a main net mounting a ref at "leg"
        lib = FlatNetFile(
            net="lib",
            places={"ready": {}, "done": {}},
            transitions={"process": {}},
            arcs=[FlatArc(source="ready", target="process")],
        )
        resolved = _resolve(
            FlatNetFile(net="main", refs={"leg": RefEntry(ref="./lib.json")}),
            {"./lib.json": lib},
        )

        # when: navigated
        nav = NetNav(resolved)

        # then: the inlined leg's nodes are reachable under the mount (all of them)
        assert dir(nav.s) == ["leg"]
        assert nav.s.leg.p.ready == NetPath("main", "leg", "ready")
        assert nav.s.leg.p.done == NetPath("main", "leg", "done")
        assert nav.s.leg.t.process == NetPath("main", "leg", "process")
