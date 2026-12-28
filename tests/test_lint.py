import subprocess
import sys

import pytest

from numpydoc_ast.lint import RULES, check_source, fix_source


def function(signature, body, before="", after=""):
    lines = "".join(f"    {line}\n" if line else "\n" for line in body.split("\n"))
    return f'{before}def f({signature}):\n    """Do it.\n\n{lines}    """{after}\n'


def parameters(signature, entry, **options):
    return function(signature, f"Parameters\n----------\n{entry}", **options)


def rules(source, selected=tuple(RULES)):
    return [finding.rule for finding in check_source(source, selected)]


@pytest.mark.parametrize(
    ("signature", "before", "after"),
    [
        ("x=1", "x : int, default 2", "x : int, default 1"),
        ("x=1", "x : int, default=2, optional", "x : int, default=1, optional"),
        ("x=1", "x : int, optional (default: 2)", "x : int, optional (default: 1)"),
        ("x=1e-5", "x : float, default ``1e-6``", "x : float, default ``1e-5``"),
        ('x="a"', "x : str, default 'b'", "x : str, default 'a'"),
        ("x='a'", 'x : str, default "b"', 'x : str, default "a"'),
        ("x='a'", "x : {'a', 'b'}, default 'b'", "x : {'a', 'b'}, default 'a'"),
        ("x=0", "x : {0 or 'row', None}, default None", "x : {0 or 'row', None}, default 0"),
        ("alpha", "alhpa : int", "alpha : int"),
        ("rates", "rate : int\n    See `rate`.", "rates : int\n    See `rates`."),
        ("x", "x: int", "x : int"),
        ("x, *args", "x, *args: int", "x, *args : int"),
        ("*args, **kw", "args : int\nkw : int", "*args : int\n**kw : int"),
        ("**kw", "*kw : int", "**kw : int"),
        ("x", "x : int\nReturns\n-------\nint", "x : int\n\nReturns\n-------\nint"),
        ("x=1", "x: int, default 2", "x : int, default 1"),  # needs two passes
    ],
)
def test_fixes(signature, before, after):
    source, fixed, left = fix_source(parameters(signature, before))
    assert source == parameters(signature, after)
    assert fixed
    assert not left


@pytest.mark.parametrize(
    ("signature", "entry", "rule"),
    [
        ("how='E'", "how : {'end', 'start'}, default 'end'", "wrong-default"),
        ("x=1, y=1", "x, y : int, default 2", "wrong-default"),
        ("x_min", "y_min : int", "misspelled-parameter"),
        ("x=None", "x : int, default 2", "none-default"),
        ("x='deprecated'", "x : int, default 2", "none-default"),
        ("x", "x : int, optional", "required-but-optional"),
        ("", "x : int", "unknown-parameter"),
        ("x, y", "x : int", "undocumented-parameter"),
    ],
)
def test_reported_without_a_fix(signature, entry, rule):
    source = parameters(signature, entry)
    assert rule in rules(source)
    new, fixed, left = fix_source(source, RULES)
    assert (new, fixed) == (source, [])
    assert left


@pytest.mark.parametrize(
    ("signature", "entry"),
    [
        ("x=1", "x : int, default 1"),
        ("x=1.0", "x : float, default 1"),
        ("x=a.b", "x : int, default 2"),
        ("x=1", "x : int, default is chosen automatically"),
        ("x='*'", r"x : str, default '\\*'"),
        ("**kwargs", "x : int"),
        ("*args, **kwargs", "*args, **kwargs"),
        ("_private=1", "Prose is not a name."),
    ],
)
def test_no_finding(signature, entry):
    assert rules(parameters(signature, entry)) == []


def test_decorators_may_add_parameters():
    assert rules(parameters("", "x : int", before="@wraps\n")) == []


def test_class_docstring_uses_the_constructor():
    source = (
        'class A:\n    """An object.\n\n    Parameters\n    ----------\n'
        '    x : int, default 2\n    """\n\n    def __init__(self, x=1):\n        pass\n'
    )
    assert "x : int, default 1\n" in fix_source(source)[0]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("Return\n------\nint", "Returns\n-------\nint"),
        ("Notes:\n------\nText", "Notes\n-----\nText"),
        ("Notes\n----\nText", "Notes\n-----\nText"),
        ("Notes\n=======\nText", "Notes\n=====\nText"),
    ],
)
def test_headings(before, after):
    assert fix_source(function("", before))[0] == function("", after)


