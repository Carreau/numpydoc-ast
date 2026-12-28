"""Command line of numpydoc-ast."""

from __future__ import annotations

import argparse
import difflib
import io
import json
import pydoc
import sys
import tokenize
import warnings
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from .lint import DEFAULT_RULES, RULES, Finding, check_source, fix_source
from .nodes import Docstring
from .parser import parse as parse_ours
from .parser import parse_object
from .source import parse_source


def main() -> int:
    parser = argparse.ArgumentParser(prog="numpydoc-ast", description="Read and check docstrings.")
    commands = parser.add_subparsers(dest="command", required=True)

    show = commands.add_parser("show", help="print docstrings as JSON")
    show.add_argument("target", help="a dotted object name, or the path of a .py file")
    show.add_argument("--spans", action="store_true", help="include source positions")

    check = commands.add_parser("check", help="compare docstrings with the code")
    check.add_argument("paths", nargs="+", type=Path, help="files or directories")
    mode = check.add_mutually_exclusive_group()
    mode.add_argument("--fix", action="store_true", help="fix files in place")
    mode.add_argument("--diff", action="store_true", help="print the fixes without applying them")
    check.add_argument("--select", type=_rules, help="run only these rules, or 'all'")
    check.add_argument("--extend-select", type=_rules, default=frozenset(), help="add rules")
    check.add_argument("--ignore", type=_rules, default=frozenset(), help="skip rules")
    check.add_argument(
        "--parser",
        choices=("numpydoc-ast", "pydocstring"),
        default="numpydoc-ast",
        help="experimental: 'pydocstring' needs the package pydocstring-rs",
    )
    check.epilog = f"Rules: {', '.join(r if on else f'{r} (off)' for r, on in RULES.items())}"

    options = parser.parse_args()
    if options.command == "show":
        return _show(options.target, options.spans, parser)
    for path in options.paths:
        if not path.exists():
            parser.error(f"{path} does not exist")
    selected = DEFAULT_RULES if options.select is None else options.select
    rules = (selected | options.extend_select) - options.ignore
    action = "fix" if options.fix else "diff" if options.diff else ""
    return _check(options.paths, rules, action, options.parser)


def _rules(text: str) -> frozenset[str]:
    names = frozenset(RULES) if text == "all" else frozenset(text.split(","))
    if unknown := names - RULES.keys():
        raise argparse.ArgumentTypeError(f"unknown rule {', '.join(sorted(unknown))}")
    return names


def _show(target: str, spans: bool, parser: argparse.ArgumentParser) -> int:
    if target.endswith(".py"):
        result = {
            found.name: {"origin": found.origin, **found.docstring.to_dict(spans=spans)}
            for found in parse_source(_read(Path(target))[0])
        }
    else:
        obj = pydoc.locate(target)
        if obj is None:
            parser.error(f"cannot import {target}")
        result = parse_object(obj).to_dict(spans=spans)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def _check(paths: Iterable[Path], rules: frozenset[str], mode: str, parser: str) -> int:
    files = list(dict.fromkeys(_files(paths)))
    work = partial(_check_file, rules=rules, mode=mode, parser=parser)
    if len(files) < 50:
        results = [work(path) for path in files]
    else:
        with ProcessPoolExecutor() as pool:
            results = list(pool.map(work, files, chunksize=8))
    found = fixed = fixable = 0
    failed = False
    for path, (findings, repaired, diff, error) in zip(files, results):
        if error:
            print(f"{path}: {error}", file=sys.stderr)
            failed = True
        print(diff, end="")
        fixed += repaired
        if mode == "diff":
            continue
        for finding in findings:
            line, column = finding.position
            fixable += bool(finding.fix)
            mark = " [fixable]" if finding.fix else ""
            print(f"{path}:{line + 1}:{column + 1}: {finding.rule}{mark} {finding.message}")
        found += len(findings)
    if mode == "diff":
        print(f"{fixed} would be fixed", file=sys.stderr)
        return int(failed or fixed > 0)
    summary = f"{found} found in {len(files)} files"
    if mode == "fix":
        summary = f"{fixed} fixed, {found} left in {len(files)} files"
    elif fixable:
        summary += f", {fixable} fixable with --fix"
    print(summary, file=sys.stderr)
    return int(failed or found > 0)


def _check_file(
    path: Path, rules: frozenset[str], mode: str, parser: str
) -> tuple[list[Finding], int, str, str]:
    """Findings that are left, how many were fixed, the diff and any error."""
    parse: Callable[[str], Docstring] = parse_ours
    if parser == "pydocstring":
        from .pydocstring import parse
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        try:
            source, encoding = _read(path)
            if not mode:
                return check_source(source, rules, parse), 0, "", ""
            new, fixed, left = fix_source(source, rules, parse)
        except (SyntaxError, UnicodeDecodeError, ValueError) as error:
            return [], 0, "", f"cannot be read: {error}"
        diff = ""
        if mode == "diff":
            lines = source.splitlines(keepends=True), new.splitlines(keepends=True)
            diff = "".join(difflib.unified_diff(*lines, str(path), str(path)))
        elif new != source:
            path.write_bytes(new.encode(encoding))
        return left, len(fixed), diff, ""


def _read(path: Path) -> tuple[str, str]:
    """Decode a file like Python does, keeping its line endings."""
    data = path.read_bytes()
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    return data.decode(encoding), encoding


def _files(paths: Iterable[Path]) -> Iterator[Path]:
    for path in paths:
        if path.is_dir():
            for file in sorted(path.rglob("*.py")):
                if not any(part.startswith(".") for part in file.relative_to(path).parts):
                    yield file
        else:
            yield path


if __name__ == "__main__":
    sys.exit(main())
