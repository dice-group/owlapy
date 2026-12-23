import pytest

from owlapy.owl_ontology import RDFLibOntology


def test_missing_file_raises_file_not_found_with_path():
    with pytest.raises(FileNotFoundError, match="nope.owl"):
        RDFLibOntology("nope.owl")


def test_iri_like_path_hints_load_false():
    with pytest.raises(FileNotFoundError, match="load=False"):
        RDFLibOntology("http://example.com/new")
