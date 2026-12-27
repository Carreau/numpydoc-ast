"""The tree produced by :func:`numpydoc_ast.parse`.

Every node knows where it came from.  Positions are 0-based ``(line, column)``
pairs into the text given to ``parse``, and columns count characters.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, fields, is_dataclass
from typing import Any, ClassVar, NamedTuple


class Position(NamedTuple):
    line: int
    column: int


class Span(NamedTuple):
    """A half-open source range."""

    start: Position
    end: Position


@dataclass(frozen=True, slots=True)
class Line:
    """A source line, or the part of it left once indentation is removed."""

    text: str
    row: int
    column: int = 0

    @property
    def blank(self) -> bool:
        return not self.text.strip()

    @property
    def indent(self) -> int:
        return len(self.text) - len(self.text.lstrip())

    def drop(self, count: int) -> Line:
        """The line without its first ``count`` characters."""
        return Line(self.text[count:], self.row, self.column + count)

    def slice(self, start: int, end: int) -> Text:
        """The fragment ``[start:end]``, without surrounding whitespace."""
        raw = self.text[start:end]
        start += len(raw) - len(raw.lstrip())
        value = raw.strip()
        begin = Position(self.row, self.column + start)
        return Text(value, Span(begin, Position(self.row, begin.column + len(value))))

    def stripped(self) -> Text:
        return self.slice(0, len(self.text))


@dataclass(frozen=True, slots=True)
class Text:
    """A fragment of a single source line."""

    value: str
    span: Span

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class Block:
    """Consecutive lines of reStructuredText with common indentation removed.

    Blank lines are kept as written, so a block is a faithful excerpt.
    """

    lines: tuple[Line, ...] = ()

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def span(self) -> Span | None:
        if not self.lines:
            return None
        first, last = self.lines[0], self.lines[-1]
        return Span(
            Position(first.row, first.column),
            Position(last.row, last.column + len(last.text)),
        )

    def source_position(self, line: int, column: int) -> Position:
        """Map a position inside ``self.text`` to one in the parsed source."""
        origin = self.lines[line]
        return Position(origin.row, origin.column + column)

    def __bool__(self) -> bool:
        return bool(self.lines)

    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A problem found while parsing.  Parsing itself never fails."""

    code: str
    severity: str  # "error" or "warning"
    message: str
    span: Span


@dataclass(frozen=True, slots=True)
class TypeSpec:
    """A type line.

    ``text`` is what the author wrote.  The other fields are a best-effort
    reading of numpydoc's conventions, since type lines are free text.
    """

    text: str
    span: Span
    #: The type with ``optional``, the default and the shape removed.
    expression: str = ""
    #: ``expression`` split on "or" and "|".
    alternatives: tuple[str, ...] = ()
    #: Members of a ``{'a', 'b'}`` set.
    choices: tuple[str, ...] = ()
    optional: bool = False
    default: str | None = None
    shape: str | None = None

    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True, slots=True)
class Parameter:
    """An entry of Parameters, Returns, Raises, Attributes and the like."""

    header: Text
    names: tuple[Text, ...]
    type: TypeSpec | None
    description: Block


@dataclass(frozen=True, slots=True)
class Reference:
    """A See Also target, such as ``func`` or ``:meth:`func```."""

    name: str
    role: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class SeeAlsoItem:
    references: tuple[Reference, ...]
    description: Block


@dataclass(frozen=True, slots=True)
class Citation:
    """A ``.. [label] text`` entry."""

    label: Text
    body: Block


@dataclass(frozen=True, slots=True)
class Prose:
    kind: ClassVar[str] = "prose"
    body: Block


@dataclass(frozen=True, slots=True)
class CodeExample:
    """One ``>>>`` statement, prompts removed, and its expected output."""

    kind: ClassVar[str] = "code"
    source: Block
    output: Block


@dataclass(frozen=True, slots=True)
class Section:
    """A section holding free text; also the base of the other sections.

    ``name`` is the canonical spelling, ``title`` is what the author wrote.
    """

    kind: ClassVar[str] = "text"
    name: str
    title: Text
    underline: Text | None
    content: Block
    known: bool


@dataclass(frozen=True, slots=True)
class ParameterSection(Section):
    kind: ClassVar[str] = "parameters"
    items: tuple[Parameter, ...] = ()


@dataclass(frozen=True, slots=True)
class SeeAlsoSection(Section):
    kind: ClassVar[str] = "see_also"
    items: tuple[SeeAlsoItem, ...] = ()


@dataclass(frozen=True, slots=True)
class ReferencesSection(Section):
    kind: ClassVar[str] = "references"
    items: tuple[Citation, ...] = ()


@dataclass(frozen=True, slots=True)
class ExamplesSection(Section):
    kind: ClassVar[str] = "examples"
    items: tuple[Prose | CodeExample, ...] = ()


@dataclass(frozen=True, slots=True)
class IndexSection(Section):
    """The legacy ``.. index::`` block."""

    kind: ClassVar[str] = "index"
    default: str = ""
    entries: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class Deprecation:
    """A ``.. deprecated:: version`` directive before the first section."""

    version: Text
    body: Block


@dataclass(frozen=True, slots=True)
class Docstring:
    signatures: tuple[Block, ...]
    summary: Block
    extended_summary: Block
    deprecated: Deprecation | None
    sections: tuple[Section, ...]
    diagnostics: tuple[Diagnostic, ...]

    def __getitem__(self, name: str) -> Section:
        """The first section with this canonical name."""
        for section in self.sections:
            if section.name == name:
                return section
        raise KeyError(name)

    def __contains__(self, name: object) -> bool:
        return any(section.name == name for section in self.sections)

    def __iter__(self) -> Iterator[Section]:
        return iter(self.sections)

    def to_dict(self, *, spans: bool = False) -> dict[str, Any]:
        """The tree as plain, JSON-serialisable data."""
        plain: dict[str, Any] = _plain(self, spans)
        return plain


def _plain(node: Any, spans: bool) -> Any:
    if isinstance(node, Span):
        return [list(node.start), list(node.end)]
    if isinstance(node, (tuple, list)):
        return [_plain(item, spans) for item in node]
    if isinstance(node, Block):
        return {"text": node.text, "span": _plain(node.span, spans)} if spans else node.text
    if isinstance(node, Text) and not spans:
        return node.value
    if is_dataclass(node):
        out = {"kind": node.kind} if hasattr(node, "kind") else {}
        for field in fields(node):
            if field.name != "span" or spans or isinstance(node, Diagnostic):
                out[field.name] = _plain(getattr(node, field.name), spans)
        return out
    return node
