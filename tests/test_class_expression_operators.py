"""Tests for the `&`, `|` and `~` operators on class expressions (#337)."""
import inspect

import pytest

import owlapy.class_expression as ce_module
from owlapy.class_expression import (
    OWLClass,
    OWLClassExpression,
    OWLDataAllValuesFrom,
    OWLDataExactCardinality,
    OWLDataHasValue,
    OWLDataMaxCardinality,
    OWLDataMinCardinality,
    OWLDataOneOf,
    OWLDataSomeValuesFrom,
    OWLNothing,
    OWLObjectAllValuesFrom,
    OWLObjectComplementOf,
    OWLObjectExactCardinality,
    OWLObjectHasSelf,
    OWLObjectHasValue,
    OWLObjectIntersectionOf,
    OWLObjectMaxCardinality,
    OWLObjectMinCardinality,
    OWLObjectOneOf,
    OWLObjectSomeValuesFrom,
    OWLObjectUnionOf,
    OWLThing,
)
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_literal import IntegerOWLDatatype, OWLLiteral
from owlapy.owl_property import OWLDataProperty, OWLObjectProperty
from owlapy.render import DLSyntaxObjectRenderer, ManchesterOWLSyntaxOWLObjectRenderer

NS = "http://example.com/society#"
A, B, C, D = (OWLClass(NS + name) for name in "ABCD")
has_child = OWLObjectProperty(NS + "hasChild")
has_age = OWLDataProperty(NS + "hasAge")
john = OWLNamedIndividual(NS + "john")
five = OWLLiteral(5)

ALL_KINDS = [
    A,
    OWLThing,
    OWLNothing,
    OWLObjectIntersectionOf([A, B]),
    OWLObjectUnionOf([A, B]),
    OWLObjectComplementOf(A),
    OWLObjectSomeValuesFrom(has_child, A),
    OWLObjectAllValuesFrom(has_child, A),
    OWLObjectMinCardinality(1, has_child, A),
    OWLObjectMaxCardinality(1, has_child, A),
    OWLObjectExactCardinality(1, has_child, A),
    OWLObjectHasSelf(has_child),
    OWLObjectHasValue(has_child, john),
    OWLObjectOneOf([john]),
    OWLDataSomeValuesFrom(has_age, IntegerOWLDatatype),
    OWLDataAllValuesFrom(has_age, IntegerOWLDatatype),
    OWLDataMinCardinality(1, has_age, IntegerOWLDatatype),
    OWLDataMaxCardinality(1, has_age, IntegerOWLDatatype),
    OWLDataExactCardinality(1, has_age, IntegerOWLDatatype),
    OWLDataHasValue(has_age, five),
]
all_kinds = pytest.mark.parametrize("ce", ALL_KINDS, ids=lambda ce: type(ce).__name__)


def ops(ce):
    """Operands as a list: nary equality ignores the order, so order has to be compared separately."""
    return list(ce.operands())


def test_all_kinds_is_complete():
    concrete = {cls for _, cls in inspect.getmembers(ce_module, inspect.isclass)
                if issubclass(cls, OWLClassExpression) and hasattr(cls, "type_index")}
    assert concrete == {type(ce) for ce in ALL_KINDS}


@all_kinds
def test_and(ce):
    own = ops(ce) if isinstance(ce, OWLObjectIntersectionOf) else [ce]
    for result, expected in ((ce & D, own + [D]), (D & ce, [D] + own)):
        assert type(result) is OWLObjectIntersectionOf
        assert ops(result) == expected
        assert result == OWLObjectIntersectionOf(expected)
        assert hash(result) == hash(OWLObjectIntersectionOf(expected))


@all_kinds
def test_or(ce):
    own = ops(ce) if isinstance(ce, OWLObjectUnionOf) else [ce]
    for result, expected in ((ce | D, own + [D]), (D | ce, [D] + own)):
        assert type(result) is OWLObjectUnionOf
        assert ops(result) == expected
        assert result == OWLObjectUnionOf(expected)
        assert hash(result) == hash(OWLObjectUnionOf(expected))


@all_kinds
def test_invert(ce):
    assert ~ce == OWLObjectComplementOf(ce) == ce.get_object_complement_of()
    assert ~~ce == ce


def test_chains_are_flat_and_ordered():
    for result in (C & A & B, C & (A & B)):
        assert ops(result) == [C, A, B]
    for result in (C | A | B, C | (A | B)):
        assert ops(result) == [C, A, B]
    assert ops((D & B) & (C & A)) == [D, B, C, A]
    assert ops((D | B) | (C | A)) == [D, B, C, A]


def test_no_flattening_across_types():
    assert ops((A | B) & C) == [A | B, C]
    assert ops((A & B) | C) == [A & B, C]
    assert ops(A | B & C) == [A, B & C]
    assert ops(~(A & B) & C) == [~(A & B), C]


def test_nested_operands_of_an_operand_are_kept():
    nested = OWLObjectIntersectionOf([OWLObjectIntersectionOf([A, B]), C])
    assert ops(nested & D) == [OWLObjectIntersectionOf([A, B]), C, D]


def test_no_simplification_and_operands_unchanged():
    assert ops(A & A) == [A, A]
    assert ops(A | OWLThing) == [A, OWLThing]
    left = original = A & B
    left &= C
    assert ops(left) == [A, B, C]
    assert ops(original) == [A, B]


def test_rendering():
    dl, manchester = DLSyntaxObjectRenderer(), ManchesterOWLSyntaxOWLObjectRenderer()
    ce = A & ~OWLObjectSomeValuesFrom(has_child, B)
    assert dl.render(ce) == "A ⊓ (¬(∃ hasChild.B))"
    assert manchester.render(ce) == "A and (not (hasChild some B))"
    assert dl.render(A & B & C) == "A ⊓ B ⊓ C"
    assert manchester.render(A & B & C) == "A and B and C"
    assert dl.render(A | B | ~C) == "A ⊔ B ⊔ (¬C)"
    assert manchester.render(A | B | ~C) == "A or B or (not C)"
    assert dl.render((A | B) & C) == "(A ⊔ B) ⊓ C"
    assert manchester.render((A | B) & C) == "(A or B) and C"


@pytest.mark.parametrize("other", [None, 1, True, "B", [B], {B}, B.iri, has_child, john, five,
                                   IntegerOWLDatatype, OWLDataOneOf([five])],
                         ids=lambda other: type(other).__name__)
@pytest.mark.parametrize("ce", [A, OWLObjectSomeValuesFrom(has_child, A)], ids=["class", "restriction"])
def test_other_operands_raise_type_error(ce, other):
    for operation in (lambda: ce & other, lambda: other & ce, lambda: ce | other, lambda: other | ce):
        with pytest.raises(TypeError, match="unsupported operand"):
            operation()


def test_data_ranges_are_unsupported():
    with pytest.raises(TypeError):
        IntegerOWLDatatype & IntegerOWLDatatype
    with pytest.raises(TypeError):
        ~IntegerOWLDatatype
