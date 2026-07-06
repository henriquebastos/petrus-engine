"""
Python DSL for defining Petri nets with minimal boilerplate.

The DSL is a thin test-scenario builder over :class:`petrus.schema.FlatSchema`.
``Net`` owns one mutable ``FlatSchema`` plus root proxies, ``net.p``, ``net.t``,
and ``net.s``. Accessing ``net.s.<name>`` creates a subnet namespace cursor into
that same schema; subnets do not own independent schema storage.
"""

from __future__ import annotations

# Python imports
import copy
from dataclasses import dataclass
from typing import NamedTuple, Self

# Internal imports
from petrus.schema import ArcDef, FlatSchema, PlaceDef, TransitionDef
from petrus.types import ArcKind, NetPath, NetPathLike  # noqa: F401 -- re-export for backwards compat


def flatten(*items) -> tuple:
    """Flatten one level of tuples for flow expressions."""
    return tuple(node for item in items for node in (item if isinstance(item, tuple) else (item,)))


class ArcOptions(NamedTuple):
    weight: int
    kind: ArcKind
    metadata: dict | None


def _arc_options(
    *,
    inhibit: bool = False,
    read: bool = False,
    weight: int = 1,
    metadata: dict | None = None,
) -> ArcOptions:
    """Transient arc options used only while evaluating one DSL expression."""
    kind = ArcKind.READ if read else ArcKind.INHIBITOR if inhibit else ArcKind.NORMAL
    return ArcOptions(
        weight=weight,
        kind=kind,
        metadata=copy.deepcopy(metadata) if metadata else None,
    )


@dataclass
class Node:
    """Shared cursor behavior for places and transitions."""

    net: Net
    id: str

    def __post_init__(self) -> None:
        self._pending_arc = _arc_options()

    @property
    def path(self) -> NetPath:
        """Absolute schema path to this node."""
        return self.net.node_path(self.id)

    @property
    def definition(self) -> PlaceDef | TransitionDef:
        """Schema definition this cursor points at."""
        raise NotImplementedError

    def __abs__(self) -> NetPath:
        """Return absolute path via ``abs(node)``."""
        return self.path

    @property
    def label(self) -> str | None:
        return self.definition.label

    @label.setter
    def label(self, value: str | None) -> None:
        self.definition.label = value

    @property
    def metadata(self) -> dict:
        if self.definition.metadata is None:
            self.definition.metadata = {}
        return self.definition.metadata

    def to(self, *others) -> Flow:
        """Start or continue a flow from this node."""
        return Flow(self).to(*flatten(*others))

    __gt__ = __rshift__ = to

    def receive(self, *others) -> Flow:
        """Receive flow from the given node(s) - reverse of ``to``."""
        return Flow(*flatten(*others)).to(self)

    __lt__ = __rrshift__ = receive

    def merge(self, *others: Node) -> Flow:
        """Fan in from this node and peers to the next opposite-kind node."""
        return Flow(self, *others)

    def take_arc_options(self) -> ArcOptions:
        """Return and reset pending options for this node's next outgoing arc."""
        options = self._pending_arc
        self._pending_arc = _arc_options()
        return options

    def __str__(self) -> str:
        return self.label or self.id

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.id!r})"


@dataclass
class Place(Node):
    """A lightweight cursor into a place definition."""

    @property
    def definition(self) -> PlaceDef:
        """Schema definition this cursor points at."""
        return self.net.schema.places[self.path]

    @property
    def initial(self) -> int:
        return self.definition.initial

    @initial.setter
    def initial(self, value: int) -> None:
        self.definition.initial = value

    def __call__(
        self,
        *,
        initial: int | None = None,
        inhibit: bool = False,
        read: bool = False,
        weight: int = 1,
        arc_meta: dict | None = None,
        label: str | None = None,
        **metadata,
    ) -> Self:
        """Configure this place and the next outgoing arc in a fluent chain."""
        if initial is not None:
            self.initial = initial
        if label is not None:
            self.label = label
        if metadata:
            self.metadata.update(metadata)
        self._pending_arc = _arc_options(inhibit=inhibit, read=read, weight=weight, metadata=arc_meta)
        return self


