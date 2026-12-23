"""Tests for the ``&``, ``|`` and ``~`` operators on class expressions."""
import pytest

from owlapy import owl_expression_to_dl, owl_expression_to_manchester
from owlapy.class_expression import (
    OWLClass,
    OWLObjectComplementOf,
    OWLObjectIntersectionOf,
    OWLObjectSomeValuesFrom,
    OWLObjectUnionOf,
)
from owlapy.owl_property import OWLObjectProperty

NS = "http://example.com/society#"

male = OWLClass(NS + "male")
person = OWLClass(NS + "person")
teacher = OWLClass(NS + "teacher")
has_child = OWLObjectProperty(NS + "hasChild")
has_child_male = OWLObjectSomeValuesFrom(has_child, male)


def test_and_builds_an_intersection():
    result = male & person
    assert isinstance(result, OWLObjectIntersectionOf)
    assert list(result.operands()) == [male, person]


def test_or_builds_a_union():
    result = male | person
    assert isinstance(result, OWLObjectUnionOf)
    assert list(result.operands()) == [male, person]


def test_invert_builds_a_complement():
    assert ~male == OWLObjectComplementOf(male)
    assert ~~male == male


def test_operators_work_on_anonymous_class_expressions():
    assert male & ~has_child_male == OWLObjectIntersectionOf([male, OWLObjectComplementOf(has_child_male)])
    assert has_child_male | male == OWLObjectUnionOf([has_child_male, male])


@pytest.mark.parametrize("result", [male & person & teacher, male & (person & teacher)])
def test_chained_and_is_flat(result):
    assert isinstance(result, OWLObjectIntersectionOf)
    assert list(result.operands()) == [male, person, teacher]


@pytest.mark.parametrize("result", [male | person | teacher, male | (person | teacher)])
def test_chained_or_is_flat(result):
    assert isinstance(result, OWLObjectUnionOf)
    assert list(result.operands()) == [male, person, teacher]


def test_only_operands_of_the_same_kind_are_merged():
    assert list((male & (person | teacher)).operands()) == [male, person | teacher]
    assert list(((male & person) | teacher).operands()) == [male & person, teacher]


def test_operands_are_not_changed():
    intersection = male & person
    intersection & teacher
    assert list(intersection.operands()) == [male, person]


@pytest.mark.parametrize("other", [1, "person", None, has_child])
def test_other_operand_types_raise_type_error(other):
    with pytest.raises(TypeError, match="unsupported operand"):
        male & other
    with pytest.raises(TypeError, match="unsupported operand"):
        other | male


@pytest.mark.parametrize(
    "expression, dl, manchester",
    [
        (male & person & teacher, "male ⊓ person ⊓ teacher", "male and person and teacher"),
        (male | person, "male ⊔ person", "male or person"),
        (~male, "¬male", "not male"),
        (male & ~has_child_male, "male ⊓ (¬(∃ hasChild.male))", "male and (not (hasChild some male))"),
        (male & (person | teacher), "male ⊓ (person ⊔ teacher)", "male and (person or teacher)"),
    ],
)
def test_rendering(expression, dl, manchester):
    assert owl_expression_to_dl(expression) == dl
    assert owl_expression_to_manchester(expression) == manchester
