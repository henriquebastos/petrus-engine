"""
Tests for the v2 flat-net source loading pipeline.

NetLoader returns mounted source files as ``dict[NetPath, FlatNetFile]`` where
``NetPath()`` is the root. FlatNet.from_filename covers the thin integration with
NetResolver.
"""

# Pip imports
import pytest

# Internal imports
from petrus.loader import NetDictSource, NetFileSource, NetLoader
from petrus.schema import FlatArc, FlatNet, FlatNetFile
from petrus.types import NetPath


@pytest.fixture
def persist_net(tmp_path):
    """Persist a FlatNetFile under tmp_path and return its path."""

    def _persist(filename: str, net_file: FlatNetFile):
        path = tmp_path / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(net_file.to_json())
        return path

    return _persist


class TestNetFileSource:
    def test_reads_mounted_sources_with_nested_and_reused_refs(self, persist_net):
        """NetLoader resolves file refs from the root net directory."""
        main = FlatNetFile(
            net="main",
            refs={
                "leg": {"ref": "./lib.json"},
                "direct_leaf": {"ref": "./leaf.json"},
                "via_mid": {"ref": "./mid.json"},
            },
        )
        lib = FlatNetFile(net="lib", places={"ready": {}}, refs={"sub": {"ref": "./sublib.json"}})
        sublib = FlatNetFile(net="sublib", places={"done": {}})
        leaf = FlatNetFile(net="leaf", places={"x": {}})
        mid = FlatNetFile(net="mid", refs={"leaf": {"ref": "./leaf.json"}})

        main_path = persist_net("main.json", main)
        persist_net("lib.json", lib)
        persist_net("sublib.json", sublib)
        persist_net("leaf.json", leaf)
        persist_net("mid.json", mid)

        assert dict(NetLoader(NetFileSource(main_path))) == {
            NetPath(): main,
            NetPath("leg"): lib,
            NetPath("leg", "sub"): sublib,
            NetPath("direct_leaf"): leaf,
            NetPath("via_mid"): mid,
            NetPath("via_mid", "leaf"): leaf,
        }

    def test_duplicate_net_names_from_different_files_fail_loud(self, persist_net):
        """Two files declaring the same semantic net name are ambiguous and rejected."""
        main = FlatNetFile(net="main", refs={"a": {"ref": "./a.json"}, "b": {"ref": "./b.json"}})
        a = FlatNetFile(net="dup", places={"a": {}})
        b = FlatNetFile(net="dup", places={"b": {}})

        main_path = persist_net("main.json", main)
        persist_net("a.json", a)
        persist_net("b.json", b)

        with pytest.raises(ValueError, match=r"Net name 'dup' is declared by multiple sources"):
            dict(NetLoader(NetFileSource(main_path)))

    def test_duplicate_net_names_from_identical_different_files_are_reused(self, persist_net):
        """Identical duplicate files are accepted because the resolved shape is unchanged."""
        main = FlatNetFile(net="main", refs={"a": {"ref": "./a.json"}, "b": {"ref": "./b.json"}})
        duplicate = FlatNetFile(net="dup", places={"p": {}})

        main_path = persist_net("main.json", main)
        persist_net("a.json", duplicate)
        persist_net("b.json", duplicate)

        assert dict(NetLoader(NetFileSource(main_path))) == {
            NetPath(): main,
            NetPath("a"): duplicate,
            NetPath("b"): duplicate,
        }

    def test_missing_referenced_file_raises(self, persist_net):
        """A ref filename pointing at a missing file raises FileNotFoundError naming it."""
        main = FlatNetFile(net="main", refs={"leg": {"ref": "./gone.json"}})
        main_path = persist_net("main.json", main)

        with pytest.raises(FileNotFoundError, match=r"gone.json"):
            dict(NetLoader(NetFileSource(main_path)))


