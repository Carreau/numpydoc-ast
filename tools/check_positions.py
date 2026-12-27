"""Check, on the docstrings of installed packages, that the tree is faithful.

Usage: python tools/check_positions.py PACKAGE...

Every span must select exactly the text of its node, and every non-blank
source line must appear in the tree.
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import fields, is_dataclass

from compare_upstream import corpus

from numpydoc_ast import Line, Reference, Text, TypeSpec, parse


def nodes(node):
    yield node
    if isinstance(node, tuple):
        for item in node:
            yield from nodes(item)
    elif is_dataclass(node):
        for field in fields(node):
            yield from nodes(getattr(node, field.name))


def problems(text):
    source = text.split("\n")
    tree = parse(text)
    covered = set()
    for node in nodes(tree):
        if isinstance(node, Line):
            covered.add(node.row)
            selected = source[node.row][node.column :][: len(node.text)]
            if not node.blank and selected != node.text:
                yield f"line {node}"
        elif isinstance(node, (Text, TypeSpec, Reference)):
            (row, start), (end_row, end) = node.span
            covered.add(row)
            selected = source[row][start:end]
            expected = node.name if isinstance(node, Reference) else str(node)
            if row != end_row or (
                expected not in selected if isinstance(node, Reference) else selected != expected
            ):
                yield f"{node} selects {selected!r}"
    for row, line in enumerate(source):
        if line.strip() and row not in covered:
            yield f"line {row} is lost: {line!r}"


def check(package):
    found = [(where, p) for where, text in corpus(package) for p in problems(text)]
    return package, found


if __name__ == "__main__":
    failed = False
    with ProcessPoolExecutor() as pool:
        for package, found in pool.map(check, sys.argv[1:]):
            print(f"{package}: {len(found)} problems")
            for item in found[:5]:
                print("  ", *item)
            failed |= bool(found)
    sys.exit(failed)
