"""
Canonical data schema for V2 flat Petri net definitions, runtime state, and persistence.

This module defines the cross-platform data structures used by the Python DSL,
runtime engine, JSON net files, and external consumers. The source-of-truth net
file format is :class:`FlatNetFile` (``fileVersion: "2"``): places, transitions,
refs, and arcs are keyed by dot-separated paths relative to the root net.

Runtime execution uses :class:`FlatSchema`, which re-keys those paths as absolute
:class:`~petrus.types.NetPath` values. :class:`FlatNet` represents a
resolved, refs-inlined net produced by the loader/resolver.
"""

from __future__ import annotations

# Python imports
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

# Pip imports
from pydantic import BaseModel, Field, model_serializer, model_validator

# Internal imports
from petrus.json_formatter import compact_json
from petrus.types import ArcKind, Factory, NetPath


class ArcDef(BaseModel):
    """
    Typed arc definition with source, target, and options.

    Accepts both the compact list format ``["source", "target", {options}]`` and dict format
    ``{"source": ..., "target": ..., ...}`` for backward compatibility. Serializes to the compact list format.
    """

    source: NetPath
    target: NetPath
    weight: int = 1
    kind: ArcKind = ArcKind.NORMAL
    metadata: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_list(cls, data: Any) -> Any:
        if isinstance(data, (list, tuple)):
            source, target = data[0], data[1]
            opts = data[2] if len(data) > 2 else {}
            return {"source": source, "target": target, **opts}
        return data

    def is_satisfied(self, token_count: int) -> bool:
        """Is this arc satisfied given the number of tokens in the place?"""
        if self.kind in (ArcKind.NORMAL, ArcKind.READ):
            return token_count >= self.weight
        return token_count < self.weight  # INHIBITOR

    @model_serializer
    def _serialize(self) -> dict:
        d: dict[str, Any] = {"source": str(self.source), "target": str(self.target)}
        if self.weight != 1:
            d["weight"] = self.weight
        if self.kind != ArcKind.NORMAL:
            d["kind"] = self.kind.value
        if self.metadata:
            d["metadata"] = self.metadata
        return d


class PlaceDef(BaseModel):
    """
    Definition of a place in the net. ``initial`` is the number of tokens at the start of execution. An empty ``{}``
    in JSON means zero initial tokens.
    """

    initial: int = 0
    label: str | None = None
    interface: Literal["input", "output", "awaiting", "control"] | None = None
    metadata: dict[str, Any] | None = None

    @model_serializer
    def _serialize(self) -> dict:
        d: dict[str, Any] = {}
        if self.initial:
            d["initial"] = self.initial
        if self.label is not None:
            d["label"] = self.label
        if self.interface is not None:
            d["interface"] = self.interface
        if self.metadata is not None:
            d["metadata"] = self.metadata
        return d


class TransitionDef(BaseModel):
    """
    Definition of a transition in the net. ``handler`` and ``guard`` are string names resolved at runtime:

    - **handler** -- function called when the transition fires; mutates context.
    - **guard** -- function called to check if the transition is enabled; returns bool based on context. Guards control
      conditional INPUT (which transition fires). Conditional OUTPUT is modeled with the branch pattern (multiple
      transitions from one place).
    """

    handler: str | None = None
    guard: str | None = None
    label: str | None = None
    metadata: dict[str, Any] | None = None
    delay: timedelta | None = None

    @model_serializer
    def _serialize(self) -> dict:
        d: dict[str, Any] = {}
        if self.handler is not None:
            d["handler"] = self.handler
        if self.guard is not None:
            d["guard"] = self.guard
        if self.label is not None:
            d["label"] = self.label
        if self.metadata is not None:
            d["metadata"] = self.metadata
        if self.delay is not None:
            d["delay"] = self.delay.total_seconds()
        return d


class TemplateBindingKey(BaseModel):
    """Template-scoped key like ``payment/request_transfer`` — resolves to all mount points of that template."""

    model_config = {"frozen": True}

    template_name: str
    binding_name: str
    raw: str


class BareBindingKey(BaseModel):
    """Bare name like ``request_transfer`` — matches all transitions with that handler/guard name."""

    model_config = {"frozen": True}

    name: str


class FullPathBindingKey(BaseModel):
    """Full dot-path like ``net.subnet.transition`` — exact match, highest priority."""

    model_config = {"frozen": True}

    path: str


BindingKey = TemplateBindingKey | BareBindingKey | FullPathBindingKey


