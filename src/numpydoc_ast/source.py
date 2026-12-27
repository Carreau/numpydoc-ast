"""Find and parse the docstrings of a Python file without importing it."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass

from .nodes import Docstring, Position
from .parser import parse

_LITERAL = re.compile(r"[rRuU]?('''|\"\"\"|'|\")(.*)\1$", re.S)


@dataclass(frozen=True, slots=True)
class SourceDocstring:
    #: Dotted name inside the module, empty for the module itself.
    name: str
    docstring: Docstring
    #: Where the text starts in the file, or None if escapes or implicit
    #: concatenation mean that positions cannot be mapped.
    origin: Position | None

    def file_position(self, position: Position) -> Position | None:
        """Convert a docstring position into a 0-based position in the file."""
        if self.origin is None:
            return None
        column = position.column + (self.origin.column if position.line == 0 else 0)
        return Position(self.origin.line + position.line, column)


def parse_source(source: str) -> Iterator[SourceDocstring]:
    """Yield every docstring in ``source``, in file order."""
    lines = source.splitlines()
    pending: list[tuple[str, ast.AST]] = [("", ast.parse(source))]
    while pending:
        name, node = pending.pop()
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            text = ast.get_docstring(node, clean=False)
            if text is not None:
                literal = node.body[0].value  # type: ignore[attr-defined]
                yield SourceDocstring(name, parse(text), _origin(source, lines, literal, text))
        children = []
        for child in ast.iter_child_nodes(node):
            own = getattr(child, "name", None) if isinstance(child, ast.stmt) else None
            children.append((f"{name}.{own}".lstrip(".") if own else name, child))
        pending.extend(reversed(children))


def _origin(source: str, lines: list[str], node: ast.expr, text: str) -> Position | None:
    match = _LITERAL.match(ast.get_source_segment(source, node) or "")
    if match is None or match[2] != text:
        return None
    # ast counts columns in UTF-8 bytes.
    row = node.lineno - 1
    column = len(lines[row].encode()[: node.col_offset].decode())
    return Position(row, column + match.start(2))
