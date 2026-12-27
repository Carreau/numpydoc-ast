"""Run numpydoc itself on top of this parser.

:func:`install` replaces the parsing half of ``numpydoc.docscrape`` with
:func:`numpydoc_ast.parse`.  Rendering, introspection, validation and the
Sphinx extension stay numpydoc's own and read the converted result.
"""

from __future__ import annotations

import copy
import re
import textwrap
from typing import Any

from .nodes import (
    Block,
    Docstring,
    IndexSection,
    ParameterSection,
    Section,
    SeeAlsoSection,
)
from .parser import NAMED_SECTIONS, parse

#: The numpydoc methods that ``install`` makes redundant.
REPLACED = (
    "_is_at_section",
    "_strip",
    "_read_sections",
    "_parse_param_list",
    "_parse_see_also",
    "_parse_index",
    "_parse_summary",
)


def install() -> None:
    """Make every ``numpydoc.docscrape`` class use this parser."""
    from numpydoc import docscrape  # type: ignore[import-not-found]

    cls = docscrape.NumpyDocString
    cls.__init__ = _init
    cls._parse = _parse
    cls._read_to_next_section = lambda self: self._doc.read_section()
    for name in REPLACED:
        if hasattr(cls, name):
            delattr(cls, name)
    if hasattr(docscrape, "Reader"):
        del docscrape.Reader


def _init(self: Any, docstring: str, config: Any = None) -> None:  # noqa: ARG001
    self._parsed_data = copy.deepcopy(self.sections)
    self.ast = parse(docstring, cleaned=True)
    self._doc = _Chunks(self.ast)
    self._parse_text = textwrap.dedent(docstring)
    self._parse()


class _Chunks:
    """The part of numpydoc's reader that ``numpydoc.validate`` relies on."""

    def __init__(self, tree: Docstring) -> None:
        self.chunks = []
        for section in tree.sections:
            heading = [section.title.value]
            if section.underline:
                heading.append(section.underline.value)
            self.chunks.append(heading + squeeze(section.content))
        self.reset()

    def reset(self) -> None:
        self.position = 0

    def eof(self) -> bool:
        return self.position >= len(self.chunks)

    def read_section(self) -> list[str]:
        self.position += 1
        return self.chunks[self.position - 1]


def _parse(self: Any) -> None:
    tree: Docstring = self.ast
    if tree.signatures:
        self["Signature"] = " ".join(ln.text.strip() for ln in tree.signatures[-1].lines)
    summary = tree.summary
    if tree.signatures and not summary and tree.sections:
        summary = tree.signatures[-1]  # numpydoc uses a lone signature for both
    if summary or not tree.sections:
        self["Summary"] = [line.text for line in summary.lines]
    if tree.extended_summary:
        self["Extended Summary"] = squeeze(tree.extended_summary)

    remaining = [
        d for d in tree.diagnostics if d.code not in ("unknown-section", "duplicate-section")
    ]
    for diagnostic in remaining:
        if diagnostic.code == "underline-length":
            self._error_location(
                f"potentially wrong underline length... {diagnostic.message}", error=False
            )
        elif diagnostic.code == "receives-without-yields":
            raise ValueError("Docstring contains a Receives section but not Yields.")

    for section in tree.sections:
        if section.name != "index" and self.get(section.name):
            self._error_location(f"The section {section.name} appears twice in  {self._parse_text}")
        rows = {line.row for line in section.content.lines}
        for diagnostic in remaining:
            if diagnostic.span.start.line in rows and diagnostic.code != "underline-length":
                self._error_location(diagnostic.message, error=diagnostic.severity == "error")
        self[section.name] = convert(section)


def convert(section: Section) -> Any:
    """The value numpydoc stores for ``section``."""
    from numpydoc.docscrape import Parameter  # type: ignore[import-not-found]

    if isinstance(section, ParameterSection):
        typed = section.name not in NAMED_SECTIONS
        out = []
        for item in section.items:
            name, colon, type_ = item.header.value.partition(" : ")
            if colon:
                type_ = re.sub(r"\s{2,}", " ", type_)
            else:
                name = name.removesuffix(" :")
                if typed:
                    name, type_ = "", name
            out.append(Parameter(name, type_, squeeze(item.description)))
        return out
    if isinstance(section, SeeAlsoSection):
        return [
            (
                [(reference.name, reference.role) for reference in item.references],
                [line.text.strip() for line in item.description.lines if not line.blank],
            )
            for item in section.items
        ]
    if isinstance(section, IndexSection):
        entries: dict[str, Any] = {"default": section.default}
        entries.update((key, list(values)) for key, values in section.entries)
        return entries
    return squeeze(section.content)


def squeeze(block: Block) -> list[str]:
    """Collapse runs of blank lines, except inside literal blocks."""
    out: list[str] = []
    blanks = 0
    literal: int | None = None  # indentation of the line that opened a literal block
    inside = False
    for line in block.lines:
        if line.blank:
            blanks += 1
            continue
        if literal is not None and line.indent <= literal:
            literal, inside = None, False
        out += [""] * (blanks if inside else min(blanks, 1))
        out.append(line.text)
        blanks = 0
        if literal is None:
            literal = line.indent if line.text.rstrip().endswith("::") else None
        else:
            inside = True
    return out