def test_arguments_heading():
    body = "Arguments\n---------\nx : int"
    assert fix_source(function("x", body))[0] == parameters("x", "x : int")
    # Not the parameters of this function.
    assert rules(function("y", body)) == []
    assert rules(function("x", "Options\n-------\nx : int")) == []


def test_missing_blank_line_below_the_summary():
    source = 'def f(x):\n    """Do it.\n    Parameters\n    ----------\n    x : int\n    """\n'
    fixed = source.replace("Do it.\n", "Do it.\n\n")
    assert fix_source(source)[0] == fixed
    assert fix_source(source.replace("\n", "\r\n"))[0] == fixed.replace("\n", "\r\n")


def test_no_blank_line_added_before_a_repeated_section_or_example():
    twice = function("", "Notes\n-----\nA\nNotes\n-----\nB")
    assert fix_source(twice)[0] == twice
    assert rules(function("", "Notes\n-----\nA::\n\n    B\n    Notes\n    -----")) == []


def test_headings_are_not_merged_or_guessed():
    twice = function("", "Notes\n-----\nA\n\nNote\n----\nB")
    assert fix_source(twice)[0] == twice
    assert rules(twice) == ["misspelled-section"]
    assert rules(function("", "Example 1\n---------\nA\n\nTheory\n------\nB")) == []


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_line_endings_and_unicode_are_kept(newline):
    source = parameters("x=1", "x : int, default 2\n    Été.", before="# é\n")
    source = source.replace("\n", newline)
    expected = source.replace("default 2", "default 1")
    assert fix_source(source)[0] == expected


@pytest.mark.parametrize(
    "extra", ["A\\tb.", "\\\\alpha \\N{BULLET} \\x41.", "A \\\n    b.", '\\d é \\"\\".']
)
def test_escapes_around_a_fix_are_kept(extra):
    source = parameters("x=1", f"x : int, default 2\n    {extra}", before="# é\n")
    fixed = source.replace("default 2", "default 1")
    assert fix_source(source)[0] == fixed
    # Also when they come first.
    source = source.replace("Do it.", f"Do {extra}")
    assert fix_source(source)[0] == source.replace("default 2", "default 1")


def test_docstring_that_starts_with_a_continuation():
    source = parameters("x=1", "x : int, default 2").replace('"""Do', '"""\\\n    Do')
    source = source.replace("-" * 10, "---")
    expected = source.replace("---", "-" * 10).replace("default 2", "default 1")
    assert fix_source(source)[0] == expected


def test_text_written_with_escapes_is_reported_but_not_fixed():
    source = parameters("x=11", "x : int, default 1\\x32")
    assert rules(source) == ["wrong-default"]
    assert fix_source(source)[0] == source


def test_fix_does_not_end_the_string_early():
    one_line = 'def f(x="a"):\n    "Do.\\n\\nParameters\\n----------\\nx : str, default 1\\n"\n'
    at_end = (
        'def f(x="a"):\n    """Do.\n\n    Parameters\n    ----------\n    x : str, default 1"""\n'
    )
    for source in (one_line, at_end):
        assert rules(source) == ["wrong-default"]
        assert fix_source(source)[0] == source


@pytest.mark.parametrize(
    ("comment", "expected"),
    [
        ("  # numpydoc-ast: ignore", []),
        ("  # numpydoc-ast: ignore[wrong-default]", []),
        ("  # numpydoc-ast: ignore[underline-length]", ["wrong-default"]),
    ],
)
def test_ignore_comment(comment, expected):
    assert rules(parameters("x=1", "x : int, default 2", after=comment)) == expected


def run(*arguments):
    return subprocess.run(
        [sys.executable, "-m", "numpydoc_ast", "check", *map(str, arguments)],
        capture_output=True,
        text=True,
    )


def test_command_line(tmp_path):
    file = tmp_path / "a.py"
    text = parameters("x=1", "x : int, default 2")
    file.write_bytes(b"\xef\xbb\xbf" + text.encode())

    result = run(tmp_path)
    assert result.returncode == 1
    assert f"{file}:6:9: wrong-default [fixable]" in result.stdout

    result = run("--diff", file)
    assert result.returncode == 1
    assert "+    x : int, default 1" in result.stdout
    assert b"default 2" in file.read_bytes()

    assert run("--fix", file).returncode == 0
    assert file.read_bytes() == b"\xef\xbb\xbf" + text.replace("default 2", "default 1").encode()
    assert run(file).returncode == 0

    file.write_text("def f(:")
    assert "cannot be read" in run(file).stderr
    assert run("--select", "nonsense", file).returncode == 2