class BindingResolver:
    """
    Resolves user-provided handler/guard dicts into full-path-keyed dicts.

    Constructed with the flat schema's transitions and ref-to-subnets map, then called
    via :meth:`resolve`.
    """

    # Resolution priority: types resolved first get overridden by types resolved later.
    # Bare < Template < FullPath (more specific keys win).
    _PRIORITY: list[type[BindingKey]] = [BareBindingKey, TemplateBindingKey, FullPathBindingKey]

    def __init__(
        self,
        transitions: dict[NetPath, TransitionDef],
        ref_to_subnets: dict[str, list[NetPath]],
    ):
        self.transitions = transitions
        self.ref_to_subnets = ref_to_subnets

    @staticmethod
    def parse_key(raw_key: str) -> BindingKey:
        """Classify a raw binding key string into a typed value object."""
        if "/" in raw_key:
            slash_idx = raw_key.rindex("/")
            return TemplateBindingKey(
                template_name=raw_key[:slash_idx], binding_name=raw_key[slash_idx + 1 :], raw=raw_key
            )
        if "." not in raw_key:
            return BareBindingKey(name=raw_key)
        return FullPathBindingKey(path=raw_key)

    def resolve(self, raw: dict[str, Any], binding_attr: str) -> dict[str, Any]:
        """
        Expand a handler/guard dict into a full-path-keyed dict.

        Three key formats, applied in priority order (last wins):
        1. Bare name ("request_transfer") -- expand to all matching transitions
        2. Template-scoped ("payment/request_transfer") -- expand to all mount points of that template
        3. Full path ("net.subnet.transition") -- direct match (highest priority, overrides 1 & 2)
        """
        parsed = [(self.parse_key(k), fn) for k, fn in raw.items()]

        resolved: dict[str, Any] = {}
        for key_type in self._PRIORITY:
            for key, fn in parsed:
                if isinstance(key, key_type):
                    resolved.update(self._resolve_key(key, fn, binding_attr))

        return resolved

    def _resolve_key(self, key: BindingKey, fn: Any, binding_attr: str) -> dict[str, Any]:
        """Dispatch a parsed binding key to the appropriate resolver."""
        match key:
            case TemplateBindingKey():
                return self._resolve_template(key, fn, binding_attr)
            case BareBindingKey():
                return self._resolve_bare(key, fn, binding_attr)
            case FullPathBindingKey():
                return self._resolve_full(key, fn)
            case _:
                raise TypeError(f"Unknown binding key type: {type(key)}")

    def _resolve_template(self, key: TemplateBindingKey, fn: Any, binding_attr: str) -> dict[str, Any]:
        """Expand a template-scoped key to all matching transitions under the template's mount points."""
        if key.template_name not in self.ref_to_subnets:
            raise ValueError(f"Unknown template '{key.template_name}' in binding key '{key.raw}'")
        result = {
            str(tpath): fn() if isinstance(fn, Factory) else fn
            for mount_prefix in self.ref_to_subnets[key.template_name]
            for tpath, tdef in self.transitions.items()
            if tpath.startswith(mount_prefix) and getattr(tdef, binding_attr) == key.binding_name
        }
        if not result:
            raise ValueError(
                f"Template binding '{key.raw}' does not match any transition's {binding_attr} "
                f"under template '{key.template_name}'"
            )
        return result

    def _resolve_bare(self, key: BareBindingKey, fn: Any, binding_attr: str) -> dict[str, Any]:
        """Expand a bare name to all transitions whose binding attr matches."""
        result = {
            str(tpath): fn() if isinstance(fn, Factory) else fn
            for tpath, tdef in self.transitions.items()
            if getattr(tdef, binding_attr) == key.name
        }
        if not result:
            raise ValueError(f"Bare binding '{key.name}' does not match any transition's {binding_attr}")
        return result

    def _resolve_full(self, key: FullPathBindingKey, fn: Any) -> dict[str, Any]:
        """Direct match — highest priority, no expansion needed."""
        target = NetPath.from_str(key.path)
        if target not in self.transitions:
            raise ValueError(f"Full-path binding '{key.path}' does not match any transition")
        return {key.path: fn}


