"""Print docstrings as JSON: ``python -m numpydoc_ast numpy.mean`` or ``file.py``."""

from __future__ import annotations

import argparse
import json
import pydoc
from pathlib import Path

from .parser import parse_object
from .source import parse_source


def main() -> None:
    arguments = argparse.ArgumentParser(prog="numpydoc-ast", description=__doc__)
    arguments.add_argument("target", help="a dotted object name, or the path of a .py file")
    arguments.add_argument("--spans", action="store_true", help="include source positions")
    options = arguments.parse_args()

    if options.target.endswith(".py"):
        result = {
            found.name: {"origin": found.origin, **found.docstring.to_dict(spans=options.spans)}
            for found in parse_source(Path(options.target).read_text(encoding="utf-8"))
        }
    else:
        obj = pydoc.locate(options.target)
        if obj is None:
            arguments.error(f"cannot import {options.target}")
        result = parse_object(obj).to_dict(spans=options.spans)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
