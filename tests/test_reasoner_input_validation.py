"""Invalid reasoner input raises a clear error instead of giving empty results or unrelated errors (#338)."""
from pathlib import Path

import pytest

from owlapy.class_expression import OWLClass, OWLObjectSomeValuesFrom
from owlapy.iri import IRI
from owlapy.owl_ontology import RDFLibOntology, SyncOntology
from owlapy.owl_property import OWLObjectProperty
from owlapy.owl_reasoner import SyncReasoner
from owlapy.owl_reasoner_rdflib import RDFLibReasoner

FATHER = "KGs/Family/father.owl"
NS = "http://example.com/father#"
MALE = OWLClass(NS + "male")
HAS_CHILD = OWLObjectProperty(NS + "hasChild")
SUBCLASS = "InferredSubClassAxiomGenerator"


@pytest.fixture(scope="module")
def sync_reasoner():
    with SyncReasoner(FATHER) as reasoner:
        yield reasoner


@pytest.fixture(scope="module")
def rdflib_reasoner():
    return RDFLibReasoner(FATHER)


@pytest.fixture(params=["sync", "index", "sparql"])
def instances(request, sync_reasoner, rdflib_reasoner):
    if request.param == "sync":
        return sync_reasoner.instances
    return lambda ce: rdflib_reasoner.instances(ce, engine=request.param)


# Nothing below iterates the result: the error has to be raised by the call itself.
@pytest.mark.parametrize("text", ["male", "∃ hasChild.male", ""])
def test_instances_rejects_strings(instances, text):
    with pytest.raises(TypeError, match="dl_to_owl_expression.*manchester_to_owl_expression"):
        instances(text)


@pytest.mark.parametrize("value", [None, 1, b"male", [MALE], HAS_CHILD, IRI.create(NS + "male")])
def test_instances_rejects_other_types(instances, value):
    with pytest.raises(TypeError, match=f"expects an OWLClassExpression, got {type(value).__name__}"):
        instances(value)


def test_instances_still_accepts_class_expressions(instances):
    assert {i.remainder for i in instances(MALE)} == {"stefan", "markus", "martin", "heinz"}
    assert {i.remainder for i in instances(OWLObjectSomeValuesFrom(HAS_CHILD, MALE))} == {"stefan", "martin", "anna"}


def test_sync_reasoner_rejects_rdflib_ontology():
    with pytest.raises(TypeError, match="got RDFLibOntology.*pass the path.*SyncOntology"):
        SyncReasoner(RDFLibOntology(FATHER))


@pytest.mark.parametrize("value", [None, 1, FATHER.encode()])
def test_sync_reasoner_rejects_other_types(value):
    with pytest.raises(TypeError, match=f"expects a SyncOntology or the path.*got {type(value).__name__}"):
        SyncReasoner(value)


def test_reasoners_accept_path_like(sync_reasoner, rdflib_reasoner):
    with SyncReasoner(Path(FATHER)) as reasoner:
        assert reasoner.instances(MALE) == sync_reasoner.instances(MALE)
    assert set(RDFLibReasoner(Path(FATHER)).instances(MALE)) == set(rdflib_reasoner.instances(MALE))


def test_sync_reasoner_still_accepts_sync_ontology():
    ontology = SyncOntology(FATHER)
    with SyncReasoner(ontology) as reasoner:
        assert reasoner.ontology is ontology


@pytest.mark.parametrize("types", [["Foo"], "Foo", "all", [SUBCLASS, "Foo"]])
def test_infer_axioms_rejects_unknown_types(sync_reasoner, types):
    with pytest.raises(ValueError, match=f"Unknown inference type.*Valid types.*{SUBCLASS}"):
        sync_reasoner.infer_axioms(types)


def test_infer_axioms_accepts_single_string(sync_reasoner):
    from_list = list(sync_reasoner.infer_axioms([SUBCLASS]))
    assert len(from_list) == 4
    assert set(sync_reasoner.infer_axioms(SUBCLASS)) == set(from_list)


def test_infer_axioms_none_means_all_types(sync_reasoner):
    every_type = set(sync_reasoner.infer_axioms(list(sync_reasoner.inference_types_mapping)))
    assert set(sync_reasoner.infer_axioms(None)) == set(sync_reasoner.infer_axioms()) == every_type
    assert every_type > set(sync_reasoner.infer_axioms(SUBCLASS))


def test_infer_axioms_returns_iterator_and_keeps_empty_list(sync_reasoner):
    axioms = sync_reasoner.infer_axioms([SUBCLASS])
    assert iter(axioms) is axioms
    assert list(sync_reasoner.infer_axioms([])) == []


# infer_axioms_and_save() adds the inferred axioms to the loaded ontology, so these use their own reasoner.
def _saved_axioms(path, **kwargs):
    with SyncReasoner(FATHER) as reasoner:
        reasoner.infer_axioms_and_save(str(path), **kwargs)
    ontology = SyncOntology(str(path))
    return {str(axiom) for axiom in ontology.get_owlapi_ontology().getAxioms()}


def test_infer_axioms_and_save_defaults_to_all_types(tmp_path, sync_reasoner):
    by_default = _saved_axioms(tmp_path / "default.owl")
    assert by_default == _saved_axioms(tmp_path / "all.owl",
                                       inference_types=list(sync_reasoner.inference_types_mapping))
    assert by_default > _saved_axioms(tmp_path / "none.owl", inference_types=[])


def test_infer_axioms_and_save_accepts_single_string(tmp_path):
    from_string = _saved_axioms(tmp_path / "string.owl", inference_types=SUBCLASS)
    assert from_string == _saved_axioms(tmp_path / "list.owl", inference_types=[SUBCLASS])
    assert from_string > _saved_axioms(tmp_path / "none.owl", inference_types=[])


@pytest.mark.parametrize("types", [["Typo"], "Typo", [SUBCLASS, "Typo"]])
def test_infer_axioms_and_save_rejects_unknown_types(tmp_path, sync_reasoner, types):
    output = tmp_path / "out.owl"
    with pytest.raises(ValueError, match="Unknown inference type.*Typo.*Valid types"):
        sync_reasoner.infer_axioms_and_save(str(output), inference_types=types)
    assert not output.exists()


@pytest.mark.parametrize("value", ["male", "", b"male", ["male"]])
def test_mapper_rejects_strings(sync_reasoner, value):
    with pytest.raises(TypeError, match="Cannot map"):
        sync_reasoner.mapper.map_(value)


def test_mapper_still_maps_other_iterables(sync_reasoner):
    assert list(sync_reasoner.mapper.map_(c for c in [MALE])) == [sync_reasoner.mapper.map_(MALE)]
