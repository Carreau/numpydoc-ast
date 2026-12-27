"""Pytest plugin: run numpydoc's own tests with this parser in place of its own."""

from numpydoc_ast import compat

compat.install()
