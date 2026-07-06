"""
Colored token infrastructure for the Petri net engine.

- ``Token`` — a colored token carrying typed payloads (one object per type).
- ``Marking`` — dict subclass mapping ``NetPath`` → ``tuple[Token, ...]`` with Petri net operations.
- ``ArcIndex`` — dict subclass mapping ``NetPath`` → ``list[tuple[NetPath, ArcDef]]`` with arc operations.
- ``CallableMap`` — type-aware callable registry that extracts typed args from consumed tokens.
"""

from __future__ import annotations

# Python imports
import dataclasses
import inspect
import logging
from typing import Any, TypeVar, get_args, get_origin, get_type_hints

# Internal imports
from petrus.types import ArcKind, NetPath


logger = logging.getLogger(__name__)


T = TypeVar("T")


class Token:
    """Colored token carrying typed payloads. One object per type."""

    def __init__(self, *objects):
        self.typemap = {type(o): o for o in objects}
        assert len(self.typemap) == len(objects), "duplicate types in Token"

    def get(self, type_: type[T]) -> T | None:
        """Extract payload by type, or None."""
        return self.typemap.get(type_)

    @classmethod
    def merge(cls, *tokens: Token) -> Token:
        """Combine payloads from multiple tokens into one. Deduplicates by type (last wins)."""
        merged = {}
        for t in tokens:
            merged.update(t.typemap)
        result = cls.__new__(cls)
        result.typemap = merged
        return result

    def __iter__(self):
        yield from self.typemap.values()

    def __len__(self):
        return len(self.typemap)

    def __bool__(self):
        return True  # a Token always "exists" — absence = no key in marking

    def __eq__(self, other):
        return isinstance(other, Token) and self.typemap == other.typemap

    def dump(self) -> dict[str, Any]:
        """Serialize token contents: {type_name: serialized_object}."""
        result = {}
        for cls, obj in self.typemap.items():
            name = cls.__name__
            if hasattr(obj, "model_dump"):
                result[name] = obj.model_dump()
            elif dataclasses.is_dataclass(obj):
                result[name] = dataclasses.asdict(obj)
            else:
                result[name] = repr(obj)
        return result

    def __repr__(self):
        if not self.typemap:
            return f"{type(self).__name__}()"
        return f"{type(self).__name__}({', '.join(repr(v) for v in self)})"


class Marking(dict):
    """
    dict[NetPath, tuple[Token, ...]] with Petri net operations.

    Example::

        p = NetPath("net", "idle")
        m = Marking.from_counts({p: 2})
        # {NetPath("net", "idle"): (Token(), Token())}

        m.consume(p, 1)               # removes 1 token from front
        m.deposit(NetPath("net", "busy"), Token())  # appends token to place
        m.seed(NetPath("net", "data"), payload)     # replaces with Token(payload)

        m.token_counts()  # {NetPath("net", "idle"): 1, NetPath("net", "busy"): 1}
    """

    @classmethod
    def from_counts(cls, counts: dict[NetPath, int]) -> Marking:
        """Create from {path: int} initial marking."""
        return cls({path: (Token(),) * count for path, count in counts.items()})

    def copy(self) -> Marking:
        return Marking(self)  # shallow copy, tuples are immutable

    def token_counts(self) -> dict[NetPath, int]:
        return {k: len(v) for k, v in self.items() if v}

    def consume(self, place, weight) -> list[Token]:
        """Pop weight tokens from front. Mutates self."""
        queue = self.get(place)
        consumed = list(queue[:weight])
        remaining = queue[weight:]
        if remaining:
            self[place] = remaining
        else:
            self.pop(place, None)
        return consumed

    def seed(self, place, *objects) -> None:
        """Replace a place's tokens with a single colored token wrapping the given objects."""
        self[place] = (Token(*objects),)

    def deposit(self, place, token):
        """Append token to place queue. Mutates self."""
        self[place] = self.get(place) + (token,)

    def get(self, place, default=()):
        """Override to default to empty tuple."""
        return super().get(place, default)

    def peek(self, place, weight=1) -> list[Token]:
        """Front tokens without consuming."""
        return list(self.get(place)[:weight])


class ArcIndex(dict):
    """dict[NetPath, list[tuple[NetPath, ArcDef]]] with arc operations."""

    def get(self, transition, default=None):
        """Override to default to empty list."""
        return super().get(transition, default if default is not None else [])

    def all_satisfied(self, transition, marking) -> bool:
        """All arcs for this transition satisfied?"""
        return all(arc.is_satisfied(len(marking.get(place_path))) for place_path, arc in self.get(transition))

    def peek_tokens(self, transition, marking) -> list[Token]:
        """Peek at input tokens (for guard eval). Normal + read arcs only."""
        result = []
        for place_path, arc in self.get(transition):
            if arc.kind in (ArcKind.NORMAL, ArcKind.READ):
                result.extend(marking.peek(place_path, arc.weight))
        return result

    def consume(self, transition, marking) -> list[Token]:
        """Consume (normal) or peek (read) based on arc kind."""
        consumed = []
        for place_path, arc in self.get(transition):
            if arc.kind == ArcKind.NORMAL:
                consumed.extend(marking.consume(place_path, arc.weight))
            elif arc.kind == ArcKind.READ:
                consumed.extend(marking.peek(place_path, arc.weight))
        return consumed

    def deposit(self, transition, marking, token):
        """Deposit token to all output places."""
        for place_path, arc in self.get(transition):
            marking.deposit(place_path, token)


class CallableMap(dict):
    """Registry of {name: (fn, params)} with type-aware extraction."""

    def __init__(self, funcs=None):
        super().__init__()
        for name, fn in (funcs or {}).items():
            try:
                hints = get_type_hints(fn)
            except Exception:
                logger.warning("get_type_hints failed for %s", name, exc_info=True)
                hints = {}
            params = {pname: hints.get(pname) for pname in inspect.signature(fn).parameters if pname != "self"}
            logger.debug("CallableMap registered %s: params=%s", name, params)
            self[name] = (fn, params)

    def resolve(self, name, consumed_tokens):
        """Return (fn, kwargs) with types extracted from consumed tokens."""
        fn, params = self[name]
        kwargs = {}
        for pname, expected in params.items():
            if expected is None:
                continue

            if get_origin(expected) is list:
                # list[TransferResult] → collect all matches
                inner = get_args(expected)[0]
                matches = [v for t in consumed_tokens if (v := t.get(inner)) is not None]
                if matches:
                    kwargs[pname] = matches
            else:
                # TransferResult → first match
                for token in consumed_tokens:
                    val = token.get(expected)
                    if val is not None:
                        kwargs[pname] = val
                        break
                else:
                    available = [list(t.typemap.keys()) for t in consumed_tokens]
                    raise TypeError(
                        f"resolve({name}): param '{pname}' expects {expected} "
                        f"but not found in tokens; available types: {available}"
                    )
        return fn, kwargs
