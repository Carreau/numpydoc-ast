"""Compare this parser with numpydoc's on every docstring of installed packages.

Usage: python tools/compare_upstream.py [--examples N] PACKAGE...

Reads files without importing them.  Besides docstrings it takes any
multi-line string with an underlined heading, because NumPy documents its C
functions with ``add_newdoc("...")`` calls.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import inspect
import re
import time
import warnings
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path


def load_docscrape(name):
    spec = importlib.util.find_spec("numpydoc.docscrape")
    module_spec = importlib.util.spec_from_file_location(name, spec.origin)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def corpus(package):
    root = Path(importlib.util.find_spec(package).origin).parent
    for path in sorted(root.rglob("*.py")):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                tree = ast.parse(path.read_bytes())
            except SyntaxError:
                continue
        docs = {
            node.body[0].value
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and ast.get_docstring(node, clean=False)
        }
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if node in docs or re.search(r"\n\s*---+\n", node.value):
                where = f"{path.relative_to(root.parent)}:{node.lineno}"
                yield where, inspect.cleandoc(node.value)


def run(cls, text):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            data = dict(cls(text))
        except Exception as error:  # noqa: BLE001
            data = {"raises": type(error).__name__}
    kinds = {re.sub(r"\W.*", "", str(w.message).split(" ")[0]) for w in caught}
    return {**data, "warnings": sorted(kinds)}


def same(expected, actual):
    """Equality, except that numpydoc adds a second blank line after "::"."""
    pattern = re.compile(r"(?:'', ){2,}")
    return pattern.sub("'', ", repr(expected)) == pattern.sub("'', ", repr(actual))


def compare(package):
    from numpydoc import docscrape

    from numpydoc_ast import compat

    original = load_docscrape("numpydoc_original").NumpyDocString
    compat.install()
    seconds, differing, total, blanks = Counter(), [], 0, 0
    for where, text in corpus(package):
        start = time.perf_counter()
        expected = run(original, text)
        middle = time.perf_counter()
        actual = run(docscrape.NumpyDocString, text)
        seconds["numpydoc"] += middle - start
        seconds["numpydoc-ast"] += time.perf_counter() - middle
        total += 1
        if "raises" in expected or "raises" in actual:
            keys = ["raises"] if expected.get("raises") != actual.get("raises") else []
        else:
            keys = [k for k in expected if not same(expected[k], actual[k])]
            blanks += not keys and expected != actual
        differing += [(key, where, repr(expected.get(key)), repr(actual.get(key))) for key in keys]
    return package, total, blanks, differing, seconds


def main():
    arguments = argparse.ArgumentParser()
    arguments.add_argument("packages", nargs="+")
    arguments.add_argument("--examples", type=int, default=0)
    options = arguments.parse_args()

    seconds = Counter()
    differing = defaultdict(list)
    with ProcessPoolExecutor() as pool:
        for package, total, blanks, found, spent in pool.map(compare, options.packages):
            places = len({where for _, where, _, _ in found})
            print(f"{package}: {total} docstrings, {places} differ, {blanks} only in blank lines")
            seconds.update(spent)
            for key, *rest in found:
                differing[key].append(rest)
    print(", ".join(f"{name} {value:.1f}s" for name, value in seconds.items()))
    for key, found in differing.items():
        print(f"\n{key}: {len(found)}")
        for where, expected, actual in found[: options.examples]:
            print(f"  {where}\n    numpydoc: {expected:.600}\n    ours:     {actual:.600}")


if __name__ == "__main__":
    main()
