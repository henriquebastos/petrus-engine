"""
Format Petrus net JSON files.

Usage:
    python -m petrus.cli.format_json myapp/workflows/order/nets/net_*.json
    python -m petrus.cli.format_json --fail-on-change nets/net_*.json
    cat myapp/workflows/order/nets/net_payment.json | python -m petrus.cli.format_json
    python -m petrus.cli.format_json --infile input.json --outfile output.json
"""

# Python imports
import argparse
import json
import sys
from pathlib import Path

# Internal imports
from petrus.schema import FlatNetFile


INDENT_DEFAULT = 2
MAX_INLINE_DEFAULT = 120


def reformat_content(
    content: str,
    *,
    indent: int = INDENT_DEFAULT,
    max_inline: int = MAX_INLINE_DEFAULT,
) -> tuple[bool, str]:
    """Pure transform: return (changed, formatted_content)."""
    raw = json.loads(content)
    net_file = FlatNetFile.model_validate(raw)
    formatted = net_file.to_json(indent=indent, max_inline=max_inline)
    return formatted != content, formatted


def parse(argv=None):
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Format Petrus net JSON files.")
    parser.add_argument("paths", nargs="*", type=Path, help="JSON file paths to format in-place")
    parser.add_argument(
        "--infile",
        type=argparse.FileType("r"),
        default=sys.stdin,
        help="Single-file input stream (default: stdin; ignored when paths are provided)",
    )
    parser.add_argument(
        "--outfile",
        type=argparse.FileType("w"),
        default=sys.stdout,
        help="Single-file output stream (default: stdout; ignored when paths are provided)",
    )
    parser.add_argument(
        "--indent",
        type=int,
        default=INDENT_DEFAULT,
        help=f"Indent size (default: {INDENT_DEFAULT})",
    )
    parser.add_argument(
        "--max-inline",
        type=int,
        default=MAX_INLINE_DEFAULT,
        help=f"Max chars for one-line objects/lists (default: {MAX_INLINE_DEFAULT})",
    )
    parser.add_argument(
        "--fail-on-change",
        action="store_const",
        const=1,
        default=0,
        help="Exit with code 1 when any input is reformatted",
    )
    return parser.parse_args(argv)


def cli(argv=None):
    """Run formatter. With paths: format in-place. Without paths: stream mode."""
    args = parse(argv)

    targets = (
        [(str(path), path.read_text, path.write_text) for path in args.paths]
        if args.paths
        else [(getattr(args.infile, "name", "<stdin>"), args.infile.read, args.outfile.write)]
    )

    changed = []
    for label, read, write in targets:
        has_changed, formatted = reformat_content(read(), indent=args.indent, max_inline=args.max_inline)
        if not has_changed:
            continue

        changed.append(label)
        write(formatted)

    if changed and args.paths:
        for label in changed:
            print(f"reformatted: {label}")

    exit_code = args.fail_on_change if changed else 0
    sys.exit(exit_code)


if __name__ == "__main__":
    cli()