class FlatSchema:
    """
    Executable flat projection with absolute NetPath keys.

    Built from resolved :class:`FlatNet` DTOs. Stores schema types
    (PlaceDef, TransitionDef, ArcDef) instead of DSL types.
    """

    def __init__(
        self,
        name: str,
        places: dict[NetPath, PlaceDef] | None = None,
        transitions: dict[NetPath, TransitionDef] | None = None,
        arcs: dict[tuple[NetPath, NetPath], ArcDef] | None = None,
        version: str | None = None,
        ref_to_subnets: dict[str, list[NetPath]] | None = None,
    ):
        self.name = name
        self.version = version
        self.places = places or {}
        self.transitions = transitions or {}
        self.arcs = arcs or {}
        self.ref_to_subnets = ref_to_subnets or {}

    def initial_marking(self) -> dict[NetPath, int]:
        """Return initial token distribution for places with tokens > 0."""
        return {path: pdef.initial for path, pdef in self.places.items() if pdef.initial > 0}

    def input_arcs(self, transition_path: NetPath) -> list[tuple[NetPath, int, ArcKind]]:
        """Input arcs for a transition: [(place_path, weight, kind), ...]."""
        result = []
        for (src, tgt), arc in self.arcs.items():
            if tgt == transition_path and src in self.places:
                result.append((src, arc.weight, arc.kind))
        return result

    def output_arcs(self, transition_path: NetPath) -> list[tuple[NetPath, int, ArcKind]]:
        """Output arcs for a transition: [(place_path, weight, kind), ...]."""
        result = []
        for (src, tgt), arc in self.arcs.items():
            if src == transition_path and tgt in self.places:
                result.append((tgt, arc.weight, arc.kind))
        return result

    def resolve_bindings(
        self,
        raw: dict[str, Any] | None,
        binding_attr: str = "handler",
    ) -> dict[str, Any]:
        """Expand a handler/guard dict into a full-path-keyed dict. Delegates to :class:`BindingResolver`."""
        if not raw:
            return {}
        return BindingResolver(self.transitions, self.ref_to_subnets).resolve(raw, binding_attr)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FlatSchema):
            return NotImplemented
        return (
            self.name == other.name
            and self.version == other.version
            and self.places == other.places
            and self.transitions == other.transitions
            and self.arcs == other.arcs
            and self.ref_to_subnets == other.ref_to_subnets
        )

    def __repr__(self) -> str:
        return (
            f"FlatSchema(name={self.name!r}, places={list(self.places)}, "
            f"transitions={list(self.transitions)}, arcs={list(self.arcs)})"
        )


class StateEntry(BaseModel):
    """
    A snapshot of the net captured after a transition fires.

    ``context`` is the OUTPUT of ``fired`` -- the state of the data dict after the handler ran. This becomes the INPUT
    to whatever fires next. In a branch scenario all competing transitions evaluate their guards against the same
    context, avoiding data duplication::

                   +-> [approve] (guard: is_approved)  -+
        validated -+-> [reject]  (guard: is_rejected)  -+-> all see same context
                   +-> [timeout] (guard: is_expired)   -+

    All paths use absolute NetPath (tuple of strings from root to node).
    """

    fired: NetPath | None = None
    marking: dict[NetPath, int] = Field(default_factory=dict)
    consumed: dict[str, Any] = Field(default_factory=dict)
    produced: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)
    enabled: list[NetPath] | None = None
    ts: datetime | None = None


