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
mode.names[0].value  # "mode"
mode.type.choices  # ("'fast'", "'safe'")
mode.type.default  # "'fast'"
mode.names[0].span  # start=(6, 4), end=(6, 8): 0-based line and column
doc.to_dict(spans=True)  # JSON-serialisable
```

- `parse_object(obj)` reads a live object.
- `parse_source(text)` reads every docstring of a Python file without importing
  it, and converts positions to positions in the file.
- `numpydoc-ast show numpy.mean` or `... show file.py` prints JSON.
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

## Checking docstrings against the code

```sh
numpydoc-ast check src/            # report
numpydoc-ast check --diff src/     # show the fixes
numpydoc-ast check --fix src/      # apply them
```

Files are read, never imported. The exit status is 1 if problems are left.

| Rule | Default | Fix |
| --- | --- | --- |
| `wrong-default`: the documented default differs from the signature | on | mostly |
| `misspelled-parameter`: close to an undocumented parameter | on | mostly |
| `misspelled-section`: such as `Return`, `Notes:` or `Arguments` | on | mostly |
| `missing-blank-line`: a heading right below text, which numpydoc reads as text | on | mostly |
| `missing-stars`: `args` for `*args` | on | yes |
| `missing-space-before-colon`: `x: int` | on | yes |
| `underline-length`: on known sections | on | yes |
| `none-default`: the default is None or a placeholder, the docs give a value | off | no |
| `required-but-optional`: documented as optional, but has no default | off | no |
| `unknown-parameter` | off | no |
| `undocumented-parameter` | off | no |

Choose rules with `--select`, `--extend-select` and `--ignore`. To silence one
docstring, put `# numpydoc-ast: ignore` or `# numpydoc-ast: ignore[wrong-default]`
after its closing quotes.

A fix makes the docstring follow the signature, so check that the signature is
right. A fix that would change anything except docstrings is refused. A problem
is reported without a fix when the right answer is unclear, for example when the
real default is not among the documented choices, or when the part to change is
written with escape sequences. Implicitly concatenated docstrings are skipped,
because positions in them cannot be mapped. Parameters
added by decorators are not visible, so unknown names are not reported on
decorated functions.

For [pre-commit](https://pre-commit.com), use a local hook. This repository
stores its objects with SHA-256, which pre-commit cannot fetch directly:

```yaml
- repo: local
  hooks:
    - id: numpydoc-ast
      name: numpydoc-ast
      entry: numpydoc-ast check --fix
      language: python
      types: [python]
      additional_dependencies:
        - numpydoc-ast @ git+https://github.com/Carreau/numpydoc-ast
```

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
