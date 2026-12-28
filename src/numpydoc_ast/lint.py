"""Check docstrings against the code they document, and fix what is certain.

Files are read, never imported.
"""

from __future__ import annotations

import ast
import difflib
import re
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass

from .nodes import Block, Docstring, Parameter, ParameterSection, Position, Section, Text, TypeSpec
from .parser import KNOWN_SECTIONS, canonical_name, parse
from .source import SourceDocstring, parse_source

#: Every rule, and whether it is on by default.
RULES = {
    "wrong-default": True,
    "misspelled-parameter": True,
    "misspelled-section": True,
    "missing-blank-line": True,
    "missing-stars": True,
    "missing-space-before-colon": True,
    "underline-length": True,
    "none-default": False,
    "required-but-optional": False,
    "unknown-parameter": False,
    "undocumented-parameter": False,
}
DEFAULT_RULES = frozenset(rule for rule, enabled in RULES.items() if enabled)

#: Placeholders that a function replaces with the documented default.
_PLACEHOLDERS = (None, "warn", "deprecated")
#: Headings that other styles use for Parameters.
_PARAMETER_ALIASES = ("Arguments", "Args")
_IGNORE = re.compile(r"#\s*numpydoc-ast:\s*ignore(?:\[(?P<rules>[^\]]*)\])?")

_Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class Edit:
    """Replace ``[start:end]`` on one line of the file (all 0-based)."""

    line: int
    start: int
    end: int
    text: str


