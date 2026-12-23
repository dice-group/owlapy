"""OWL Base Classes Expressions"""

from abc import ABCMeta, abstractmethod
from typing import TYPE_CHECKING, Final, Iterable, List

from ..meta_classes import HasOperands
from ..owl_data_ranges import OWLPropertyRange

if TYPE_CHECKING:
    from .nary_boolean_expression import OWLNaryBooleanClassExpression, OWLObjectIntersectionOf, OWLObjectUnionOf


class OWLClassExpression(OWLPropertyRange):
    """OWL Class expressions represent sets of individuals by formally specifying conditions on the individuals' properties;
    individuals satisfying these conditions are said to be instances of the respective class expressions.
    In the structural specification of OWL 2, class expressions are represented by ClassExpression.
    (https://www.w3.org/TR/owl2-syntax/#Class_Expressions)
    """

    __slots__ = ()

    @abstractmethod
    def is_owl_thing(self) -> bool:
        """Determines if this expression is the built in class owl:Thing. This method does not determine if the class
        is equivalent to owl:Thing.

        Returns:
            True if this expression is owl:Thing.
        """
        pass

    @abstractmethod
    def is_owl_nothing(self) -> bool:
        """Determines if this expression is the built in class owl:Nothing. This method does not determine if the class
        is equivalent to owl:Nothing.
        """
        pass

    @abstractmethod
    def get_object_complement_of(self) -> "OWLObjectComplementOf":
        """Gets the object complement of this class expression.

        Returns:
            A class expression that is the complement of this class expression.
        """
        pass

    @abstractmethod
    def get_nnf(self) -> "OWLClassExpression":
        """Gets the negation normal form of the complement of this expression.

        Returns:
            A expression that represents the NNF of the complement of this expression.
        """
        pass

    def __and__(self, other: "OWLClassExpression") -> "OWLObjectIntersectionOf":
        """Intersection of this class expression and another one: ``A & B`` is ``OWLObjectIntersectionOf([A, B])``.

        Operands that are intersections themselves are merged, so ``A & B & C`` has three operands
        instead of a nested intersection.
        """
        if not isinstance(other, OWLClassExpression):
            return NotImplemented
        from .nary_boolean_expression import OWLObjectIntersectionOf

        return OWLObjectIntersectionOf(_merge_operands(OWLObjectIntersectionOf, self, other))

    def __or__(self, other: "OWLClassExpression") -> "OWLObjectUnionOf":
        """Union of this class expression and another one: ``A | B`` is ``OWLObjectUnionOf([A, B])``.

        Operands that are unions themselves are merged, so ``A | B | C`` has three operands instead of
        a nested union.
        """
        if not isinstance(other, OWLClassExpression):
            return NotImplemented
        from .nary_boolean_expression import OWLObjectUnionOf

        return OWLObjectUnionOf(_merge_operands(OWLObjectUnionOf, self, other))

    def __invert__(self) -> "OWLClassExpression":
        """Complement of this class expression: ``~A`` is ``OWLObjectComplementOf(A)``, and ``~~A`` is ``A``."""
        return OWLObjectComplementOf(self)


def _merge_operands(nary_type: "type[OWLNaryBooleanClassExpression]", *expressions: OWLClassExpression) -> List[OWLClassExpression]:
    """Operands for a new ``nary_type`` expression, with the operands of any ``nary_type`` in ``expressions``
    taken in its place."""
    operands: List[OWLClassExpression] = []
    for expression in expressions:
        if isinstance(expression, nary_type):
            operands.extend(expression.operands())
        else:
            operands.append(expression)
    return operands


class OWLAnonymousClassExpression(OWLClassExpression, metaclass=ABCMeta):
    """A Class Expression which is not a named Class."""

    def is_owl_nothing(self) -> bool:
        # documented in parent
        return False

    def is_owl_thing(self) -> bool:
        # documented in parent
        return False

    def get_object_complement_of(self) -> "OWLObjectComplementOf":
        # documented in parent
        return OWLObjectComplementOf(self)

    def get_nnf(self) -> "OWLClassExpression":
        # documented in parent
        from owlapy.utils import NNF

        return NNF().get_class_nnf(self)


class OWLBooleanClassExpression(OWLAnonymousClassExpression, metaclass=ABCMeta):
    """Represent an anonymous boolean class expression."""

    __slots__ = ()
    pass


class OWLObjectComplementOf(OWLBooleanClassExpression, HasOperands[OWLClassExpression]):
    """A complement class expression ObjectComplementOf( CE ) contains all individuals that are not instances of the
    class expression CE.
    (https://www.w3.org/TR/owl2-syntax/#Complement_of_Class_Expressions)"""

    __slots__ = "_operand"
    type_index: Final = 3003

    _operand: OWLClassExpression

    def __new__(cls, op: OWLClassExpression = None):
        """
        Creates a new instance or returns the operand if op is already a complement.
        """
        if isinstance(op, OWLObjectComplementOf):
            return op.get_operand()
        else:
            return super(OWLObjectComplementOf, cls).__new__(cls)

    def __init__(self, op: OWLClassExpression):
        """
        Args:
            op: Class expression to complement.
        """
        if not isinstance(op, OWLClassExpression):
            raise TypeError(
                f"Expected 'op' to be an instance of OWLClassExpression, got {type(op).__name__} instead ({op!r})."
            )
        self._operand = op

    def get_operand(self) -> OWLClassExpression:
        """
        Returns:
            The wrapped expression.
        """
        return self._operand

    def operands(self) -> Iterable[OWLClassExpression]:
        # documented in parent
        yield self._operand

    def __repr__(self):
        return f"OWLObjectComplementOf({repr(self._operand)})"

    def __eq__(self, other):
        if type(other) is type(self):
            return self._operand == other._operand
        return NotImplemented

    def __hash__(self):
        return hash(("OWLObjectComplementOf", self._operand))