class TestNetDictSource:
    def test_reads_three_net_hierarchy_as_mounted_source_map(self):
        """NetLoader returns dict sources by mount NetPath."""
        root = {"fileVersion": "2", "net": "main", "refs": {"leg": {"ref": "./lib.json"}}}
        lib = {
            "fileVersion": "2",
            "net": "lib",
            "places": {"ready": {}},
            "refs": {"sub": {"ref": "./sublib.json"}},
        }
        sublib = {"fileVersion": "2", "net": "sublib", "places": {"done": {}}}

        assert dict(NetLoader(NetDictSource(root, {"./lib.json": lib, "./sublib.json": sublib}))) == {
            NetPath(): FlatNetFile.from_dict(root),
            NetPath("leg"): FlatNetFile.from_dict(lib),
            NetPath("leg", "sub"): FlatNetFile.from_dict(sublib),
        }

    def test_missing_source_ref_names_ref_filename(self):
        """A source ref absent from deps raises with the ref filename."""
        loader = NetLoader(
            NetDictSource({"fileVersion": "2", "net": "main", "refs": {"leg": {"ref": "./missing.json"}}})
        )

        with pytest.raises(ValueError, match=r"Unknown ref.*missing.json"):
            dict(loader)

    def test_missing_transitive_source_ref_names_ref_filename(self):
        """A missing source ref below the root raises during mount traversal."""
        root = {"fileVersion": "2", "net": "main", "refs": {"leg": {"ref": "./lt.json"}}}
        deps = {"./lt.json": {"fileVersion": "2", "net": "lt", "refs": {"payment": {"ref": "./net_payment.json"}}}}

        with pytest.raises(ValueError, match=r"Unknown ref.*net_payment.json"):
            dict(NetLoader(NetDictSource(root, deps)))

    def test_duplicate_net_names_with_conflicting_layouts_fail_loud(self):
        """Two distinct sources with one net name but different layouts are ambiguous and rejected."""
        root = {"fileVersion": "2", "net": "main", "refs": {"a": {"ref": "./a.json"}, "b": {"ref": "./b.json"}}}
        deps = {
            "./a.json": {"fileVersion": "2", "net": "dup", "viewState": {"layout": {"p": [0.0, 0.0]}}},
            "./b.json": {"fileVersion": "2", "net": "dup", "viewState": {"layout": {"p": [9.0, 9.0]}}},
        }

        with pytest.raises(ValueError, match=r"Net name 'dup' is declared by multiple sources"):
            dict(NetLoader(NetDictSource(root, deps)))

    def test_duplicate_resolved_mount_netpath_fails_loud(self):
        """Two authored ref paths resolving to one mount NetPath are ambiguous and rejected."""
        root = {
            "fileVersion": "2",
            "net": "main",
            "refs": {"a": {"ref": "./lib.json"}, "a.b": {"ref": "./direct.json"}},
        }
        deps = {
            "./lib.json": {"fileVersion": "2", "net": "lib", "refs": {"b": {"ref": "./nested.json"}}},
            "./nested.json": {"fileVersion": "2", "net": "nested"},
            "./direct.json": {"fileVersion": "2", "net": "direct"},
        }

        with pytest.raises(ValueError, match=r"Duplicate mount NetPath: a\.b"):
            dict(NetLoader(NetDictSource(root, deps)))

    def test_cyclic_reference_fails_loud(self):
        """A semantic cycle raises instead of recursing forever."""
        root = {"fileVersion": "2", "net": "a", "refs": {"to_b": {"ref": "./b.json"}}}
        deps = {
            "./a.json": root,
            "./b.json": {"fileVersion": "2", "net": "b", "refs": {"to_a": {"ref": "./a.json"}}},
        }

        with pytest.raises(ValueError, match=r"Cyclic net reference: a -> b -> a"):
            dict(NetLoader(NetDictSource(root, deps)))


class TestFlatNetConstruction:
    def test_flat_net_from_filename_coordinates_source_loader_and_resolver(self, persist_net):
        """FlatNet.from_filename reads a three-net file hierarchy and resolves it."""
        main = FlatNetFile(net="main", places={"start": {"initial": 1}}, refs={"leg": {"ref": "./lib.json"}})
        lib = FlatNetFile(
            net="lib",
            places={"ready": {}},
            transitions={"go": {}},
            arcs=[FlatArc(source="ready", target="go")],
            refs={"sub": {"ref": "./sublib.json"}},
        )
        sublib = FlatNetFile(
            net="sublib",
            places={"done": {}},
            transitions={"finish": {}},
            arcs=[FlatArc(source="done", target="finish")],
        )

        main_path = persist_net("main.json", main)
        persist_net("lib.json", lib)
        persist_net("sublib.json", sublib)

        assert FlatNet.from_filename(main_path) == FlatNet(
            net="main",
            places={"start": {"initial": 1}, "leg.ready": {}, "leg.sub.done": {}},
            transitions={"leg.go": {}, "leg.sub.finish": {}},
            arcs=[
                FlatArc(source="leg.ready", target="leg.go"),
                FlatArc(source="leg.sub.done", target="leg.sub.finish"),
            ],
            ref_origins={"lib": [NetPath("leg")], "sublib": [NetPath("leg", "sub")]},
        )

    def test_flat_net_from_dict_coordinates_source_loader_and_resolver(self):
        """FlatNet.from_dict mirrors from_filename for in-memory roots and deps."""
        root = {
            "fileVersion": "2",
            "net": "main",
            "places": {"start": {"initial": 1}},
            "refs": {"leg": {"ref": "./lib.json"}},
        }
        lib = {
            "fileVersion": "2",
            "net": "lib",
            "places": {"ready": {}},
            "transitions": {"go": {}},
            "arcs": [{"source": "ready", "target": "go"}],
        }

        assert FlatNet.from_dict(root, {"./lib.json": lib}) == FlatNet(
            net="main",
            places={"start": {"initial": 1}, "leg.ready": {}},
            transitions={"leg.go": {}},
            arcs=[FlatArc(source="leg.ready", target="leg.go")],
            ref_origins={"lib": [NetPath("leg")]},
        )
