import json
import sys
from pathlib import Path

import pytest

from numpydoc_ast import (
    CodeExample,
    ParameterSection,
    Position,
    Prose,
    parse,
    parse_object,
    parse_source,
)

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
from check_positions import nodes, problems  # noqa: E402

DOC = """\
mean(a, axis=None, *, where=True)

    Compute the mean.

    .. deprecated:: 1.6
        Use `average`.

    The é average is taken over the *flattened* array.

    Parameters
    ----------
    a, b : array_like of shape (n, m)
        First line.

        Second paragraph::

            Parameters
            ----------
            not_a_section : int
    axis : {'rows', 'columns'} or None, default: None
    *args
        Extra.

    Returns
    -------
    float
        The mean.
    err : int or None

    See Also
    --------
    average, :func:`numpy.median` : Weighted
        average.
    std

    Mope
    ----
    Kept.

    References
    ----------
    .. [1] A. Author,
           "Title".

    Examples
    --------
    Try it:

    >>> for x in y:
    ...     mean(x)
    1.0
    >>> z

    .. index:: stats
       :refguide: mean;average, other
    """


@pytest.fixture
def doc():
    return parse(DOC)


def names(parameter):
    return [str(name) for name in parameter.names]


def codes(text):
    return [diagnostic.code for diagnostic in parse(text).diagnostics]


def test_opening(doc):
    assert doc.signatures[0].text == "mean(a, axis=None, *, where=True)"
    assert doc.summary.text == "Compute the mean."
    assert str(doc.deprecated.version) == "1.6"
    assert doc.deprecated.body.text == "Use `average`."
    assert doc.extended_summary.text.endswith("*flattened* array.")


def test_sections_keep_source_order_and_unknown_content(doc):
    assert [section.name for section in doc] == [
        "Parameters", "Returns", "See Also", "Mope", "References", "Examples", "index",
    ]  # fmt: skip
    assert not doc["Mope"].known
    assert doc["Mope"].content.text == "Kept."


def test_parameters(doc):
    first, axis, args = doc["Parameters"].items
    assert names(first) == ["a", "b"]
    assert first.type.expression == "array_like"
    assert first.type.shape == "(n, m)"
    assert first.description.text == (
        "First line.\n\nSecond paragraph::\n\n"
        "    Parameters\n    ----------\n    not_a_section : int"
    )
    assert axis.type.choices == ("'rows'", "'columns'")
    assert axis.type.default == "None"
    assert names(args) == ["*args"]
    assert args.type is None


def test_returns_lone_word_is_a_type(doc):
    anonymous, named = doc["Returns"].items
    assert (names(anonymous), anonymous.type.text) == ([], "float")
    assert (names(named), named.type.alternatives) == (["err"], ("int", "None"))


def test_see_also(doc):
    first, second = doc["See Also"].items
    assert [(r.name, r.role) for r in first.references] == [
        ("average", None),
        ("numpy.median", "func"),
    ]
    assert first.description.text == "Weighted\naverage."
    assert not second.description


def test_references_examples_and_index(doc):
    (citation,) = doc["References"].items
    assert (str(citation.label), citation.body.text) == ("1", 'A. Author,\n"Title".')
    prose, loop, last = doc["Examples"].items
    assert isinstance(prose, Prose)
    assert isinstance(loop, CodeExample)
    assert loop.source.text == "for x in y:\n    mean(x)"
    assert loop.output.text == "1.0"
    assert not last.output
    assert doc["index"].default == "stats"
    assert doc["index"].entries == (("refguide", ("mean;average", "other")),)


def test_positions_select_their_text():
    assert list(problems(DOC)) == []
    assert len(list(nodes(parse(DOC)))) > 100


def test_position_check_notices_a_shift(monkeypatch):
    import check_positions

    monkeypatch.setattr(check_positions, "parse", lambda text: parse(" " + text))
    assert list(problems("Summary.\n\nNotes\n-----\nText."))


def test_block_positions_map_back_to_the_source(doc):
    description = doc["Parameters"].items[0].description
    line, column = description.source_position(2, len("Second "))
    assert DOC.split("\n")[line][column:] == "paragraph::"


def test_json(doc):
    plain = json.loads(json.dumps(doc.to_dict()))
    assert plain["summary"] == "Compute the mean."
    assert plain["sections"][0]["items"][0]["names"] == ["a", "b"]
    assert plain["sections"][0]["kind"] == "parameters"
    assert json.loads(json.dumps(doc.to_dict(spans=True)))["summary"]["span"] == [[2, 4], [2, 21]]


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("S.\n\nParamters\n---------\nx : int", "unknown-section"),
        ("S.\n\nNotes\n----\nText", "underline-length"),
        ("S.\n\nNotes\n-----\na\n\nNotes\n-----\nb", "duplicate-section"),
        ("S.\n\nParameters\n----------\nx: int", "missing-space-before-colon"),
        ("S.\n\nReceives\n--------\nx : int", "receives-without-yields"),
        ("S.\n\nSee Also\n--------\n:func:`~foo`", "invalid-see-also"),
        ("S.\n\nSee Also\n--------\n:func:`foo`, : text", "see-also-punctuation"),
    ],
)
def test_diagnostics(text, code):
    assert codes(text) == [code]


