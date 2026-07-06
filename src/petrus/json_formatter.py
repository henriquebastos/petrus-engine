"""JSON formatting helpers used by Petrus net tooling."""

# Python imports
import json
from typing import Any


def compact_json(
    obj: Any,
    indent: int = 2,
    max_inline: int = 100,
    key_order: list[str] | None = None,
    item_key_order: list[str] | None = None,
) -> str:
    """
    JSON formatter that collapses short arrays and objects onto one line.

    Like ``json.dumps(indent=2)`` but any value that serializes to <= ``max_inline`` chars is kept inline.
    All dict keys are sorted alphabetically. At depth 0, ``key_order`` (if given) takes precedence.
    At depth > 0, ``item_key_order`` keys come first, then the rest alphabetically.
    """

    def sort_keys(d: dict, depth: int) -> list[tuple[str, Any]]:
        items = list(d.items())
        if depth == 0 and key_order:
            order_map = {k: i for i, k in enumerate(key_order)}
            return sorted(items, key=lambda kv: (order_map.get(kv[0], len(key_order)), kv[0]))
        if item_key_order:
            order_map = {k: i for i, k in enumerate(item_key_order)}
            return sorted(items, key=lambda kv: (order_map.get(kv[0], len(item_key_order)), kv[0]))
        return sorted(items, key=lambda kv: kv[0])

    def clean(value: Any) -> Any:
        """Recursively sort dict keys and convert whole-number floats to ints."""
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, dict):
            return {k: clean(v) for k, v in sort_keys(value, -1)}
        if isinstance(value, (list, tuple)):
            return [clean(item) for item in value]
        return value

    def has_nested(value: Any) -> bool:
        """True if a container holds other containers (don't inline these)."""
        if isinstance(value, dict):
            return any(isinstance(v, (dict, list, tuple)) for v in value.values())
        if isinstance(value, (list, tuple)):
            return any(isinstance(v, (dict, list, tuple)) for v in value)
        return False

    def format_value(value: Any, depth: int) -> str:
        cleaned = clean(value)
        compact = json.dumps(cleaned, separators=(", ", ": "), sort_keys=not item_key_order)
        if not isinstance(value, (dict, list, tuple)):
            return compact
        if len(compact) <= max_inline and not has_nested(value):
            return compact

        pad = " " * (indent * depth)
        inner_pad = " " * (indent * (depth + 1))

        if isinstance(value, (list, tuple)):
            items = [f"{inner_pad}{format_value(item, depth + 1)}" for item in value]
            return "[\n" + ",\n".join(items) + f"\n{pad}]"

        entries = sort_keys(value, depth)
        items = [f"{inner_pad}{json.dumps(k)}: {format_value(v, depth + 1)}" for k, v in entries]
        return "{\n" + ",\n".join(items) + f"\n{pad}}}"

    return format_value(obj, 0) + "\n"
