"""OWL Reasoner"""
import json
import logging
import operator
import os
import subprocess
import sys
import threading
import warnings
from collections import Counter, OrderedDict, defaultdict
from functools import cached_property, reduce, singledispatchmethod
from itertools import chain, repeat
from types import FunctionType, MappingProxyType
from typing import DefaultDict, Dict, FrozenSet, Generator, Iterable, List, Mapping, Optional, Set, Tuple, Type, TypeVar, Union

import jpype
from jpype import JClass

from owlapy._lazy_owlready2 import import_owlready2
from owlapy.abstracts.abstract_owl_ontology import AbstractOWLOntology
from owlapy.abstracts.abstract_owl_reasoner import AbstractOWLReasoner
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
    OWLDatatypeRestriction,
    OWLFacetRestriction,
    OWLNothing,
    OWLObjectAllValuesFrom,
    OWLObjectCardinalityRestriction,
    OWLObjectComplementOf,
    OWLObjectExactCardinality,
    OWLObjectHasValue,
    OWLObjectIntersectionOf,
    OWLObjectMaxCardinality,
    OWLObjectMinCardinality,
    OWLObjectOneOf,
    OWLObjectSomeValuesFrom,
    OWLObjectUnionOf,
    OWLThing,
)
from owlapy.iri import IRI
from owlapy.owl_axiom import OWLAxiom, OWLSubClassOfAxiom
from owlapy.owl_data_ranges import OWLDataComplementOf, OWLDataIntersectionOf, OWLDataUnionOf
from owlapy.owl_datatype import OWLDatatype
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_literal import OWLBottomDataProperty, OWLBottomObjectProperty, OWLLiteral, OWLTopDataProperty, OWLTopObjectProperty
from owlapy.owl_object import OWLEntity
from owlapy.owl_ontology import NeuralOntology, Ontology, RDFLibOntology, SyncOntology, _parse_concept_to_owlapy
from owlapy.owl_property import OWLDataProperty, OWLDataPropertyExpression, OWLObjectInverseOf, OWLObjectProperty, OWLObjectPropertyExpression, OWLProperty, OWLPropertyExpression
from owlapy.owl_reasoner_nir import NIRReasoner as NIRReasoner
from owlapy.owl_reasoner_rdflib import _check_class_expression
from owlapy.utils import run_with_timeout

logger = logging.getLogger(__name__)

# owlready2 is an optional dependency, needed only by StructuralReasoner (see
# owlapy._lazy_owlready2 / issue #205); SyncReasoner is JVM/OWLAPI-backed and doesn't need it.
owlready2 = import_owlready2()

_P = TypeVar('_P', bound=OWLPropertyExpression)


class _MemoKey:
    """Expression-memo key that hashes its class expression once.

    Class expressions recompute their hash from the whole subtree on every call, and the memo would otherwise hash
    each key twice per lookup (get + insert or move_to_end). Equality is still the expression's own `__eq__`.
    """
    __slots__ = ('ce', '_hash')

    def __init__(self, ce: OWLClassExpression):
        self.ce = ce
        self._hash = hash(ce)

    def __hash__(self) -> int:
        return self._hash

    def __eq__(self, other) -> bool:
        if isinstance(other, _MemoKey):
            return self._hash == other._hash and self.ce == other.ce
        return self.ce == other


