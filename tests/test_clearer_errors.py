"""Missing files, bad IRIs and bad namespaces raise errors that say how to fix them (#339)."""
import pickle
import shutil
from pathlib import Path

import pytest

from owlapy import dl_to_owl_expression, manchester_to_owl_expression
from owlapy.class_expression import OWLClass, OWLObjectSomeValuesFrom
from owlapy.iri import IRI
from owlapy.namespaces import Namespaces
from owlapy.owl_axiom import OWLDeclarationAxiom
from owlapy.owl_ontology import RDFLibOntology, SyncOntology
from owlapy.owl_property import OWLObjectProperty
from owlapy.parser import DLSyntaxParser, ManchesterOWLSyntaxParser

FATHER = "KGs/Family/father.owl"
NS = "http://example.com/father#"
PARSERS = [(dl_to_owl_expression, DLSyntaxParser, "∃ hasChild.male"),
           (manchester_to_owl_expression, ManchesterOWLSyntaxParser, "hasChild some male")]

both_ontologies = pytest.mark.parametrize("ontology_cls", [RDFLibOntology, SyncOntology])
both_parsers = pytest.mark.parametrize("parse, parser_cls, expression", PARSERS)


# --- Ontology files ---

@both_ontologies
@pytest.mark.parametrize("path", ["nope.owl", Path("nope.owl"), IRI.create("nope.owl", is_file_path=True)])
def test_missing_file(ontology_cls, path):
    with pytest.raises(FileNotFoundError, match="nope.owl") as error:
        ontology_cls(path)
    assert "load=False" not in str(error.value)


@both_ontologies
@pytest.mark.parametrize("iri", ["http://example.com/new", IRI.create("http://example.com/new"),
                                 "urn:x:new", "file:///nope.owl"])
def test_loading_an_iri_mentions_load_false(ontology_cls, iri):
    with pytest.raises(FileNotFoundError, match="load=False") as error:
        ontology_cls(iri)
    assert (iri.str if isinstance(iri, IRI) else iri) in str(error.value)


@both_ontologies
@pytest.mark.parametrize("convert", [str, Path, lambda p: str(Path(p).absolute()),
                                     lambda p: IRI.create(p, is_file_path=True),
                                     lambda p: IRI.create(str(Path(p).absolute()))])
def test_loading_an_existing_file(ontology_cls, convert):
    onto = ontology_cls(convert(FATHER))
    assert OWLClass(NS + "male") in set(onto.classes_in_signature())


@both_ontologies
def test_path_behaves_like_str(ontology_cls):
    from_path, from_str = ontology_cls(Path(FATHER)), ontology_cls(FATHER)
    assert repr(from_path) == repr(from_str)
    assert from_path == from_str
    assert hash(from_path) == hash(from_str)


def test_sync_ontology_path_with_load_false():
    onto = SyncOntology(Path("new.owl"), load=False)
    assert onto.get_ontology_id().get_ontology_iri().str == "file:" + str(Path("new.owl").absolute())


def test_rdflib_ontology_saves_with_a_path(tmp_path):
    source, target = tmp_path / "father.owl", tmp_path / "sub" / "copy.owl"
    shutil.copy(FATHER, source)
    onto = RDFLibOntology(source)
    new_class = OWLClass(NS + "grandfather")
    onto.add_axiom(OWLDeclarationAxiom(new_class))

    onto.save(target)
    assert new_class in set(RDFLibOntology(target).classes_in_signature())
    assert new_class not in set(RDFLibOntology(source).classes_in_signature())

    onto.save(inplace=True)
    assert new_class in set(RDFLibOntology(source).classes_in_signature())


# --- IRIs ---

@pytest.mark.parametrize("name", ["male", "", "male#a", ":male", "C:\\male.owl"])
@pytest.mark.parametrize("create", [IRI.create, OWLClass])
def test_bare_name_says_a_full_iri_is_needed(create, name):
    with pytest.raises(ValueError, match="full IRI is needed.*http://example.com/father#male") as error:
        create(name)
    assert repr(name) in str(error.value)
    assert "file" not in str(error.value)


