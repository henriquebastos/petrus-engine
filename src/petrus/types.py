from __future__ import annotations

# Python imports
from collections.abc import Callable
from enum import StrEnum
from typing import Any, TypeAlias


NetName: TypeAlias = str
RefFilename: TypeAlias = str
NetPathLike: TypeAlias = "NetPath | str | tuple[str, ...] | list[str]"


class NetPath(tuple):
    """
    Immutable path for navigating net hierarchies. Inherits from tuple.

    Pydantic-compatible: serializes to dot-separated string, deserializes from list/tuple/string.
    """

    SEP = "."  # Separator for string representation

    def __new__(cls, *values: str | NetPathLike) -> NetPath:
        if not values:
            return super().__new__(cls, ())

        if len(values) == 1:
            value = values[0]
            if isinstance(value, cls):
                return value
            if isinstance(value, str):
                segments = () if value == "" else tuple(value.split(cls.SEP))
            else:
                segments = tuple(value)
        else:
            segments = values

        for segment in segments:
            if cls.SEP in segment:
                raise ValueError(
                    f"NetPath segment {segment!r} must not contain the separator {cls.SEP!r}; "
                    f"pass a single dot-separated string to split on it."
                )

        return super().__new__(cls, segments)

    @classmethod
    def from_str(cls, value: str) -> NetPath:
        """Create a NetPath from a dot-separated string."""
        return cls(value)

    @classmethod
    def coerce(cls, value: NetPathLike) -> NetPath:
        """Convert a supported path-like value into a NetPath."""
        return value if isinstance(value, cls) else cls(value)

    @classmethod
    def join(cls, *segments: NetPathLike) -> NetPath:
        """Join path-like values into one NetPath."""
        path = cls()
        for segment in segments:
            path = path.append(segment)
        return path

    def append(self, suffix: NetPathLike) -> NetPath:
        """Return this path followed by suffix."""
        suffix_path = NetPath.coerce(suffix)
        return NetPath(*self, *suffix_path)

    def prepend(self, prefix: NetPathLike) -> NetPath:
        """Return prefix followed by this path."""
        prefix_path = NetPath.coerce(prefix)
        return NetPath(*prefix_path, *self)

    def startswith(self, prefix: NetPathLike) -> bool:
        """Return whether this path starts with prefix segments."""
        prefix_path = NetPath.coerce(prefix)
        return self[: len(prefix_path)] == prefix_path

    def relative_to(self, prefix: NetPathLike) -> NetPath:
        """Return this path after prefix, raising if prefix does not match."""
        prefix_path = NetPath.coerce(prefix)
        if not self.startswith(prefix_path):
            raise ValueError(f"{self!s} is not relative to {prefix_path!s}")
        return NetPath(self[len(prefix_path) :])

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: Any) -> Any:
        """Enable Pydantic to serialize/deserialize NetPath as a dot-separated string."""
        # Pip imports
        from pydantic_core import core_schema

        def _validate(value: Any) -> NetPath:
            return cls.coerce(value)

        return core_schema.no_info_plain_validator_function(
            _validate,
            serialization=core_schema.plain_serializer_function_ser_schema(
                str, info_arg=False, return_schema=core_schema.str_schema()
            ),
        )

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: Any, handler: Any) -> dict:
        return {"type": "string", "description": "Dot-separated net path (e.g. 'subnet.node_id')"}

    def __str__(self) -> str:
        return self.SEP.join(self)

    def __repr__(self) -> str:
        return f"{type(self).__name__}{tuple.__repr__(self)}"

    @property
    def head(self) -> str:
        """First path segment."""
        return self[0]

    @property
    def node_id(self) -> str:
        """Last segment is the node ID."""
        return self[-1]

    @property
    def net_path(self) -> NetPath:
        """All segments except the last (subnet path)."""
        return NetPath(self[:-1])


class Factory:
    """
    Wraps a zero-argument callable so BindingResolver calls it once per resolved path.

    Use this in handler/guard dicts to give each expanded transition its own independent
    function instance (e.g. closures that carry per-leg mutable state like an attempt counter).

    Example::

        "payment/request_transfer": Factory(handle_request_transfer_factory)

    The resolver will call ``handle_request_transfer_factory()`` once per matching transition
    instead of sharing a single closure across all of them.
    """

    def __init__(self, fn: Callable[[], Any]) -> None:
        self.fn = fn

    def __call__(self) -> Any:
        return self.fn()


class ArcKind(StrEnum):
    """
    Kind of arc connecting a place to a transition.

    - ``NORMAL`` -- consumes tokens on input, produces on output.
    - ``INHIBITOR`` -- blocks the transition when the place has tokens.
    - ``READ`` -- checks for tokens without consuming them.
    """

    NORMAL = "normal"
    INHIBITOR = "inhibitor"
    READ = "read"
