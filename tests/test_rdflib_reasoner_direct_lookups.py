"""RDFLibReasoner per-call query methods answer from direct graph lookups, not SPARQL, with unchanged results.

The old SPARQL queries are kept here as reference oracles. The "no SPARQL" tests make ``graph.query`` raise
while the method under test runs, so they fail as long as the method still parses a SPARQL query.
"""
import inspect
from collections import Counter

import pytest
from rdflib import OWL, RDFS, Literal, URIRef

from owlapy.class_expression import OWLClass, OWLObjectSomeValuesFrom, OWLThing
from owlapy.iri import IRI
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_literal import OWLLiteral, StringOWLDatatype
from owlapy.owl_property import OWLDataProperty, OWLObjectProperty
from owlapy.owl_reasoner_rdflib import RDFLibReasoner

CARCINOGENESIS = "KGs/Carcinogenesis/carcinogenesis.owl"
FAMILY = "KGs/Family/family-benchmark_rich_background.owl"
EX = "http://example.org/t#"

TTL = """
@prefix : <http://example.org/t#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<http://example.org/t> a owl:Ontology .

:p a owl:ObjectProperty .
:name a owl:DatatypeProperty .
:age a owl:DatatypeProperty .
:dur a owl:DatatypeProperty .
:custom a owl:DatatypeProperty .
:val a owl:DatatypeProperty .
:empty a owl:DatatypeProperty .

:Root a owl:Class .
:Mid a owl:Class ; rdfs:subClassOf :Root .
:Leaf a owl:Class ; rdfs:subClassOf :Mid ,
    [ a owl:Restriction ; owl:onProperty :p ; owl:someValuesFrom :Root ] .
[ a owl:Restriction ; owl:onProperty :p ; owl:someValuesFrom :Mid ] rdfs:subClassOf :Leaf .
:Leaf2 a owl:Class .
:Lone a owl:Class .
:NewSub a owl:Class .
:NewSuper a owl:Class .

:E1 a owl:Class ; owl:equivalentClass :E2 , :E1 , [ a owl:Class ; owl:unionOf ( :Root :Mid ) ] .
:E3 a owl:Class ; owl:equivalentClass :E1 .
:E2 a owl:Class .
:D1 a owl:Class ; owl:disjointWith :D2 , :D1 , [ a owl:Class ; owl:unionOf ( :Root :Mid ) ] .
:D3 a owl:Class ; owl:disjointWith :D1 .
:D2 a owl:Class .

:i1 a owl:NamedIndividual ; owl:sameAs :i2 , :i1 , [ a owl:Thing ] .
:i3 a owl:NamedIndividual ; owl:sameAs :i1 .
:i2 a owl:NamedIndividual .
:i4 a owl:NamedIndividual .

:j1 a owl:NamedIndividual ; owl:differentFrom :j2 .
:j3 a owl:NamedIndividual ; owl:differentFrom :j1 .
:j2 a owl:NamedIndividual .
:k1 a owl:NamedIndividual .
:k2 a owl:NamedIndividual .
:k3 a owl:NamedIndividual .
:k4 a owl:NamedIndividual .
:m1 a owl:NamedIndividual .
:m2 a owl:NamedIndividual .

[ a owl:AllDifferent ; owl:distinctMembers ( :j1 :k1 :k2 [ a owl:Thing ] ) ] .
[ a owl:AllDifferent ; owl:members ( :j1 :k3 :j1 ) ] .
[ a owl:AllDifferent ; owl:distinctMembers ( :k1 :k4 ) ] .
[ a owl:AllDifferent ; owl:members ( :m1 :m2 ) ] .

:a a owl:NamedIndividual ;
   :name "x" , "x"@en , "y" ;
   :age 1 , "01"^^xsd:integer , 2.5 ;
   :dur "P1D"^^xsd:duration ;
   :custom "z"^^<http://example.org/dt> ;
   :val :b , "lit1" , 5 .
:b a owl:NamedIndividual .
"""


# ---- old SPARQL queries, kept as reference oracles ----------------------------------------------

