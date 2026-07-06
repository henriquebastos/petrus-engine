#!/usr/bin/env python
"""
CLI entry point for Petrus schema tooling.

Usage:
    python -m petrus.cli gen-stub MODULE [-o out.pyi]
    python -m petrus.cli gen-json-schema [-o out.json]
"""

# Python imports
import argparse
import importlib
import json
import sys
from pathlib import Path

# Internal imports
from petrus.cli.stubgen import generate_stub
from petrus.schema import FlatNetFile


def cmd_gen_stub(args):
    """Generate .pyi stub from a net module."""
    mod = importlib.import_module(args.module)
    args.outfile.write(generate_stub(mod.SCHEMA))


def cmd_gen_json_schema(args):
    """Generate JSON Schema from the Pydantic FlatNetFile model."""
    schema = FlatNetFile.model_json_schema()
    comment = "Generated — do not edit by hand. Regenerate with: python -m petrus.cli gen-json-schema"
    schema = {"$comment": comment, **schema}
    Path(args.outfile).write_text(json.dumps(schema, indent=2, sort_keys=False) + "\n")
    print(f"  {args.outfile}")


def parse(argv=None):
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(prog="petrus-cli", description="Petrus schema tools.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("gen-stub", help="Generate .pyi stub from a net module")
    p.add_argument("module", help="Dotted module path with SCHEMA attribute")
    p.add_argument("-o", "--outfile", type=argparse.FileType("w"), default=sys.stdout, help="Output .pyi file")
    p.set_defaults(func=cmd_gen_stub)

    p = sub.add_parser("gen-json-schema", help="Generate JSON Schema from Pydantic FlatNetFile model")
    p.add_argument(
        "-o",
        "--outfile",
        default="src/petrus/net_file_schema.json",
        help="Output .json file (default: net_file_schema.json)",
    )
    p.set_defaults(func=cmd_gen_json_schema)

    return parser.parse_args(argv)


def cli(argv=None):
    """Entry point for the CLI."""
    args = parse(argv)
    args.func(args)


if __name__ == "__main__":
    cli()