class NetState(BaseModel):
    """
    Runtime execution trace with time-travel support.

    Stores every state the net has been in as a list of :class:`StateEntry` snapshots. The ``current`` index points to
    the active state. Time travel operations:

    - :meth:`undo` / :meth:`redo` -- step backward/forward through history.
    - :meth:`goto` -- jump to an arbitrary state index.
    - :meth:`record` from a non-head position -- truncates future states and starts a new branch (like discarding a
      redo stack).
    """

    net: str
    net_version: str | None = None
    states: list[StateEntry] = Field(default_factory=list)
    current: int = -1

    @property
    def marking(self) -> dict[NetPath, int]:
        """Sparse marking at the current state (empty if no states recorded)."""
        if self.current < 0:
            return {}
        return self.states[self.current].marking

    @property
    def context(self) -> dict[str, Any]:
        """Context dict at the current state (empty if no states recorded)."""
        if self.current < 0:
            return {}
        return self.states[self.current].context

    def record(
        self,
        fired: NetPath | None,
        marking: dict[NetPath, int],
        context: dict[str, Any] | None = None,
        enabled: list[NetPath] | None = None,
        consumed: dict[str, Any] | None = None,
        produced: dict[str, Any] | None = None,
        ts: datetime | None = None,
    ):
        """
        Append a new state snapshot and advance ``current``. The marking is stored sparse (zero-token places omitted).
        If recording from a position before the head, all future states are truncated first -- this is how branching
        from a past state works.
        """
        if self.current < len(self.states) - 1:
            self.states = self.states[: self.current + 1]

        sparse = {k: v for k, v in marking.items() if v > 0}

        self.states.append(
            StateEntry(
                fired=fired,
                marking=sparse,
                consumed=consumed or {},
                produced=produced or {},
                context=context or {},
                ts=ts,
                enabled=enabled,
            )
        )
        self.current = len(self.states) - 1

    def goto(self, index: int):
        """
        Jump to a specific state index. Raises :class:`IndexError` if the index is out of range. Does NOT truncate --
        use :meth:`record` after goto to branch.
        """
        if index < 0 or index >= len(self.states):
            raise IndexError(f"State index {index} out of range")
        self.current = index

    def undo(self) -> bool:
        """Move to the previous state. Returns False if already at the start."""
        if self.current > 0:
            self.current -= 1
            return True
        return False

    def redo(self) -> bool:
        """Move to the next state. Returns False if already at the head."""
        if self.current < len(self.states) - 1:
            self.current += 1
            return True
        return False

    def can_undo(self) -> bool:
        """Whether there is a previous state to undo to."""
        return self.current > 0

    def can_redo(self) -> bool:
        """Whether there is a future state to redo to."""
        return self.current < len(self.states) - 1


class ViewState(BaseModel):
    """
    Visual/editor state for a Petri net. This captures all visualization concerns that are separate from the pure net
    definition:

    - **layout** -- Node positions as ``{"path": [x, y]}`` mapping. Paths are dot-separated :class:`NetPath` strings
      like ``"payment_flow.process"``.
    - **zoom** -- Current zoom level (1.0 = 100%).
    - **pan** -- Viewport offset as ``[x, y]``.
    - **selected** -- Currently selected node paths.
    """

    arcWaypoints: dict[str, list[tuple[float, float]]] | None = None
    layout: dict[NetPath, tuple[float, float]] = Field(default_factory=dict)
    zoom: float = 1.0
    pan: tuple[float, float] = (0.0, 0.0)
    selected: list[NetPath] = Field(default_factory=list)


class FlatArc(BaseModel):
    """
    A flat arc entry with source, target, and optional overrides.
    Only non-default kind/weight fields are included.
    """

    source: NetPath
    target: NetPath
    kind: ArcKind = ArcKind.NORMAL
    weight: int = 1
    metadata: dict[str, Any] | None = None


class RefEntry(BaseModel):
    """A ref-subnet mount point in v2 flat format."""

    ref: str


class FlatNetFile(BaseModel):
    """
    V2 flat source net file format — all paths are dot-separated strings.

    The arcs list contains objects with ``source`` and ``target`` fields, sorted by source then
    target. Places, transitions, and refs use paths relative to this file's root net. ViewState is
    optional editor metadata. This DTO validates and serializes one source file; executable schema
    projection goes through :class:`FlatNet` after loader/resolver processing.
    """

    fileVersion: str = "2"
    net: str
    arcs: list[FlatArc] = Field(default_factory=list)
    places: dict[NetPath, PlaceDef] = Field(default_factory=dict)
    transitions: dict[NetPath, TransitionDef] = Field(default_factory=dict)
    refs: dict[NetPath, RefEntry] = Field(default_factory=dict)
    viewState: ViewState | None = None

    @model_validator(mode="after")
    def _validate_ref_mounts(self) -> FlatNetFile:
        """Reject empty ref mount NetPaths; refs must mount under a named path."""
        for mount_netpath in self.refs:
            if not mount_netpath:
                raise ValueError("Empty mount NetPath is invalid")
        return self

    @classmethod
    def from_dict(cls, source: dict) -> FlatNetFile:
        """Parse a v2 flat net from a raw source dict."""
        return cls.model_validate(source)

    @classmethod
    def from_filename(cls, filename: str | Path) -> FlatNetFile:
        """Read and parse a v2 flat net file from disk."""
        return cls.model_validate_json(Path(filename).read_text())

    def to_json(self, indent: int = 2, max_inline: int = 100) -> str:
        """Serialize to JSON with compact formatting for short values."""
        data = self.model_dump(exclude_none=True, exclude_defaults=True)
        data["fileVersion"] = self.fileVersion
        data["net"] = self.net
        return compact_json(
            data,
            indent=indent,
            max_inline=max_inline,
            key_order=FLAT_NET_FILE_KEY_ORDER,
            item_key_order=ARC_KEY_ORDER,
        )