def old_data_property_values(r, e, pe):
    q = f"""SELECT DISTINCT ?value WHERE {{ <{e.str}> <{pe.str}> ?value . FILTER(isLiteral(?value)) }}"""
    out = []
    for row in r._graph.query(q):
        lit = row.value
        try:
            out.append(OWLLiteral(lit.toPython()))
        except NotImplementedError:
            out.append(OWLLiteral(str(lit), StringOWLDatatype))
    return out


def old_pair(r, ce, pred):
    q = f"""SELECT DISTINCT ?x WHERE {{
        {{ <{ce.str}> {pred} ?x }} UNION {{ ?x {pred} <{ce.str}> }}
        FILTER(isIRI(?x) && ?x != <{ce.str}>) }}"""
    return {str(row.x) for row in r._graph.query(q)}


def old_different(r, ind):
    u = ind.str
    q = f"""SELECT DISTINCT ?other WHERE {{
        {{ <{u}> owl:differentFrom ?other }} UNION {{ ?other owl:differentFrom <{u}> }}
        UNION {{ ?axiom a owl:AllDifferent ; owl:distinctMembers ?list .
                 ?list rdf:rest*/rdf:first <{u}> . ?list rdf:rest*/rdf:first ?other . }}
        UNION {{ ?axiom a owl:AllDifferent ; owl:members ?list .
                 ?list rdf:rest*/rdf:first <{u}> . ?list rdf:rest*/rdf:first ?other . }}
        FILTER(isIRI(?other) && ?other != <{u}>) }}"""
    return {str(row.other) for row in r._graph.query(q)}


def old_subs(r, cls):
    q = f"SELECT DISTINCT ?s WHERE {{ ?s rdfs:subClassOf <{cls.str}> . FILTER(isIRI(?s)) }}"
    return {str(row.s) for row in r._graph.query(q)}


def old_supers(r, cls):
    q = f"SELECT DISTINCT ?s WHERE {{ <{cls.str}> rdfs:subClassOf ?s . FILTER(isIRI(?s)) }}"
    return {str(row.s) for row in r._graph.query(q)}


# ---- helpers --------------------------------------------------------------------------------------

def iris(xs):
    return {x.str for x in xs}


def C(n):
    return OWLClass(EX + n)


def I(n):
    return OWLNamedIndividual(EX + n)


def DP(n):
    return OWLDataProperty(EX + n)


def add_triple(r, triple):
    """Add to the reasoner's graph and to the ontology's, so the triple survives flush()."""
    r._graph.add(triple)
    onto_graph = r.get_root_ontology().rdflib_graph
    if onto_graph is not r._graph:
        onto_graph.add(triple)


def boom(*args, **kwargs):
    raise AssertionError("SPARQL query executed; expected a direct graph lookup")


@pytest.fixture
def small(tmp_path):
    p = tmp_path / "t.ttl"
    p.write_text(TTL)
    return RDFLibReasoner(str(p))


@pytest.fixture
def nosparql(small, monkeypatch):
    """The small reasoner with graph.query disabled (the prefill has already run)."""
    monkeypatch.setattr(small._graph, "query", boom)
    return small


@pytest.fixture(scope="module")
def carc():
    return RDFLibReasoner(CARCINOGENESIS)


@pytest.fixture(scope="module")
def family():
    return RDFLibReasoner(FAMILY)


# ---- 1. data_property_values ----------------------------------------------------------------------

def test_data_property_values_literals_only_without_sparql(nosparql):
    got = list(nosparql.data_property_values(I("a"), DP("val")))
    assert Counter(got) == Counter([OWLLiteral("lit1"), OWLLiteral(5)])


def test_data_property_values_dedupe_by_term_identity(small):
    # "x", "x"@en, "y" are three terms; "1", "01" (both xsd:integer) and 2.5 are three terms.
    names = list(small.data_property_values(I("a"), DP("name")))
    assert Counter(names) == Counter(old_data_property_values(small, I("a"), DP("name")))
    assert len(names) == 3
    ages = list(small.data_property_values(I("a"), DP("age")))
    assert Counter(ages) == Counter(old_data_property_values(small, I("a"), DP("age")))
    assert len(ages) == 2  # rdflib normalises "01"^^xsd:integer to the same term as 1


