"""Parse descriptions with tree-sitter-rst (``pip install numpydoc-ast[rst]``)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import tree_sitter
import tree_sitter_rst

from .nodes import Block, Position, Span


@cache
def _parser() -> tree_sitter.Parser:
    return tree_sitter.Parser(tree_sitter.Language(tree_sitter_rst.language()))


@dataclass(frozen=True, slots=True)
class RstTree:
    block: Block
    root: tree_sitter.Node

    def span(self, node: tree_sitter.Node) -> Span:
        """Where ``node`` is in the source given to ``numpydoc_ast.parse``."""
        return Span(self._position(node.start_point), self._position(node.end_point))

    def _position(self, point: tree_sitter.Point) -> Position:
        lines = self.block.lines
        if point.row >= len(lines):  # just past the final newline
            return self.block.source_position(len(lines) - 1, len(lines[-1].text))
        # tree-sitter counts columns in UTF-8 bytes.
        prefix = lines[point.row].text.encode()[: point.column]
        return self.block.source_position(point.row, len(prefix.decode()))


def parse_rst(block: Block) -> RstTree:
    return RstTree(block, _parser().parse(f"{block.text}\n".encode()).root_node)