@pytest.mark.parametrize("text, namespace, remainder", [("urn:x:male", "urn:x:", "male"),
                                                        ("urn:isbn:123#title", "urn:isbn:123#", "title"),
                                                        ("mailto:a@example.com", "mailto:", "a@example.com")])
def test_iri_without_slash(text, namespace, remainder):
    iri = IRI.create(text)
    assert (iri.get_namespace(), iri.get_remainder(), iri.str) == (namespace, remainder, text)
    assert iri == IRI(namespace, remainder) == IRI.create(namespace, remainder)
    assert hash(iri) == hash(IRI(namespace, remainder))
    assert pickle.loads(pickle.dumps(iri)) == iri
    assert pickle.loads(pickle.dumps(OWLClass(text))) == OWLClass(iri)


def test_iri_without_slash_rejects_whitespace():
    with pytest.raises(ValueError, match="whitespace"):
        IRI.create("urn:x:a b")


def test_namespace_without_separator():
    with pytest.raises(ValueError, match="must end in '#', '/' or ':', got 'http://example.com/father'"):
        IRI.create("http://example.com/father", "male")


def test_is_file_path_still_accepts_any_path():
    assert IRI.create("male.owl", is_file_path=True).str == "male.owl"


@both_ontologies
def test_urn_iris_in_ontologies(ontology_cls, tmp_path):
    onto = ontology_cls("urn:x:onto", load=False)
    onto.add_axiom(OWLDeclarationAxiom(OWLClass("urn:x:male")))
    path = str(tmp_path / "urn.owl")
    onto.save(path)
    loaded = ontology_cls(path)
    assert loaded.get_ontology_id().get_ontology_iri() == IRI.create("urn:x:onto")
    assert list(loaded.classes_in_signature()) == [OWLClass("urn:x:male")]


# --- Parser namespaces ---

@both_parsers
def test_namespace_is_checked_before_parsing(parse, parser_cls, expression):
    match = "must end in '#', '/' or ':', got 'http://example.com/father'"
    with pytest.raises(ValueError, match=match):
        parse(expression, "http://example.com/father")
    with pytest.raises(ValueError, match=match):
        parser_cls("http://example.com/father")
    parser = parser_cls()
    with pytest.raises(ValueError, match=match):
        parser.ns = "http://example.com/father"
    with pytest.raises(TypeError, match="namespace"):
        parse(expression, 3)


@both_parsers
@pytest.mark.parametrize("namespace", [NS, "http://example.com/", "urn:x:", Namespaces("ex", NS)])
def test_valid_namespaces(parse, parser_cls, expression, namespace):
    prefix = namespace.ns if isinstance(namespace, Namespaces) else namespace
    expected = OWLObjectSomeValuesFrom(OWLObjectProperty(prefix + "hasChild"), OWLClass(prefix + "male"))
    assert parse(expression, namespace) == expected
    assert parser_cls(namespace).parse_expression(expression) == expected


@both_parsers
@pytest.mark.parametrize("namespace", [None, ""])
def test_no_namespace_is_enough_for_full_iris(parse, parser_cls, expression, namespace):
    assert parse(f"<{NS}male>", namespace) == OWLClass(NS + "male")
    assert parser_cls(namespace).parse_expression(f"<{NS}male>") == OWLClass(NS + "male")
    with pytest.raises(Exception, match="namespace attribute of the parser has to be set"):
        parse(expression, namespace)


@pytest.mark.parametrize("name, full", [("owl:Thing", "http://www.w3.org/2002/07/owl#Thing"),
                                        ("xsd:integer", "http://www.w3.org/2001/XMLSchema#integer")])
def test_unexpanded_standard_prefix(name, full):
    with pytest.raises(ValueError, match="abbreviated name") as error:
        IRI.create(name)
    assert full in str(error.value)