class StructuralReasoner(AbstractOWLReasoner):
    """Tries to check instances fast (but maybe incomplete).

    .. deprecated::
        `StructuralReasoner` is owlready2-backed and is being phased out in favor of
        `RDFLibReasoner` (`owlapy.owl_reasoner_rdflib.RDFLibReasoner`), a pure-Python
        replacement with no owlready2/JVM dependency and no circular sub/super-class
        dependency issue (see issue #205). Prefer `RDFLibReasoner` for new code.

    Caching:
        While `class_cache` is enabled the reasoner keeps three retrieval caches: the instances of each named class,
        the set of all named individuals (needed for every `¬C`, `∀r.C` and `≤n r.C`), and the instances of up to
        `expression_cache_size` complex class expressions, including the nested sub-expressions visited during
        retrieval (least recently used entries are evicted first). Concept learners evaluate many expressions that
        share sub-expressions, so they benefit most.

        - Memory: each memoised entry holds a frozenset of individuals, so the cost grows with ontology size
          (roughly +60 to +100 MB at the default size on ontologies with 14k-22k individuals). Lower
          `expression_cache_size`, set it to 0 to turn the expression memo off, or call `reset()` to free the caches.
        - Invalidation: caches are keyed by structural equality of class expressions. When the ontology is modified
          through `add_axiom`/`remove_axiom` (which set `is_modified`), the next retrieval clears all caches and
          disables caching for the lifetime of this reasoner (`reset_and_disable_cache()`); `reset()` alone clears the
          caches but keeps them enabled. Edits made directly through owlready2 objects do not set `is_modified` and
          are not detected: call `reset()` after such edits.
    """

    def __init__(self, ontology: Union[AbstractOWLOntology, str], *, class_cache: bool = True,
                 property_cache: bool = True, negation_default: bool = True, sub_properties: bool = False,
                 expression_cache_size: int = 1024):
        """Fast instance checker.

        Args:
            ontology: Ontology to use.
            class_cache: Whether to cache retrieval results (named classes, all individuals and complex class
                expressions, see the class docstring).
            property_cache: Whether to cache property values.
            negation_default: Whether to assume a missing fact means it is false ("closed world view").
            sub_properties: Whether to take sub properties into account for the
                :func:`StructuralReasoner.instances` retrieval.
            expression_cache_size: Maximum number of complex class expressions whose instances are memoised while
                `class_cache` is enabled; 0 turns the expression memo off.
            """
        if expression_cache_size < 0:
            raise ValueError(f"expression_cache_size must be >= 0, got {expression_cache_size}")
        warnings.warn(
            "StructuralReasoner is owlready2-backed, deprecated, and will be removed in owlapy 2.0. "
            "Use RDFLibReasoner (owlapy.owl_reasoner_rdflib.RDFLibReasoner), a pure-Python "
            "replacement with no owlready2/JVM dependency, or SyncReasoner for complete OWL 2 DL "
            "reasoning. See issue #310.",
            DeprecationWarning,
            stacklevel=2,
        )
        if isinstance(ontology, str):
            warnings.warn(
                "StructuralReasoner(path) loads the file into an owlready2-backed Ontology. Both are "
                "removed in owlapy 2.0. To switch now, use RDFLibReasoner(RDFLibOntology(path)), or "
                "SyncReasoner(SyncOntology(path)) for complete OWL 2 DL reasoning. See issue #310.",
                FutureWarning,
                stacklevel=2,
            )
            ontology = Ontology(ontology)

        super().__init__(ontology)
        assert isinstance(ontology, Ontology)
        self._world: owlready2.World = ontology._world
        self._ontology: Ontology = ontology
        self.class_cache: bool = class_cache
        self._property_cache: bool = property_cache
        self._negation_default: bool = negation_default
        self._sub_properties: bool = sub_properties
        self.__warned: int = 0
        self._warned_malformed_props: Set[OWLObjectProperty] = set()
        self.expression_cache_size: int = expression_cache_size
        # Guards the expression memo: a retrieval that timed out keeps running in a worker thread and may still
        # read or write it while the caller (or another thread) uses the same reasoner.
        self._memo_lock = threading.Lock()
        # Incremented by every reset; a result computed before a reset is not inserted into the new memo.
        self._memo_generation: int = 0
        self._init()

    def _init(self):
        if self.class_cache:
            # Class => individuals
            self._cls_to_ind: Dict[OWLClass, FrozenSet[OWLNamedIndividual]] = {}
        # Created even when class_cache is off, so that reset_and_disable_cache() releases them.
        with self._memo_lock:
            self._memo_generation += 1
            # All named individuals, used by complement-based retrieval (¬C, ∀r.C, ≤n r.C)
            self._all_inds: Optional[FrozenSet[OWLNamedIndividual]] = None
            # Complex class expression => individuals, least recently used first (bounded by expression_cache_size)
            self._ce_to_ind: OrderedDict[_MemoKey, FrozenSet[OWLNamedIndividual]] = OrderedDict()

        if self._property_cache:
            # ObjectProperty => { individual => individuals }
            self._obj_prop: Dict[OWLObjectProperty, Mapping[OWLNamedIndividual, Set[OWLNamedIndividual]]] = dict()
            # ObjectProperty => { individual => individuals }
            self._obj_prop_inv: Dict[OWLObjectProperty, Mapping[OWLNamedIndividual, Set[OWLNamedIndividual]]] = dict()
            # DataProperty => { individual => literals }
            self._data_prop: Dict[OWLDataProperty, Mapping[OWLNamedIndividual, Set[OWLLiteral]]] = dict()
        else:
            self._has_prop: Mapping[Type[_P], Dict[_P, FrozenSet[OWLNamedIndividual]]] = {
                OWLDataProperty: {},
                OWLObjectProperty: {},
                OWLObjectInverseOf: {},
            }

    def reset(self):
        """The reset method shall reset any cached state."""
        self._init()

    def data_property_domains(self, pe: OWLDataProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        domains = {d.get_domain() for d in self.get_root_ontology().data_property_domain_axioms(pe)}
        sub_domains = set(chain.from_iterable([self.sub_classes(d) for d in domains]))
        yield from domains - sub_domains
        if not direct:
            yield from sub_domains

    def object_property_domains(self, pe: OWLObjectProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        domains = {d.get_domain() for d in self.get_root_ontology().object_property_domain_axioms(pe)}
        sub_domains = set(chain.from_iterable([self.sub_classes(d) for d in domains]))
        yield from domains - sub_domains
        if not direct:
            yield from sub_domains

    def object_property_ranges(self, pe: OWLObjectProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        ranges = {r.get_range() for r in self.get_root_ontology().object_property_range_axioms(pe)}
        sub_ranges = set(chain.from_iterable([self.sub_classes(d) for d in ranges]))
        yield from ranges - sub_ranges
        if not direct:
            yield from sub_ranges

    def data_property_ranges(self, pe: OWLDataProperty, direct: bool = True) -> Iterable[OWLClassExpression]:
        if direct:
            yield from [r.get_range() for r in self.get_root_ontology().data_property_range_axioms(pe)]
        else:
            # hierarchy of data types is not considered.
            return NotImplemented()

    def equivalent_classes(self, ce: OWLClassExpression, only_named: bool = True) -> Iterable[OWLClassExpression]:
        seen_set = {ce}
        if isinstance(ce, OWLClass):
            c_x: owlready2.ThingClass = self._world[ce.str]
            for eq_x in c_x.INDIRECT_equivalent_to:
                eq = _parse_concept_to_owlapy(eq_x)
                if (isinstance(eq, OWLClass) or
                    (isinstance(eq, OWLClassExpression) and not only_named)) and eq not in seen_set:
                    seen_set.add(eq)
                    yield eq
                # Workaround for problems in owlready2. It does not always recognize equivalent complex class
                # expressions through INDIRECT_equivalent_to. Maybe it will work as soon as owlready2 adds support for
                # EquivalentClasses general class axioms.
                if not only_named and isinstance(eq_x, owlready2.ThingClass):
                    for eq_2_x in eq_x.equivalent_to:
                        eq_2 = _parse_concept_to_owlapy(eq_2_x)
                        if eq_2 not in seen_set:
                            seen_set.add(eq_2)
                            yield eq_2
        elif isinstance(ce, OWLClassExpression):
            # Extend as soon as owlready2 supports EquivalentClasses general class axioms
            # Slow but works. No better way to do this in owlready2 without using the reasoners at the moment.
            # Might be able to change this when owlready2 supports general class axioms for EquivalentClasses.
            for c in self._ontology.classes_in_signature():
                if ce in self.equivalent_classes(c, only_named=False) and c not in seen_set:
                    seen_set.add(c)
                    yield c
                    for e_c in self.equivalent_classes(c, only_named=False):
                        if e_c not in seen_set and (not only_named or isinstance(e_c, OWLClass)):
                            seen_set.add(e_c)
                            yield e_c
        else:
            raise ValueError(f'Equivalent classes not implemented for: {ce}')

    def _find_disjoint_classes(self, ce: OWLClassExpression, only_named: bool = True, seen_set=None):
        if isinstance(ce, OWLClass):
            c_x: owlready2.ThingClass = self._world[ce.str]
            for d_x in chain.from_iterable(map(lambda d: d.entities, c_x.disjoints())):
                if d_x != c_x and (isinstance(d_x, owlready2.ThingClass) or
                                   (isinstance(d_x, owlready2.ClassConstruct) and not only_named)):
                    d_owlapy = _parse_concept_to_owlapy(d_x)
                    seen_set.add(d_owlapy)
                    yield d_owlapy
                    for c in self.equivalent_classes(d_owlapy, only_named=only_named):
                        if c not in seen_set:
                            seen_set.add(c)
                            yield c
                    for c in self.sub_classes(d_owlapy, only_named=only_named):
                        if c not in seen_set:
                            seen_set.add(c)
                            yield c
        elif isinstance(ce, OWLClassExpression):
            # Extend as soon as owlready2 supports DisjointClasses general class axioms
            # Slow but works. No better way to do this in owlready2 without using the reasoners at the moment.
            # Might be able to change this when owlready2 supports general class axioms for DjsjointClasses
            yield from (c for c in self._ontology.classes_in_signature() if ce in self.disjoint_classes(c, False))
        else:
            raise ValueError(f'Equivalent classes not implemented for: {ce}')

    def disjoint_classes(self, ce: OWLClassExpression, only_named: bool = True) -> Iterable[OWLClassExpression]:
        seen_set = set()
        if ce is OWLNothing:
            yield from self._ontology.classes_in_signature()
            yield OWLThing
            return
        if ce is OWLThing:
            yield OWLNothing
            return
        yield from self._find_disjoint_classes(ce, only_named, seen_set)
        for c in self.super_classes(ce, only_named=only_named):
            if c != OWLClass(IRI('http://www.w3.org/2002/07/owl#', 'Thing')):
                yield from self._find_disjoint_classes(c, only_named=only_named, seen_set=seen_set)

    def different_individuals(self, ind: OWLNamedIndividual) -> Iterable[OWLNamedIndividual]:
        i: owlready2.Thing = self._world[ind.str]
        yield from (OWLNamedIndividual(IRI.create(d_i.iri))
                    for d_i in chain.from_iterable(map(lambda x: x.entities, i.differents()))
                    if isinstance(d_i, owlready2.Thing) and i != d_i)

    def same_individuals(self, ind: OWLNamedIndividual) -> Iterable[OWLNamedIndividual]:
        i: owlready2.Thing = self._world[ind.str]
        yield from (OWLNamedIndividual(IRI.create(d_i.iri)) for d_i in i.equivalent_to
                    if isinstance(d_i, owlready2.Thing))

    def data_property_values(self, e: OWLEntity, pe: OWLDataProperty, direct: bool = True) \
            -> Iterable[OWLLiteral]:
        i: owlready2.Thing = self._world[e.str]
        p: owlready2.DataPropertyClass = self._world[pe.str]
        retrieval_func = p._get_values_for_individual if direct else p._get_indirect_values_for_individual
        for val in retrieval_func(i):
            yield OWLLiteral(val)

    def all_data_property_values(self, pe: OWLDataProperty, direct: bool = True) -> Iterable[OWLLiteral]:
        p: owlready2.DataPropertyClass = self._world[pe.str]
        relations = p.get_relations()
        if not direct:
            indirect_relations = chain.from_iterable(
                map(lambda x: self._world[x.str].get_relations(),
                    self.sub_data_properties(pe, direct=False)))
            relations = chain(relations, indirect_relations)
        for _, val in relations:
            yield OWLLiteral(val)

    def _named_individuals_from_property_values(self, values: Iterable, pe: OWLObjectProperty) \
            -> Iterable[OWLNamedIndividual]:
        """Map owlready2 property values to named individuals. Ontologies that illegally pun an entity as
        several property types (e.g. ObjectProperty and AnnotationProperty) make owlready2's load-time repair
        return internal class-expression nodes (e.g. owlready2.Or) as values of unrelated properties; those
        carry no IRI and are skipped with a warning instead of crashing (issue #242)."""
        for val in values:
            if isinstance(val, owlready2.Thing):
                yield OWLNamedIndividual(IRI.create(val.iri))
            elif pe not in self._warned_malformed_props:
                self._warned_malformed_props.add(pe)
                logger.warning(f"Skipping malformed value of type {type(val).__name__!r} for object property "
                               f"{pe.str}. The source ontology likely puns an entity as multiple property types "
                               f"(illegal under OWL 2 DL), which owlready2 attempted to repair at load time. "
                               f"Further malformed values for this property will be skipped silently.")

    def object_property_values(self, ind: OWLNamedIndividual, pe: OWLObjectPropertyExpression, direct: bool = False) \
            -> Iterable[OWLNamedIndividual]:
        if isinstance(pe, OWLObjectProperty):
            i: owlready2.Thing = self._world[ind.str]
            p: owlready2.ObjectPropertyClass = self._world[pe.str]
            # Recommended to use direct=False because _get_values_for_individual does not give consistent result
            # for the case when there are equivalent object properties. At least until this is fixed on owlready2.
            retieval_func = p._get_values_for_individual if direct else p._get_indirect_values_for_individual
            yield from self._named_individuals_from_property_values(retieval_func(i), pe)
        elif isinstance(pe, OWLObjectInverseOf):
            p: owlready2.ObjectPropertyClass = self._world[pe.get_named_property().str]
            inverse_p = p.inverse_property
            # If the inverse property is explicitly defined we can take shortcut
            if inverse_p is not None:
                yield from self.object_property_values(ind, OWLObjectProperty(IRI.create(inverse_p.iri)), direct)
            else:
                if not direct:
                    raise NotImplementedError('Indirect values of inverse properties are only implemented if the '
                                              'inverse property is explicitly defined in the ontology.'
                                              f'Property: {pe}')
                i: owlready2.Thing = self._world[ind.str]
                yield from self._named_individuals_from_property_values(
                    p._get_inverse_values_for_individual(i), pe.get_named_property())
        else:
            raise NotImplementedError(pe)

    def _instances(self, ce: OWLClassExpression, direct: bool = False) -> Iterable[OWLNamedIndividual]:
        # Must return eagerly, not via `yield`/generator: instances() runs this inside
        # run_with_timeout(), which times a *call* to this function. A generator function call
        # returns a generator object immediately without executing any of its body, so a
        # generator version of this method would make the timeout enforce nothing -- the real
        # work (_find_instances) would only happen once the caller iterates the result, outside
        # the timeout-protected region (owlapy#260). _find_instances() already returns eagerly.
        if direct:
            if not self.__warned & 2:
                logger.warning("direct not implemented")
                self.__warned |= 2
        return self._find_instances(ce)

    def instances(self, ce: OWLClassExpression, direct: bool = False, timeout: int = 1000):
        return run_with_timeout(self._instances, timeout, (ce, direct))

    def _sub_classes_recursive(self, ce: OWLClassExpression, seen_set: Set, only_named: bool = True) \
            -> Iterable[OWLClassExpression]:

        # work around issue in class equivalence detection in Owlready2
        for c in [ce, *self.equivalent_classes(ce, only_named=False)]:
            if c not in seen_set:
                seen_set.add(c)
                yield c
            # First go through all general class axioms, they should only have complex classes as sub_classes.
            # Done for OWLClass and OWLClassExpression.
            for axiom in self._ontology.general_class_axioms():
                if (isinstance(axiom, OWLSubClassOfAxiom) and axiom.get_super_class() == c
                        and axiom.get_sub_class() not in seen_set):
                    seen_set.add(axiom.get_sub_class())
                    if not only_named:
                        yield axiom.get_sub_class()
                    yield from self._sub_classes_recursive(axiom.get_sub_class(), seen_set, only_named)

            if isinstance(c, OWLClass):
                c_x: owlready2.EntityClass = self._world[c.str]
                # Subclasses will only return named classes
                for sc_x in c_x.subclasses(world=self._world):
                    sc = _parse_concept_to_owlapy(sc_x)
                    if isinstance(sc, OWLClass) and sc not in seen_set:
                        seen_set.add(sc)
                        yield sc
                        yield from self._sub_classes_recursive(sc, seen_set, only_named=only_named)
            elif isinstance(c, OWLClassExpression):
                # Slow but works. No better way to do this in owlready2 without using the reasoners at the moment.
                for atomic_c in self._ontology.classes_in_signature():
                    if c in self.super_classes(atomic_c, direct=True, only_named=False) and atomic_c not in seen_set:
                        seen_set.add(atomic_c)
                        yield atomic_c
                        yield from self._sub_classes_recursive(atomic_c, seen_set, only_named=only_named)
                if isinstance(ce, OWLObjectSomeValuesFrom):
                    for r in self.sub_object_properties(ce.get_property()):
                        osvf = OWLObjectSomeValuesFrom(property=r,
                                                       filler=ce.get_filler())
                        if osvf not in seen_set:
                            seen_set.add(osvf)
                            yield osvf
                            # yield from self._sub_classes_recursive(osvf, seen_set, only_named=only_named)
            else:
                raise ValueError(f'Sub classes retrieval not implemented for: {ce}')

    def sub_classes(self, ce: OWLClassExpression, direct: bool = False, only_named: bool = True) \
            -> Iterable[OWLClassExpression]:
        if not direct:
            seen_set = {ce}
            yield from self._sub_classes_recursive(ce, seen_set, only_named=only_named)
        else:
            # First go through all general class axioms, they should only have complex classes as sub_classes.
            # Done for OWLClass and OWLClassExpression.
            if not only_named:
                for axiom in self._ontology.general_class_axioms():
                    if isinstance(axiom, OWLSubClassOfAxiom) and axiom.get_super_class() == ce:
                        yield axiom.get_sub_class()
            if isinstance(ce, OWLClass):
                c_x: owlready2.ThingClass = self._world[ce.str]
                # Subclasses will only return named classes
                for sc in c_x.subclasses(world=self._world):
                    if isinstance(sc, owlready2.ThingClass):
                        yield OWLClass(IRI.create(sc.iri))
            elif isinstance(ce, OWLClassExpression):
                # Slow but works. No better way to do this in owlready2 without using the reasoners at the moment.
                for c in self._ontology.classes_in_signature():
                    if ce in self.super_classes(c, direct=True, only_named=False):
                        yield c
            else:
                raise ValueError(f'Sub classes retrieval not implemented for: {ce}')

    def _super_classes_recursive(self, ce: OWLClassExpression, seen_set: Set, only_named: bool = True) \
            -> Iterable[OWLClassExpression]:
        # work around issue in class equivalence detection in Owlready2
        for c in [ce, *self.equivalent_classes(ce, only_named=False)]:
            if c not in seen_set:
                seen_set.add(c)
                yield c
            if isinstance(c, OWLClass):
                c_x: owlready2.EntityClass = self._world[c.str]
                for sc_x in c_x.is_a:
                    sc = _parse_concept_to_owlapy(sc_x)
                    if (isinstance(sc, OWLClass) or isinstance(sc, OWLClassExpression)) and sc not in seen_set:
                        seen_set.add(sc)
                        # Return class expression if it is a named class or complex class expressions should be
                        # included
                        if isinstance(sc, OWLClass) or not only_named:
                            yield sc
                        yield from self._super_classes_recursive(sc, seen_set, only_named=only_named)
            elif isinstance(c, OWLClassExpression):
                for axiom in self._ontology.general_class_axioms():
                    if (isinstance(axiom, OWLSubClassOfAxiom) and axiom.get_sub_class() == c
                            and (axiom.get_super_class() not in seen_set)):
                        super_class = axiom.get_super_class()
                        seen_set.add(super_class)
                        # Return class expression if it is a named class or complex class expressions should be
                        # included
                        if isinstance(super_class, OWLClass) or not only_named:
                            yield super_class
                        yield from self._super_classes_recursive(super_class, seen_set, only_named=only_named)

                # Slow but works. No better way to do this in owlready2 without using the reasoners at the moment.
                for atomic_c in self._ontology.classes_in_signature():
                    if c in self.sub_classes(atomic_c, direct=True, only_named=False) and atomic_c not in seen_set:
                        seen_set.add(atomic_c)
                        yield atomic_c
                        yield from self._super_classes_recursive(atomic_c, seen_set, only_named=only_named)
            else:
                raise ValueError(f'Super classes retrieval not supported for: {ce}')

    def super_classes(self, ce: OWLClassExpression, direct: bool = False, only_named: bool = True) \
            -> Iterable[OWLClassExpression]:
        if not direct:
            seen_set = {ce}
            yield from self._super_classes_recursive(ce, seen_set, only_named=only_named)
        else:
            if isinstance(ce, OWLClass):
                c_x: owlready2.ThingClass = self._world[ce.str]
                for sc in c_x.is_a:
                    if (isinstance(sc, owlready2.ThingClass) or
                            (not only_named and isinstance(sc, owlready2.ClassConstruct))):
                        yield _parse_concept_to_owlapy(sc)
            elif isinstance(ce, OWLClassExpression):
                seen_set = set()
                for axiom in self._ontology.general_class_axioms():
                    if (isinstance(axiom, OWLSubClassOfAxiom) and axiom.get_sub_class() == ce
                            and (not only_named or isinstance(axiom.get_super_class(), OWLClass))):
                        seen_set.add(axiom.get_super_class())
                        yield axiom.get_super_class()
                # Slow but works. No better way to do this in owlready2 without using the reasoners at the moment.
                # TODO: Might not be needed, in theory the general class axioms above should cover all classes
                # that can be found here
                for c in self._ontology.classes_in_signature():
                    if ce in self.sub_classes(c, direct=True, only_named=False) and c not in seen_set:
                        seen_set.add(c)
                        yield c
            else:
                raise ValueError(f'Super classes retrieval not supported for {ce}')

    def equivalent_object_properties(self, op: OWLObjectPropertyExpression) -> Iterable[OWLObjectPropertyExpression]:
        if isinstance(op, OWLObjectProperty):
            p_x: owlready2.ObjectPropertyClass = self._world[op.str]
            yield from (OWLObjectProperty(IRI.create(ep_x.iri)) for ep_x in p_x.INDIRECT_equivalent_to
                        if isinstance(ep_x, owlready2.ObjectPropertyClass))
        else:
            raise NotImplementedError("equivalent properties of inverse properties not yet implemented", op)

    def equivalent_data_properties(self, dp: OWLDataProperty) -> Iterable[OWLDataProperty]:
        p_x: owlready2.DataPropertyClass = self._world[dp.str]
        yield from (OWLDataProperty(IRI.create(ep_x.iri)) for ep_x in p_x.INDIRECT_equivalent_to
                    if isinstance(ep_x, owlready2.DataPropertyClass))

    def _find_disjoint_object_properties(self, op: OWLObjectPropertyExpression, seen_set=None) \
            -> Iterable[OWLObjectPropertyExpression]:
        if isinstance(op, OWLObjectProperty):
            p_x: owlready2.ObjectPropertyClass = self._world[op.str]
            ont_x: owlready2.Ontology = self.get_root_ontology()._onto
            for disjoint in ont_x.disjoint_properties():
                if p_x in disjoint.entities:
                    for o_p in disjoint.entities:
                        if isinstance(o_p, owlready2.ObjectPropertyClass) and o_p != p_x:
                            op_owlapy = OWLObjectProperty(IRI.create(o_p.iri))
                            seen_set.add(op_owlapy)
                            yield op_owlapy
                            for o in self.equivalent_object_properties(op_owlapy):
                                if o not in seen_set:
                                    seen_set.add(o)
                                    yield o
                            for o in self.sub_object_properties(op_owlapy):
                                if o not in seen_set:
                                    seen_set.add(o)
                                    yield o
        else:
            raise NotImplementedError("disjoint object properties of inverse properties not yet implemented", op)

    def disjoint_object_properties(self, op: OWLObjectPropertyExpression) -> Iterable[OWLObjectPropertyExpression]:
        seen_set = set()
        if op is OWLBottomObjectProperty:
            yield from self._ontology.object_properties_in_signature()
            yield OWLTopObjectProperty
            return
        if op is OWLTopObjectProperty:
            yield OWLBottomObjectProperty
            return
        yield from self._find_disjoint_object_properties(op, seen_set)
        for o in self.super_object_properties(op):
            if o != OWLObjectProperty(IRI('http://www.w3.org/2002/07/owl#', 'ObjectProperty')):
                yield from self._find_disjoint_object_properties(o, seen_set=seen_set)

    def _find_disjoint_data_properties(self, dp: OWLDataProperty, seen_set=None) -> Iterable[OWLDataProperty]:
        p_x: owlready2.DataPropertyClass = self._world[dp.str]
        ont_x: owlready2.Ontology = self.get_root_ontology()._onto
        for disjoint in ont_x.disjoint_properties():
            if p_x in disjoint.entities:
                for d_p in disjoint.entities:
                    if isinstance(d_p, owlready2.DataPropertyClass) and d_p != p_x:
                        dp_owlapy = OWLDataProperty(IRI.create(d_p.iri))
                        seen_set.add(dp_owlapy)
                        yield dp_owlapy
                        for d in self.equivalent_data_properties(dp_owlapy):
                            if d not in seen_set:
                                seen_set.add(d)
                                yield d
                        for d in self.sub_data_properties(dp_owlapy):
                            if d not in seen_set:
                                seen_set.add(d)
                                yield d

    def disjoint_data_properties(self, dp: OWLDataProperty) -> Iterable[OWLDataProperty]:
        seen_set = set()
        if dp is OWLBottomDataProperty:
            yield from self._ontology.data_properties_in_signature()
            yield OWLTopDataProperty
            return
        if dp is OWLTopDataProperty:
            yield OWLBottomDataProperty
            return
        yield from self._find_disjoint_data_properties(dp, seen_set)
        for d in self.super_data_properties(dp):
            if d != OWLDataProperty(IRI('http://www.w3.org/2002/07/owl#', 'DatatypeProperty')):
                yield from self._find_disjoint_data_properties(d, seen_set=seen_set)

    def _sup_or_sub_data_properties_recursive(self, dp: OWLDataProperty, seen_set: Set, super_or_sub="") \
            -> Iterable[OWLDataProperty]:
        for d in self.equivalent_data_properties(dp):
            if d not in seen_set:
                seen_set.add(d)
                yield d
        p_x: owlready2.DataPropertyClass = self._world[dp.str]
        assert isinstance(p_x, owlready2.DataPropertyClass)
        if super_or_sub == "super":
            dps = set(p_x.is_a)
        else:
            dps = set(p_x.subclasses(world=self._world))
        for sp_x in dps:
            if isinstance(sp_x, owlready2.DataPropertyClass):
                sp = OWLDataProperty(IRI.create(sp_x.iri))
                if sp not in seen_set:
                    seen_set.add(sp)
                    yield sp
                    yield from self._sup_or_sub_data_properties_recursive(sp, seen_set, super_or_sub)

    def _sup_or_sub_data_properties(self, dp: OWLDataProperty, direct: bool = False, super_or_sub=""):
        assert isinstance(dp, OWLDataProperty)
        if direct:
            p_x: owlready2.DataPropertyClass = self._world[dp.str]
            if super_or_sub == "super":
                dps = set(p_x.is_a)
            else:
                dps = set(p_x.subclasses(world=self._world))
            for sp in dps:
                if isinstance(sp, owlready2.DataPropertyClass):
                    yield OWLDataProperty(IRI.create(sp.iri))
        else:
            seen_set = set()
            yield from self._sup_or_sub_data_properties_recursive(dp, seen_set, super_or_sub)

    def super_data_properties(self, dp: OWLDataProperty, direct: bool = False) -> Iterable[OWLDataProperty]:
        yield from self._sup_or_sub_data_properties(dp, direct, "super")

    def sub_data_properties(self, dp: OWLDataProperty, direct: bool = False) -> Iterable[OWLDataProperty]:
        yield from self._sup_or_sub_data_properties(dp, direct, "sub")

    def _sup_or_sub_object_properties_recursive(self, op: OWLObjectProperty, seen_set: Set, super_or_sub=""):
        for o in self.equivalent_object_properties(op):
            if o not in seen_set:
                seen_set.add(o)
                yield o
        p_x: owlready2.ObjectPropertyClass = self._world[op.str]
        assert isinstance(p_x, owlready2.ObjectPropertyClass)
        if super_or_sub == "super":
            dps = set(p_x.is_a)
        else:
            dps = set(p_x.subclasses(world=self._world))
        for sp_x in dps:
            if isinstance(sp_x, owlready2.ObjectPropertyClass):
                sp = OWLObjectProperty(IRI.create(sp_x.iri))
                if sp not in seen_set:
                    seen_set.add(sp)
                    yield sp
                    yield from self._sup_or_sub_object_properties_recursive(sp, seen_set, super_or_sub)

    def _sup_or_sub_object_properties(self, op: OWLObjectPropertyExpression, direct: bool = False, super_or_sub="") \
            -> Iterable[OWLObjectPropertyExpression]:
        if isinstance(op, OWLObjectProperty):
            if direct:
                p_x: owlready2.ObjectPropertyClass = self._world[op.str]
                if super_or_sub == "super":
                    dps = set(p_x.is_a)
                else:
                    dps = set(p_x.subclasses(world=self._world))
                for sp in dps:
                    if isinstance(sp, owlready2.ObjectPropertyClass):
                        yield OWLObjectProperty(IRI.create(sp.iri))
            else:
                seen_set = set()
                yield from self._sup_or_sub_object_properties_recursive(op, seen_set, super_or_sub)
        elif isinstance(op, OWLObjectInverseOf):
            p: owlready2.ObjectPropertyClass = self._world[op.get_named_property().str]
            inverse_p = p.inverse_property
            if inverse_p is not None:
                yield from self._sup_or_sub_object_properties(OWLObjectProperty(IRI.create(inverse_p.iri)), direct,
                                                              super_or_sub)
            else:
                raise NotImplementedError(f'{super_or_sub} properties of inverse properties are only implemented if the'
                                          ' inverse property is explicitly defined in the ontology. '
                                          f'Property: {op}')
        else:
            raise NotImplementedError(op)

    def super_object_properties(self, op: OWLObjectPropertyExpression, direct: bool = False) \
            -> Iterable[OWLObjectPropertyExpression]:
        """Gets the stream of object properties that are the strict (potentially direct) super properties of the
         specified object property with respect to the imports closure of the root ontology.

         Args:
             op (OWLObjectPropertyExpression): The object property expression whose super properties are to be
                                                retrieved.
             direct (bool): Specifies if the direct super properties should be retrieved (True) or if the all
                            super properties (ancestors) should be retrieved (False).

         Returns:
             Iterable of super properties.
         """
        yield from self._sup_or_sub_object_properties(op, direct, "super")

    def sub_object_properties(self, op: OWLObjectPropertyExpression, direct: bool = False) \
            -> Iterable[OWLObjectPropertyExpression]:
        yield from self._sup_or_sub_object_properties(op, direct, "sub")

    def types(self, ind: OWLNamedIndividual, direct: bool = False) -> Iterable[OWLClass]:
        i: owlready2.Thing = self._world[ind.str]
        if direct:
            for c in i.is_a:
                if isinstance(c, owlready2.ThingClass):
                    yield OWLClass(IRI.create(c.iri))
                # Anonymous classes are ignored
        else:
            for c in i.INDIRECT_is_a:
                if isinstance(c, owlready2.ThingClass):
                    yield OWLClass(IRI.create(c.iri))
                # Anonymous classes are ignored

    def get_root_ontology(self) -> AbstractOWLOntology:
        return self._ontology

    def _lazy_cache_obj_prop(self, pe: OWLObjectPropertyExpression) -> None:
        """Get all individuals involved in this object property and put them in a Dict."""
        if isinstance(pe, OWLObjectInverseOf):
            inverse = True
            if pe.get_named_property() in self._obj_prop_inv:
                return
        elif isinstance(pe, OWLObjectProperty):
            inverse = False
            if pe in self._obj_prop:
                return
        else:
            raise NotImplementedError

        # Dict with Individual => Set[Individual]
        opc: DefaultDict[OWLNamedIndividual, Set[OWLNamedIndividual]] = defaultdict(set)

        # shortcut for owlready2
        from owlapy.owl_ontology import Ontology
        if isinstance(self._ontology, Ontology):
            import owlready2
            # _x => owlready2 objects
            for l_x, r_x in self._retrieve_triples(pe):
                if inverse:
                    o_x = l_x
                    s_x = r_x
                else:
                    s_x = l_x
                    o_x = r_x
                if isinstance(s_x, owlready2.Thing) and isinstance(o_x, owlready2.Thing):
                    s = OWLNamedIndividual(IRI.create(s_x.iri))
                    o = OWLNamedIndividual(IRI.create(o_x.iri))
                    if s not in opc:
                        opc[s] = set()
                    opc[s] |= {o}
        else:
            all_ = self._all_individuals()
            for s in all_:
                individuals = set(self.object_property_values(s, pe, not self._sub_properties))
                if individuals:
                    opc[s] = individuals

        if inverse:
            self._obj_prop_inv[pe.get_named_property()] = MappingProxyType(opc)
        else:
            self._obj_prop[pe] = MappingProxyType(opc)

    def _some_values_subject_index(self, pe: OWLPropertyExpression) -> FrozenSet[OWLNamedIndividual]:
        if isinstance(pe, OWLDataProperty):
            typ = OWLDataProperty
        elif isinstance(pe, OWLObjectProperty):
            typ = OWLObjectProperty
        elif isinstance(pe, OWLObjectInverseOf):
            typ = OWLObjectInverseOf
        else:
            raise NotImplementedError

        if pe not in self._has_prop[typ]:
            subs = set()

            # shortcut for owlready2
            from owlapy.owl_ontology import Ontology
            if isinstance(self._ontology, Ontology):
                import owlready2
                # _x => owlready2 objects
                for s_x, o_x in self._retrieve_triples(pe):
                    if isinstance(pe, OWLObjectInverseOf):
                        l_x = o_x
                    else:
                        l_x = s_x
                    if isinstance(l_x, owlready2.Thing):
                        subs |= {OWLNamedIndividual(IRI.create(l_x.iri))}
            else:
                if isinstance(pe, OWLDataProperty):
                    func = self.data_property_values
                else:
                    func = self.object_property_values
                all_ = self._all_individuals()
                for s in all_:
                    try:
                        next(iter(func(s, pe, not self._sub_properties)))
                        subs |= {s}
                    except StopIteration:
                        pass

            self._has_prop[typ][pe] = frozenset(subs)

        return self._has_prop[typ][pe]

    def _find_some_values(self, pe: OWLObjectPropertyExpression, filler_inds: Set[OWLNamedIndividual],
                          min_count: int = 1, max_count: Optional[int] = None) -> FrozenSet[OWLNamedIndividual]:
        """Get all individuals that have one of filler_inds as their object property value."""
        ret = set()
        if self._ontology.is_modified and (self.class_cache or self._property_cache):
            self.reset_and_disable_cache()
        if self._property_cache:
            self._lazy_cache_obj_prop(pe)

            if isinstance(pe, OWLObjectInverseOf):
                ops = self._obj_prop_inv[pe.get_named_property()]
            elif isinstance(pe, OWLObjectProperty):
                ops = self._obj_prop[pe]
            else:
                raise ValueError

            exists_p = min_count == 1 and max_count is None

            for s, o_set in ops.items():
                if exists_p:
                    if o_set & filler_inds:
                        ret |= {s}
                else:
                    count = len(o_set & filler_inds)
                    if count >= min_count and (max_count is None or count <= max_count):
                        ret |= {s}
        else:
            subs = self._some_values_subject_index(pe)

            for s in subs:
                count = 0
                for o in self.object_property_values(s, pe, not self._sub_properties):
                    if {o} & filler_inds:
                        count = count + 1
                        if max_count is None and count >= min_count:
                            break
                if count >= min_count and (max_count is None or count <= max_count):
                    ret |= {s}

        return frozenset(ret)

    def _lazy_cache_data_prop(self, pe: OWLDataPropertyExpression) -> None:
        """Get all individuals and values involved in this data property and put them in a Dict."""
        assert (isinstance(pe, OWLDataProperty))
        if pe in self._data_prop:
            return

        opc: Dict[OWLNamedIndividual, Set[OWLLiteral]] = dict()

        # shortcut for owlready2
        from owlapy.owl_ontology import Ontology
        if isinstance(self._ontology, Ontology):
            import owlready2
            # _x => owlready2 objects
            for s_x, o_x in self._retrieve_triples(pe):
                if isinstance(s_x, owlready2.Thing):
                    o_literal = OWLLiteral(o_x)
                    s = OWLNamedIndividual(IRI.create(s_x.iri))
                    if s not in opc:
                        opc[s] = set()
                    opc[s].add(o_literal)
        else:
            for s in self._ind_set:
                values = set(self.data_property_values(s, pe))
                if len(values) > 0:
                    opc[s] = values

        self._data_prop[pe] = MappingProxyType(opc)

    # single dispatch is still not implemented in mypy, see https://github.com/python/mypy/issues/2904
    def _find_instances(self, ce: OWLClassExpression) -> FrozenSet[OWLNamedIndividual]:
        """Instances of `ce`, memoised per complex (sub-)expression while `class_cache` is enabled.

        Retrieval is recursive, so the nested expressions of `ce` are looked up here too. Named classes are not
        memoised here: they have their own unbounded cache (`_cls_to_ind`). Results are frozensets and therefore safe
        to share between callers. Type-specific retrieval is registered on `_compute_instances`.
        """
        if self._ontology.is_modified and (self.class_cache or self._property_cache):
            self.reset_and_disable_cache()
        if not self.class_cache or self.expression_cache_size == 0 or isinstance(ce, OWLClass):
            return self._compute_instances(ce)
        key = _MemoKey(ce)
        with self._memo_lock:
            memo = self._ce_to_ind
            generation = self._memo_generation
            cached = memo.get(key)
            if cached is not None:
                memo.move_to_end(key)
                return cached
        result = self._compute_instances(ce)
        with self._memo_lock:
            # Skip the insert if the caches were reset (or disabled) while this result was being computed, e.g. by
            # the caller after this retrieval timed out.
            if self.class_cache and generation == self._memo_generation:
                memo[key] = result
                while len(memo) > self.expression_cache_size:
                    memo.popitem(last=False)
        return result

    @singledispatchmethod
    def _compute_instances(self, ce: OWLClassExpression) -> FrozenSet[OWLNamedIndividual]:
        raise NotImplementedError(ce)

    @_compute_instances.register
    def _(self, c: OWLClass) -> FrozenSet[OWLNamedIndividual]:
        if self._ontology.is_modified and (self.class_cache or self._property_cache):
            self.reset_and_disable_cache()
        if self.class_cache:
            self._lazy_cache_class(c)
            return self._cls_to_ind[c]
        else:
            return frozenset(self.get_instances_from_owl_class(c))

    @_compute_instances.register
    def _(self, ce: OWLObjectUnionOf) -> FrozenSet[OWLNamedIndividual]:
        return reduce(operator.or_, map(self._find_instances, ce.operands()))

    @_compute_instances.register
    def _(self, ce: OWLObjectIntersectionOf) -> FrozenSet[OWLNamedIndividual]:
        return reduce(operator.and_, map(self._find_instances, ce.operands()))

    @_compute_instances.register
    def _(self, ce: OWLObjectSomeValuesFrom) -> FrozenSet[OWLNamedIndividual]:
        p = ce.get_property()
        assert isinstance(p, OWLObjectPropertyExpression)
        if not self._property_cache and ce.get_filler().is_owl_thing():
            return self._some_values_subject_index(p)

        filler_ind = self._find_instances(ce.get_filler())

        ind = self._find_some_values(p, filler_ind)

        return ind

    @_compute_instances.register
    def _(self, ce: OWLObjectComplementOf) -> FrozenSet[OWLNamedIndividual]:
        if self._negation_default:
            all_ = self._all_individuals()
            complement_ind = self._find_instances(ce.get_operand())
            return all_ ^ complement_ind
        else:
            # TODO! XXX
            if not self.__warned & 1:
                logger.warning("Object Complement Of not implemented at %s", ce)
                self.__warned |= 1
            return frozenset()
            # if self.complement_as_negation:
            #     ...
            # else:
            #     self._lazy_cache_negation

    @_compute_instances.register
    def _(self, ce: OWLObjectAllValuesFrom) -> FrozenSet[OWLNamedIndividual]:
        return self._find_instances(
            OWLObjectSomeValuesFrom(
                property=ce.get_property(),
                filler=ce.get_filler().get_object_complement_of().get_nnf()
            ).get_object_complement_of())

    @_compute_instances.register
    def _(self, ce: OWLObjectOneOf) -> FrozenSet[OWLNamedIndividual]:
        return frozenset(ce.individuals())

    @_compute_instances.register
    def _(self, ce: OWLObjectHasValue) -> FrozenSet[OWLNamedIndividual]:
        return self._find_instances(ce.as_some_values_from())

    @_compute_instances.register
    def _(self, ce: OWLObjectMinCardinality) -> FrozenSet[OWLNamedIndividual]:
        return self._get_instances_object_card_restriction(ce)

    @_compute_instances.register
    def _(self, ce: OWLObjectMaxCardinality) -> FrozenSet[OWLNamedIndividual]:
        all_ = self._all_individuals()
        min_ind = self._find_instances(OWLObjectMinCardinality(cardinality=ce.get_cardinality() + 1,
                                                               property=ce.get_property(),
                                                               filler=ce.get_filler()))
        return all_ ^ min_ind

    @_compute_instances.register
    def _(self, ce: OWLObjectExactCardinality) -> FrozenSet[OWLNamedIndividual]:
        return self._get_instances_object_card_restriction(ce)

    def _get_instances_object_card_restriction(self, ce: OWLObjectCardinalityRestriction):
        p = ce.get_property()
        assert isinstance(p, OWLObjectPropertyExpression)

        if isinstance(ce, OWLObjectMinCardinality):
            min_count = ce.get_cardinality()
            max_count = None
        elif isinstance(ce, OWLObjectExactCardinality):
            min_count = max_count = ce.get_cardinality()
        elif isinstance(ce, OWLObjectMaxCardinality):
            min_count = 0
            max_count = ce.get_cardinality()
        else:
            assert isinstance(ce, OWLObjectCardinalityRestriction)
            raise NotImplementedError
        assert min_count >= 0
        assert max_count is None or max_count >= 0

        filler_ind = self._find_instances(ce.get_filler())

        ind = self._find_some_values(p, filler_ind, min_count=min_count, max_count=max_count)

        return ind

    @_compute_instances.register
    def _(self, ce: OWLDataSomeValuesFrom) -> FrozenSet[OWLNamedIndividual]:
        pe = ce.get_property()
        filler = ce.get_filler()
        assert isinstance(pe, OWLDataProperty)

        if self._ontology.is_modified and (self.class_cache or self._property_cache):
            self.reset_and_disable_cache()
        property_cache = self._property_cache

        if property_cache:
            self._lazy_cache_data_prop(pe)
            dps = self._data_prop[pe]
        else:
            subs = self._some_values_subject_index(pe)

        ind = set()

        if isinstance(filler, OWLDatatype):
            if property_cache:
                # TODO: Currently we just assume that the values are of the given type (also done in DLLearner)
                for s in dps.keys():
                    ind |= {s}
            else:
                for s in subs:
                    for lit in self.data_property_values(s, pe):
                        if lit.get_datatype() == filler:
                            ind |= {s}
                            break
        elif isinstance(filler, OWLDataOneOf):
            values = set(filler.values())
            if property_cache:
                for s, literals in dps.items():
                    if literals & values:
                        ind |= {s}
            else:
                for s in subs:
                    for lit in self.data_property_values(s, pe):
                        if lit in values:
                            ind |= {s}
                            break
        elif isinstance(filler, OWLDataComplementOf):
            temp = self._find_instances(
                OWLDataSomeValuesFrom(property=pe, filler=filler.get_data_range()))
            if property_cache:
                subs = set()
                for s in dps.keys():
                    subs |= {s}

            ind = subs.difference(temp)
        elif isinstance(filler, OWLDataUnionOf):
            operands = [OWLDataSomeValuesFrom(pe, op) for op in filler.operands()]
            ind = reduce(operator.or_, map(self._find_instances, operands))
        elif isinstance(filler, OWLDataIntersectionOf):
            operands = [OWLDataSomeValuesFrom(pe, op) for op in filler.operands()]
            ind = reduce(operator.and_, map(self._find_instances, operands))
        elif isinstance(filler, OWLDatatypeRestriction):
            def res_to_callable(res: OWLFacetRestriction):
                op = res.get_facet().operator
                v = res.get_facet_value()

                def inner(lv: OWLLiteral):
                    return op(lv, v)

                return inner

            apply = FunctionType.__call__

            facet_restrictions = tuple(map(res_to_callable, filler.get_facet_restrictions()))

            def include(lv: OWLLiteral):
                return lv.get_datatype() == filler.get_datatype() and \
                    all(map(apply, facet_restrictions, repeat(lv)))

            if property_cache:
                for s, literals in dps.items():
                    for lit in literals:
                        if include(lit):
                            ind |= {s}
                            break
            else:
                for s in subs:
                    for lit in self.data_property_values(s, pe):
                        if include(lit):
                            ind |= {s}
                            break
        else:
            raise ValueError

        r = frozenset(ind)
        return r

    @_compute_instances.register
    def _(self, ce: OWLDataAllValuesFrom) -> FrozenSet[OWLNamedIndividual]:
        filler = ce.get_filler()
        if isinstance(filler, OWLDataComplementOf):
            filler = filler.get_data_range()
        else:
            filler = OWLDataComplementOf(filler)
        return self._find_instances(
            OWLDataSomeValuesFrom(
                property=ce.get_property(),
                filler=filler
            ).get_object_complement_of())

    @_compute_instances.register
    def _(self, ce: OWLDataHasValue) -> FrozenSet[OWLNamedIndividual]:
        return self._find_instances(ce.as_some_values_from())

    def _lazy_cache_class(self, c: OWLClass) -> None:
        if c in self._cls_to_ind:
            return
        temp = self.get_instances_from_owl_class(c)
        self._cls_to_ind[c] = frozenset(temp)

    @_compute_instances.register
    def _(self, ce: OWLDataMinCardinality):
        return self._get_instances_data_card_restriction(ce)

    @_compute_instances.register
    def _(self, ce: OWLDataMaxCardinality):
        all_ = self._all_individuals()
        min_ind = self._get_instances_data_card_restriction(
            OWLDataMinCardinality(cardinality=ce.get_cardinality() + 1,
                                  property=ce.get_property(),
                                  filler=ce.get_filler()))
        return all_ ^ min_ind

    @_compute_instances.register
    def _(self, ce: OWLDataExactCardinality):
        return self._get_instances_data_card_restriction(ce)

    def _get_instances_data_card_restriction(self, ce) -> FrozenSet[OWLNamedIndividual]:
        """Get instances for OWLDataMinCardinality or OWLDataExactCardinality restrictions."""
        pe = ce.get_property()
        filler = ce.get_filler()
        assert isinstance(pe, OWLDataProperty)

        if ce.get_cardinality() == 0:
            all_ = self._all_individuals()
            if isinstance(ce, OWLDataMinCardinality):
                return all_
            return all_ - self._get_instances_data_card_restriction(OWLDataMinCardinality(1, pe, filler))

        if isinstance(ce, OWLDataMinCardinality):
            min_count = ce.get_cardinality()
            max_count = None
        elif isinstance(ce, OWLDataExactCardinality):
            min_count = max_count = ce.get_cardinality()
        else:
            raise NotImplementedError

        assert min_count >= 0
        assert max_count is None or max_count >= 0

        if self._ontology.is_modified and (self.class_cache or self._property_cache):
            self.reset_and_disable_cache()
        property_cache = self._property_cache

        if property_cache:
            self._lazy_cache_data_prop(pe)
            dps = self._data_prop[pe]
        else:
            subs = self._some_values_subject_index(pe)

        ind = set()

        if isinstance(filler, OWLDatatype):
            if property_cache:
                for s, literals in dps.items():
                    count = sum(1 for lit in literals if lit.get_datatype() == filler)
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
            else:
                for s in subs:
                    count = sum(1 for lit in self.data_property_values(s, pe) if lit.get_datatype() == filler)
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
        elif isinstance(filler, OWLDataOneOf):
            values = set(filler.values())
            if property_cache:
                for s, literals in dps.items():
                    count = len(literals & values)
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
            else:
                for s in subs:
                    count = sum(1 for lit in self.data_property_values(s, pe) if lit in values)
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
        elif isinstance(filler, OWLDatatypeRestriction):
            def res_to_callable(res: OWLFacetRestriction):
                op = res.get_facet().operator
                v = res.get_facet_value()

                def inner(lv: OWLLiteral):
                    return op(lv, v)

                return inner

            apply = FunctionType.__call__
            facet_restrictions = tuple(map(res_to_callable, filler.get_facet_restrictions()))

            def include(lv: OWLLiteral):
                return lv.get_datatype() == filler.get_datatype() and \
                    all(map(apply, facet_restrictions, repeat(lv)))

            if property_cache:
                for s, literals in dps.items():
                    count = sum(1 for lit in literals if include(lit))
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
            else:
                for s in subs:
                    count = sum(1 for lit in self.data_property_values(s, pe) if include(lit))
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
        elif isinstance(filler, OWLDataComplementOf):
            # Count values NOT matching the inner data range
            inner_filler = filler.get_data_range()
            # some_inner = OWLDataSomeValuesFrom(property=pe, filler=inner_filler)
            # We need to count per-individual, so we iterate
            if property_cache:
                for s, literals in dps.items():
                    # Count literals that match the complement (i.e., do NOT match the inner filler)
                    match_inner = self._count_data_filler_matches(literals, inner_filler)
                    count = len(literals) - match_inner
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
            else:
                for s in subs:
                    all_lits = set(self.data_property_values(s, pe))
                    match_inner = self._count_data_filler_matches(all_lits, inner_filler)
                    count = len(all_lits) - match_inner
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
        elif isinstance(filler, OWLDataUnionOf):
            if property_cache:
                for s, literals in dps.items():
                    count = sum(1 for lit in literals
                                if any(self._literal_matches_data_range(lit, op)
                                       for op in filler.operands()))
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
            else:
                for s in subs:
                    count = sum(1 for lit in self.data_property_values(s, pe)
                                if any(self._literal_matches_data_range(lit, op)
                                       for op in filler.operands()))
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
        elif isinstance(filler, OWLDataIntersectionOf):
            if property_cache:
                for s, literals in dps.items():
                    count = sum(1 for lit in literals
                                if all(self._literal_matches_data_range(lit, op)
                                       for op in filler.operands()))
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
            else:
                for s in subs:
                    count = sum(1 for lit in self.data_property_values(s, pe)
                                if all(self._literal_matches_data_range(lit, op)
                                       for op in filler.operands()))
                    if count >= min_count and (max_count is None or count <= max_count):
                        ind.add(s)
        else:
            raise ValueError

        return frozenset(ind)

    def _literal_matches_data_range(self, lit: OWLLiteral, dr) -> bool:
        """Check if a single literal matches a data range."""
        if isinstance(dr, OWLDatatype):
            return lit.get_datatype() == dr
        elif isinstance(dr, OWLDataOneOf):
            return lit in set(dr.values())
        elif isinstance(dr, OWLDatatypeRestriction):
            if lit.get_datatype() != dr.get_datatype():
                return False
            for res in dr.get_facet_restrictions():
                op = res.get_facet().operator
                if not op(lit, res.get_facet_value()):
                    return False
            return True
        elif isinstance(dr, OWLDataComplementOf):
            return not self._literal_matches_data_range(lit, dr.get_data_range())
        elif isinstance(dr, OWLDataUnionOf):
            return any(self._literal_matches_data_range(lit, op) for op in dr.operands())
        elif isinstance(dr, OWLDataIntersectionOf):
            return all(self._literal_matches_data_range(lit, op) for op in dr.operands())
        else:
            raise ValueError(f"Unsupported data range type: {type(dr)}")

    def _count_data_filler_matches(self, literals: Set[OWLLiteral], dr) -> int:
        """Count how many literals in the set match the given data range."""
        return sum(1 for lit in literals if self._literal_matches_data_range(lit, dr))

    def get_instances_from_owl_class(self, c: OWLClass):
        if c.is_owl_thing():
            yield from self._ontology.individuals_in_signature()
        elif isinstance(c, OWLClass):
            c_x: owlready2.ThingClass = self._world[c.str]
            for i in c_x.instances(world=self._world):
                if isinstance(i, owlready2.Thing):
                    yield OWLNamedIndividual(IRI.create(i.iri))

    def _retrieve_triples(self, pe: OWLPropertyExpression) -> Iterable:
        """Retrieve all subject/object pairs for the given property."""

        if isinstance(pe, OWLObjectPropertyExpression):
            retrieval_func = self.sub_object_properties
            p_x: owlready2.ObjectProperty = self._ontology._world[pe.get_named_property().str]
        else:
            retrieval_func = self.sub_data_properties
            p_x: owlready2.DataProperty = self._ontology._world[pe.str]

        relations = p_x.get_relations()
        if self._sub_properties:
            # Retrieve the subject/object pairs for all sub properties of pe
            indirect_relations = chain.from_iterable(
                map(lambda x: self._ontology._world[x.str].get_relations(),
                    retrieval_func(pe, direct=False)))
            # If pe is an OWLObjectInverseOf we need to swap the pairs
            if isinstance(pe, OWLObjectInverseOf):
                indirect_relations = ((r[1], r[0]) for r in indirect_relations)
            relations = chain(relations, indirect_relations)
        yield from relations

    def _all_individuals(self) -> FrozenSet[OWLNamedIndividual]:
        """All named individuals of the ontology, computed once while `class_cache` is enabled.

        Retrieving ¬C, ∀r.C and ≤n r.C needs this set every time; building it from the ontology walks every
        individual and creates a new IRI object for each.
        """
        if self._ontology.is_modified and (self.class_cache or self._property_cache):
            self.reset_and_disable_cache()
        if not self.class_cache:
            return frozenset(self._ontology.individuals_in_signature())
        with self._memo_lock:
            all_inds, generation = self._all_inds, self._memo_generation
        if all_inds is None:
            all_inds = frozenset(self._ontology.individuals_in_signature())
            with self._memo_lock:
                if self.class_cache and generation == self._memo_generation:
                    self._all_inds = all_inds
        return all_inds

    def reset_and_disable_cache(self):
        self.class_cache = False
        self._property_cache = False
        self.reset()


class SyncReasoner(AbstractOWLReasoner):

    def __init__(self, ontology: Union[SyncOntology, str, os.PathLike], reasoner="HermiT"):
        """
        OWL reasoner that syncs to other reasoners like HermiT,Pellet,etc.

        Args:
            ontology: Ontology that will be used by this reasoner: a SyncOntology, or the path of an ontology
               file (str or os.PathLike).
            reasoner: Name of the reasoner. Possible values (case-sensitive): ["HermiT", "Pellet", "ELK", "JFact",
               "Openllet", "Structural"]. Default: "HermiT".

        Raises:
            TypeError: If ontology is of any other type.
        """
        assert reasoner in ["HermiT", "Pellet", "ELK", "JFact", "Openllet", "Structural"], \
            (f"'{reasoner}' is not implemented. Available reasoners: ['HermiT', 'Pellet', 'ELK', 'JFact', 'Openllet', "
             f"'Structural']. "
             f"This field is case sensitive.")

        #  TODO: ELK does not support all reasoning methods. That means that mapping unsupported methods in owlapy will
        #   also raise NotImplementedError. Check for new release of elk and if any of these method is
        #   implemented, remove the `raise NotImplementedError` statement for the respective mapping
        #   implemented in this class. Current version of elk is 0.6.0.
        #   Maven releases: https://mvnrepository.com/artifact/io.github.liveontologies/elk-owlapi
        #   ElkReasoner GitHub link: https://github.com/liveontologies/elk-reasoner/blob/main/elk-owlapi/src/main/java/org/semanticweb/elk/owlapi/ElkReasoner.java

        if isinstance(ontology, os.PathLike):
            ontology = os.fspath(ontology)
        if isinstance(ontology, SyncOntology):
            self.ontology = ontology
        elif isinstance(ontology, str):
            self.ontology = SyncOntology(ontology)
        else:
            message = ("SyncReasoner expects a SyncOntology or the path of an ontology file (str or os.PathLike), "
                       f"got {type(ontology).__name__}.")
            if isinstance(ontology, RDFLibOntology):
                message += (" An RDFLibOntology is not backed by OWLAPI: pass the path of its file, or load that "
                            "file with SyncOntology(path).")
            raise TypeError(message)

        self.reasoner_name = reasoner
        self._owlapi_manager = self.ontology.owlapi_manager
        self._owlapi_ontology = self.ontology.get_owlapi_ontology()
        self.mapper = self.ontology.mapper
        self.inference_types_mapping = import_and_include_axioms_generators()
        self._owlapi_reasoner = initialize_reasoner(reasoner, self._owlapi_ontology)
        # A single-threaded Java executor shared across all instances() calls.
        # Using one reusable executor ensures that reasoning tasks are serialized,
        # preventing "ExtensionManager is not reentrant" errors that occur when
        # two Java threads concurrently access a non-thread-safe reasoner (e.g. HermiT).
        # We use a daemon-thread factory so that lingering reasoning threads
        # (e.g. ones that ignored an interrupt after a timeout) do not prevent
        # the JVM / Python process from exiting.
        Executors = JClass("java.util.concurrent.Executors")
        ThreadFactory = JClass("java.util.concurrent.ThreadFactory")

        @jpype.JImplements(ThreadFactory)
        class _DaemonThreadFactory:
            @jpype.JOverride
            def newThread(self_, r):
                t = jpype.JClass("java.lang.Thread")(r)
                t.setDaemon(True)
                t.setName("owlapy-reasoner-worker")
                return t

        self._reasoning_executor = Executors.newSingleThreadExecutor(_DaemonThreadFactory())

    def __del__(self):
        """Shut down the shared Java executor and dispose the reasoner when garbage-collected."""
        try:
            self.close()
        except Exception:
            pass

    def close(self):
        """Explicitly shut down the reasoner and the shared Java executor.

        Call this when done with the reasoner to release all Java resources
        and allow the process to exit cleanly.
        """
        # 1. Dispose the OWL API reasoner (releases internal threads & caches).
        if hasattr(self, "_owlapi_reasoner") and self._owlapi_reasoner is not None:
            try:
                self._owlapi_reasoner.dispose()
            except Exception:
                pass
            self._owlapi_reasoner = None

        # 2. Shut down the executor and wait briefly for its thread to finish.
        if hasattr(self, "_reasoning_executor") and self._reasoning_executor is not None:
            self._reasoning_executor.shutdownNow()
            try:
                TimeUnit = JClass("java.util.concurrent.TimeUnit")
                self._reasoning_executor.awaitTermination(5, TimeUnit.SECONDS)
            except Exception:
                pass
            self._reasoning_executor = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    def _execute_with_java_timeout(self, java_callable_fn, timeout: int, task_description: str = "Reasoning task"):
        """Execute a Java-level callable on the shared reasoning executor with a timeout.

        This helper encapsulates the common boilerplate of:
        1. Creating a ``java.util.concurrent.Callable`` from *java_callable_fn*.
        2. Submitting it to ``self._reasoning_executor``.
        3. Waiting up to *timeout* seconds for the result.
        4. Handling ``TimeoutException`` and ``ExecutionException``.

        Args:
            java_callable_fn: A **no-arg** Python callable that performs the
                actual Java work.  It will be executed on the executor thread.
            timeout (int): Maximum time in seconds to wait for the result.
            task_description (str): Human-readable label used in error / log
                messages (e.g. ``"Consistency check"``).

        Returns:
            Whatever *java_callable_fn* returns (already a Python / JPype object).

        Raises:
            TimeoutError: If the task exceeds *timeout* seconds.
            RuntimeError: If the callable raises an exception.
        """
        TimeUnit = JClass("java.util.concurrent.TimeUnit")

        fn = java_callable_fn  # capture for the inner class

        @jpype.JImplements("java.util.concurrent.Callable")
        class _Callable:
            @jpype.JOverride
            def call(self_):
                return fn()

        future = self._reasoning_executor.submit(_Callable())
        try:
            return future.get(timeout, TimeUnit.SECONDS)
        except jpype.JException as e:
            if "TimeoutException" in type(e).__name__:
                future.cancel(True)
                raise TimeoutError(
                    f"{task_description} timed out after {timeout} seconds."
                ) from None
            elif "ExecutionException" in type(e).__name__:
                cause = e.getCause()
                raise RuntimeError(
                    f"{task_description} failed: {cause}"
                ) from None
            else:
                raise

    def _instances(self, ce: OWLClassExpression, direct=False) -> Set[OWLNamedIndividual]:
        """
        Get the instances for a given class expression.

        Args:
            ce (OWLClassExpression): The class expression in OWLAPY format.
            direct (bool): Whether to get direct instances or not. Defaults to False.

        Returns:
            set: A set of individuals classified by the given class expression.
        """
        mapped_ce = self.mapper.map_(ce)
        instances = self._owlapi_reasoner.getInstances(mapped_ce, direct)
        flattened_instances = instances.getFlattened()
        assert str(type(flattened_instances)) == "<java class 'java.util.LinkedHashSet'>"
        return {self.mapper.map_(ind) for ind in flattened_instances}

    def instances(self, ce: OWLClassExpression, direct: bool = False, timeout: int = 1000):
        """
        Get the instances for a given class expression with a Java-level timeout.

        Uses Java's ExecutorService to run the reasoning task in a separate Java thread,
        enabling proper timeout and interruption of the underlying Java reasoner (e.g. HermiT,
        Pellet). This overcomes the limitation of Python's threading which cannot interrupt
        JPype Java calls.

        Args:
            ce (OWLClassExpression): The class expression in OWLAPY format.
            direct (bool): Whether to get direct instances or not. Defaults to False.
            timeout (int): Timeout in seconds for the reasoning task. Defaults to 1000.

        Returns:
            set: A set of individuals classified by the given class expression.
                 Returns an empty set if the timeout is exceeded.

        Raises:
            TypeError: If ce is not an OWLClassExpression (e.g. a string).
        """
        _check_class_expression(ce)
        mapped_ce = self.mapper.map_(ce)

        TimeUnit = JClass("java.util.concurrent.TimeUnit")

        # Submit the reasoning task to the shared single-threaded executor.
        # Using a shared executor (created once in __init__) ensures that all
        # instances() calls are serialized on one Java thread, preventing the
        # "ExtensionManager is not reentrant" error that arises when a new
        # executor is created per call and two threads overlap during shutdown.
        owlapi_reasoner = self._owlapi_reasoner

        @jpype.JImplements("java.util.concurrent.Callable")
        class _ReasonerCallable:
            @jpype.JOverride
            def call(self_):
                return owlapi_reasoner.getInstances(mapped_ce, direct)

        future = self._reasoning_executor.submit(_ReasonerCallable())
        try:
            instances = future.get(timeout, TimeUnit.SECONDS)
            flattened_instances = instances.getFlattened()
            return {self.mapper.map_(ind) for ind in flattened_instances}
        except jpype.JException as e:
            # java.util.concurrent.TimeoutException when reasoning exceeds the timeout
            if "TimeoutException" in type(e).__name__:
                future.cancel(True)  # Interrupt the Java reasoning thread
                logger.warning(f"Reasoner timed out after {timeout} seconds for instances query on: {ce}")
                return set()
            # java.util.concurrent.ExecutionException wraps exceptions from the Callable
            elif "ExecutionException" in type(e).__name__:
                cause = e.getCause()
                raise RuntimeError(
                    f"Reasoning failed for class expression '{ce}': {cause}"
                ) from None
            else:
                raise

    def equivalent_classes(self, ce: OWLClassExpression):
        """
        Gets the set of named classes that are equivalent to the specified class expression with
        respect to the set of reasoner axioms.

        Args:
            ce (OWLClassExpression): The class expression whose equivalent classes are to be retrieved.

        Returns:
            Equivalent classes of the given class expression.
        """
        classes = self._owlapi_reasoner.getEquivalentClasses(self.mapper.map_(ce)).getEntities()
        yield from [self.mapper.map_(cls) for cls in classes]

    def disjoint_classes(self, ce: OWLClassExpression, include_bottom_entity=False):
        """
        Gets the classes that are disjoint with the specified class expression.

        Args:
            ce (OWLClassExpression): The class expression whose disjoint classes are to be retrieved.
            include_bottom_entity(bool,optional): Whether to consider OWL Nothing. Defaults to False.

        Returns:
            Disjoint classes of the given class expression.
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getDisjointClasses` is not yet implemented for ELK!")
        classes = self._owlapi_reasoner.getDisjointClasses(self.mapper.map_(ce)).getFlattened()
        if include_bottom_entity:
            yield from [self.mapper.map_(cls) for cls in classes]
        else:
            yield from [self.mapper.map_(cls) for cls in classes if not cls.isBottomEntity()]

    def sub_classes(self, ce: OWLClassExpression, direct=False, include_bottom_entity=False):
        """
         Gets the set of named classes that are the strict (potentially direct) subclasses of the
         specified class expression with respect to the reasoner axioms.

         Args:
             ce (OWLClassExpression): The class expression whose strict (direct) subclasses are to be retrieved.
             direct (bool, optional): Specifies if the direct subclasses should be retrieved (True) or if
                all subclasses (descendant) classes should be retrieved (False). Defaults to False.
             include_bottom_entity (bool, optional): Specifies if owl nothing should be returned or not.
        Returns:
            The subclasses of the given class expression depending on `direct` field.
        """
        classes = list(self._owlapi_reasoner.getSubClasses(self.mapper.map_(ce), direct).getFlattened())
        if include_bottom_entity:
            yield from [self.mapper.map_(cls) for cls in classes]
        else:
            yield from [self.mapper.map_(cls) for cls in classes if not cls.isBottomEntity()]

    def super_classes(self, ce: OWLClassExpression, direct=False):
        """
        Gets the stream of named classes that are the strict (potentially direct) super classes of
        the specified class expression with respect to the imports closure of the root ontology.

        Args:
             ce (OWLClassExpression): The class expression whose strict (direct) subclasses are to be retrieved.
             direct (bool, optional): Specifies if the direct superclasses should be retrieved (True) or if
                all superclasses (descendant) classes should be retrieved (False). Defaults to False.

        Returns:
            The subclasses of the given class expression depending on `direct` field.
        """
        classes = self._owlapi_reasoner.getSuperClasses(self.mapper.map_(ce), direct).getFlattened()
        yield from [self.mapper.map_(cls) for cls in classes]

    def data_property_domains(self, p: OWLDataProperty, direct: bool = False):
        """Gets the class expressions that are the direct or indirect domains of this property with respect to the
           imports closure of the root ontology.

        Args:
            p: The property expression whose domains are to be retrieved.
            direct: Specifies if the direct domains should be retrieved (True), or if all domains should be retrieved
                (False).

        Returns:
            :Let N = equivalent_classes(DataSomeValuesFrom(pe rdfs:Literal)). If direct is True: then if N is not
            empty then the return value is N, else the return value is the result of
            super_classes(DataSomeValuesFrom(pe rdfs:Literal), true). If direct is False: then the result of
            super_classes(DataSomeValuesFrom(pe rdfs:Literal), false) together with N if N is non-empty.
            (Note, rdfs:Literal is the top datatype).
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getDataPropertyDomains` is not yet implemented by ELK!")
        yield from [self.mapper.map_(ce) for ce in
                    self._owlapi_reasoner.getDataPropertyDomains(self.mapper.map_(p), direct).getFlattened()]

    def object_property_domains(self, p: OWLObjectProperty, direct: bool = False):
        """Gets the class expressions that are the direct or indirect domains of this property with respect to the
           imports closure of the root ontology.

        Args:
            p: The property expression whose domains are to be retrieved.
            direct: Specifies if the direct domains should be retrieved (True), or if all domains should be retrieved
                (False).

        Returns:
            :Let N = equivalent_classes(ObjectSomeValuesFrom(pe owl:Thing)). If direct is True: then if N is not empty
            then the return value is N, else the return value is the result of
            super_classes(ObjectSomeValuesFrom(pe owl:Thing), true). If direct is False: then the result of
            super_classes(ObjectSomeValuesFrom(pe owl:Thing), false) together with N if N is non-empty.
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getObjectPropertyDomains` is not yet implemented by ELK!")
        yield from [self.mapper.map_(ce) for ce in
                    self._owlapi_reasoner.getObjectPropertyDomains(self.mapper.map_(p), direct).getFlattened()]

    def object_property_ranges(self, p: OWLObjectProperty, direct: bool = False):
        """Gets the class expressions that are the direct or indirect ranges of this property with respect to the
           imports closure of the root ontology.

        Args:
            p: The property expression whose ranges are to be retrieved.
            direct: Specifies if the direct ranges should be retrieved (True), or if all ranges should be retrieved
                (False).

        Returns:
            :Let N = equivalent_classes(ObjectSomeValuesFrom(ObjectInverseOf(pe) owl:Thing)). If direct is True: then
            if N is not empty then the return value is N, else the return value is the result of
            super_classes(ObjectSomeValuesFrom(ObjectInverseOf(pe) owl:Thing), true). If direct is False: then
            the result of super_classes(ObjectSomeValuesFrom(ObjectInverseOf(pe) owl:Thing), false) together with N
            if N is non-empty.
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getObjectPropertyRanges` is not yet implemented by ELK!")
        yield from [self.mapper.map_(ce) for ce in
                    self._owlapi_reasoner.getObjectPropertyRanges(self.mapper.map_(p), direct).getFlattened()]

    def sub_object_properties(self, p: OWLObjectProperty, direct: bool = False, include_bottom_entity=False):
        """Gets the stream of simplified object property expressions that are the strict (potentially direct)
        subproperties of the specified object property expression with respect to the imports closure of the root
        ontology.

        Args:
            p: The object property expression whose strict (direct) subproperties are to be retrieved.
            direct: Specifies if the direct subproperties should be retrieved (True) or if the all subproperties
                (descendants) should be retrieved (False).
            include_bottom_entity (bool, optional): Specifies if the bottomObjectProperty should be returned.

        Returns:
            If direct is True, simplified object property expressions, such that for each simplified object property
            expression, P, the set of reasoner axioms entails DirectSubObjectPropertyOf(P, pe).
            If direct is False, simplified object property expressions, such that for each simplified object property
            expression, P, the set of reasoner axioms entails StrictSubObjectPropertyOf(P, pe).
            If pe is equivalent to owl:bottomObjectProperty then nothing will be returned.
        """
        if include_bottom_entity:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getSubObjectProperties(self.mapper.map_(p), direct).getFlattened()]
        else:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getSubObjectProperties(self.mapper.map_(p), direct).getFlattened()
                        if not pe.isBottomEntity()]

    def super_object_properties(self, p: OWLObjectProperty, direct: bool = False):
        """Gets the stream of object properties that are the strict (potentially direct) super properties of the
         specified object property with respect to the imports closure of the root ontology.

         Args:
             p (OWLObjectPropertyExpression): The object property expression whose super properties are to be
                                                retrieved.
             direct (bool): Specifies if the direct super properties should be retrieved (True) or if the all
                            super properties (ancestors) should be retrieved (False).

         Returns:
             Iterable of super properties.
         """
        yield from [self.mapper.map_(pe) for pe in
                    self._owlapi_reasoner.getSuperObjectProperties(self.mapper.map_(p), direct).getFlattened()]

    def sub_data_properties(self, p: OWLDataProperty, direct: bool = False, include_bottom_entity=False):
        """Gets the set of named data properties that are the strict (potentially direct) subproperties of the
        specified data property expression with respect to the imports closure of the root ontology.

        Args:
            p: The data property whose strict (direct) subproperties are to be retrieved.
            direct: Specifies if the direct subproperties should be retrieved (True) or if the all subproperties
                (descendants) should be retrieved (False).
            include_bottom_entity: Specifies if the bottomDataProperty should be returned.

        Returns:
            If direct is True, each property P where the set of reasoner axioms entails DirectSubDataPropertyOf(P, pe).
            If direct is False, each property P where the set of reasoner axioms entails
            StrictSubDataPropertyOf(P, pe). If pe is equivalent to owl:bottomDataProperty then nothing will be
            returned.
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getSubDataProperties` is not yet implemented by ELK!")
        if include_bottom_entity:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getSubDataProperties(self.mapper.map_(p), direct).getFlattened()]
        else:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getSubDataProperties(self.mapper.map_(p), direct).getFlattened()
                        if not pe.isBottomEntity()]

    def super_data_properties(self, p: OWLDataProperty, direct: bool = False):
        """Gets the stream of data properties that are the strict (potentially direct) super properties of the
         specified data property with respect to the imports closure of the root ontology.

         Args:
             p (OWLDataProperty): The data property whose super properties are to be retrieved.
             direct (bool): Specifies if the direct super properties should be retrieved (True) or if the all
                            super properties (ancestors) should be retrieved (False).

         Returns:
             Iterable of super properties.
         """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getSuperDataProperties` is not yet implemented by ELK!")
        yield from [self.mapper.map_(pe) for pe in
                    self._owlapi_reasoner.getSuperDataProperties(self.mapper.map_(p), direct).getFlattened()]

    def different_individuals(self, i: OWLNamedIndividual):
        """Gets the individuals that are different from the specified individual with respect to the set of
        reasoner axioms.

        Args:
            i: The individual whose different individuals are to be retrieved.

        Returns:
            All individuals x where the set of reasoner axioms entails DifferentIndividuals(ind x).
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getDifferentIndividuals` is not yet implemented by ELK!")
        yield from [self.mapper.map_(ind) for ind in
                    self._owlapi_reasoner.getDifferentIndividuals(self.mapper.map_(i)).getFlattened()]

    def same_individuals(self, i: OWLNamedIndividual):
        """Gets the individuals that are the same as the specified individual with respect to the set of
        reasoner axioms.

        Args:
            i: The individual whose same individuals are to be retrieved.

        Returns:
            All individuals x where the root ontology imports closure entails SameIndividual(ind x).
        """
        yield from [self.mapper.map_(ind) for ind in
                    self.mapper.to_list(self._owlapi_reasoner.sameIndividuals(self.mapper.map_(i)))]

    def equivalent_object_properties(self, p: OWLObjectProperty):
        """Gets the simplified object properties that are equivalent to the specified object property with respect
        to the set of reasoner axioms.

        Args:
            p: The object property whose equivalent object properties are to be retrieved.

        Returns:
            All simplified object properties e where the root ontology imports closure entails
            EquivalentObjectProperties(op e). If op is unsatisfiable with respect to the set of reasoner axioms
            then owl:bottomDataProperty will be returned.
        """
        yield from [self.mapper.map_(pe) for pe in
                    self.mapper.to_list(self._owlapi_reasoner.equivalentObjectProperties(self.mapper.map_(p)))]

    def equivalent_data_properties(self, p: OWLDataProperty):
        """Gets the data properties that are equivalent to the specified data property with respect to the set of
        reasoner axioms.

        Args:
            p: The data property whose equivalent data properties are to be retrieved.

        Returns:
            All data properties e where the root ontology imports closure entails EquivalentDataProperties(dp e).
            If dp is unsatisfiable with respect to the set of reasoner axioms then owl:bottomDataProperty will
            be returned.
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`equivalentDataProperties` is not yet implemented by ELK!")
        yield from [self.mapper.map_(pe) for pe in
                    self.mapper.to_list(self._owlapi_reasoner.equivalentDataProperties(self.mapper.map_(p)))]

    def object_property_values(self, i: OWLNamedIndividual, p: OWLObjectProperty):
        """Gets the object property values for the specified individual and object property expression.

        Args:
            i: The individual that is the subject of the object property values.
            p: The object property expression whose values are to be retrieved for the specified individual.

        Returns:
            The named individuals such that for each individual j, the set of reasoner axioms entails
            ObjectPropertyAssertion(pe ind j).
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getObjectPropertyValues` is not yet implemented by ELK!")
        yield from [self.mapper.map_(ind) for ind in
                    self._owlapi_reasoner.getObjectPropertyValues(self.mapper.map_(i),
                                                                  self.mapper.map_(p)).getFlattened()]

    def data_property_values(self, e: OWLEntity, p: OWLDataProperty):
        """Gets the data property values for the specified entity and data property expression.

        Args:
            e: The entity (usually an individual) that is the subject of the data property values.
            p: The data property expression whose values are to be retrieved for the specified individual.

        Returns:
            A set of OWLLiterals containing literals such that for each literal l in the set, the set of reasoner
            axioms entails DataPropertyAssertion(pe ind l).
        """
        yield from [self.mapper.map_(literal) for literal in
                    self.mapper.to_list(
                        self._owlapi_reasoner.dataPropertyValues(self.mapper.map_(e), self.mapper.map_(p)))]

    def disjoint_object_properties(self, p: OWLObjectProperty, include_bottom_entity=False):
        """Gets the simplified object properties that are disjoint with the specified object property with respect
        to the set of reasoner axioms.

        Args:
            p: The object property whose disjoint object properties are to be retrieved.
            include_bottom_entity(bool,optional): Whether to consider bottomObjectProperty.

        Returns:
            All simplified object properties e where the root ontology imports closure entails
            EquivalentObjectProperties(e ObjectPropertyComplementOf(op)) or
            StrictSubObjectPropertyOf(e ObjectPropertyComplementOf(op)).
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getDisjointObjectProperties` is not yet implemented by ELK!")
        if include_bottom_entity:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getDisjointObjectProperties(self.mapper.map_(p)).getFlattened()]
        else:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getDisjointObjectProperties(self.mapper.map_(p)).getFlattened()
                        if not pe.isBottomEntity()]

    def disjoint_data_properties(self, p: OWLDataProperty, include_bottom_entity=False):
        """Gets the data properties that are disjoint with the specified data property with respect
        to the set of reasoner axioms.

        Args:
            p: The data property whose disjoint data properties are to be retrieved.
            include_bottom_entity(bool,optional): Whether to consider bottomDataProperty.

        Returns:
            All data properties e where the root ontology imports closure entails
            EquivalentDataProperties(e DataPropertyComplementOf(dp)) or
            StrictSubDataPropertyOf(e DataPropertyComplementOf(dp)).
        """
        if self.reasoner_name == "ELK":
            raise NotImplementedError("`getDisjointDataProperties` is not yet implemented by ELK!")
        if include_bottom_entity:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getDisjointDataProperties(self.mapper.map_(p)).getFlattened()]
        else:
            yield from [self.mapper.map_(pe) for pe in
                        self._owlapi_reasoner.getDisjointDataProperties(self.mapper.map_(p)).getFlattened()
                        if not pe.isBottomEntity()]

    def types(self, individual: OWLNamedIndividual, direct: bool = False):
        """Gets the named classes which are (potentially direct) types of the specified named individual.

        Args:
            individual: The individual whose types are to be retrieved.
            direct: Specifies if the direct types should be retrieved (True), or if all types should be retrieved
                (False).

        Returns:
            If direct is True, each named class C where the set of reasoner axioms entails
            DirectClassAssertion(C, ind). If direct is False, each named class C where the set of reasoner axioms
            entails ClassAssertion(C, ind).
        """
        yield from [self.mapper.map_(ind) for ind in
                    self._owlapi_reasoner.getTypes(self.mapper.map_(individual), direct).getFlattened()]

    def has_consistent_ontology(self, timeout: int = 1000) -> bool:
        """
        Check if the used ontology is consistent.

        Args:
            timeout (int): Timeout in seconds for the reasoning task. Defaults to 1000.

        Returns:
            bool: True if the ontology used by this reasoner is consistent, False otherwise.

        Raises:
            TimeoutError: If the reasoning task exceeds the timeout.
            RuntimeError: If the reasoning task fails for another reason.
        """
        return bool(self._execute_with_java_timeout(
            lambda: self._owlapi_reasoner.isConsistent(),
            timeout,
            "Consistency check",
        ))

    def infer_axioms(self, inference_types: Optional[Union[str, Iterable[str]]] = None) -> Iterable[OWLAxiom]:
        """
        Infer the specified inference type of axioms for the ontology managed by this instance's reasoner and
        return them.

        Args:
            inference_types: Axiom inference types, as a list or a single string. None (default) means all of
             them. Available options:
             ["InferredClassAssertionAxiomGenerator", "InferredSubClassAxiomGenerator",
             "InferredDisjointClassesAxiomGenerator", "InferredEquivalentClassAxiomGenerator",
             "InferredEquivalentDataPropertiesAxiomGenerator","InferredEquivalentObjectPropertyAxiomGenerator",
             "InferredInverseObjectPropertiesAxiomGenerator","InferredSubDataPropertyAxiomGenerator",
             "InferredSubObjectPropertyAxiomGenerator","InferredDataPropertyCharacteristicAxiomGenerator",
             "InferredObjectPropertyCharacteristicAxiomGenerator",
             "InferredPropertyAssertionGenerator"
             ]

        Returns:
            Iterable of inferred axioms. They are computed lazily, while iterating.

        Raises:
            ValueError: If an inference type is unknown (raised by the call itself, not while iterating).
        """
        return self._generate_inferred_axioms(self._axiom_generators(inference_types))

    def _axiom_generators(self, inference_types: Optional[Union[str, Iterable[str]]]) -> list:
        """The OWLAPI axiom generators for the given inference types (None: all, str: only that one)."""
        if inference_types is None:
            return list(self.inference_types_mapping.values())
        names = [inference_types] if isinstance(inference_types, str) else list(inference_types)
        unknown = [name for name in names if name not in self.inference_types_mapping]
        if unknown:
            raise ValueError(f"Unknown inference type(s): {unknown}. Valid types: "
                             f"{list(self.inference_types_mapping)}. Use None for all of them.")
        return [self.inference_types_mapping[name] for name in names]

    def _generate_inferred_axioms(self, axiom_generators: list) -> Iterable[OWLAxiom]:
        # noinspection PyUnresolvedReferences
        from java.util import ArrayList

        # noinspection PyUnresolvedReferences
        from org.semanticweb.owlapi.util import InferredOntologyGenerator

        generators = ArrayList()
        for generator in axiom_generators:
            generators.add(generator)
        iog = InferredOntologyGenerator(self._owlapi_reasoner, generators)
        inferred_axioms = list(iog.getAxiomGenerators())
        for ia in inferred_axioms:
            for axiom in ia.createAxioms(self._owlapi_manager.getOWLDataFactory(), self._owlapi_reasoner):
                yield self.mapper.map_(axiom)

    def infer_axioms_and_save(self, output_path: str = None, output_format: str = None,
                              inference_types: Optional[Union[str, Iterable[str]]] = None):
        """
        Generates inferred axioms for the ontology managed by this instance's reasoner and saves them to a file.
        This function uses the OWL API to generate inferred class assertion axioms based on the ontology and reasoner
        associated with this instance. The inferred axioms are saved to the specified output file in the desired format.

        Args:
            output_path : The name of the file where the inferred axioms will be saved.
            output_format : The format in which to save the inferred axioms. Supported formats are:
                - "ttl" or "turtle" for Turtle format
                - "rdf/xml" for RDF/XML format
                - "owl/xml" for OWL/XML format
                If not specified, the format of the original ontology is used.
            inference_types: Axiom inference types, as a list or a single string. None (default) means all of
             them. Available options:
             ["InferredClassAssertionAxiomGenerator", "InferredSubClassAxiomGenerator",
             "InferredDisjointClassesAxiomGenerator", "InferredEquivalentClassAxiomGenerator",
             "InferredEquivalentDataPropertiesAxiomGenerator","InferredEquivalentObjectPropertyAxiomGenerator",
             "InferredInverseObjectPropertiesAxiomGenerator","InferredSubDataPropertyAxiomGenerator",
             "InferredSubObjectPropertyAxiomGenerator","InferredDataPropertyCharacteristicAxiomGenerator",
             "InferredObjectPropertyCharacteristicAxiomGenerator",
             "InferredPropertyAssertionGenerator"
             ]

        Returns:
            None (the file is saved to the specified directory)

        Raises:
            ValueError: If an inference type is unknown. Nothing is inferred or written in that case.
        """
        axiom_generators = self._axiom_generators(inference_types)

        # noinspection PyUnresolvedReferences
        from java.io import File, FileOutputStream

        # noinspection PyUnresolvedReferences
        from java.util import ArrayList

        # noinspection PyUnresolvedReferences
        from org.semanticweb.owlapi.formats import OWLXMLDocumentFormat, RDFXMLDocumentFormat, TurtleDocumentFormat

        # noinspection PyUnresolvedReferences
        from org.semanticweb.owlapi.util import InferredOntologyGenerator
        if output_format == "ttl" or output_format == "turtle":
            document_format = TurtleDocumentFormat()
        elif output_format == "rdf/xml":
            document_format = RDFXMLDocumentFormat()
        elif output_format == "owl/xml":
            document_format = OWLXMLDocumentFormat()
        else:
            document_format = self._owlapi_manager.getOntologyFormat(self._owlapi_ontology)
        generators = ArrayList()
        for generator in axiom_generators:
            generators.add(generator)
        iog = InferredOntologyGenerator(self._owlapi_reasoner, generators)
        # CD: No need to create a new ontology
        # inferred_axioms_ontology = self._owlapi_manager.createOntology()
        iog.fillOntology(self._owlapi_manager.getOWLDataFactory(), self._owlapi_ontology)
        self._owlapi_manager.saveOntology(self._owlapi_ontology,
                                          document_format,
                                          FileOutputStream(File(output_path).getAbsoluteFile()))

    def generate_and_save_inferred_class_assertion_axioms(self, output="temp.ttl", output_format: str = None):
        """
        Generates inferred class assertion axioms for the ontology managed by this instance's reasoner and saves them
        to a file. This function uses the OWL API to generate inferred class assertion axioms based on the ontology
        and reasoner associated with this instance. The inferred axioms are saved to the specified output file in
        the desired format.
        Parameters:
        -----------
        output : str, optional
            The name of the file where the inferred axioms will be saved. Default is "temp.ttl".
        output_format : str, optional
            The format in which to save the inferred axioms. Supported formats are:
            - "ttl" or "turtle" for Turtle format
            - "rdf/xml" for RDF/XML format
            - "owl/xml" for OWL/XML format
            If not specified, the format of the original ontology is used.
        Notes:
        ------
        - The function supports saving in multiple formats: Turtle, RDF/XML, and OWL/XML.
        - The inferred axioms are generated using the reasoner associated with this instance and the OWL API's
          InferredClassAssertionAxiomGenerator.
        - The inferred axioms are added to a new ontology which is then saved in the specified format.
        Example:
        --------
        >>> instance.generate_and_save_inferred_class_assertion_axioms(output="inferred_axioms.ttl", format="ttl")
        This will save the inferred class assertion axioms to the file "inferred_axioms.ttl" in Turtle format.
        """
        self.infer_axioms_and_save(output, output_format, ["InferredClassAssertionAxiomGenerator"])

    def is_entailed(self, axiom: OWLAxiom, timeout: int = 1000) -> bool:
        """A convenience method that determines if the specified axiom is entailed by the set of reasoner axioms.

        Args:
            axiom: The axiom to check for entailment.
            timeout (int): Timeout in seconds for the reasoning task. Defaults to 1000.

        Return:
            True if the axiom is entailed by the reasoner axioms and False otherwise.

        Raises:
            TimeoutError: If the reasoning task exceeds the timeout.
            RuntimeError: If the reasoning task fails for another reason.
        """
        j_axiom = self.mapper.map_(axiom)
        return bool(self._execute_with_java_timeout(
            lambda: self._owlapi_reasoner.isEntailed(j_axiom),
            timeout,
            f"Entailment check for axiom: {axiom}",
        ))

    def is_satisfiable(self, ce: OWLClassExpression, timeout: int = 1000) -> bool:
        """A convenience method that determines if the specified class expression is satisfiable with respect
        to the reasoner axioms.

        Args:
            ce: The class expression to check for satisfiability.
            timeout (int): Timeout in seconds for the reasoning task. Defaults to 1000.

        Return:
            True if the class expression is satisfiable by the reasoner axioms and False otherwise.

        Raises:
            TimeoutError: If the reasoning task exceeds the timeout.
            RuntimeError: If the reasoning task fails for another reason.
        """
        j_ce = self.mapper.map_(ce)
        return bool(self._execute_with_java_timeout(
            lambda: self._owlapi_reasoner.isSatisfiable(j_ce),
            timeout,
            f"Satisfiability check for: {ce}",
        ))

    def unsatisfiable_classes(self, timeout: int = 1000):
        """A convenience method that obtains the classes in the signature of the root ontology that are
        unsatisfiable.

        Args:
            timeout (int): Timeout in seconds for the reasoning task. Defaults to 1000.

        Returns:
            The unsatisfiable classes.

        Raises:
            TimeoutError: If the reasoning task exceeds the timeout.
            RuntimeError: If the reasoning task fails for another reason.
        """
        result = self._execute_with_java_timeout(
            lambda: self._owlapi_reasoner.unsatisfiableClasses(),
            timeout,
            "Unsatisfiable classes retrieval",
        )
        return self.mapper.map_(result)

    def create_axiom_justifications(self,
                                    axiom_to_explain: OWLAxiom,
                                    n_max_justifications: Optional[int] = 10,
                                    timeout: int = 1000,
                                    save: bool = False,
    ) -> List[Set[OWLAxiom]]:
        """Generate multiple justifications for why an axiom is entailed by the ontology.
        The implementation uses the ``owlexplanation`` library (which also depends on ``owlapi``
        and ``telemetry-2.0.0``), by Matthew Horridge.  Internally an
        ``ExplanationProgressMonitor`` is used so that (a) the generator can be
        cooperatively cancelled when the *timeout* is reached and (b) any
        justifications that were already found before the timeout are still returned.

        The supported axiom types are:
        - OWLClassAssertionAxiom
        - OWLDataPropertyAssertionAxiom
        - OWLDataPropertyDomainAxiom
        - OWLDataPropertyRangeAxiom
        - OWLDifferentIndividualsAxiom
        - OWLDisjointClassesAxiom
        - OWLEquivalentClassesAxiom
        - OWLNegativeDataPropertyAssertionAxiom
        - OWLNegativeObjectPropertyAssertionAxiom
        - OWLObjectPropertyAssertionAxiom
        - OWLObjectPropertyDomainAxiom
        - OWLObjectPropertyRangeAxiom
        - OWLSameIndividualAxiom
        - OWLSubClassOfAxiom
        - SWRL Rule (OWLAPI-backed reasoners only; SWRL reasoning support is reasoner-dependent)

        For example, some unsupported axiom types (which can still be inferred but not explained) are:
        - OWLSubObjectPropertyOfAxiom
        - OWLSubDataPropertyOfAxiom

        Args:
            axiom_to_explain (OWLAxiom): The axiom to create justifications for.
            n_max_justifications (Optional[int], optional): The maximum number of justifications to generate. Defaults to 10.
            timeout (int, optional): The maximum time (in seconds) to wait for justification generation. Defaults to 1000.
            save (bool, optional): If True, saves all justifications in a new ontology as axioms. Defaults to False.

        Raises:
            ValueError: If the axiom is not entailed by the ontology or if n_max_justifications is not an integer or None.
            NotImplementedError: If the specified reasoner is not supported for axiom justification.

        Returns:
            List[Set[OWLAxiom]]: Each item is a justification (set of OWLAxioms) that explains why the axiom is entailed
                by the ontology. If the timeout is reached, the justifications found so far are returned (which may be
                an empty list).
        """
        import time as _time

        # First verify that the axiom is even entailed
        if not self.is_entailed(axiom_to_explain):
            raise ValueError(
                f"The axiom {axiom_to_explain} is not entailed by the ontology. No justifications to create."
            )

        from org.semanticweb.owl.explanation.impl.blackbox import Configuration
        from org.semanticweb.owl.explanation.impl.blackbox.checker import (
            BlackBoxExplanationGeneratorFactory,
            SatisfiabilityEntailmentCheckerFactory,
        )

        TimeUnit = JClass("java.util.concurrent.TimeUnit")
        Thread = JClass("java.lang.Thread")

        # Get a hold of the reasoner factory
        if self.reasoner_name == "Pellet":
            from openllet.owlapi import PelletReasonerFactory
            j_reasoner_factory = PelletReasonerFactory.getInstance()
        elif self.reasoner_name == "HermiT":
            from org.semanticweb.HermiT import ReasonerFactory
            j_reasoner_factory = ReasonerFactory()
        elif self.reasoner_name == "ELK":
            from org.semanticweb.elk.owlapi import ElkReasonerFactory
            j_reasoner_factory = ElkReasonerFactory()
        elif self.reasoner_name == "JFact":
            from uk.ac.manchester.cs.jfact import JFactFactory
            j_reasoner_factory = JFactFactory()
        elif self.reasoner_name == "Openllet":
            from openllet.owlapi import PelletReasonerFactory
            j_reasoner_factory = PelletReasonerFactory.getInstance()
        elif self.reasoner_name == "Structural":
            from org.semanticweb.owlapi.reasoner.structural import StructuralReasonerFactory
            j_reasoner_factory = StructuralReasonerFactory()
        else:
            raise NotImplementedError(f"Reasoner '{self.reasoner_name}' is not supported for axiom justification.")

        j_ontology = self._owlapi_ontology

        # Convert timeout from seconds to milliseconds for the Java-level
        # SatisfiabilityEntailmentCheckerFactory (cooperative timeout inside
        # the explanation library).
        timeout_ms = timeout * 1000

        # Build the owlexplanation generator chain with timeout support.
        # Explicitly use JLong to disambiguate the (OWLReasonerFactory, long)
        # constructor from the (OWLReasonerFactory, boolean) overload.
        j_checker_factory = SatisfiabilityEntailmentCheckerFactory(
            j_reasoner_factory, jpype.JLong(timeout_ms)
        )
        j_config = Configuration(j_checker_factory)
        j_gen_fac = BlackBoxExplanationGeneratorFactory(j_config)

        # Create a progress monitor that collects partial results and supports
        # cooperative cancellation via both a wall-clock deadline and Java
        # thread interruption (set by future.cancel(True) on hard timeout).
        @jpype.JImplements("org.semanticweb.owl.explanation.api.ExplanationProgressMonitor")
        class _TimeoutProgressMonitor:
            def __init__(self_, deadline):
                self_._found = []
                self_._deadline = deadline

            @jpype.JOverride
            def foundExplanation(self_, generator, explanation, allExplanations):
                self_._found.append(explanation)

            @jpype.JOverride
            def isCancelled(self_):
                return (_time.time() >= self_._deadline
                        or Thread.currentThread().isInterrupted())

        deadline = _time.time() + timeout
        monitor = _TimeoutProgressMonitor(deadline)

        j_gen = j_gen_fac.createExplanationGenerator(j_ontology, monitor)

        j_axiom = self.mapper.map_(axiom_to_explain)
        if n_max_justifications is not None and not isinstance(
            n_max_justifications, int
        ):
            raise ValueError(
                f"n_max_justifications must be an integer or None, but got {n_max_justifications}"
            )

        # Submit the justification task to the shared single-threaded executor
        # so that Future.get(timeout) provides a hard, enforceable timeout and
        # future.cancel(True) can interrupt the Java reasoning thread.
        n_max = n_max_justifications  # capture for closure

        @jpype.JImplements("java.util.concurrent.Callable")
        class _JustificationCallable:
            @jpype.JOverride
            def call(self_):
                if n_max is not None and n_max > 0:
                    return j_gen.getExplanations(j_axiom, n_max)
                else:
                    return j_gen.getExplanations(j_axiom)

        future = self._reasoning_executor.submit(_JustificationCallable())
        timed_out = False
        try:
            j_explanations = future.get(timeout, TimeUnit.SECONDS)
        except jpype.JException as e:
            if "TimeoutException" in type(e).__name__:
                future.cancel(True)  # Interrupt the Java reasoning thread
                timed_out = True
                logger.warning(
                    "Justification generation timed out after %d seconds. "
                    "Returning %d partial justification(s) found before timeout.",
                    timeout, len(monitor._found)
                )
                j_explanations = monitor._found
            elif "ExecutionException" in type(e).__name__:
                if monitor._found:
                    logger.warning(
                        "Justification generation was interrupted. "
                        "Returning %d partial justification(s) found so far.",
                        len(monitor._found)
                    )
                    j_explanations = monitor._found
                else:
                    cause = e.getCause()
                    raise RuntimeError(
                        f"Justification failed for axiom '{axiom_to_explain}': {cause}"
                    ) from None
            else:
                raise

        justifications = []
        for j_expl in j_explanations:
            py_axioms = {self.mapper.map_(ax) for ax in j_expl.getAxioms()}
            justifications.append(py_axioms)

        # If the normal result set was empty but the monitor collected partial
        # results (e.g. timeout fired between getExplanations completing and
        # result mapping), fall back to the monitor's collection.
        if not justifications and monitor._found and not timed_out:
            for j_expl in monitor._found:
                py_axioms = {self.mapper.map_(ax) for ax in j_expl.getAxioms()}
                justifications.append(py_axioms)

        # Save to justifications.owl if requested
        if save:
            from owlapy.iri import IRI
            from owlapy.owl_ontology import SyncOntology

            # Create a new in-memory ontology to store justifications
            just_iri = IRI.create("http://example.org/justifications")
            just_ontology = SyncOntology(path=just_iri, load=False)

            for axiom_set in justifications:
                for axiom in axiom_set:
                    just_ontology.add_axiom(axiom)

            # Save to file
            save_path = "justifications.owl"
            just_ontology.save(save_path)
            logger.info(f"Justifications saved to {os.path.abspath(save_path)}")

        return justifications

    def create_laconic_axiom_justifications(self,
                                            axiom_to_explain: OWLAxiom,
                                            n_max_justifications: Optional[int] = 10,
                                            timeout: int = 1000,
                                            save: bool = False) -> List[Set[OWLAxiom]]:
        """Generate multiple laconic justifications for why an axiom is entailed by the ontology.
        Laconic justifications are a subset of the full justifications, where all irrelevant axioms have been removed.
        An axiom is considered relevant if it participates in the inference of the axiom to explain, and irrelevant otherwise.
        Laconic justifications are not necessarily minimal, but they do not contain irrelevant axioms.
        The implementation uses `owlexplanation` under the hood (which also depends on `owlapi` and `telemetry-2.0.0`), by Matthew Horridge.

        Args:
            axiom_to_explain (OWLAxiom): The axiom to create laconic justifications for. Must be of a type that can be converted into a class expression (e.g., OWLSubClassOfAxiom, OWLClassAssertionAxiom, etc.). See
            n_max_justifications (Optional[int], optional): The maximum number of laconic justifications to generate. If None or a non-positive integer is provided, all justifications will be generated. Defaults to 10.
            timeout (int, optional): The maximum time (in seconds) to wait for justification generation. Defaults to 1000.
            save (bool, optional): Whether to save the generated justifications to a file. Defaults to False.

        Raises:
            NotImplementedError: If the specified reasoner is not supported for laconic axiom justification or if the axiom type is not supported for conversion into a class expression.
            ValueError: If n_max_justifications is not an integer or None.

        Returns:
            List[Set[OWLAxiom]]: A list of sets of OWLAxioms, where each set represents a laconic justification for why the axiom is entailed by the ontology.
        """
        import time as _time

        from org.semanticweb.owl.explanation.impl.blackbox import Configuration
        from org.semanticweb.owl.explanation.impl.blackbox.checker import (
            BlackBoxExplanationGeneratorFactory,
            SatisfiabilityEntailmentCheckerFactory,
        )
        from org.semanticweb.owl.explanation.impl.laconic import LaconicExplanationGeneratorFactory

        TimeUnit = JClass("java.util.concurrent.TimeUnit")
        Thread = JClass("java.lang.Thread")

        # Get a hold of the reasoner factory and the ontology
        if self.reasoner_name == "Pellet":
            from openllet.owlapi import PelletReasonerFactory
            j_reasoner_factory = PelletReasonerFactory.getInstance()
        elif self.reasoner_name == "HermiT":
            from org.semanticweb.HermiT import ReasonerFactory
            j_reasoner_factory = ReasonerFactory()
        elif self.reasoner_name == "ELK":
            from org.semanticweb.elk.owlapi import ElkReasonerFactory
            j_reasoner_factory = ElkReasonerFactory()
        elif self.reasoner_name == "JFact":
            from uk.ac.manchester.cs.jfact import JFactFactory
            j_reasoner_factory = JFactFactory()
        elif self.reasoner_name == "Openllet":
            from openllet.owlapi import PelletReasonerFactory
            j_reasoner_factory = PelletReasonerFactory.getInstance()
        elif self.reasoner_name == "Structural":
            from org.semanticweb.owlapi.reasoner.structural import StructuralReasonerFactory
            j_reasoner_factory = StructuralReasonerFactory()
        else:
            raise NotImplementedError(
                f"Reasoner '{self.reasoner_name}' is not supported for laconic axiom justification.")

        j_ontology = self._owlapi_ontology

        # Convert timeout from seconds to milliseconds for the Java-level
        # SatisfiabilityEntailmentCheckerFactory (cooperative timeout inside
        # the explanation library).
        timeout_ms = timeout * 1000

        # Build the chain manually so that the timeout is forwarded to the
        # SatisfiabilityEntailmentCheckerFactory (ExplanationManager does not
        # pass a timeout).
        # Explicitly use JLong to disambiguate the (OWLReasonerFactory, long)
        # constructor from the (OWLReasonerFactory, boolean) overload.
        j_checker_factory = SatisfiabilityEntailmentCheckerFactory(
            j_reasoner_factory, jpype.JLong(timeout_ms)
        )
        j_config = Configuration(j_checker_factory)
        j_gen_fac = BlackBoxExplanationGeneratorFactory(j_config)
        j_laconic_gen_fac = LaconicExplanationGeneratorFactory(j_gen_fac)

        # Create a progress monitor that collects partial results and supports
        # cooperative cancellation via both a wall-clock deadline and Java
        # thread interruption (set by future.cancel(True) on hard timeout).
        @jpype.JImplements("org.semanticweb.owl.explanation.api.ExplanationProgressMonitor")
        class _TimeoutProgressMonitor:
            def __init__(self_, deadline):
                self_._found = []
                self_._deadline = deadline

            @jpype.JOverride
            def foundExplanation(self_, generator, explanation, allExplanations):
                self_._found.append(explanation)

            @jpype.JOverride
            def isCancelled(self_):
                return (_time.time() >= self_._deadline
                        or Thread.currentThread().isInterrupted())

        deadline = _time.time() + timeout
        monitor = _TimeoutProgressMonitor(deadline)

        j_gen = j_laconic_gen_fac.createExplanationGenerator(j_ontology, monitor)

        j_axiom = self.mapper.map_(axiom_to_explain)
        if n_max_justifications is not None and not isinstance(
                n_max_justifications, int
        ):
            raise ValueError(
                f"n_max_justifications must be an integer or None, but got {n_max_justifications}"
            )

        # Submit the justification task to the shared single-threaded executor
        # so that Future.get(timeout) provides a hard, enforceable timeout and
        # future.cancel(True) can interrupt the Java reasoning thread.
        n_max = n_max_justifications  # capture for closure

        @jpype.JImplements("java.util.concurrent.Callable")
        class _JustificationCallable:
            @jpype.JOverride
            def call(self_):
                if n_max is not None and n_max > 0:
                    return j_gen.getExplanations(j_axiom, n_max)
                else:
                    return j_gen.getExplanations(j_axiom)

        future = self._reasoning_executor.submit(_JustificationCallable())
        timed_out = False
        try:
            j_explanations = future.get(timeout, TimeUnit.SECONDS)
        except jpype.JException as e:
            if "TimeoutException" in type(e).__name__:
                future.cancel(True)  # Interrupt the Java reasoning thread
                timed_out = True
                logger.warning(
                    "Laconic justification generation timed out after %d seconds. "
                    "Returning %d partial justification(s) found before timeout.",
                    timeout, len(monitor._found)
                )
                j_explanations = monitor._found
            elif "ExecutionException" in type(e).__name__:
                if monitor._found:
                    logger.warning(
                        "Laconic justification generation was interrupted. "
                        "Returning %d partial justification(s) found so far.",
                        len(monitor._found)
                    )
                    j_explanations = monitor._found
                else:
                    cause = e.getCause()
                    raise ValueError(
                        f"Laconic justification failed most likely because the axiom type "
                        f"{type(axiom_to_explain)} is not supported for justification "
                        f"generation.\n{cause}"
                    ) from None
            else:
                raise

        justifications = []
        for j_expl in j_explanations:
            py_axioms = {self.mapper.map_(ax) for ax in j_expl.getAxioms()}
            justifications.append(py_axioms)

        # If the normal result set was empty but the monitor collected partial
        # results (e.g. timeout fired between getExplanations completing and
        # result mapping), fall back to the monitor's collection.
        if not justifications and monitor._found and not timed_out:
            for j_expl in monitor._found:
                py_axioms = {self.mapper.map_(ax) for ax in j_expl.getAxioms()}
                justifications.append(py_axioms)

        # Save to justifications.owl if requested
        if save:
            from owlapy.iri import IRI
            from owlapy.owl_ontology import SyncOntology

            # Create a new in-memory ontology to store justifications
            just_iri = IRI.create("http://example.org/laconic_axiom_justifications")
            just_ontology = SyncOntology(path=just_iri, load=False)

            for axiom_set in justifications:
                for axiom in axiom_set:
                    just_ontology.add_axiom(axiom)

            # Save to file
            save_path = "laconic_axiom_justifications.owl"
            just_ontology.save(save_path)
            logger.info(f"Laconic axiom justifications saved to {os.path.abspath(save_path)}")
        return justifications

    def create_inconsistency_justifications(self,
                                            n_max_justifications: Optional[int] = 10,
                                            timeout: int = 10_000,
                                            save: bool = False) -> List[Set[OWLAxiom]]:
        """Generate multiple justifications for why the ontology is inconsistent.
        The implementation uses `owlexplanation` under the hood (which also depends on `owlapi` and `telemetry-2.0.0`), by Matthew Horridge.

        Args:
            n_max_justifications (Optional[int], optional): The maximum number of inconsistency justifications to generate. If None or a non-positive integer is provided, all justifications will be generated. Defaults to 10.
            timeout (int, optional): The maximum time (in milliseconds) to wait for each justification. Defaults to 10_000.
            save (bool, optional): Whether to save the generated justifications to a file. Defaults to False.

        Raises:
            ValueError: If the ontology is consistent and no inconsistency justifications can be created.
            NotImplementedError: If the specified reasoner is not supported for inconsistency justification.

        Returns:
            List[Set[OWLAxiom]]: A list of sets of OWLAxioms, where each set represents an inconsistency justification.
        """
        # Version based on owlexplainer
        if self.has_consistent_ontology():
            raise ValueError("The ontology is consistent. No inconsistency justifications to create.")

        from org.semanticweb.owl.explanation.impl.blackbox.checker import InconsistentOntologyExplanationGeneratorFactory

        # Get the reasoner factory
        if self.reasoner_name == "Pellet":
            from openllet.owlapi import PelletReasonerFactory
            j_reasoner_factory = PelletReasonerFactory.getInstance()
        elif self.reasoner_name == "HermiT":
            from org.semanticweb.HermiT import ReasonerFactory
            j_reasoner_factory = ReasonerFactory()
        elif self.reasoner_name == "ELK":
            from org.semanticweb.elk.owlapi import ElkReasonerFactory
            j_reasoner_factory = ElkReasonerFactory()
        elif self.reasoner_name == "JFact":
            from uk.ac.manchester.cs.jfact import JFactFactory
            j_reasoner_factory = JFactFactory()
        elif self.reasoner_name == "Openllet":
            from openllet.owlapi import PelletReasonerFactory
            j_reasoner_factory = PelletReasonerFactory.getInstance()
        elif self.reasoner_name == "Structural":
            from org.semanticweb.owlapi.reasoner.structural import StructuralReasonerFactory
            j_reasoner_factory = StructuralReasonerFactory()
        else:
            raise NotImplementedError(
                f"Reasoner '{self.reasoner_name}' is not supported for inconsistency justification.")

        j_exp_generator_factory = InconsistentOntologyExplanationGeneratorFactory(j_reasoner_factory, timeout)
        j_ontology = self._owlapi_ontology
        j_exp_generator = j_exp_generator_factory.createExplanationGenerator(j_ontology)

        # Ask for explanations for owl:Thing being unsatisfiable, which is the case if the ontology is inconsistent
        j_owl_manager = self._owlapi_manager
        j_entailment = j_owl_manager.getOWLDataFactory().getOWLSubClassOfAxiom(
            j_owl_manager.getOWLDataFactory().getOWLThing(),
            j_owl_manager.getOWLDataFactory().getOWLNothing()
        )

        # Get the explanations
        j_explanations = j_exp_generator.getExplanations(j_entailment, n_max_justifications)
        justifications = []
        for j_expl in j_explanations:
            py_axioms = {self.mapper.map_(ax) for ax in j_expl.getAxioms()}
            justifications.append(py_axioms)
        # Save to justifications.owl if requested
        if save:
            from owlapy.iri import IRI
            from owlapy.owl_ontology import SyncOntology

            # Create a new in-memory ontology to store justifications
            just_iri = IRI.create("http://example.org/inconsistency_justifications")
            just_ontology = SyncOntology(path=just_iri, load=False)

            for axiom_set in justifications:
                for axiom in axiom_set:
                    just_ontology.add_axiom(axiom)

            # Save to file
            save_path = "inconsistency_justifications.owl"
            just_ontology.save(save_path)
            logger.info(f"Inconsistency justifications saved to {os.path.abspath(save_path)}")
        return justifications

    def get_contrastive_explanation(
            self,
            class_expression: "OWLClassExpression",
            fact: "OWLNamedIndividual",
            foil: "OWLNamedIndividual",
            conflict_minimal: bool = True,
    ) -> Dict[str, object]:

        def _iri_str(ind):
            return ind.str

        ManchesterRenderer = JClass(
            "org.semanticweb.owlapi.manchestersyntax.renderer.ManchesterOWLSyntaxOWLObjectRendererImpl"
        )
        renderer = ManchesterRenderer()
        j_cls_main = self.ontology.mapper.map_(class_expression)
        class_expr_manchester = str(renderer.render(j_cls_main))

        ontology_path = self.ontology.path.str if hasattr(self.ontology.path, "str") else str(self.ontology.path)
        contr_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "contr_jar")

        payload = {
            "ontology_path": ontology_path,
            "class_expression_manchester": class_expr_manchester,
            "fact_iri": _iri_str(fact),
            "foil_iri": _iri_str(foil),
            "reasoner_name": self.reasoner_name,
            "conflict_minimal": bool(conflict_minimal),
            "contr_dir": contr_dir,
        }

        worker_code = r'''
import json
import os
import sys
import jpype
import jpype.imports
from jpype import JClass

def _to_str_set(jset):
    return {str(ax) for ax in jset} if jset is not None else set()

payload = json.load(sys.stdin)

jar_name = next(f for f in os.listdir(payload["contr_dir"]) if f.endswith(".jar"))
jar_file = os.path.join(payload["contr_dir"], jar_name)

jpype.startJVM(classpath=[jar_file])

from java.io import File
from org.semanticweb.owlapi.apibinding import OWLManager
from org.semanticweb.owlapi.model import IRI as JIRI
from org.semanticweb.owlapi.expression import ShortFormEntityChecker
from org.semanticweb.owlapi.util import BidirectionalShortFormProviderAdapter, SimpleShortFormProvider

CEProblem = JClass("anonymized.contrastive.ContrastiveExplanationProblem")
CEGenerator = JClass("anonymized.contrastive.ContrastiveExplanationGenerator")
ExplanationConfig = JClass("anonymized.contrastive.config.ExplanationConfig")
RC = JClass("anonymized.contrastive.config.ReasonerChoice")

manager = OWLManager.createOWLOntologyManager()
ontology = manager.loadOntologyFromOntologyDocument(File(payload["ontology_path"]))
data_factory = manager.getOWLDataFactory()

parser = OWLManager.createManchesterParser()
parser.setDefaultOntology(ontology)
parser.setStringToParse(payload["class_expression_manchester"])

short_form_provider = SimpleShortFormProvider()
bidi = BidirectionalShortFormProviderAdapter(
    manager,
    jpype.java.util.Collections.singleton(ontology),
    short_form_provider
)
parser.setOWLEntityChecker(ShortFormEntityChecker(bidi))
j_cls = parser.parseClassExpression()

j_fact = data_factory.getOWLNamedIndividual(JIRI.create(payload["fact_iri"]))
j_foil = data_factory.getOWLNamedIndividual(JIRI.create(payload["foil_iri"]))

j_choice = getattr(RC, payload["reasoner_name"], RC.HermiT)
j_config = ExplanationConfig(j_choice, payload["conflict_minimal"])
generator = CEGenerator(manager, j_config)

problem = CEProblem(ontology, j_cls, j_fact, j_foil)
j_res = generator.computeExplanation(problem)

if j_res is None:
    result = {
        "common": [],
        "different": [],
        "conflict": [],
        "foil_mapping": {},
    }
else:
    py_common = sorted(_to_str_set(j_res.getCommon()))
    py_diff = sorted(_to_str_set(j_res.getDifferent()))
    py_conflict = sorted(_to_str_set(j_res.getConflict()))

    py_mapping = {}
    j_map = j_res.getFoilMapping()
    if j_map is not None:
        for e in j_map.entrySet():
            py_mapping[str(e.getKey())] = str(e.getValue())

    result = {
        "common": py_common,
        "different": py_diff,
        "conflict": py_conflict,
        "foil_mapping": py_mapping,
    }

print(json.dumps(result))
'''

        proc = subprocess.run(
            [sys.executable, "-c", worker_code],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
        )

        if proc.returncode != 0:
            raise RuntimeError(
                "Contrastive explanation subprocess failed.\n"
                f"Return code: {proc.returncode}\n"
                f"STDOUT: {proc.stdout}\n"
                f"STDERR: {proc.stderr}"
            )

        stdout_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if not stdout_lines:
            raise RuntimeError(
                "Contrastive explanation subprocess produced no output.\n"
                f"STDERR: {proc.stderr}"
            )

        result = json.loads(stdout_lines[-1])

        return {
            "common": set(result.get("common", [])),
            "different": set(result.get("different", [])),
            "conflict": set(result.get("conflict", [])),
            "foil_mapping": dict(result.get("foil_mapping", {})),
        }

    def get_root_ontology(self) -> AbstractOWLOntology:
        return self.ontology


def initialize_reasoner(reasoner: str, owlapi_ontology):
    # () Create a reasoner using the ontology
    if reasoner == "HermiT":
        # noinspection PyUnresolvedReferences
        from org.semanticweb.HermiT import ReasonerFactory
        owlapi_reasoner = ReasonerFactory().createReasoner(owlapi_ontology)
        assert owlapi_reasoner.getReasonerName() == "HermiT"
    elif reasoner == "ELK":
        from org.semanticweb.elk.owlapi import ElkReasonerFactory
        owlapi_reasoner = ElkReasonerFactory().createReasoner(owlapi_ontology)
    elif reasoner == "JFact":
        # noinspection PyUnresolvedReferences
        from uk.ac.manchester.cs.jfact import JFactFactory
        owlapi_reasoner = JFactFactory().createReasoner(owlapi_ontology)
    elif reasoner == "Pellet":
        # noinspection PyUnresolvedReferences
        from openllet.owlapi import PelletReasonerFactory
        owlapi_reasoner = PelletReasonerFactory().createReasoner(owlapi_ontology)
    elif reasoner == "Openllet":
        # noinspection PyUnresolvedReferences
        from openllet.owlapi import OpenlletReasonerFactory
        owlapi_reasoner = OpenlletReasonerFactory().getInstance().createReasoner(owlapi_ontology)
    elif reasoner == "Structural":
        # noinspection PyUnresolvedReferences
        from org.semanticweb.owlapi.reasoner.structural import StructuralReasonerFactory
        owlapi_reasoner = StructuralReasonerFactory().createReasoner(owlapi_ontology)
    else:
        raise NotImplementedError("Not implemented")
    return owlapi_reasoner


def import_and_include_axioms_generators():
    # noinspection PyUnresolvedReferences
    from org.semanticweb.owlapi.util import (
        InferredClassAssertionAxiomGenerator,
        InferredDataPropertyCharacteristicAxiomGenerator,
        InferredDisjointClassesAxiomGenerator,
        InferredEquivalentClassAxiomGenerator,
        InferredEquivalentDataPropertiesAxiomGenerator,
        InferredEquivalentObjectPropertyAxiomGenerator,
        InferredInverseObjectPropertiesAxiomGenerator,
        InferredObjectPropertyCharacteristicAxiomGenerator,
        InferredPropertyAssertionGenerator,
        InferredSubClassAxiomGenerator,
        InferredSubDataPropertyAxiomGenerator,
        InferredSubObjectPropertyAxiomGenerator,
    )

    return {"InferredClassAssertionAxiomGenerator": InferredClassAssertionAxiomGenerator(),
            "InferredSubClassAxiomGenerator": InferredSubClassAxiomGenerator(),
            "InferredDisjointClassesAxiomGenerator": InferredDisjointClassesAxiomGenerator(),
            "InferredEquivalentClassAxiomGenerator": InferredEquivalentClassAxiomGenerator(),
            "InferredInverseObjectPropertiesAxiomGenerator": InferredInverseObjectPropertiesAxiomGenerator(),
            "InferredEquivalentDataPropertiesAxiomGenerator": InferredEquivalentDataPropertiesAxiomGenerator(),
            "InferredEquivalentObjectPropertyAxiomGenerator": InferredEquivalentObjectPropertyAxiomGenerator(),
            "InferredSubDataPropertyAxiomGenerator": InferredSubDataPropertyAxiomGenerator(),
            "InferredSubObjectPropertyAxiomGenerator": InferredSubObjectPropertyAxiomGenerator(),
            "InferredDataPropertyCharacteristicAxiomGenerator": InferredDataPropertyCharacteristicAxiomGenerator(),
            "InferredObjectPropertyCharacteristicAxiomGenerator": InferredObjectPropertyCharacteristicAxiomGenerator(),
            "InferredPropertyAssertionGenerator": InferredPropertyAssertionGenerator()}


class EBR(AbstractOWLReasoner): # pragma: no cover
    """The Embedding-Based Reasoner uses neural embeddings to retrieve concept instances from knowledge bases. """

    STR_IRI_SUBCLASSOF = "http://www.w3.org/2000/01/rdf-schema#subClassOf"
    STR_IRI_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    STR_IRI_OWL_CLASS = "http://www.w3.org/2002/07/owl#Class"
    STR_IRI_OBJECT_PROPERTY = "http://www.w3.org/2002/07/owl#ObjectProperty"
    STR_IRI_RANGE = "http://www.w3.org/2000/01/rdf-schema#range"
    STR_IRI_DOMAIN = "http://www.w3.org/2000/01/rdf-schema#domain"
    STR_IRI_DOUBLE = "http://www.w3.org/2001/XMLSchema#double"
    STR_IRI_BOOLEAN = "http://www.w3.org/2001/XMLSchema#boolean"
    STR_IRI_DATA_PROPERTY = "http://www.w3.org/2002/07/owl#DatatypeProperty"
    STR_IRI_SUBPROPERTY = "http://www.w3.org/2000/01/rdf-schema#subPropertyOf"

    def __init__(self, ontology: NeuralOntology):
        super().__init__(ontology)
        self.gamma = ontology.gamma
        self.ontology = ontology
        self.model = ontology.model

    def __str__(self):
        return f"Embedding-Based Reasoner using: {self.model.model} with gamma: {self.gamma}"

    @cached_property
    def inferred_object_properties(self) -> set:
        return set(self.object_properties_in_signature())

    @cached_property
    def inferred_owl_classes(self) -> set:
        return set(self.classes_in_signature())

    def predict(self, h: List[str] = None, r: List[str] = None, t: List[str] = None) -> List[Tuple[str, float]]:
        return self.ontology.predict(h=h, r=r, t=t)

    def predict_individuals_of_owl_class(self, owl_class: OWLClass) -> List[OWLNamedIndividual]:
        top_entities = set()
        # Find all subconcepts
        owl_classes = [owl_class] + self.sub_classes(owl_class)
        top_entity: str
        for top_entity, score in self.predict(h=None,
                                              r=self.STR_IRI_TYPE,
                                              t=[c.iri.str for c in owl_classes]):
            top_entities.add(top_entity)
        return [OWLNamedIndividual(i) for i in top_entities]

    def abox(self, str_iri: str) -> Generator[
        Tuple[
            Tuple[OWLNamedIndividual, OWLProperty, OWLClass],
            Tuple[OWLObjectProperty, OWLObjectProperty, OWLNamedIndividual],
            Tuple[OWLObjectProperty, OWLDataProperty, OWLLiteral]], None, None]:
        # Initialize an owl named individual object.
        subject_ = OWLNamedIndividual(str_iri)
        # Return a triple indicating the type.
        for cl in self.types(subject_):
            yield subject_, OWLProperty(self.STR_IRI_TYPE), cl

        # Return a triple based on an object property.
        for op in self.object_properties_in_signature():
            for o in self.object_property_values(subject_, op):
                yield subject_, op, o
        # TODO: Data properties

    def classes_in_signature(self) -> List[OWLClass]:
        return self.ontology.classes_in_signature()

    def individuals_in_signature(self) -> List[OWLNamedIndividual]:
        return self.ontology.individuals_in_signature()

    def data_properties_in_signature(self) -> List[OWLDataProperty]:
        return self.ontology.data_properties_in_signature()

    def object_properties_in_signature(self) -> List[OWLObjectProperty]:
        return self.ontology.object_properties_in_signature()

    def direct_subconcepts(self, named_concept: OWLClass) -> List[OWLClass]:
        if self.STR_IRI_SUBCLASSOF not in self.model.relation_to_idx:
            return []
        return [OWLClass(top_entity) for top_entity, score in self.predict(h=None,
                                                                           r=self.STR_IRI_SUBCLASSOF,
                                                                           t=named_concept.str)]

    def sub_classes(self, named_concept: OWLClass, visited=None) -> List[OWLClass]:
        if visited is None:
            visited = set()
        all_subconcepts = []
        for subconcept in self.direct_subconcepts(named_concept):
            if subconcept not in self.classes_in_signature() or subconcept in visited:
                continue
            visited.add(subconcept)
            all_subconcepts.append(subconcept)
            all_subconcepts.extend(self.sub_classes(subconcept, visited))
        return all_subconcepts

    def most_general_classes(self) -> List[OWLClass]:  # pragma: no cover
        """At least it has single subclass and there is no superclass"""
        owl_concepts_not_having_parents = set()
        for c in self.classes_in_signature():
            direct_parents = set()
            for x in self.get_direct_parents(c):
                # Ignore c if (c subclass x) \in KG.
                direct_parents.add(x)
                break
            if len(direct_parents) == 0:
                for sub_c in self.sub_classes(named_concept=c):
                    owl_concepts_not_having_parents.add(sub_c)
                    break
        return [i for i in owl_concepts_not_having_parents]

    def least_general_named_concepts(self) -> Generator[OWLClass, None, None]:  # pragma: no cover
        """At least it has single superclass and there is no subclass"""
        for _class in self.classes_in_signature():
            for concept in self.sub_classes(
                    named_concept=_class
            ):
                break
            else:
                # checks if superclasses is not empty -> there is at least one superclass
                if list(
                        self.get_direct_parents(_class)
                ):
                    yield _class

    def get_direct_parents(self, named_concept: OWLClass) -> List[OWLClass]:  # pragma: no cover
        return [OWLClass(entity) for entity, score in self.predict(h=named_concept.str, r=self.STR_IRI_SUBCLASSOF,
                                                                   t=None)]

    def super_classes(self, ce: OWLClassExpression, direct: bool = False) -> Iterable[OWLClassExpression]:
        if not isinstance(ce, OWLClass):
            raise NotImplementedError("Only named classes are supported in the embedding-based reasoner")

        if direct:
            return self.get_direct_parents(ce)
        else:
            visited = set()
            all_superclasses = []

            def collect_superclasses(concept):
                for parent in self.get_direct_parents(concept):
                    if parent not in visited:
                        visited.add(parent)
                        all_superclasses.append(parent)
                        collect_superclasses(parent)

            collect_superclasses(ce)
            return all_superclasses

    def types(self, individual: OWLNamedIndividual) -> List[OWLClass]:
        return [OWLClass(top_entity) for top_entity, score in
                self.predict(h=individual.str, r=self.STR_IRI_TYPE, t=None)]

    def boolean_data_properties(self) -> Generator[OWLDataProperty, None, None]:  # pragma: no cover
        return [OWLDataProperty(top_entity) for top_entity, score in self.predict(h=None, r=self.STR_IRI_RANGE,
                                                                                  t=self.STR_IRI_BOOLEAN)]

    def double_data_properties(self) -> List[OWLDataProperty]:  # pragma: no cover
        return [OWLDataProperty(top_entity) for top_entity, score in self.predict(
            h=None,
            r=self.STR_IRI_RANGE,
            t=self.STR_IRI_DOUBLE)]

    def individuals(self, expression: OWLClassExpression = None, named_individuals: bool = False) -> Generator[
        OWLNamedIndividual, None, None]:
        if expression is None or expression.is_owl_thing():
            yield from self.individuals_in_signature()
        else:
            yield from self.instances(expression)

    def instances(self, expression: OWLClassExpression, direct: bool = False, timeout: int = 1000) -> Generator[
        OWLNamedIndividual, None, None]:
        if isinstance(expression, OWLClass):
            """ Given an OWLClass A, retrieve its instances Retrieval(A)={ x | phi(x, type, A) ≥ γ } """
            yield from self.predict_individuals_of_owl_class(expression)
        elif isinstance(expression, OWLObjectComplementOf):
            """ Handling complement of class expressions:
            Given an OWLObjectComplementOf ¬A, hence (A is an OWLClass),
            retrieve its instances => Retrieval(¬A)= All Instance Set-DIFF { x | phi(x, type, A) ≥ γ } """
            excluded_individuals: Set[OWLNamedIndividual]
            excluded_individuals = set(self.instances(expression.get_operand()))
            all_individuals = {i for i in self.individuals_in_signature()}
            yield from all_individuals - excluded_individuals
        elif isinstance(expression, OWLObjectIntersectionOf):
            """ Handling intersection of class expressions:
            Given an OWLObjectIntersectionOf (C ⊓ D),
            retrieve its instances by intersecting the instance of each operands.
            {x | phi(x, type, C) ≥ γ} ∩ {x | phi(x, type, D) ≥ γ}
            """
            # Get the class expressions
            #
            result = None
            for op in expression.operands():
                retrieval_of_op = {_ for _ in self.instances(expression=op)}
                if result is None:
                    result = retrieval_of_op
                else:
                    result = result.intersection(retrieval_of_op)
            yield from result
        elif isinstance(expression, OWLObjectAllValuesFrom):
            r"""
            Given an OWLObjectAllValuesFrom ∀ r.C, retrieve its instances =>
            Retrieval(¬∃ r.¬C) =
            Entities \setminus {x | ∃ y: \phi(y, type, C) < \gamma AND \phi(x,r,y)  ≥ \gamma }
            """
            object_property = expression.get_property()
            filler_expression = expression.get_filler()
            yield from self.instances(OWLObjectComplementOf(
                OWLObjectSomeValuesFrom(object_property, OWLObjectComplementOf(filler_expression))))

        elif isinstance(expression, OWLObjectMinCardinality) or isinstance(expression, OWLObjectSomeValuesFrom):
            r"""
            Given an OWLObjectSomeValuesFrom ∃ r.C, retrieve its instances =>
            Retrieval(∃ r.C) =
            {x | ∃ y : phi(y, type, C) ≥ \gamma AND phi(x, r, y) ≥ \gamma }
            """
            object_property = expression.get_property()
            filler_expression = expression.get_filler()
            cardinality = 1
            if isinstance(expression, OWLObjectMinCardinality):
                cardinality = expression.get_cardinality()

            object_individuals = self.instances(filler_expression)
            result = Counter()
            subjects = self.get_individuals_with_object_property(
                objs=object_individuals,
                object_property=object_property)
            # Update the counter for all subjects found
            result.update(subjects)
            # Yield only those individuals who meet the cardinality requirement
            for individual, count in result.items():
                if count >= cardinality:
                    yield individual
        elif isinstance(expression, OWLObjectMaxCardinality):
            object_property = expression.get_property()
            filler_expression = expression.get_filler()
            cardinality = expression.get_cardinality()

            # Get all individuals that are instances of the filler expression.
            object_individuals = list(self.instances(filler_expression))

            # Initialize counts for every subject in the signature.
            counts = {ind.str: (ind, 0) for ind in self.individuals_in_signature()}

            # Retrieve all subjects related to any of the object individuals at once.
            subject_individuals = self.get_individuals_with_object_property(
                objs=object_individuals,
                object_property=object_property
            )

            # Increment counts for each related subject.
            for subj in subject_individuals:
                if subj.str in counts:
                    owl_obj, cnt = counts[subj.str]
                    counts[subj.str] = (owl_obj, cnt + 1)

            # Yield only those subjects whose count does not exceed the max cardinality.
            yield from {
                ind for _, (ind, cnt) in counts.items()
                if cnt <= cardinality
            }


        elif isinstance(expression, OWLObjectUnionOf):
            result = None
            for op in expression.operands():
                retrieval_of_op = {_ for _ in self.instances(expression=op)}
                if result is None:
                    result = retrieval_of_op
                else:
                    result = result.union(retrieval_of_op)
            yield from result

        elif isinstance(expression, OWLObjectOneOf):
            yield from expression.individuals()
        else:
            raise NotImplementedError(f"Instances for {type(expression)} are not implemented yet")

    def object_property_values(
            self, subject: OWLNamedIndividual, object_property: OWLObjectProperty = None) -> List[OWLNamedIndividual]:
        assert isinstance(object_property, OWLObjectProperty) or isinstance(object_property, OWLObjectInverseOf)
        if is_inverse := isinstance(object_property, OWLObjectInverseOf):
            object_property = object_property.get_inverse()
        return [OWLNamedIndividual(top_entity) for top_entity, score in self.predict(
            h=None if is_inverse else subject.str,
            r=object_property.iri.str,
            t=subject.str if is_inverse else None)]

    def get_individuals_with_object_property(
            self,
            object_property: OWLObjectProperty, objs: List[OWLClass]) \
            -> Generator[OWLNamedIndividual, None, None]:
        is_inverse = isinstance(object_property, OWLObjectInverseOf)

        if is_inverse:
            object_property = object_property.get_inverse()
        return_subjects = list()
        for entity, score in self.predict(
                h=[obj.str for obj in objs] if is_inverse else None,
                r=object_property.str,
                t=None if is_inverse else [obj.str for obj in objs]):
            try:
                return_subjects.append(OWLNamedIndividual(entity))
            except Exception as e:  # pragma: no cover
                # Log the invalid IRI
                logger.warning(f"Invalid IRI detected: {entity}, error: {e}")
                continue

        return return_subjects

    def data_property_domains(self, pe: OWLDataProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        """Gets the class expressions that are the direct or indirect domains of this property with respect to the imports closure of the root ontology.

        Args:
            pe: The property expression whose domains are to be retrieved.
            direct: Specifies if the direct domains should be retrieved (True), or if all domains should be retrieved (False).

        Returns:
            The class expressions that are the domains of the specified property.
        """
        # Get all classes that are domains of this property
        domain_classes = [OWLClass(top_entity) for top_entity, score in self.predict(
            h=pe.str,
            r=self.STR_IRI_DOMAIN,
            t=None
        )]

        if direct:
            # If only direct domains are requested, return them as is
            yield from domain_classes
        else:
            # If all domains are requested, also include all superclasses of each domain
            all_domains = set(domain_classes)
            for cls in domain_classes:
                all_domains.update(self.super_classes(cls))
            yield from all_domains

            # If no domain is found, yield OWLThing as the default domain
            if not all_domains:
                yield OWLThing

    def object_property_domains(self, pe: OWLObjectProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        # Check if the property is inverse
        is_inverse = isinstance(pe, OWLObjectInverseOf)
        if is_inverse:
            # For inverse properties, the domains are the ranges of the original property
            original_property = pe.get_inverse()
            yield from self.object_property_ranges(original_property, direct)
        else:
            # Get all classes that are domains of this property
            domain_classes = [OWLClass(top_entity) for top_entity, score in self.predict(
                h=pe.str,
                r=self.STR_IRI_DOMAIN,
                t=None
            )]

            if direct:
                # If only direct domains are requested, return them as is
                yield from domain_classes
            else:
                # If all domains are requested, also include all superclasses of each domain
                all_domains = set(domain_classes)
                for cls in domain_classes:
                    all_domains.update(self.super_classes(cls))
                yield from all_domains

                # If no domain is found, yield OWLThing as the default domain
                if not all_domains:
                    yield OWLThing

    def object_property_ranges(self, pe: OWLObjectProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        # Check if the property is inverse
        is_inverse = isinstance(pe, OWLObjectInverseOf)
        if is_inverse:
            pe = pe.get_inverse()
            # For inverse properties, the ranges are the domains of the original property
            if direct:
                yield from [OWLClass(top_entity) for top_entity, score in self.predict(
                    h=pe.str,
                    r=self.STR_IRI_DOMAIN,
                    t=None
                )]
            else:
                # Get all domains and their superclasses
                domain_classes = [OWLClass(top_entity) for top_entity, score in self.predict(
                    h=pe.str,
                    r=self.STR_IRI_DOMAIN,
                    t=None
                )]
                all_domains = set(domain_classes)
                for cls in domain_classes:
                    all_domains.update(self.super_classes(cls))
                yield from all_domains

                # If no range is found, yield OWLThing as the default range
                if not all_domains:
                    yield OWLThing
        else:
            # For regular properties, get ranges directly
            range_classes = [OWLClass(top_entity) for top_entity, score in self.predict(
                h=pe.str,
                r=self.STR_IRI_RANGE,
                t=None
            )]

            if direct:
                # If only direct ranges are requested, return them as is
                yield from range_classes
            else:
                # If all ranges are requested, also include all superclasses of each range
                all_ranges = set(range_classes)
                for cls in range_classes:
                    all_ranges.update(self.super_classes(cls))
                yield from all_ranges

                # If no range is found, yield OWLThing as the default range
                if not all_ranges:
                    yield OWLThing

    def equivalent_classes(self, ce: OWLClassExpression) -> Iterable[OWLClassExpression]:
        raise NotImplementedError("Equivalent classes are not implemented for the embedding-based reasoner")

    def disjoint_classes(self, ce: OWLClassExpression) -> Iterable[OWLClassExpression]:
        raise NotImplementedError("Disjoint classes are not implemented for the embedding-based reasoner")

    def different_individuals(self, ind: OWLNamedIndividual) -> Iterable[OWLNamedIndividual]:
        raise NotImplementedError("Different individuals are not implemented for the embedding-based reasoner")

    def same_individuals(self, ind: OWLNamedIndividual) -> Iterable[OWLNamedIndividual]:
        raise NotImplementedError("Same individuals are not implemented for the embedding-based reasoner")

    def equivalent_object_properties(self, op: OWLObjectPropertyExpression) -> Iterable[OWLObjectPropertyExpression]:
        raise NotImplementedError("Equivalent object properties are not implemented for the embedding-based reasoner")

    def equivalent_data_properties(self, dp: OWLDataProperty) -> Iterable[OWLDataProperty]:
        raise NotImplementedError("Equivalent data properties are not implemented for the embedding-based reasoner")

    def data_property_values(self, e: OWLEntity, pe: OWLDataProperty) -> Iterable['OWLLiteral']:
        raise NotImplementedError("Data property values are not implemented for the embedding-based reasoner")

    def disjoint_object_properties(self, op: OWLObjectPropertyExpression) -> Iterable[OWLObjectPropertyExpression]:
        raise NotImplementedError("Disjoint object properties are not implemented for the embedding-based reasoner")

    def disjoint_data_properties(self, dp: OWLDataProperty) -> Iterable[OWLDataProperty]:
        raise NotImplementedError("Disjoint data properties are not implemented for the embedding-based reasoner")

    def sub_data_properties(self, dp: OWLDataProperty, direct: bool = False) -> Iterable[OWLDataProperty]:
        # Get direct sub properties
        sub_properties = [OWLDataProperty(top_entity) for top_entity, score in self.predict(
            h=None,
            r=self.STR_IRI_SUBPROPERTY,
            t=dp.str
        )]

        if direct:
            # If only direct sub properties are requested, return them as is
            yield from sub_properties
        else:
            # If all sub properties are requested, also include all sub properties of each sub property
            visited = set()
            all_sub_properties = []

            def collect_sub_properties(property_):
                for sub_prop in [OWLDataProperty(top_entity) for top_entity, score in self.predict(
                        h=None,
                        r=self.STR_IRI_SUBPROPERTY,
                        t=property_.str
                )]:
                    if sub_prop not in visited:
                        visited.add(sub_prop)
                        all_sub_properties.append(sub_prop)
                        collect_sub_properties(sub_prop)

            for prop in sub_properties:
                visited.add(prop)
                all_sub_properties.append(prop)
                collect_sub_properties(prop)

            yield from all_sub_properties

    def super_data_properties(self, dp: OWLDataProperty, direct: bool = False) -> Iterable[OWLDataProperty]:
        # Get direct super properties
        super_properties = [OWLDataProperty(top_entity) for top_entity, score in self.predict(
            h=dp.str,
            r=self.STR_IRI_SUBPROPERTY,
            t=None
        )]

        if direct:
            # If only direct super properties are requested, return them as is
            yield from super_properties
        else:
            # If all super properties are requested, also include all super properties of each super property
            visited = set()
            all_super_properties = []

            def collect_super_properties(property_):
                for super_prop in [OWLDataProperty(top_entity) for top_entity, score in self.predict(
                        h=property_.str,
                        r=self.STR_IRI_SUBPROPERTY,
                        t=None
                )]:
                    if super_prop not in visited:
                        visited.add(super_prop)
                        all_super_properties.append(super_prop)
                        collect_super_properties(super_prop)

            for prop in super_properties:
                visited.add(prop)
                all_super_properties.append(prop)
                collect_super_properties(prop)

            yield from all_super_properties

    def sub_object_properties(self, op: OWLObjectPropertyExpression, direct: bool = False) -> Iterable[
        OWLObjectPropertyExpression]:
        # Check if the property is inverse
        is_inverse = isinstance(op, OWLObjectInverseOf)
        if is_inverse:
            # For inverse properties, the sub properties are the inverse of the super properties of the original property
            original_property = op.get_inverse()
            for super_prop in self.super_object_properties(original_property, direct):
                yield OWLObjectInverseOf(super_prop)
        else:
            # Get direct sub properties
            sub_properties = [OWLObjectProperty(top_entity) for top_entity, score in self.predict(
                h=None,
                r=self.STR_IRI_SUBPROPERTY,
                t=op.str
            )]

            if direct:
                # If only direct sub properties are requested, return them as is
                yield from sub_properties
            else:
                # If all sub properties are requested, also include all sub properties of each sub property
                visited = set()
                all_sub_properties = []

                def collect_sub_properties(property_):
                    for sub_prop in [OWLObjectProperty(top_entity) for top_entity, score in self.predict(
                            h=None,
                            r=self.STR_IRI_SUBPROPERTY,
                            t=property_.str
                    )]:
                        if sub_prop not in visited:
                            visited.add(sub_prop)
                            all_sub_properties.append(sub_prop)
                            collect_sub_properties(sub_prop)

                for prop in sub_properties:
                    visited.add(prop)
                    all_sub_properties.append(prop)
                    collect_sub_properties(prop)

                yield from all_sub_properties

    def super_object_properties(self, op: OWLObjectPropertyExpression, direct: bool = False) -> Iterable[
        OWLObjectPropertyExpression]:
        # Check if the property is inverse
        is_inverse = isinstance(op, OWLObjectInverseOf)
        if is_inverse:
            # For inverse properties, the super properties are the inverse of the sub properties of the original property
            original_property = op.get_inverse()
            for sub_prop in self.sub_object_properties(original_property, direct):
                yield OWLObjectInverseOf(sub_prop)
        else:
            # Get direct super properties
            super_properties = [OWLObjectProperty(top_entity) for top_entity, score in self.predict(
                h=op.str,
                r=self.STR_IRI_SUBPROPERTY,
                t=None
            )]

            if direct:
                # If only direct super properties are requested, return them as is
                yield from super_properties
            else:
                # If all super properties are requested, also include all super properties of each super property
                visited = set()
                all_super_properties = []

                def collect_super_properties(property_):
                    for super_prop in [OWLObjectProperty(top_entity) for top_entity, score in self.predict(
                            h=property_.str,
                            r=self.STR_IRI_SUBPROPERTY,
                            t=None
                    )]:
                        if super_prop not in visited:
                            visited.add(super_prop)
                            all_super_properties.append(super_prop)
                            collect_super_properties(super_prop)

                for prop in super_properties:
                    visited.add(prop)
                    all_super_properties.append(prop)
                    collect_super_properties(prop)

                yield from all_super_properties

    def get_root_ontology(self) -> NeuralOntology:
        return self.ontology
