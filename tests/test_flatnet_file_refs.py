"""Tests for the FlatNetFile source DTO."""

# Pip imports
import pytest

# Internal imports
from petrus.schema import FlatNetFile, RefEntry
from petrus.types import NetPath


class TestFlatNetFileRefs:
    def test_from_filename_reads_json(self, tmp_path):
        """FlatNetFile.from_filename reads and parses one v2 JSON file."""
        source = FlatNetFile(net="main")
        source_path = tmp_path / "main.json"
        source_path.write_text(source.to_json())

        assert FlatNetFile.from_filename(source_path) == source

    def test_ref_keys_are_netpaths_after_validation(self):
        """FlatNetFile refs keys are NetPath values, not raw strings."""
        source = FlatNetFile(net="main", refs={"leg.sub": RefEntry(ref="./lib.json")})

        assert list(source.refs) == [NetPath("leg", "sub")]

    def test_ref_keys_serialize_as_strings(self):
        """FlatNetFile refs remain string-keyed in JSON payloads."""
        source = FlatNetFile(net="main", refs={NetPath("leg", "sub"): RefEntry(ref="./lib.json")})

        assert source.model_dump(mode="json")["refs"] == {"leg.sub": {"ref": "./lib.json"}}

    def test_empty_ref_mount_netpath_is_rejected(self):
        """FlatNetFile rejects empty ref mount NetPaths at the DTO boundary."""
        with pytest.raises(ValueError, match="Empty mount NetPath"):
            FlatNetFile(net="main", refs={"": RefEntry(ref="./lib.json")})