def test_data_property_values_duration_falls_back_to_string_without_sparql(nosparql):
    assert list(nosparql.data_property_values(I("a"), DP("dur"))) == [OWLLiteral("P1D", StringOWLDatatype)]


def test_data_property_values_custom_datatype_matches_oracle_without_sparql(small, monkeypatch):
    expected = Counter(old_data_property_values(small, I("a"), DP("custom")))
    monkeypatch.setattr(small._graph, "query", boom)
    assert Counter(small.data_property_values(I("a"), DP("custom"))) == expected
    assert sum(expected.values()) == 1


def test_data_property_values_no_values_is_empty_without_sparql(nosparql):
    assert list(nosparql.data_property_values(I("a"), DP("empty"))) == []
    assert list(nosparql.data_property_values(I("b"), DP("name"))) == []


def test_data_property_values_is_generator_and_sees_changes_immediately(small):
    gen = small.data_property_values(I("a"), DP("empty"))
    assert inspect.isgenerator(gen)
    assert list(gen) == []
    small._graph.add((URIRef(EX + "a"), URIRef(EX + "empty"), Literal("fresh")))  # no flush()
    assert list(small.data_property_values(I("a"), DP("empty"))) == [OWLLiteral("fresh")]


# ---- 2/3. equivalent_classes, disjoint_classes ------------------------------------------------------

@pytest.mark.parametrize("name,expected", [("E1", {"E2", "E3"}), ("E2", {"E1"}), ("E3", {"E1"}), ("Lone", set())])
def test_equivalent_classes_both_directions_named_only_without_sparql(nosparql, name, expected):
    assert iris(nosparql.equivalent_classes(C(name))) == {EX + n for n in expected}


@pytest.mark.parametrize("name,expected", [("D1", {"D2", "D3"}), ("D2", {"D1"}), ("D3", {"D1"}), ("Lone", set())])
def test_disjoint_classes_both_directions_named_only_without_sparql(nosparql, name, expected):
    assert iris(nosparql.disjoint_classes(C(name))) == {EX + n for n in expected}


def test_equivalent_and_disjoint_classes_results_are_owlclasses(nosparql):
    assert all(isinstance(c, OWLClass) for c in nosparql.equivalent_classes(C("E1")))
    assert all(isinstance(c, OWLClass) for c in nosparql.disjoint_classes(C("D1")))


def test_equivalent_and_disjoint_classes_non_class_input_is_empty_iterator(nosparql):
    ce = OWLObjectSomeValuesFrom(OWLObjectProperty(EX + "p"), C("Root"))
    for fn in (nosparql.equivalent_classes, nosparql.disjoint_classes):
        res = fn(ce)
        assert iter(res) is res
        assert list(res) == []


def test_equivalent_and_disjoint_classes_are_generators(small):
    assert inspect.isgenerator(small.equivalent_classes(C("E1")))
    assert inspect.isgenerator(small.disjoint_classes(C("D1")))


def test_equivalent_and_disjoint_classes_see_changes_immediately(small):
    small._graph.add((URIRef(EX + "Lone"), OWL.equivalentClass, URIRef(EX + "E2")))
    small._graph.add((URIRef(EX + "D2"), OWL.disjointWith, URIRef(EX + "Lone")))
    assert iris(small.equivalent_classes(C("Lone"))) == {EX + "E2"}
    assert iris(small.disjoint_classes(C("Lone"))) == {EX + "D2"}


# ---- 4. same_individuals ----------------------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [("i1", {"i2", "i3"}), ("i2", {"i1"}), ("i3", {"i1"}), ("i4", set())])
def test_same_individuals_both_directions_iri_only_without_sparql(nosparql, name, expected):
    assert iris(nosparql.same_individuals(I(name))) == {EX + n for n in expected}


def test_same_individuals_is_generator_of_individuals_and_fresh(small):
    assert inspect.isgenerator(small.same_individuals(I("i1")))
    small._graph.add((URIRef(EX + "i4"), OWL.sameAs, URIRef(EX + "i2")))
    res = list(small.same_individuals(I("i2")))
    assert all(isinstance(i, OWLNamedIndividual) for i in res)
    assert iris(res) == {EX + "i1", EX + "i4"}


# ---- 5/6/7. different_individuals ---------------------------------------------------------------------

