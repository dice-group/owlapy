import logging
from typing import TYPE_CHECKING, Any

from .class_expression import (
    OWLClass,
    OWLDataAllValuesFrom,
    OWLDataExactCardinality,
    OWLDataHasValue,
    OWLDataMaxCardinality,
    OWLDataMinCardinality,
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
from .converter import owl_expression_to_sparql, owl_expression_to_sparql_with_confusion_matrix
from .expressivity import get_dl_expressivity
from .iri import IRI
from .owl_axiom import (
    OWLAnnotation,
    OWLAnnotationAssertionAxiom,
    OWLAnnotationProperty,
    OWLAsymmetricObjectPropertyAxiom,
    OWLClassAssertionAxiom,
    OWLDataPropertyAssertionAxiom,
    OWLDataPropertyDomainAxiom,
    OWLDataPropertyRangeAxiom,
    OWLDeclarationAxiom,
    OWLDifferentIndividualsAxiom,
    OWLDisjointClassesAxiom,
    OWLDisjointDataPropertiesAxiom,
    OWLDisjointObjectPropertiesAxiom,
    OWLDisjointUnionAxiom,
    OWLEquivalentClassesAxiom,
    OWLEquivalentDataPropertiesAxiom,
    OWLEquivalentObjectPropertiesAxiom,
    OWLFunctionalDataPropertyAxiom,
    OWLFunctionalObjectPropertyAxiom,
    OWLHasKeyAxiom,
    OWLInverseFunctionalObjectPropertyAxiom,
    OWLInverseObjectPropertiesAxiom,
    OWLIrreflexiveObjectPropertyAxiom,
    OWLNegativeDataPropertyAssertionAxiom,
    OWLNegativeObjectPropertyAssertionAxiom,
    OWLObjectPropertyAssertionAxiom,
    OWLObjectPropertyDomainAxiom,
    OWLObjectPropertyRangeAxiom,
    OWLReflexiveObjectPropertyAxiom,
    OWLSameIndividualAxiom,
    OWLSubClassOfAxiom,
    OWLSubDataPropertyOfAxiom,
    OWLSubObjectPropertyOfAxiom,
    OWLSubPropertyChainAxiom,
    OWLSymmetricObjectPropertyAxiom,
    OWLTransitiveObjectPropertyAxiom,
)
from .owl_individual import OWLNamedIndividual
from .owl_literal import OWLLiteral
from .owl_ontology import RDFLibOntology, SyncOntology
from .owl_property import OWLDataProperty, OWLObjectInverseOf, OWLObjectProperty
from .owl_reasoner_nir import NIRReasoner  # encoder in owlapy.nir; torch imported lazily
from .owl_reasoner_rdflib import RDFLibReasoner
from .parser import dl_to_owl_expression, manchester_to_owl_expression
from .render import owl_expression_to_dl, owl_expression_to_manchester

if TYPE_CHECKING:
    from .owl_reasoner import SyncReasoner

__version__ = '1.7.0'

# Library best practice: attach a no-op handler to the package's top-level logger
# so owlapy never emits log output unless the host application configures logging.
# Consumers opt in via e.g. logging.getLogger("owlapy").setLevel(logging.INFO).
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    'owl_expression_to_dl', 'owl_expression_to_manchester',
    'dl_to_owl_expression', 'manchester_to_owl_expression',
    'owl_expression_to_sparql', 'owl_expression_to_sparql_with_confusion_matrix',
    'get_dl_expressivity',
    'RDFLibReasoner',
    'NIRReasoner',
    'SyncReasoner',
    'RDFLibOntology', 'SyncOntology',
    # Entities and literals
    'IRI', 'OWLObjectProperty', 'OWLObjectInverseOf', 'OWLDataProperty', 'OWLNamedIndividual', 'OWLLiteral',
    # Class expressions
    'OWLClass', 'OWLThing', 'OWLNothing', 'OWLObjectIntersectionOf', 'OWLObjectUnionOf', 'OWLObjectComplementOf', 'OWLObjectOneOf',
    'OWLObjectSomeValuesFrom', 'OWLObjectAllValuesFrom', 'OWLObjectHasValue', 'OWLObjectHasSelf', 'OWLObjectMinCardinality', 'OWLObjectMaxCardinality', 'OWLObjectExactCardinality',
    'OWLDataSomeValuesFrom', 'OWLDataAllValuesFrom', 'OWLDataHasValue', 'OWLDataMinCardinality', 'OWLDataMaxCardinality', 'OWLDataExactCardinality',
    # Axioms
    'OWLDeclarationAxiom', 'OWLSubClassOfAxiom', 'OWLEquivalentClassesAxiom', 'OWLDisjointClassesAxiom', 'OWLDisjointUnionAxiom', 'OWLHasKeyAxiom',
    'OWLClassAssertionAxiom', 'OWLSameIndividualAxiom', 'OWLDifferentIndividualsAxiom',
    'OWLObjectPropertyAssertionAxiom', 'OWLNegativeObjectPropertyAssertionAxiom', 'OWLDataPropertyAssertionAxiom', 'OWLNegativeDataPropertyAssertionAxiom',
    'OWLSubObjectPropertyOfAxiom', 'OWLSubPropertyChainAxiom', 'OWLEquivalentObjectPropertiesAxiom', 'OWLDisjointObjectPropertiesAxiom', 'OWLInverseObjectPropertiesAxiom',
    'OWLObjectPropertyDomainAxiom', 'OWLObjectPropertyRangeAxiom',
    'OWLFunctionalObjectPropertyAxiom', 'OWLInverseFunctionalObjectPropertyAxiom', 'OWLSymmetricObjectPropertyAxiom', 'OWLAsymmetricObjectPropertyAxiom',
    'OWLReflexiveObjectPropertyAxiom', 'OWLIrreflexiveObjectPropertyAxiom', 'OWLTransitiveObjectPropertyAxiom',
    'OWLSubDataPropertyOfAxiom', 'OWLEquivalentDataPropertiesAxiom', 'OWLDisjointDataPropertiesAxiom',
    'OWLDataPropertyDomainAxiom', 'OWLDataPropertyRangeAxiom', 'OWLFunctionalDataPropertyAxiom',
    'OWLAnnotationProperty', 'OWLAnnotation', 'OWLAnnotationAssertionAxiom',
]

# Exports whose module `import owlapy` does not load anyway, so they are imported on first access
# (PEP 562). Add a name here (and to the TYPE_CHECKING block above) rather than importing it
# eagerly if its module would make `import owlapy` slower.
_LAZY_EXPORTS = {
    'SyncReasoner': '.owl_reasoner',
}

# Hidden from type checkers: a visible module-level `__getattr__` makes them accept any name.
if not TYPE_CHECKING:
    def __getattr__(name: str) -> Any:
        module_name = _LAZY_EXPORTS.get(name)
        if module_name is None:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        from importlib import import_module
        value = getattr(import_module(module_name, __name__), name)
        globals()[name] = value  # later accesses skip __getattr__
        return value

    def __dir__() -> list[str]:
        return sorted(set(globals()) | set(__all__))
