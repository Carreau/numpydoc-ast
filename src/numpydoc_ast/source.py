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
    #: The documented module, class or function.
    node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
    #: The class whose body holds ``node`` directly, for methods.
    owner: ast.ClassDef | None

    def file_position(self, position: Position) -> Position | None:
        """Convert a docstring position into a 0-based position in the file."""
        if self.origin is None:
            return None
        column = position.column + (self.origin.column if position.line == 0 else 0)
        return Position(self.origin.line + position.line, column)


def parse_source(source: str) -> Iterator[SourceDocstring]:
    """Yield every docstring in ``source``, in file order."""
    lines = source.split("\n")
    pending: list[tuple[str, ast.AST, ast.ClassDef | None]] = [("", ast.parse(source), None)]
    while pending:
        name, node, owner = pending.pop()
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            text = ast.get_docstring(node, clean=False)
            if text is not None:
                literal = node.body[0].value  # type: ignore[attr-defined]
                origin = _origin(source, lines, literal, text)
                yield SourceDocstring(name, parse(text), origin, node, owner)
        children = []
        for child in ast.iter_child_nodes(node):
            own = getattr(child, "name", None) if isinstance(child, ast.stmt) else None
            inside = node if isinstance(node, ast.ClassDef) else None
            children.append((f"{name}.{own}".lstrip(".") if own else name, child, inside))
        pending.extend(reversed(children))


def _origin(source: str, lines: list[str], node: ast.expr, text: str) -> Position | None:
    match = _LITERAL.match(ast.get_source_segment(source, node) or "")
    # The parser turns Windows line endings into "\n".
    if match is None or match[2].replace("\r\n", "\n") != text:
        return None
    # ast counts columns in UTF-8 bytes.
    row = node.lineno - 1
    column = len(lines[row].encode()[: node.col_offset].decode())
    return Position(row, column + match.start(2))