def test_different_individuals_differentfrom_both_directions_without_sparql(nosparql):
    assert iris(nosparql.different_individuals(I("j2"))) == {EX + "j1"}
    assert iris(nosparql.different_individuals(I("j3"))) == {EX + "j1"}


def test_different_individuals_all_different_lists_without_sparql(nosparql):
    # k4 sits in one distinctMembers list with k1; m1/m2 in an owl:members list.
    assert iris(nosparql.different_individuals(I("k4"))) == {EX + "k1"}
    assert iris(nosparql.different_individuals(I("m1"))) == {EX + "m2"}
    assert iris(nosparql.different_individuals(I("m2"))) == {EX + "m1"}


def test_different_individuals_blank_member_dropped(nosparql):
    assert iris(nosparql.different_individuals(I("k2"))) == {EX + "j1", EX + "k1"}


def test_different_individuals_list_containing_individual_itself(nosparql):
    # j1 occurs twice in the owl:members list (j1 k3 j1); j1 itself must not be returned.
    res = iris(nosparql.different_individuals(I("j1")))
    assert EX + "j1" not in res
    assert EX + "k3" in res


def test_different_individuals_union_over_several_all_different_and_differentfrom(nosparql):
    assert iris(nosparql.different_individuals(I("j1"))) == {EX + n for n in ("j2", "j3", "k1", "k2", "k3")}
    assert iris(nosparql.different_individuals(I("k1"))) == {EX + n for n in ("j1", "k2", "k4")}


def test_different_individuals_unrelated_is_empty_and_generator(small):
    assert inspect.isgenerator(small.different_individuals(I("i4")))
    assert list(small.different_individuals(I("i4"))) == []


def test_different_individuals_sees_new_axioms_immediately(small):
    small._graph.add((URIRef(EX + "i4"), OWL.differentFrom, URIRef(EX + "i2")))
    assert iris(small.different_individuals(I("i2"))) == {EX + "i4"}


def test_small_ontology_oracle_parity_for_individual_methods(small):
    for n in ("i1", "i2", "i3", "i4", "j1", "j2", "j3", "k1", "k2", "k3", "k4", "m1", "m2", "a", "b"):
        assert iris(small.different_individuals(I(n))) == old_different(small, I(n)), n
        assert iris(small.same_individuals(I(n))) == old_pair(small, I(n), "owl:sameAs"), n


# ---- 8/10. sub_classes(direct=True) cache behaviour -----------------------------------------------------

def test_direct_subclasses_on_cache_miss_without_sparql(nosparql):
    assert C("Leaf") not in nosparql._subclass_cache  # only a blank subclass: not prefilled
    assert list(nosparql.sub_classes(C("Leaf"), direct=True)) == []  # blank-node subclass dropped
    assert list(nosparql.sub_classes(C("Lone"), direct=True)) == []
    assert list(nosparql.sub_classes(C("Leaf2"), direct=True)) == []


def test_direct_subclasses_miss_result_is_stored_in_cache(nosparql):
    list(nosparql.sub_classes(C("Lone"), direct=True))
    assert nosparql._subclass_cache[C("Lone")] == set()


def test_direct_subclasses_prefill_unchanged(small):
    assert small._subclass_cache[C("Root")] == {C("Mid")}
    assert small._subclass_cache[C("Mid")] == {C("Leaf")}
    assert iris(small.sub_classes(C("Mid"), direct=True)) == {EX + "Leaf"}


def test_direct_subclasses_returns_iterator(nosparql):
    res = nosparql.sub_classes(C("Lone"), direct=True)
    assert iter(res) is res


def test_direct_subclasses_new_subclass_hidden_until_flush(small):
    assert list(small.sub_classes(C("Leaf2"), direct=True)) == []
    add_triple(small, (URIRef(EX + "NewSub"), RDFS.subClassOf, URIRef(EX + "Leaf2")))
    assert list(small.sub_classes(C("Leaf2"), direct=True)) == []
    small.flush()
    assert iris(small.sub_classes(C("Leaf2"), direct=True)) == {EX + "NewSub"}


# ---- 9/11. _direct_superclasses cache behaviour ------------------------------------------------------------