@dataclass
class Transition(Node):
    """A lightweight cursor into a transition definition."""

    @property
    def definition(self) -> TransitionDef:
        """Schema definition this cursor points at."""
        return self.net.schema.transitions[self.path]

    @property
    def handler(self) -> str | None:
        return self.definition.handler

    @handler.setter
    def handler(self, value: str | None) -> None:
        self.definition.handler = value

    @property
    def guard(self) -> str | None:
        return self.definition.guard

    @guard.setter
    def guard(self, value: str | None) -> None:
        self.definition.guard = value

    def __call__(
        self,
        *,
        handler: str | None = None,
        guard: str | None = None,
        weight: int = 1,
        arc_meta: dict | None = None,
        label: str | None = None,
        **metadata,
    ) -> Self:
        """Configure this transition and the next outgoing arc in a fluent chain."""
        if handler is not None:
            self.handler = handler
        if guard is not None:
            self.guard = guard
        if label is not None:
            self.label = label
        if metadata:
            self.metadata.update(metadata)
        self._pending_arc = _arc_options(weight=weight, metadata=arc_meta)
        return self


class Flow:
    """Expression plumbing for ``node > node`` chains."""

    def __init__(self, *nodes: Node):
        self.pending: list[Node] = list(flatten(*nodes))
        self.entry_node: Node | None = self.pending[0] if self.pending else None

    def _connect_pending_to(self, targets: tuple[Node, ...]) -> None:
        for source in self.pending:
            options = source.take_arc_options()
            for target in targets:
                if type(source) is type(target):
                    raise TypeError(f"source and target must be different node types: {source!r} -> {target!r}")
                source.net.root_net._connect_nodes(source, target, *options)

    def to(self, *others) -> Flow:
        """Connect pending nodes to nodes or flow entry nodes."""
        others = flatten(*others)
        first = others[0]
        if isinstance(first, Flow):
            self._connect_pending_to(tuple(flow.entry_node for flow in others))
            self.pending = []
        else:
            self._connect_pending_to(others)
            self.pending = list(others)

        return self

    __gt__ = __rshift__ = to


class NodeProxy:
    """Proxy that creates schema definitions and returns node cursors on attribute access."""

    def __init__(self, net: Net, node_type: type[Place] | type[Transition]):
        self.net = net
        self.node_type = node_type

    def __getattr__(self, name: str) -> Place | Transition:
        """Reject underscore-prefixed names so introspection does not create phantom nodes."""
        if name.startswith("_"):
            raise AttributeError(name)
        return self.net._node(name, self.node_type)


class SubnetProxy:
    """Proxy that returns subnet namespace cursors on attribute access."""

    def __init__(self, net: Net):
        self.net = net

    def __getattr__(self, name: str) -> Net:
        """Return a subnet cursor; private names are left to normal attribute lookup."""
        if name.startswith("_"):
            raise AttributeError(name)
        return self.net._subnet(name)


