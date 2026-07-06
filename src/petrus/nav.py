"""
Schema-driven path navigator with IDE autocomplete support.

Provides dot-access to Petri net paths instead of raw NetPath tuples::

    NAV.s.happy_path.p.pending          # NetPath("payment", "happy_path", "pending")
    NAV.s.happy_path.t.request_transfer # NetPath("payment", "happy_path", "request_transfer")
    NAV.s.environment.t.webhook         # NetPath("payment", "environment", "webhook")

Three accessors: ``.p`` (places), ``.t`` (transitions), ``.s`` (subnets).
"""

from __future__ import annotations

# Python imports
from typing import Any

# Internal imports
from petrus.schema import FlatNet, FlatNetFile
from petrus.types import NetPath


class Accessor:
    """Dot-access to named items (places, transitions, or subnets)."""

    __slots__ = ("items", "label")

    def __init__(self, items: dict[str, Any], label: str) -> None:
        self.items = items
        self.label = label

    def __getattr__(self, name: str) -> Any:
        try:
            return self.items[name]
        except KeyError:
            available = ", ".join(sorted(self.items))
            raise AttributeError(f"No {self.label} {name!r}. Available: {available}") from None

    def __dir__(self) -> list[str]:
        return sorted(self.items)

    def __repr__(self) -> str:
        return f"Accessor({self.label}, {sorted(self.items)})"


def _nav_node(
    prefix: tuple[str, ...],
    place_paths: set[NetPath],
    transition_paths: set[NetPath],
    ref_paths: set[NetPath],
) -> NetNav:
    """Recursively build a NetNav node from sets of relative NetPaths."""
    node: NetNav = object.__new__(NetNav)
    node.schema = None
    node.prefix = prefix

    top_places = {p for p in place_paths if len(p) == 1}
    top_transitions = {t for t in transition_paths if len(t) == 1}
    node.place_accessor = Accessor({path.node_id: NetPath(*prefix, *path) for path in top_places}, label="place")
    node.transition_accessor = Accessor(
        {path.node_id: NetPath(*prefix, *path) for path in top_transitions}, label="transition"
    )

    subnet_names = {path.head for path in (*place_paths, *transition_paths) if len(path) > 1}
    subnet_names.update({path.head for path in ref_paths if path})

    subnets: dict[str, NetNav] = {}
    for sname in subnet_names:
        sp = {p.relative_to(sname) for p in place_paths if p.startswith(sname) and len(p) > 1}
        st = {t.relative_to(sname) for t in transition_paths if t.startswith(sname) and len(t) > 1}
        sr = {r.relative_to(sname) for r in ref_paths if r.startswith(sname) and len(r) > 1}
        subnets[sname] = _nav_node((*prefix, sname), sp, st, sr)

    node.subnet_accessor = Accessor(subnets, label="subnet")
    return node


class NetNav:
    """
    Schema-driven path navigator with ``.p``, ``.t``, ``.s`` accessors.

    Accepts a :class:`~schema.FlatNetFile` source or a resolved
    :class:`~schema.FlatNet`::

        NAV = NetNav(source_net_file)        # built directly from V2 source file
        NAV = NetNav(resolved_flat_net)      # built from a resolved FlatNet
        NAV.s.happy_path.p.pending  # -> NetPath("payment", "happy_path", "pending")
    """

    __slots__ = ("schema", "prefix", "place_accessor", "transition_accessor", "subnet_accessor")

    def __init__(self, schema: FlatNetFile | FlatNet, prefix: tuple[str, ...] | None = None) -> None:
        self.schema = None
        self.prefix = prefix or (schema.net,)
        # A resolved FlatNet has no refs (all inlined); subnets are inferred from paths.
        ref_paths = set(schema.refs) if isinstance(schema, FlatNetFile) else set()
        nav = _nav_node(
            self.prefix,
            set(schema.places),
            set(schema.transitions),
            ref_paths,
        )
        self.place_accessor = nav.place_accessor
        self.transition_accessor = nav.transition_accessor
        self.subnet_accessor = nav.subnet_accessor

    @property
    def p(self) -> Accessor:
        """Places at this level."""
        return self.place_accessor

    @property
    def t(self) -> Accessor:
        """Transitions at this level."""
        return self.transition_accessor

    @property
    def s(self) -> Accessor:
        """Subnets at this level."""
        return self.subnet_accessor

    def __repr__(self) -> str:
        return f"NetNav({'.'.join(self.prefix)})"