#: Empty when a person has to decide.
_Fix = tuple[Edit, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    rule: str
    message: str
    #: 0-based position in the file.
    position: Position
    #: What to change, or empty when a person has to decide.
    fix: tuple[Edit, ...] = ()


def check_source(
    source: str,
    rules: Collection[str] = DEFAULT_RULES,
    parse: Callable[[str], Docstring] = parse,
) -> list[Finding]:
    """Check every docstring of a Python file, in file order."""
    lines = source.split("\n")
    findings = []
    for item in parse_source(source, parse):
        if item.file_position(Position(0, 0)) is not None:
            ignored = _ignored_rules(item, lines)
            checker = _Checker(item, lines)
            findings += [f for f in checker.run() if f.rule in rules and f.rule not in ignored]
    return sorted(findings, key=lambda finding: finding.position)


def fix_source(
    source: str,
    rules: Collection[str] = DEFAULT_RULES,
    parse: Callable[[str], Docstring] = parse,
) -> tuple[str, list[Finding], list[Finding]]:
    """Apply every available fix.

    Returns
    -------
    source : str
        The new source.  Only docstrings differ from the original.
    fixed : list of Finding
        What was fixed.
    left : list of Finding
        What needs a person.
    """
    original = source
    fixed: list[Finding] = []
    left = check_source(source, rules, parse)
    # A fix can uncover another problem, such as below a repaired heading.
    for _ in range(5):
        edits: list[Edit] = []
        for finding in left:
            if finding.fix and not any(_overlap(a, b) for a in finding.fix for b in edits):
                edits += finding.fix
                fixed.append(finding)
        if not edits:
            break
        lines = source.split("\n")
        for edit in sorted(edits, key=lambda e: (e.line, e.start), reverse=True):
            line = lines[edit.line]
            lines[edit.line] = line[: edit.start] + edit.text + line[edit.end :]
        source = "\n".join(lines)
        left = check_source(source, rules, parse)
    if fixed and _code_only(source) != _code_only(original):
        raise RuntimeError("a fix would have changed code outside docstrings")
    return source, fixed, left


def _all(*fixes: _Fix) -> _Fix:
    """Combine fixes that only make sense together."""
    return tuple(edit for fix in fixes for edit in fix) if all(fixes) else ()


def _overlap(a: Edit, b: Edit) -> bool:
    return a.line == b.line and a.start <= b.end and b.start <= a.end


def _code_only(source: str) -> str:
    """The syntax tree with every docstring emptied."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, _Function)) and (
            ast.get_docstring(node, clean=False) is not None
        ):
            node.body[0] = ast.Pass()
    return ast.dump(tree)


def _ignored_rules(item: SourceDocstring, lines: list[str]) -> Collection[str]:
    """Rules turned off by a comment after the closing quotes."""
    literal = item.node.body[0]
    if literal.end_lineno is None or literal.end_col_offset is None:
        return ()
    rest = lines[literal.end_lineno - 1].encode()[literal.end_col_offset :].decode()
    match = _IGNORE.search(rest)
    if match is None:
        return ()
    if match["rules"] is None:
        return RULES
    return {rule.strip() for rule in match["rules"].split(",")}


class _Checker:
    """Checks for one docstring."""

    def __init__(self, item: SourceDocstring, lines: list[str]) -> None:
        self.item = item
        self.doc = item.docstring
        self.text = item.text.split("\n")
        self.lines = lines
        self.is_method = item.owner is not None

    def run(self) -> Iterator[Finding]:
        function = _described_function(self.item)
        yield from self.check_headings(function)
        if function is not None:
            yield from self.check_parameters(function)

    def place(self, position: Position) -> Position:
        place = self.item.file_position(position)
        assert place is not None
        return place

    def replace(self, node: Text | TypeSpec, text: str, start: int = 0, end: int = -1) -> _Fix:
        """Replace ``[start:end]`` of a node, by default all of it."""
        (row, column), (_, stop) = node.span
        return self.edit(row, column + start, stop if end < 0 else column + end, text)

    def edit(self, row: int, start: int, end: int, text: str) -> _Fix:
        """Replace part of a docstring line, if the file has it in the same form."""
        first = self.place(Position(row, start))
        old = self.text[row][start:end]
        if self.lines[first.line][first.column : first.column + len(old)] != old:
            return ()
        literal = self.item.node.body[0]
        source = self.lines[literal.lineno - 1].encode()[literal.col_offset :].decode()
        quote = source.lstrip("rRuU")[:3]
        if quote not in ('"""', "'''"):
            if quote[0] in text or "\n" in text:
                return ()
        elif text.endswith(quote[0]) and row == len(self.text) - 1 and end == len(self.text[row]):
            return ()
        return (Edit(first.line, first.column, first.column + len(old), text),)

    # Headings

    def check_headings(self, function: _Function | None) -> Iterator[Finding]:
        for diagnostic in self.doc.diagnostics:
            if diagnostic.code == "underline-length":
                title, below = diagnostic.span
                line = self.text[title.line][title.column :].strip()
                if canonical_name(line) in KNOWN_SECTIONS:
                    underline = self.text[below.line][: below.column].lstrip()
                    begin = below.column - len(underline)
                    fix = self.edit(below.line, begin, below.column, underline[0] * len(line))
                    yield Finding(diagnostic.code, diagnostic.message, self.place(title), fix)
        taken = {section.name for section in self.doc.sections}
        for section in self.doc.sections:
            # "Example 1" is a heading of its own.
            if not section.known and not re.search(r"\d", section.name):
                close = difflib.get_close_matches(section.name, KNOWN_SECTIONS, 1, 0.8)
                if close:
                    yield from self.rename_section(section, close[0], taken)
                elif section.name.rstrip(":") in _PARAMETER_ALIASES and function is not None:
                    names = {n.lstrip("*") for n in _signature(function, self.is_method)}
                    first = re.match(r"\**(\w+)", section.content.text)
                    if first and first[1] in names:
                        yield from self.rename_section(section, "Parameters", taken)
        for block in (
            self.doc.summary,
            self.doc.extended_summary,
            *(section.content for section in self.doc.sections),
        ):
            yield from self.check_blank_lines(block, taken)

    def check_blank_lines(self, block: Block, taken: set[str]) -> Iterator[Finding]:
        """Find headings that numpydoc takes for text, as they follow it directly."""
        for before, title, below in zip(block.lines, block.lines[1:], block.lines[2:]):
            name, underline = canonical_name(title.text), below.text.strip()
            if (
                before.blank
                or title.indent
                or name not in KNOWN_SECTIONS
                or len(underline) < 3
                or set(underline) not in ({"-"}, {"="})
            ):
                continue
            position = self.place(title.stripped().span.start)
            fix: _Fix = ()
            if name not in taken and self.place(Position(title.row, 0)).column == 0:
                taken.add(name)
                newline = "\r\n" if self.lines[position.line].endswith("\r") else "\n"
                fix = self.edit(title.row, 0, 0, newline)
            message = f"Section {name!r} needs a blank line before it"
            yield Finding("missing-blank-line", message, position, fix)

    def rename_section(self, section: Section, name: str, taken: set[str]) -> Iterator[Finding]:
        if section.underline is None:
            return
        fix: _Fix = ()
        # numpydoc rejects a docstring that has the same section twice.
        if name not in taken:
            taken.add(name)
            underline = section.underline.value[0] * len(name)
            fix = _all(
                self.replace(section.title, name), self.replace(section.underline, underline)
            )
        message = f"Section {section.title.value!r} should be {name!r}"
        yield Finding("misspelled-section", message, self.place(section.title.span.start), fix)

    # Parameters

    def check_parameters(self, function: _Function) -> Iterator[Finding]:
        sections = [
            section
            for section in self.doc.sections
            if isinstance(section, ParameterSection)
            and section.name in ("Parameters", "Other Parameters")
        ]
        if not sections:
            return
        actual = _signature(function, self.is_method)
        known = {name.lstrip("*") for name in actual}
        starred = {name.lstrip("*"): name for name in actual if name.startswith("*")}

        documented: list[tuple[Text, Parameter]] = []
        for section in sections:
            for parameter in section.items:
                broken = _missing_space(parameter, known)
                if broken is None:
                    documented += [(name, parameter) for name in parameter.names]
                    continue
                known_names, colon = broken
                yield Finding(
                    "missing-space-before-colon",
                    f"Parameter {parameter.header.value!r} has no space before the colon",
                    self.place(parameter.header.span.start),
                    self.replace(parameter.header, " ", colon, colon),
                )
                known -= known_names

        names = {name.value.lstrip("*") for name, _ in documented}
        missing = [n for n in actual if n.lstrip("*") in known - names and not n.startswith("_")]
        if names - known:  # these document what **kwargs takes
            missing = [n for n in missing if not n.startswith("**")]
        # Decorators and **kwargs both accept names that are not in the signature.
        closed = not function.decorator_list and not any(n.startswith("**") for n in actual)
        for name, parameter in documented:
            if name.value in actual:
                yield from self.check_default(name.value, parameter, actual[name.value])
            elif right := starred.get(name.value.lstrip("*")):
                message = f"{name.value!r} should be {right!r}"
                where = self.place(name.span.start)
                yield Finding("missing-stars", message, where, self.replace(name, right))
            elif name.value.lstrip("*") not in known and closed and name.value.isidentifier():
                yield from self.check_unknown(name, missing)
        if missing:
            yield Finding(
                "undocumented-parameter",
                f"Not documented: {', '.join(missing)}",
                self.place(sections[0].title.span.start),
            )

    def check_unknown(self, name: Text, missing: list[str]) -> Iterator[Finding]:
        where = self.place(name.span.start)
        close = difflib.get_close_matches(name.value, missing, 1, 0.8)
        if not close:
            message = f"{name.value!r} is not a parameter"
            yield Finding("unknown-parameter", message, where)
            return
        right = close[0]
        missing.remove(right)
        fix: _Fix = ()
        # "x_min" may well be a leftover, not a misspelling of "y_min".
        if len(name.value) != len(right) or sorted(name.value) == sorted(right):
            fix = self.replace(name, right)
            if fix:
                fix += tuple(self.rename_mentions(name.value, right))
        message = f"{name.value!r} should be {right!r}"
        yield Finding("misspelled-parameter", message, where, fix)

    def rename_mentions(self, wrong: str, right: str) -> Iterator[Edit]:
        """Follow a rename in the names that the docstring quotes in backticks."""
        literal = self.item.node.body[0]
        origin = self.place(Position(0, 0))
        for row in range(origin.line, literal.end_lineno or origin.line):
            start = origin.column if row == origin.line else 0
            for match in re.compile(f"(?<=`){re.escape(wrong)}(?=`)").finditer(
                self.lines[row], start
            ):
                yield Edit(row, *match.span(), right)

    def check_default(
        self, name: str, parameter: Parameter, default: ast.expr | None
    ) -> Iterator[Finding]:
        type_ = parameter.type
        if type_ is None:
            return
        where = self.place(type_.span.start)
        if default is None:
            if type_.optional or type_.default is not None:
                message = f"{name!r} is required but documented as optional"
                yield Finding("required-but-optional", message, where)
            return
        if type_.default is None:
            return
        text = type_.default.strip("`")
        documented, actual = _literal(text), _literal(ast.unparse(default))
        if documented is None or actual is None or _same(documented[0], actual[0]):
            return
        value = actual[0]
        if any(value is p or (p is not None and value == p) for p in _PLACEHOLDERS):
            message = f"{name!r} defaults to {value!r}, documented as {text}"
            yield Finding("none-default", message, where)
            return
        right = self.source_of(default)
        if isinstance(value, str) and text[0] in "'\"" and text[0] not in right[1:-1]:
            right = text[0] + right[1:-1] + text[0]
        fix: _Fix = ()
        # A line with several names documents a default for each of them.
        if len(parameter.names) == 1 and _allowed(right, type_):
            fix = self.fix_default(type_, text, right)
        yield Finding("wrong-default", f"{name!r} defaults to {right}, not {text}", where, fix)

    def source_of(self, node: ast.expr) -> str:
        """An expression as written, or normalised if it spans several lines."""
        if node.end_lineno == node.lineno:
            line = self.lines[node.lineno - 1].encode()
            return line[node.col_offset : node.end_col_offset].decode()
        return ast.unparse(node)

    def fix_default(self, type_: TypeSpec, wrong: str, right: str) -> _Fix:
        if "\\" in right or '"""' in right or "'''" in right:
            return ()
        pattern = rf"\bdefaults?\b\s*(?:is\b|to\b|[:=])?\s*`*({re.escape(wrong)})(?![\w.])"
        matches = list(re.finditer(pattern, type_.text, re.I))
        if len(matches) != 1:
            return ()
        return self.replace(type_, right, *matches[0].span(1))


def _described_function(item: SourceDocstring) -> _Function | None:
    """The function whose parameters a docstring lists: for a class, its constructor."""
    if isinstance(item.node, _Function):
        return item.node
    for name in ("__init__", "__new__"):
        for node in reversed(item.node.body):
            if isinstance(node, _Function) and node.name == name:
                return node if isinstance(item.node, ast.ClassDef) else None
    return None


def _signature(function: _Function, is_method: bool) -> dict[str, ast.expr | None]:
    """Parameter names, with their stars, and default values."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    static = any(
        isinstance(d, ast.Name) and d.id == "staticmethod" for d in function.decorator_list
    )
    no_default: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    pairs = list(zip([a.arg for a in positional], no_default + args.defaults))
    if (is_method or function.name in ("__init__", "__new__")) and not static:
        pairs = pairs[1:]
    if args.vararg:
        pairs.append((f"*{args.vararg.arg}", None))
    pairs += zip([a.arg for a in args.kwonlyargs], args.kw_defaults)
    if args.kwarg:
        pairs.append((f"**{args.kwarg.arg}", None))
    return dict(pairs)


def _missing_space(parameter: Parameter, known: set[str]) -> tuple[set[str], int] | None:
    """The names and colon offset of a ``name: type`` line, if the names are real."""
    if parameter.type is not None:
        return None
    before, colon, _ = parameter.header.value.partition(": ")
    names = {name.strip().lstrip("*") for name in before.split(",")}
    return (names, len(before)) if colon and names <= known else None


def _allowed(value: str, type_: TypeSpec) -> bool:
    """Whether a default is among the documented choices, if there are any."""
    options = {part.strip() for choice in type_.choices for part in re.split(r"\s+or\s+", choice)}
    return not any(_literal(option) for option in options) or value in options


def _literal(text: str) -> tuple[object] | None:
    try:
        return (ast.literal_eval(text),)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return None


def _same(documented: object, actual: object) -> bool:
    if isinstance(documented, str):  # reStructuredText needs "\*" for a star
        documented = documented.replace("\\", "")
        actual = actual.replace("\\", "") if isinstance(actual, str) else actual
    return documented == actual
