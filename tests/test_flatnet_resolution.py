"""
Tests for FlatNet -- the resolved (refs-inlined) counterpart of the FlatNetFile
source format.

FlatNet is what the runtime executes after ref-subnets are combined into one net.
Unlike the source FlatNetFile (one local viewState + refs), a FlatNet carries a
``view_states`` map keyed PER REF NET (the source of truth for layout) and
``ref_origins`` (net-name -> mount dot-paths) needed for template-scoped bindings.
"""

# Internal imports
from petrus.dsl import Net
from petrus.loader import NetResolver
from petrus.schema import ArcDef, FlatArc, FlatNet, FlatNetFile, PlaceDef, TransitionDef, ViewState
from petrus.types import ArcKind, NetPath


def _resolve(root: FlatNetFile, mounted: dict[tuple[str, ...], FlatNetFile] | None = None) -> FlatNet:
    """Resolve explicitly mounted source fixtures."""
    loaded = {NetPath(): root}
    loaded.update({NetPath(path): source for path, source in (mounted or {}).items()})
    return NetResolver(loaded.items()).resolve()


def _lib(net_name: str = "lib") -> FlatNetFile:
    """A small ref-able source net with two places and one transition."""
    return FlatNetFile(
        net=net_name,
        places={"ready": {}, "done": {}},
        transitions={"process": {}},
        arcs=[
            FlatArc(source="ready", target="process"),
            FlatArc(source="process", target="done"),
        ],
        viewState=ViewState(layout={"ready": (0.0, 0.0), "process": (50.0, 0.0)}),
    )


class TestFlatNetFromSourceNoRefs:
    def test_ref_less_source_preserves_structure(self):
        """A ref-less source resolves to a flat net with its structure unchanged."""
        # given: a ref-less source net with its own layout
        src = FlatNetFile(
            net="main",
            places={"a": {"initial": 1}, "b": {}},
            transitions={"x": {}},
            arcs=[FlatArc(source="a", target="x"), FlatArc(source="x", target="b")],
            viewState=ViewState(layout={"a": (1.0, 2.0)}),
        )

        # when: resolved with no refs available
        resolved = _resolve(src)

        # then: structure is carried through verbatim
        assert resolved == FlatNet(
            net="main",
            places={"a": {"initial": 1}, "b": {}},
            transitions={"x": {}},
            arcs=[FlatArc(source="a", target="x"), FlatArc(source="x", target="b")],
            view_states={"main": src.viewState},
        )

    def test_ref_less_source_without_view_state_has_empty_view_states(self):
        """A layout-less net resolves without inventing a spurious view_states entry."""
        # given: a ref-less source that carries no authored layout
        src = FlatNetFile(net="bare", places={"a": {}}, transitions={}, arcs=[])
        assert src.viewState is None

        # when: resolved
        resolved = _resolve(src)

        # then: no spurious view_states entry is invented for a layout-less net
        assert resolved == FlatNet(net="bare", places={"a": {}})


