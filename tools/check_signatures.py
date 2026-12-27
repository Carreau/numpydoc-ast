"""Compare docstrings with the signatures they document, without importing code.

Usage: python tools/check_signatures.py PACKAGE_OR_FILE...

Prints ``file:line:column: code message``.  Functions are checked against their
own docstring, and classes against ``__init__``.
"""

from __future__ import annotations

import ast
import difflib
import importlib.util
import keyword
import sys
import warnings
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from numpydoc_ast import ParameterSection, Position, parse_source

Function = (ast.FunctionDef, ast.AsyncFunctionDef)


def definitions(tree: ast.Module) -> Iterator[tuple[int, ast.AST, ast.AST | None]]:
    """Yield the docstring line, the documented node, and the function it describes."""
    for node in ast.walk(tree):
        if not isinstance(node, (*Function, ast.ClassDef)) or not ast.get_docstring(node, False):
            continue
        target = node
        if isinstance(node, ast.ClassDef):
            inits = [n for n in node.body if isinstance(n, Function) and n.name == "__init__"]
            target = inits[-1] if inits else None
        yield node.body[0].value.lineno, node, target


def signature(function: ast.AST, is_method: bool) -> dict[str, ast.expr | None]:
    """Parameter names, with stars, and their default values."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    missing = len(positional) - len(args.defaults)
    defaults = [None] * missing + args.defaults
    found = {a.arg: d for a, d in zip(positional, defaults, strict=True)}
    if args.vararg:
        found[f"*{args.vararg.arg}"] = None
    found.update((a.arg, d) for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True))
    if args.kwarg:
        found[f"**{args.kwarg.arg}"] = None
    if is_method and positional:
        del found[positional[0].arg]
    return found


def literal(text: str) -> tuple[bool, object]:
    try:
        return True, ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return False, None


def check(source: str) -> Iterator[tuple[int, int, str, str]]:
    tree = ast.parse(source)
    methods = {
        id(item)
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        for item in node.body
        if isinstance(item, Function)
        and not any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in item.decorator_list)
    }
    found = {line: (node, target) for line, node, target in definitions(tree)}
    # Lines are matched through the origin, so text with escapes is skipped.
    for item in parse_source(source):
        if item.origin is None or (item.origin.line + 1) not in found:
            continue
        _, function = found[item.origin.line + 1]
        doc = item.docstring
        if function is None or "Parameters" not in doc:
            continue
        actual = signature(function, id(function) in methods)
        documented = [
            (name, parameter)
            for section in doc
            if isinstance(section, ParameterSection)
            and section.name in ("Parameters", "Other Parameters")
            for parameter in section.items
            for name in parameter.names
        ]
        names = {name.value for name, _ in documented}

        def at(position: Position, item=item) -> tuple[int, int]:
            line, column = item.file_position(position)
            return line + 1, column + 1

        bare = {name.lstrip("*") for name in names}
        undocumented = [n for n in actual if n.lstrip("*") not in bare and not n.startswith("_")]
        # Decorators and **kwargs can both accept names that are not in the signature.
        closed = not function.decorator_list and not any(n.startswith("**") for n in actual)
        known = {name.lstrip("*") for name in actual}
        for name, parameter in documented:
            where = at(name.span.start)
            bare_name = name.value.lstrip("*")
            if bare_name not in known:
                if closed and bare_name.isidentifier() and not keyword.iskeyword(bare_name):
                    close = difflib.get_close_matches(bare_name, undocumented, 1, 0.7)
                    if close:
                        undocumented.remove(close[0])
                        message = f"{name.value!r} should be {close[0]!r}"
                        yield *where, "misspelled", message
                    else:
                        yield *where, "unknown", f"{name.value!r} is not a parameter"
                continue
            default = actual.get(name.value)
            type_ = parameter.type
            if type_ is None:
                continue
            if default is None:
                if (type_.optional or type_.default is not None) and name.value in actual:
                    where = at(type_.span.start)
                    yield *where, "required", f"{name.value!r} has no default but is optional"
            elif type_.default is not None:
                documented_ok, documented_value = literal(type_.default.strip("`").rstrip("."))
                actual_ok, value = literal(ast.unparse(default))
                if documented_ok and actual_ok and documented_value != value:
                    where = at(type_.span.start)
                    code = "sentinel" if value is None else "default"
                    message = f"{name.value!r} defaults to {value!r}, not {documented_value!r}"
                    yield *where, code, message
        if undocumented:
            where = at(doc["Parameters"].title.span.start)
            yield *where, "undocumented", ", ".join(undocumented)


def files(target: str) -> list[Path]:
    if target.endswith(".py"):
        return [Path(target)]
    return sorted(Path(importlib.util.find_spec(target).origin).parent.rglob("*.py"))


def check_target(target: str) -> list[str]:
    out = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for path in files(target):
            source = path.read_text(encoding="utf-8")
            out += [f"{path}:{a}:{b}: {code} {text}" for a, b, code, text in check(source)]
    return out


if __name__ == "__main__":
    with ProcessPoolExecutor() as pool:
        for result in pool.map(check_target, sys.argv[1:]):
            print(*result, sep="\n")