class Net:
    """A mutable ``FlatSchema`` builder or subnet cursor with ergonomic test-scenario proxies."""

    def __init__(
        self,
        name: str,
        *,
        root: Net | None = None,
        path: NetPathLike | None = None,
    ):
        self.root = root
        self.path = NetPath.coerce(path) if path is not None else NetPath(name)
        self.schema_storage = None if root else FlatSchema(name=self.path[0], places={}, transitions={}, arcs={})
        self.p = NodeProxy(self, Place)
        self.t = NodeProxy(self, Transition)
        self.s = SubnetProxy(self)

    @property
    def root_net(self) -> Net:
        return self.root or self

    @property
    def schema(self) -> FlatSchema:
        return self.root_net.schema_storage

    @schema.setter
    def schema(self, value: FlatSchema) -> None:
        self.root_net.schema_storage = value

    @property
    def name(self) -> str:
        """Public DSL identity for this net cursor."""
        return self.path[-1]

    def node_path(self, path: NetPathLike) -> NetPath:
        """Return an absolute node path under this net cursor."""
        return self.path.append(path)

    def _subnet(self, name: str) -> Net:
        return Net(name, root=self.root_net, path=self.path.append(name))

    def _node(self, name: str, node_type: type[Place] | type[Transition]) -> Place | Transition:
        path = self.node_path(name)
        if node_type is Place:
            self.schema.places.setdefault(path, PlaceDef())
        else:
            self.schema.transitions.setdefault(path, TransitionDef())
        return node_type(net=self, id=name)

    def resolve_path(self, relative_path: NetPathLike) -> Node:
        """Resolve a relative path to a node cursor starting from this net cursor."""
        relative_path = NetPath.coerce(relative_path)
        full_path = self.node_path(relative_path)
        node_id = relative_path[-1]
        scope_path = full_path.net_path
        scope = (
            self.root_net
            if scope_path == self.root_net.path
            else Net(scope_path[-1], root=self.root_net, path=scope_path)
        )
        if full_path in self.schema.places:
            node_type = Place
        elif full_path in self.schema.transitions:
            node_type = Transition
        else:
            raise KeyError(f"No place or transition at path {full_path!s}")
        return scope._node(node_id, node_type)

    def inhibit(self, place: Place, transition: Transition, threshold: int = 1) -> Self:
        """Add an inhibitor arc from ``place`` to ``transition``."""
        self.root_net._connect_nodes(place, transition, weight=threshold, kind=ArcKind.INHIBITOR)
        return self

    def read(self, place: Place, transition: Transition, weight: int = 1) -> Self:
        """Add a read arc from ``place`` to ``transition``."""
        self.root_net._connect_nodes(place, transition, weight=weight, kind=ArcKind.READ)
        return self

    def _connect_nodes(
        self,
        source: Node,
        target: Node,
        weight: int = 1,
        kind: str | ArcKind = ArcKind.NORMAL,
        metadata: dict | None = None,
    ) -> None:
        """Connect two node cursors with an arc."""
        self._write_arc(source.path, target.path, weight=weight, kind=kind, metadata=metadata)

    def _write_arc(
        self,
        source_path: NetPath,
        target_path: NetPath,
        weight: int = 1,
        kind: str | ArcKind = ArcKind.NORMAL,
        metadata: dict | None = None,
    ) -> None:
        self.schema.arcs[(source_path, target_path)] = ArcDef(
            source=source_path,
            target=target_path,
            weight=weight,
            kind=ArcKind(kind),
            metadata=copy.deepcopy(metadata) if metadata else None,
        )

    def build(self) -> FlatSchema:
        """Return an executable FlatSchema snapshot for this net."""
        return copy.deepcopy(self.schema)

    def copy(self) -> Net:
        """Create a deep copy of this net with no shared mutable schema data."""
        new_net = Net(self.root_net.name)
        new_net.schema = copy.deepcopy(self.schema)
        return new_net

    def to_dict(self) -> dict:
        """Return a compact, JSON-serializable view of the built schema for tests and debugging."""
        schema = self.build()
        result = {
            "net": schema.name,
            "places": {str(path): place.model_dump(mode="json") for path, place in schema.places.items()},
            "transitions": {
                str(path): transition.model_dump(mode="json") for path, transition in schema.transitions.items()
            },
            "arcs": [arc.model_dump(mode="json") for arc in schema.arcs.values()],
        }
        return result

    @classmethod
    def from_schema(cls, schema: FlatSchema) -> Net:
        """Reconstruct a Net from a FlatSchema for DSL tests."""
        net = cls(schema.name)
        net.schema = copy.deepcopy(schema)
        return net

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return (
            f"Net({self.name!r}, {len(self.schema.places)}p, {len(self.schema.transitions)}t, {len(self.schema.arcs)}a)"
        )