class TestFlatNetFromMountedSources:
    def test_mounted_places_transitions_and_arcs_inlined_and_prefixed(self):
        """A mounted source's nodes and arcs are inlined under the mount prefix and sorted."""
        # given: a main net and one source mounted at "leg"
        main = FlatNetFile(
            net="main",
            places={"start": {"initial": 1}},
            transitions={},
            arcs=[],
            viewState=ViewState(layout={"leg": (10.0, 10.0)}),
        )

        lib = _lib()

        # when: resolved from an explicit mounted source map
        resolved = _resolve(main, {("leg",): lib})

        # then: child nodes are inlined under the mount prefix; own nodes kept --
        # exactly these and nothing spurious
        assert resolved == FlatNet(
            net="main",
            places={"start": {"initial": 1}, "leg.ready": {}, "leg.done": {}},
            transitions={"leg.process": {}},
            arcs=[FlatArc(source="leg.process", target="leg.done"), FlatArc(source="leg.ready", target="leg.process")],
            view_states={"main": main.viewState, "lib": lib.viewState},
            ref_origins={"lib": [NetPath("leg")]},
        )

    def test_nested_mounted_path_is_inlined_and_recorded(self):
        """A nested mounted source is projected under its full mount prefix."""
        # given: explicit source mounts at two nested NetPaths
        main = FlatNetFile(net="main")
        mid = FlatNetFile(net="mid", places={"hold": {}})
        leaf = _lib("leaf")

        # when: resolved from the mounted source map required by NetResolver
        resolved = _resolve(main, {("leg",): mid, ("leg", "sub"): leaf})

        # then: nested source structure and ref origins use the full mount prefix
        assert resolved == FlatNet(
            net="main",
            places={"leg.hold": {}, "leg.sub.ready": {}, "leg.sub.done": {}},
            transitions={"leg.sub.process": {}},
            arcs=[
                FlatArc(source="leg.sub.process", target="leg.sub.done"),
                FlatArc(source="leg.sub.ready", target="leg.sub.process"),
            ],
            view_states={"leaf": leaf.viewState},
            ref_origins={"mid": [NetPath("leg")], "leaf": [NetPath("leg", "sub")]},
        )

    def test_inlined_arc_options_are_preserved(self):
        """Inlined arcs keep non-default kind, weight, and metadata."""
        # given: a mounted source whose arc carries non-default kind + weight + metadata
        lib = FlatNetFile(
            net="guarded",
            places={"busy": {}, "done": {}},
            transitions={"acquire": {}},
            arcs=[
                FlatArc(source="acquire", target="done"),
                FlatArc(source="busy", target="acquire", kind=ArcKind.INHIBITOR, weight=2, metadata={"note": "x"}),
            ],
        )
        main = FlatNetFile(net="main")

        # when: resolved
        resolved = _resolve(main, {("leg",): lib})

        # then: the inlined+prefixed arc keeps kind, weight, and metadata
        assert resolved == FlatNet(
            net="main",
            places={"leg.busy": {}, "leg.done": {}},
            transitions={"leg.acquire": {}},
            arcs=[
                FlatArc(source="leg.acquire", target="leg.done"),
                FlatArc(
                    source="leg.busy",
                    target="leg.acquire",
                    kind=ArcKind.INHIBITOR,
                    weight=2,
                    metadata={"note": "x"},
                ),
            ],
            ref_origins={"guarded": [NetPath("leg")]},
        )


class TestFlatNetViewStatesPerNet:
    def test_same_ref_mounted_twice_yields_one_view_state_entry(self):
        """Mounting one ref net at two legs yields a single deduped view_states entry."""
        # given: a main net that mounts the SAME ref net at two different legs
        lib = _lib("leg_template")
        main = FlatNetFile(
            net="main",
            viewState=ViewState(layout={"a": (0.0, 0.0), "b": (100.0, 0.0)}),
        )

        # when: resolved with the same template source mounted at two legs
        resolved = _resolve(main, {("a",): lib, ("b",): lib})

        # then: layout is keyed per NET, so the template appears exactly once --
        # not duplicated per instance -- with the authored layout verbatim
        assert resolved == FlatNet(
            net="main",
            places={"a.ready": {}, "a.done": {}, "b.ready": {}, "b.done": {}},
            transitions={"a.process": {}, "b.process": {}},
            arcs=[
                FlatArc(source="a.process", target="a.done"),
                FlatArc(source="a.ready", target="a.process"),
                FlatArc(source="b.process", target="b.done"),
                FlatArc(source="b.ready", target="b.process"),
            ],
            view_states={"main": main.viewState, "leg_template": lib.viewState},
            ref_origins={"leg_template": [NetPath("a"), NetPath("b")]},
        )


