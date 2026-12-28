"""The linter should give the same result with either parser."""

import pytest

from numpydoc_ast.lint import RULES, fix_source

pytest.importorskip("pydocstring")

from numpydoc_ast.pydocstring import parse  # noqa: E402


@pytest.mark.parametrize(
    "body",
    [
        "Parameters\n----------\nx : int, default 2\n    Été.\ny, z : {'a', 'b'}, optional",
        "Parameters\n-----\nx: int, default 2\n    A.\nReturns\n-------\nint",
        "Paramters\n---------\nx : optional\nargs : int\n**kwargs",
        "Arguments\n---------\nx : int\n\nReturn\n------\nint",
        "Text with \\\\alpha.\n\nParameters\n----------\nalhpa : int, default is 3",
    ],
)
def test_same_fixes(body):
    lines = "".join(f"    {line}\n" if line else "\n" for line in body.split("\n"))
    source = f'def f(x=1, alpha=2, *args, **kwargs):\n    """É.\n\n{lines}    """\n'
    assert fix_source(source, RULES, parse)[0] == fix_source(source, RULES)[0]


@pytest.mark.xfail(reason="pydocstring only accepts dashes under a heading", strict=True)
def test_underline_of_equal_signs():
    source = 'def f():\n    """Do it.\n\n    Notes\n    =======\n    Text\n    """\n'
    assert fix_source(source, RULES, parse)[0] == fix_source(source, RULES)[0]