class FlatNet(BaseModel):
    """
    Resolved (refs-inlined) Petri net -- the executable counterpart of the
    :class:`FlatNetFile` source format.

    Built by :class:`~petrus.loader.NetResolver`, which inlines every
    ref-subnet's places, transitions, and arcs (prefixed by mount NetPath) into one flat
    net. Unlike the source format (one local ``viewState`` plus ``refs``), a resolved
    net carries:

    - ``view_states`` -- layout keyed PER REF NET (``{net_name: ViewState}``). This is
      the source of truth for layout: every instance of a ref net shares one authored
      layout, so the map holds one entry per distinct net, not per mount.
    - ``ref_origins`` -- ``{template_net_name: [mount dot-paths]}``, used when projecting
      to a :class:`FlatSchema` to populate ``ref_to_subnets`` for template-scoped
      handler/guard bindings.
    """

    net: str
    arcs: list[FlatArc] = Field(default_factory=list)
    places: dict[NetPath, PlaceDef] = Field(default_factory=dict)
    transitions: dict[NetPath, TransitionDef] = Field(default_factory=dict)
    view_states: dict[str, ViewState] = Field(default_factory=dict)
    ref_origins: dict[str, list[NetPath]] = Field(default_factory=dict)

    @classmethod
    def from_filename(cls, filename: str | Path) -> FlatNet:
        """
        Read the root net file and resolve it into one refs-inlined :class:`FlatNet`.

        Coordinates :class:`~petrus.loader.NetLoader` over a
        :class:`~petrus.loader.NetFileSource`, then
        :class:`~petrus.loader.NetResolver` projects those sources into this DTO.
        """
        # Internal imports
        from petrus.loader import NetFileSource, NetLoader, NetResolver

        return NetResolver(NetLoader(NetFileSource(filename))).resolve()

    @classmethod
    def from_dict(cls, root: dict, deps: dict[str, dict] | None = None) -> FlatNet:
        """
        Resolve an in-memory root net dict into one refs-inlined :class:`FlatNet`.

        This is the dict-source counterpart to :meth:`from_filename`, useful for
        DSL-built nets and tests that should exercise the same loader/resolver
        projection without touching the filesystem.
        """
        # Internal imports
        from petrus.loader import NetDictSource, NetLoader, NetResolver

        return NetResolver(NetLoader(NetDictSource(root, deps))).resolve()

    def to_schema(self) -> FlatSchema:
        """
        Project this resolved net to an executable :class:`FlatSchema`.

        Places, transitions, and arcs are re-keyed as absolute :class:`NetPath`
        values prefixed with the net name. ``ref_origins`` populates
        ``ref_to_subnets`` so the engine can expand template-scoped handler/guard
        bindings. The ``view_states`` map is layout-only and is not carried into
        the schema.
        """
        net = self.net

        def to_path(path: NetPath) -> NetPath:
            return path.prepend(net)

        places: dict[NetPath, PlaceDef] = {to_path(dp): pdef for dp, pdef in self.places.items()}
        transitions: dict[NetPath, TransitionDef] = {to_path(dp): tdef for dp, tdef in self.transitions.items()}

        arcs: dict[tuple[NetPath, NetPath], ArcDef] = {}
        for flat_arc in self.arcs:
            src_path = to_path(flat_arc.source)
            tgt_path = to_path(flat_arc.target)
            arcs[(src_path, tgt_path)] = ArcDef(
                source=src_path,
                target=tgt_path,
                weight=flat_arc.weight,
                kind=flat_arc.kind,
                metadata=flat_arc.metadata,
            )

        ref_to_subnets: dict[str, list[NetPath]] = {
            template_name: [to_path(dp) for dp in dot_paths] for template_name, dot_paths in self.ref_origins.items()
        }

        return FlatSchema(
            name=net,
            version=None,
            places=places,
            transitions=transitions,
            arcs=arcs,
            ref_to_subnets=ref_to_subnets,
        )


FLAT_NET_FILE_KEY_ORDER = ["fileVersion", "net", "arcs", "places", "transitions", "refs", "viewState"]
ARC_KEY_ORDER = ["source", "target"]
