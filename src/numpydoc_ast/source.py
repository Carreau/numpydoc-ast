"""Find and parse the docstrings of a Python file without importing it."""

from __future__ import annotations

import ast
import re
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .nodes import Docstring, Position
from .parser import parse

_LITERAL = re.compile(r"(?P<prefix>[rRuU]?)('''|\"\"\"|'|\")(?P<body>(?:\\.|(?!\2).)*)\2$", re.S)
#: What one or more characters of the text can be written as.
_PIECE = re.compile(
    r"\\(?:\r?\n|N\{[^}]*\}|x[\da-fA-F]{2}|u[\da-fA-F]{4}|U[\da-fA-F]{8}|[0-7]{1,3}|.)|\r\n|.", re.S
)


@dataclass(frozen=True, slots=True)
class SourceDocstring:
    #: Dotted name inside the module, empty for the module itself.
    name: str
    #: The text, after escape sequences are replaced.
    text: str
    docstring: Docstring
    #: Where the text starts in the file, or None if it is not in the file as is,
    #: because of escape sequences or implicit concatenation.
    origin: Position | None
    #: The documented module, class or function.
    node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
    #: The class whose body holds ``node`` directly, for methods.
    owner: ast.ClassDef | None
    #: With escape sequences, where each character of each line is in the file.
    #: Lines have one more item, for their end.
    places: tuple[tuple[Position, ...], ...] | None = None

    def file_position(self, position: Position) -> Position | None:
        """Convert a docstring position into a 0-based position in the file.

        The result is None for implicitly concatenated strings.
        """
        if self.places is not None:
            return self.places[position.line][position.column]
        if self.origin is None:
            return None
        column = position.column + (self.origin.column if position.line == 0 else 0)
        return Position(self.origin.line + position.line, column)


def parse_source(
    source: str, parse: Callable[[str], Docstring] = parse
) -> Iterator[SourceDocstring]:
    """Yield every docstring in ``source``, in file order."""
    lines = source.split("\n")
    pending: list[tuple[str, ast.AST, ast.ClassDef | None]] = [("", ast.parse(source), None)]
    while pending:
        name, node, owner = pending.pop()
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            text = ast.get_docstring(node, clean=False)
            if text is not None:
                literal = node.body[0].value  # type: ignore[attr-defined]
                origin, places = _locate(lines, literal, text)
                yield SourceDocstring(name, text, parse(text), origin, node, owner, places)
        children = []
        for child in ast.iter_child_nodes(node):
            own = getattr(child, "name", None) if isinstance(child, ast.stmt) else None
            inside = node if isinstance(node, ast.ClassDef) else None
            children.append((f"{name}.{own}".lstrip(".") if own else name, child, inside))
        pending.extend(reversed(children))


def _locate(
    lines: list[str], node: ast.expr, text: str
) -> tuple[Position | None, tuple[tuple[Position, ...], ...] | None]:
    """The ``origin`` and ``places`` of a docstring."""
    match = _LITERAL.match(_segment(lines, node))
    if match is None:
        return None, None
    # ast counts columns in UTF-8 bytes.
    row = node.lineno - 1
    column = len(lines[row].encode()[: node.col_offset].decode())
    origin = Position(row, column + match.start("body"))
    # The parser turns Windows line endings into "\n".
    if match["body"].replace("\r\n", "\n") == text:
        return origin, None
    if match["prefix"] in ("r", "R"):
        return None, None
    return None, _places(match["body"], origin, text)


def _segment(lines: list[str], node: ast.expr) -> str:
    """The source of ``node``; `ast.get_source_segment` splits the whole file each time."""
    assert node.end_lineno is not None and node.end_col_offset is not None
    # ast counts columns in UTF-8 bytes.
    first, last = lines[node.lineno - 1].encode(), lines[node.end_lineno - 1].encode()
    if node.lineno == node.end_lineno:
        return first[node.col_offset : node.end_col_offset].decode()
    middle = lines[node.lineno : node.end_lineno - 1]
    return "\n".join(
        (first[node.col_offset :].decode(), *middle, last[: node.end_col_offset].decode())
    )


def _places(body: str, origin: Position, text: str) -> tuple[tuple[Position, ...], ...] | None:
    row, column = origin
    decoded = []
    places: list[list[Position]] = [[]]
    for match in _PIECE.finditer(body):
        piece = match[0]
        value = _unescape(piece)
        for offset, character in enumerate(value):
            # An unknown escape such as "\d" stays as it is, so it has two characters.
            places[-1].append(Position(row, column + offset))
            if character == "\n":
                places.append([])
        decoded.append(value)
        if piece.endswith("\n"):
            row, column = row + 1, 0
        else:
            column += len(piece)
    places[-1].append(Position(row, column))
    if "".join(decoded) != text:
        return None
    return tuple(map(tuple, places))


def _unescape(piece: str) -> str:
    if piece[0] != "\\":
        return "\n" if piece == "\r\n" else piece
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        value: str = ast.literal_eval(f'"""{piece}"""')
    return value
