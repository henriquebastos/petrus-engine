"""
Load and resolve v2 flat Petri net files.

:class:`NetLoader` returns mounted source files as ``dict[NetPath, FlatNetFile]``
where ``NetPath()`` is the root. :class:`NetResolver` projects that public
loaded shape into one resolved :class:`~petrus.schema.FlatNet` DTO.
"""

from __future__ import annotations

# Python imports
from collections.abc import Iterable, Iterator
from pathlib import Path

# Internal imports
from petrus.schema import (
    FlatArc,
    FlatNet,
    FlatNetFile,
    PlaceDef,
    TransitionDef,
    ViewState,
)
from petrus.types import NetPath


class NetFileSource:
    """Read FlatNetFile sources from files in the root net directory."""

    def __init__(self, root_filename: str | Path) -> None:
        self.root_filepath = Path(root_filename)

    def read_root(self) -> FlatNetFile:
        """Read the root net file."""
        return self.read_one(self.root_filepath)

    def read_one(self, filename: str | Path) -> FlatNetFile:
        """Read one FlatNetFile from disk."""
        return FlatNetFile.from_filename(filename)

    def read_child(self, ref: str) -> FlatNetFile:
        """Read a child ref from the root net file directory."""
        return self.read_one(self.root_filepath.parent / ref)


class NetDictSource:
    """Read FlatNetFile sources from in-memory dicts."""

    def __init__(self, root: dict, deps: dict[str, dict] | None = None) -> None:
        self.root = root
        self.deps = deps or {}

    def read_root(self) -> FlatNetFile:
        """Read the root source dict."""
        return self.read_one(self.root)

    def read_one(self, source: dict) -> FlatNetFile:
        """Read one FlatNetFile from a source dict."""
        return FlatNetFile.from_dict(source)

    def read_child(self, ref: str) -> FlatNetFile:
        """Read a child source dict by ref filename."""
        child = self.deps.get(ref)
        if child is None:
            raise ValueError(f"Unknown ref: {ref!r}")
        return self.read_one(child)


class NetLoader:
    """Load mounted FlatNetFile sources from a source adapter."""

    def __init__(self, source: NetFileSource | NetDictSource) -> None:
        self.source = source
        self.source_catalog: dict[str, FlatNetFile] = {}

    def mounted_sources(self) -> dict[NetPath, FlatNetFile]:
        """Build the mounted source map required by NetResolver."""
        mounted: dict[NetPath, FlatNetFile] = {}
        root = self.catalog_source(self.source.read_root())

        def visit(source: FlatNetFile, prefix: NetPath, ancestors: tuple[str, ...]) -> None:
            if source.net in ancestors:
                raise ValueError(f"Cyclic net reference: {' -> '.join([*ancestors, source.net])}")
            if prefix in mounted:
                raise ValueError(f"Duplicate mount NetPath: {prefix!s}")
            mounted[prefix] = source
            for mount_netpath, ref_entry in source.refs.items():
                child = self.catalog_source(self.source.read_child(ref_entry.ref))
                visit(child, prefix.append(mount_netpath), (*ancestors, source.net))

        visit(root, NetPath(), ())
        return mounted

    def catalog_source(self, net_file: FlatNetFile) -> FlatNetFile:
        """Catalog one unique FlatNetFile definition by net name."""
        if existing := self.source_catalog.get(net_file.net):
            if existing != net_file:
                raise ValueError(f"Net name {net_file.net!r} is declared by multiple sources")
            return existing
        self.source_catalog[net_file.net] = net_file
        return net_file

    def __iter__(self) -> Iterator[tuple[NetPath, FlatNetFile]]:
        return iter(self.mounted_sources().items())


class NetResolver:
    """Resolve mounted source files into one :class:`FlatNet`."""

    def __init__(self, loaded: Iterable[tuple[NetPath, FlatNetFile]]) -> None:
        self.loaded = loaded

    def resolve(self) -> FlatNet:
        """Project mounted source files into one refs-inlined :class:`FlatNet`."""
        loaded = dict(self.loaded)
        root = loaded[NetPath()]
        places: dict[NetPath, PlaceDef] = {}
        transitions: dict[NetPath, TransitionDef] = {}
        arcs: list[tuple[NetPath, NetPath, FlatArc]] = []
        ref_origins: dict[str, list[NetPath]] = {}
        view_states: dict[str, ViewState] = {}

        for prefix, source in loaded.items():
            for path, pdef in source.places.items():
                places[prefix.append(path)] = pdef
            for path, tdef in source.transitions.items():
                transitions[prefix.append(path)] = tdef
            for arc in source.arcs:
                arcs.append((prefix.append(arc.source), prefix.append(arc.target), arc))

            if source.viewState is not None:
                view_states[source.net] = source.viewState
            if prefix:
                ref_origins.setdefault(source.net, []).append(prefix)

        return FlatNet(
            net=root.net,
            arcs=sorted(
                [
                    FlatArc(
                        source=source,
                        target=target,
                        kind=arc.kind,
                        weight=arc.weight,
                        metadata=arc.metadata,
                    )
                    for source, target, arc in arcs
                ],
                key=lambda a: (a.source, a.target),
            ),
            places=places,
            transitions=transitions,
            view_states=view_states,
            ref_origins=ref_origins,
        )