def test_clean_docstring_has_no_diagnostics():
    assert codes("S.\n\nParameters\n----------\nx : int\n    Text: here.") == []


def test_misspelled_section_gets_a_suggestion():
    (diagnostic,) = parse("S.\n\nParamters\n---------\nx : int").diagnostics
    assert "did you mean 'Parameters'?" in diagnostic.message


@pytest.mark.parametrize(
    "text", ["", "\n", "   ", "f(x)", "Notes\n-----", "::", "a::\n\nb", "\r\n"]
)
def test_degenerate_input_never_raises(text):
    parse(text)
    parse(text, cleaned=True)


@pytest.mark.parametrize(
    ("text", "expression", "optional", "default"),
    [
        ("int, optional", "int", True, None),
        ("bool, default True", "bool", False, "True"),
        ("bool, default=True", "bool", False, "True"),
        ("str, default: 'a, b'", "str", False, "'a, b'"),
        ("data type object, optional (default : float)", "data type object", True, "float"),
        ("int (default 5)", "int", False, "5"),
        ("dict[str, int], optional", "dict[str, int]", True, None),
        ("defaultdict", "defaultdict", False, None),
        ("the object's dtype, optional", "the object's dtype", True, None),
    ],
)
def test_type_lines(text, expression, optional, default):
    type_ = parse(f"S.\n\nParameters\n----------\nx : {text}")["Parameters"].items[0].type
    assert (type_.expression, type_.optional, type_.default) == (expression, optional, default)


@pytest.mark.parametrize(
    ("text", "expression", "shape"),
    [
        ("(M, N) array_like", "array_like", "(M, N)"),
        ("ndarray, shape (n,)", "ndarray", "(n,)"),
        ("array-like of shape (n, 2), optional", "array-like", "(n, 2)"),
        ("(M,) or (M, N) array_like", "(M,) or (M, N) array_like", None),
    ],
)
def test_shapes(text, expression, shape):
    type_ = parse(f"S.\n\nParameters\n----------\nx : {text}")["Parameters"].items[0].type
    assert (type_.expression, type_.shape) == (expression, shape)


def test_parse_source_maps_to_file_positions():
    source = (
        "class A:\n    def f(self):\n"
        '        """Sum é.\n\n        Notes\n        -----\n        Hi."""\n'
    )
    (found,) = parse_source(source)
    assert found.name == "A.f"
    hi = found.docstring["Notes"].content.span.start
    line, column = found.file_position(hi)
    assert source.split("\n")[line][column:] == 'Hi."""'
    line, column = found.file_position(found.docstring.summary.span.start)
    assert source.split("\n")[line][column:] == "Sum é."


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_parse_source_maps_positions_through_escapes(newline):
    source = (
        'def f():\n    """\\\n    A\\tb \\N{BULLET} c.\n\n    \\x41 \\d é\\\n    z\\nw\n    """\n'
    )
    source = source.replace("\n", newline)
    (found,) = parse_source(source)
    assert found.origin is None
    lines = source.split("\n")
    for row, line in enumerate(found.text.split("\n")):
        for column, character in enumerate(line):
            place = found.file_position(Position(row, column))
            written = lines[place.line][place.column :]
            assert written.startswith((character, "\\t", "\\N", "\\x41"))
    place = found.file_position(Position(found.text.count("\n") - 1, 0))
    assert lines[place.line][place.column :].startswith("w")


def test_parse_source_does_not_guess_positions_of_concatenated_text():
    (found,) = parse_source('def f():\n    "A " "b."\n')
    assert found.origin is None
    assert found.file_position(Position(0, 0)) is None


def test_parse_object():
    def f():
        """Do it.

        Parameters
        ----------
        x : int
        """

    assert isinstance(parse_object(f)["Parameters"], ParameterSection)


def test_descriptions_can_be_parsed_as_rst():
    pytest.importorskip("tree_sitter_rst")
    from numpydoc_ast.rst import parse_rst

    text = "S.\n\nParameters\n----------\nx : int\n    é see `other` here.\n"
    tree = parse_rst(parse(text)["Parameters"].items[0].description)
    pending, found = [tree.root], []
    while pending:
        node = pending.pop()
        if node.text == b"`other`":
            found.append(tree.span(node))
        pending.extend(node.children)
    (start, end) = found[0]
    assert text.split("\n")[start.line][start.column : end.column] == "`other`"