class TestFlatNetToSchema:
    def test_flat_net_projects_absolute_netpaths(self):
        """to_schema keys places/transitions/arcs by net-name-prefixed NetPaths."""
        # given: a small resolved flat net
        resolved = FlatNet(
            net="test",
            places={"a": {"initial": 1}, "b": {}},
            transitions={"x": {"handler": "do_x"}},
            arcs=[FlatArc(source="a", target="x"), FlatArc(source="x", target="b")],
        )

        # when: projected to an executable FlatSchema
        flat = resolved.to_schema()

        # then: nodes and arcs are absolute NetPaths under the net name
        assert flat.name == "test"
        assert flat.places == {
            NetPath("test", "a"): PlaceDef(initial=1),
            NetPath("test", "b"): PlaceDef(),
        }
        assert flat.transitions == {NetPath("test", "x"): TransitionDef(handler="do_x")}
        assert flat.arcs == {
            (NetPath("test", "a"), NetPath("test", "x")): ArcDef(source="test.a", target="test.x"),
            (NetPath("test", "x"), NetPath("test", "b")): ArcDef(source="test.x", target="test.b"),
        }
        assert flat.ref_to_subnets == {}

    def test_dotted_ids_become_nested_netpaths(self):
        """Dotted place/transition ids project to nested NetPath segments."""
        resolved = FlatNet(
            net="root",
            places={"start": {"initial": 1}, "sub.inner": {}},
            transitions={"sub.step": {"handler": "on_step"}},
            arcs=[FlatArc(source="sub.inner", target="sub.step")],
        )

        flat = resolved.to_schema()

        assert flat.places == {
            NetPath("root", "start"): PlaceDef(initial=1),
            NetPath("root", "sub", "inner"): PlaceDef(),
        }
        assert flat.transitions == {NetPath("root", "sub", "step"): TransitionDef(handler="on_step")}
        assert flat.arcs == {
            (NetPath("root", "sub", "inner"), NetPath("root", "sub", "step")): ArcDef(
                source="root.sub.inner",
                target="root.sub.step",
            )
        }

    def test_arc_options_survive_projection(self):
        """Non-default arc kind and weight are carried into the projected ArcDef."""
        resolved = FlatNet(
            net="test",
            places={"busy": {}, "done": {}},
            transitions={"acquire": {}},
            arcs=[
                FlatArc(source="acquire", target="done"),
                FlatArc(source="busy", target="acquire", kind=ArcKind.INHIBITOR, weight=2),
            ],
        )

        flat = resolved.to_schema()

        assert flat.arcs == {
            (NetPath("test", "acquire"), NetPath("test", "done")): ArcDef(
                source="test.acquire",
                target="test.done",
            ),
            (NetPath("test", "busy"), NetPath("test", "acquire")): ArcDef(
                source="test.busy",
                target="test.acquire",
                kind=ArcKind.INHIBITOR,
                weight=2,
            ),
        }

    def test_ref_to_subnets_built_from_ref_origins(self):
        """ref_to_subnets maps each ref net name to its mount NetPaths for binding expansion."""
        # given: a resolved net with one source mounted at "leg"
        resolved = FlatNet(net="main", ref_origins={"mylib": [NetPath("leg")]})

        flat = resolved.to_schema()

        assert flat.ref_to_subnets == {"mylib": [NetPath("main", "leg")]}

    def test_dsl_roundtrip_schema_maps_match(self):
        """A DSL-built net round-trips through FlatNet with identical schema maps."""
        # given: a DSL net is its own oracle for place/transition/arc maps
        net = Net("test")
        net.p.a(initial=1) > net.t.x > net.p.b
        schema = net.build()

        def rel(path: NetPath) -> str:
            return ".".join(path[1:])

        resolved = FlatNet(
            net="test",
            places={rel(p): pdef for p, pdef in schema.places.items()},
            transitions={rel(p): tdef for p, tdef in schema.transitions.items()},
            arcs=sorted(
                [
                    FlatArc(source=rel(src), target=rel(tgt), kind=arc.kind, weight=arc.weight, metadata=arc.metadata)
                    for (src, tgt), arc in schema.arcs.items()
                ],
                key=lambda a: (a.source, a.target),
            ),
        )

        # when: round-tripped through the resolved net
        roundtripped = resolved.to_schema()

        # then: place/transition/arc maps match the DSL build exactly
        assert roundtripped.places == schema.places
        assert roundtripped.transitions == schema.transitions
        assert roundtripped.arcs == schema.arcs
