"""Tests for Petrus compact JSON formatting."""

# Internal imports
from petrus.json_formatter import compact_json


class TestCompactJson:
    def test_orders_root_and_nested_keys(self):
        data = {
            "netSchema": {"z": 0, "target": "t", "source": "s"},
            "b": 1,
            "a": 2,
        }

        result = compact_json(
            data,
            key_order=["a", "b", "netSchema"],
            item_key_order=["source", "target"],
        )

        assert result == ('{\n  "a": 2,\n  "b": 1,\n  "netSchema": {"source": "s", "target": "t", "z": 0}\n}\n')

    def test_breaks_containers_with_nested_values_into_multiple_lines(self):
        data = [{"a": 1}]

        result = compact_json(data)

        assert result == '[\n  {"a": 1}\n]\n'

    def test_converts_whole_number_floats_to_ints(self):
        data = {"a": 1.0, "b": 1.5}

        result = compact_json(data)

        assert result == '{"a": 1, "b": 1.5}\n'
