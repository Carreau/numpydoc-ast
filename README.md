# numpydoc-ast

A standalone parser for [numpydoc](https://numpydoc.readthedocs.io) docstrings.
It returns a typed tree with source positions, and has no dependencies.

```python
from numpydoc_ast import parse

doc = parse("""Compute a thing.

    Parameters
    ----------
    a, b : array_like of shape (n, m)
        Input.
    mode : {'fast', 'safe'}, default 'fast'
        How to do it.
    """)

mode = doc["Parameters"].items[1]
mode.names[0].value         # "mode"
mode.type.choices           # ("'fast'", "'safe'")
mode.type.default           # "'fast'"
mode.names[0].span          # start=(6, 4), end=(6, 8): 0-based line and column
doc.to_dict(spans=True)     # JSON-serialisable
```

- `parse_object(obj)` reads a live object.
- `parse_source(text)` reads every docstring of a Python file without importing
  it, and converts positions to positions in the file.
- `python -m numpydoc_ast numpy.mean` or `... file.py` prints JSON.
- `numpydoc_ast.rst.parse_rst(block)` parses a description with
  tree-sitter-rst and maps its nodes back to the docstring (`[rst]` extra).

## The tree

`Docstring` holds the signatures, summary, extended summary, deprecation
notice, sections in source order, and diagnostics.

| Section | Items |
| --- | --- |
| Parameters, Other Parameters, Attributes, Methods, Returns, Yields, Receives, Raises, Warns | names, type, description |
| See Also | references with their role, description |
| References | citation label, body |
| Examples | prose, or code with its expected output |
| Notes, Warnings, unknown sections | text |

Type lines are free text, so `TypeSpec` keeps the original in `text`. Its other
fields (`expression`, `alternatives`, `choices`, `optional`, `default`, `shape`)
are a best-effort reading.

Parsing never raises. Problems such as a misspelled heading, a duplicate
section or `x: int` without the space are listed in `diagnostics`, and their
text stays in the tree.

## Checking docstrings against signatures

`python tools/check_signatures.py PACKAGE_OR_FILE` is an example of what the tree
allows. It reports misspelled, unknown and undocumented parameters, and
documented defaults that differ from the real ones, at their position in the
file. It does not import the code, so it cannot see names added by decorators.

## Compatibility with numpydoc

`numpydoc_ast.compat.install()` removes numpydoc's parsing code and puts this
parser in its place. numpydoc's rendering, validation and Sphinx extension then
run on top of it. This is how its test suite is run here:

```sh
tools/run_upstream_tests.sh path/to/numpydoc
python tools/compare_upstream.py numpy scipy   # same result on real docstrings?
python tools/check_positions.py numpy scipy    # does every span select its text?
```

Known differences from numpydoc:

- numpydoc's development version adds a second blank line after a `::` that is
  not followed by an indented block. That came with numpydoc#725, and 1.11.0
  does not do it. Neither does this parser.
- An underline must consist only of `-` or `=`. numpydoc only checks how the
  line starts, so it also accepts `----------%(name)s`.
- A carriage return at the end of a line is dropped.