def test_direct_superclasses_on_cache_miss_without_sparql(nosparql):
    assert C("Root") not in nosparql._superclass_cache
    assert list(nosparql._direct_superclasses(C("Root"))) == []
    assert list(nosparql._direct_superclasses(C("Lone"))) == []
    assert nosparql._superclass_cache[C("Root")] == set()


def test_direct_superclasses_prefill_unchanged_and_blank_dropped(small):
    assert small._superclass_cache[C("Leaf")] == {C("Mid")}
    assert iris(small._direct_superclasses(C("Leaf"))) == {EX + "Mid"}


def test_direct_superclasses_new_superclass_hidden_until_flush(small):
    assert list(small._direct_superclasses(C("Lone"))) == []
    add_triple(small, (URIRef(EX + "Lone"), RDFS.subClassOf, URIRef(EX + "NewSuper")))
    assert list(small._direct_superclasses(C("Lone"))) == []
    small.flush()
    assert iris(small._direct_superclasses(C("Lone"))) == {EX + "NewSuper"}


def test_hierarchy_results_unchanged(small):
    thing = {OWLThing.str}
    assert iris(small.super_classes(C("Leaf"), direct=False)) - thing == {EX + "Mid", EX + "Root"}
    assert iris(small.super_classes(C("Lone"), direct=True)) - thing == set()
    assert iris(small.sub_classes(C("Root"), direct=False)) == {EX + "Mid", EX + "Leaf"}
    thing_direct = iris(small.sub_classes(OWLThing, direct=True))
    assert EX + "Root" in thing_direct and EX + "Mid" not in thing_direct and EX + "Lone" in thing_direct


# ---- 12. parity on real ontologies ---------------------------------------------------------------------------

def _sample(seq, n):
    seq = sorted(seq, key=lambda x: x.str)
    step = max(1, len(seq) // n)
    return seq[::step]


@pytest.mark.parametrize("fixture_name", ["carc", "family"])
def test_class_methods_match_sparql_oracles(fixture_name, request):
    r = request.getfixturevalue(fixture_name)
    classes = [c for c in r.get_root_ontology().classes_in_signature() if not c.is_owl_thing()]
    assert classes
    for c in classes:
        assert iris(r.equivalent_classes(c)) == old_pair(r, c, "owl:equivalentClass"), c
        assert iris(r.disjoint_classes(c)) == old_pair(r, c, "owl:disjointWith"), c
        assert iris(r.sub_classes(c, direct=True)) == old_subs(r, c), c
        assert iris(r._direct_superclasses(c)) == old_supers(r, c), c


@pytest.mark.parametrize("fixture_name", ["carc", "family"])
def test_individual_methods_match_sparql_oracles(fixture_name, request):
    r = request.getfixturevalue(fixture_name)
    inds = _sample(r.get_root_ontology().individuals_in_signature(), 150)
    assert inds
    for i in inds:
        assert iris(r.same_individuals(i)) == old_pair(r, i, "owl:sameAs"), i
        assert iris(r.different_individuals(i)) == old_different(r, i), i


@pytest.mark.parametrize("fixture_name", ["carc", "family"])
def test_data_property_values_match_sparql_oracle(fixture_name, request):
    r = request.getfixturevalue(fixture_name)
    onto = r.get_root_ontology()
    props = list(onto.data_properties_in_signature())
    inds = _sample(onto.individuals_in_signature(), 150)
    assert inds
    assert props or fixture_name == "family"  # the Family KG has no data properties
    for p in props:
        for i in inds:
            assert Counter(r.data_property_values(i, p)) == Counter(old_data_property_values(r, i, p)), (i, p)


def test_carcinogenesis_leaf_classes_use_cache_miss_path_and_match_oracle():
    r = RDFLibReasoner(CARCINOGENESIS)
    classes = [c for c in r.get_root_ontology().classes_in_signature() if not c.is_owl_thing()]
    leaves = [c for c in classes if c not in r._subclass_cache]
    assert leaves
    expected = {c: {OWLClass(IRI.create(u)) for u in old_subs(r, c)} for c in leaves}
    r._graph.query = boom
    for c in leaves:
        assert set(r.sub_classes(c, direct=True)) == expected[c]
        assert r._subclass_cache[c] == expected[c]
