"""RDFLib-based OWL Reasoner - Pure Python implementation."""
import logging
import os
import warnings
from typing import Dict, FrozenSet, Iterable, Literal, Optional, Set, Union

from rdflib import OWL, RDF, RDFS, Graph, URIRef
from rdflib import Literal as RDFLiteral

from owlapy._rdflib_instance_index import InstanceIndex
from owlapy.abstracts.abstract_owl_ontology import AbstractOWLOntology
from owlapy.abstracts.abstract_owl_reasoner import AbstractOWLReasoner
from owlapy.class_expression import (
    OWLClass,
    OWLClassExpression,
    OWLDataCardinalityRestriction,
    OWLDataExactCardinality,
    OWLDataMaxCardinality,
    OWLDataMinCardinality,
    OWLObjectCardinalityRestriction,
    OWLObjectExactCardinality,
    OWLObjectMaxCardinality,
    OWLObjectMinCardinality,
    OWLThing,
)
from owlapy.converter import owl_expression_to_sparql
from owlapy.iri import IRI
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_literal import OWLLiteral, StringOWLDatatype
from owlapy.owl_ontology import Ontology, RDFLibOntology, SyncOntology
from owlapy.owl_property import OWLDataProperty, OWLObjectInverseOf, OWLObjectProperty, OWLObjectPropertyExpression

logger = logging.getLogger(__name__)

InstancesEngine = Literal["index", "sparql"]
_INSTANCES_ENGINES = ("index", "sparql")


class RDFLibReasoner(AbstractOWLReasoner):
    """
    A pure Python OWL reasoner based on RDFLib.

    This reasoner answers queries over an rdflib graph: instances() evaluates class expressions with
    set operations over indexes of the graph (engine="index", the default) or with SPARQL
    (engine="sparql"); the hierarchy and property queries use SPARQL.
    It's designed as a drop-in replacement for StructuralReasoner with better
    predictability and no owlready2/Java dependencies for basic operations.

    Features:
    - Pure Python implementation using RDFLib
    - Index-based instance retrieval, with SPARQL as a selectable alternative
    - Efficient graph traversal with caching
    - Support for basic OWL 2 class expressions
    - Direct and indirect hierarchy navigation for classes, object properties and data properties
    - Domain/range, equivalence, disjointness and same/different-individual queries, including the
      RDF-list-based owl:AllDisjointProperties/owl:AllDifferent axiom forms

    Limitations:
    - Does not perform OWL 2 DL inference/entailment (use HermiT/Pellet via SyncReasoner for that) —
      results reflect asserted axioms plus simple transitive closure over sub-class/sub-property
      hierarchies, not full description logic reasoning
    - Best suited for ontology navigation and simple instance retrieval
    - Does not handle all complex class expressions (nominals, cardinalities may be limited)
    """

    def __init__(
        self,
        ontology: Union[AbstractOWLOntology, str, os.PathLike],
        *,
        class_cache: bool = True,
        property_cache: bool = True,
        infer_property_values: Optional[bool] = None,
        infer_data_property_values: Optional[bool] = None,
        negation_default: bool = True,
        sub_properties: bool = False,
        engine: "InstancesEngine" = "index",
    ):
        """
        Initialize the RDFLib-based reasoner.

        Args:
            ontology: The ontology to reason over (RDFLibOntology, SyncOntology, Ontology, or a
                path to an OWL file, as str or os.PathLike). A path or an `RDFLibOntology` is ingested directly via
                rdflib, without touching owlready2 or starting the JVM.
            class_cache: Whether to cache class-instance mappings for faster retrieval.
            property_cache: Whether to cache property assertions.
            infer_property_values: Deprecated and ignored; removed in owlapy 2.0. It never had
                an effect. Use `sub_properties` to match sub-property assertions in instances().
            infer_data_property_values: Deprecated and ignored; removed in owlapy 2.0. It never
                had an effect.
            negation_default: Whether to assume a missing fact means it is false ("closed world
                view", the default) when evaluating OWLObjectComplementOf in instances(). If
                False (open world), a complement never contributes any results, since nothing can
                be inferred to NOT be a member of a class without an explicit negative assertion.
            sub_properties: Whether instances() should also match individuals connected via a
                sub-property of the property used in someValuesFrom/allValuesFrom/hasValue/
                cardinality restrictions, mirroring StructuralReasoner's sub_properties flag.
            engine: How instances() evaluates class expressions, unless a call passes its own
                `engine`. "index" (the default) indexes the graph once and evaluates with set
                operations; "sparql" translates each expression to a SPARQL query
                (owl_expression_to_sparql) and runs it with rdflib. Both return the same
                individuals, but rdflib evaluates joins as nested loops, so "sparql" is typically
                10-1000x slower on anything but tiny ontologies (#310). The engine also selects how
                object_property_values() is answered.
        """
        _check_engine(engine)
        for name, value in (("infer_property_values", infer_property_values),
                            ("infer_data_property_values", infer_data_property_values)):
            if value is not None:
                warnings.warn(f"RDFLibReasoner's {name} argument is deprecated, has never had an effect and "
                              "will be removed in owlapy 2.0. Use sub_properties=True to match sub-property "
                              "assertions in instances().", DeprecationWarning, stacklevel=2)
        if isinstance(ontology, os.PathLike):
            ontology = os.fspath(ontology)
        if isinstance(ontology, str):
            # Parse straight into rdflib -- no owlready2 objects, no JVM.
            ontology = RDFLibOntology(ontology)

        super().__init__(ontology)
        self._ontology = ontology
        self._graph: Optional[Graph] = None
        self._class_cache_enabled = class_cache
        self._property_cache_enabled = property_cache
        self._negation_default = negation_default
        self._sub_properties = sub_properties
        self._engine = engine
        self._index: Optional[InstanceIndex] = None
        self._inverse_cache: Dict[OWLObjectProperty, tuple] = {}
        self._inverse_cache_size = -1

        # Cache structures
        self._cls_to_ind: Dict[OWLClass, FrozenSet[OWLNamedIndividual]] = {}
        self._subclass_cache: Dict[OWLClass, Set[OWLClass]] = {}
        self._superclass_cache: Dict[OWLClass, Set[OWLClass]] = {}
        self._sub_obj_prop_cache: Dict[OWLObjectProperty, Set[OWLObjectProperty]] = {}
        self._super_obj_prop_cache: Dict[OWLObjectProperty, Set[OWLObjectProperty]] = {}
        self._sub_data_prop_cache: Dict[OWLDataProperty, Set[OWLDataProperty]] = {}
        self._super_data_prop_cache: Dict[OWLDataProperty, Set[OWLDataProperty]] = {}

        self._init_graph()

    def _init_graph(self):
        """Initialize or reload the RDF graph from the ontology."""
        self._index = None
        self._inverse_cache = {}
        self._inverse_cache_size = -1
        if isinstance(self._ontology, RDFLibOntology):
            # Already backed by an rdflib graph -- reuse it directly. No owlready2/JVM involved.
            self._graph = self._ontology.rdflib_graph
        else:
            self._graph = Graph()

            # Back-compat: JVM-backed (SyncOntology) or owlready2-backed (Ontology) instances
            # have no rdflib graph of their own, so round-trip through a serialized file.
            if isinstance(self._ontology, SyncOntology):
                import tempfile
                with tempfile.NamedTemporaryFile(suffix='.owl', delete=False) as tmp:
                    tmp_path = tmp.name
                try:
                    self._ontology.save(tmp_path)
                    self._graph.parse(tmp_path, format='xml')
                finally:
                    os.unlink(tmp_path)
            elif isinstance(self._ontology, Ontology):
                import tempfile
                with tempfile.NamedTemporaryFile(suffix='.owl', delete=False) as tmp:
                    tmp_path = tmp.name
                try:
                    self._ontology.save(tmp_path)
                    self._graph.parse(tmp_path, format='xml')
                finally:
                    os.unlink(tmp_path)
            elif hasattr(self._ontology, 'get_iri'):
                # Try loading from IRI/path
                ontology_iri = str(self._ontology.get_iri())
                self._graph.parse(ontology_iri, format='xml')

        undeclared = [URIRef(ind.str) for ind in self._ontology.individuals_in_signature()
                      if (URIRef(ind.str), RDF.type, OWL.NamedIndividual) not in self._graph]
        if undeclared:
            graph = Graph()
            for triple in self._graph:
                graph.add(triple)
            for individual in undeclared:
                graph.add((individual, RDF.type, OWL.NamedIndividual))
            self._graph = graph

        # Build caches if enabled
        if self._class_cache_enabled:
            self._build_class_hierarchy_cache()

    def _build_class_hierarchy_cache(self):
        """Build subclass/superclass hierarchy cache using SPARQL."""
        # Query for all rdfs:subClassOf relationships
        query = """
        SELECT ?sub ?super
        WHERE {
            ?sub rdfs:subClassOf ?super .
            FILTER(isIRI(?sub) && isIRI(?super))
        }
        """
        results = self._graph.query(query)

        for row in results:
            sub_iri = str(row.sub)
            super_iri = str(row.super)

            sub_class = OWLClass(IRI.create(sub_iri))
            super_class = OWLClass(IRI.create(super_iri))

            # Build direct subclass relationships
            if super_class not in self._subclass_cache:
                self._subclass_cache[super_class] = set()
            self._subclass_cache[super_class].add(sub_class)

            # Build direct superclass relationships
            if sub_class not in self._superclass_cache:
                self._superclass_cache[sub_class] = set()
            self._superclass_cache[sub_class].add(super_class)

    def instances(
        self,
        ce: OWLClassExpression,
        direct: bool = False,
        timeout: int = 1000,
        engine: Optional["InstancesEngine"] = None,
    ) -> Iterable[OWLNamedIndividual]:
        """
        Get individuals that are instances of the specified class expression.

        Args:
            ce: The class expression whose instances are to be retrieved.
            direct: If True, retrieve only direct instances (not implemented - returns all).
            timeout: Timeout in milliseconds (for compatibility, not enforced).
            engine: "index" (set operations over indexes of the graph) or "sparql" (a SPARQL
                query per expression); defaults to the reasoner's `engine`. Both return the same
                individuals; see the constructor for the trade-off. The index reflects the graph
                as of the last flush() (it is also rebuilt when the graph's size changes).

        Returns:
            Iterable of named individuals that are instances of ce.

        Raises:
            TypeError: If ce is not an OWLClassExpression (e.g. a string).
        """
        _check_class_expression(ce)
        engine = self._engine if engine is None else engine
        _check_engine(engine)
        if direct:
            logger.warning("direct=True not fully implemented, returning all instances")

        # Handle simple named classes efficiently
        if isinstance(ce, OWLClass):
            if engine == "index" and not ce.is_owl_thing() and ce not in self._cls_to_ind:
                individuals = self._instance_index().class_instances(ce)
                if self._class_cache_enabled:
                    self._cls_to_ind[ce] = individuals  # same set as the SPARQL path caches
                return iter(individuals)
            return self._instances_of_class(ce)

        # Max-cardinality / cardinality==0 restrictions need special-casing: see
        # _at_most_cardinality_instances for why.
        if isinstance(ce, (OWLObjectCardinalityRestriction, OWLDataCardinalityRestriction)) and (
                isinstance(ce, (OWLObjectMaxCardinality, OWLDataMaxCardinality)) or ce.get_cardinality() == 0):
            return self._at_most_cardinality_instances(ce, engine)

        if engine == "index":
            try:
                return iter(self._instance_index().instances(ce))
            except Exception as e:  # anything the index engine can't evaluate: same answer from SPARQL
                logger.debug(f"Index engine fell back to SPARQL for {ce}: {e}")

        # For complex class expressions, use SPARQL conversion
        try:
            sparql_query = owl_expression_to_sparql(
                ce, named_individuals=True,
                negation_default=self._negation_default,
                sub_property_resolver=self._sub_property_resolver if self._sub_properties else None,
                inverse_property_resolver=self._inverse_properties,
                subclass_resolver=lambda c: self.sub_classes(c, direct=False),
            )
            results = self._graph.query(sparql_query)

            individuals = set()
            for row in results:
                # The SPARQL query should bind ?x to individuals
                ind_uri = str(row[0]) if row else None
                if ind_uri:
                    individuals.add(OWLNamedIndividual(IRI.create(ind_uri)))

            return iter(individuals)
        except NotImplementedError:
            raise
        except Exception as e:
            logger.warning(f"Failed to convert class expression to SPARQL: {e}")
            # Fallback to manual filtering (slower)
            return self._instances_manual(ce)

    def _instance_index(self) -> InstanceIndex:
        """The index engine's indexes, (re)built on first use and whenever the graph's size changed."""
        if self._index is None or self._index.size != len(self._graph):
            self._index = InstanceIndex(
                self._graph, negation_default=self._negation_default,
                sub_classes=lambda c: self.sub_classes(c, direct=False),
                inverse_properties=self._inverse_properties,
                sub_properties=self._sub_property_resolver if self._sub_properties else None)
        return self._index

    def _at_most_cardinality_instances(
        self, ce: Union[OWLObjectCardinalityRestriction, OWLDataCardinalityRestriction], engine: "InstancesEngine"
    ) -> Iterable[OWLNamedIndividual]:
        """Use minimum-cardinality queries and set differences to avoid costly
        per-individual OPTIONAL checks for zero matching values.
        """
        prop = ce.get_property()
        n = ce.get_cardinality()
        filler = ce.get_filler()
        min_restriction = OWLDataMinCardinality if isinstance(ce, OWLDataCardinalityRestriction) else OWLObjectMinCardinality

        if isinstance(ce, (OWLObjectMinCardinality, OWLDataMinCardinality)):
            # Only reached when n == 0: ">= 0" is trivially satisfied by every individual.
            return iter(set(self._ontology.individuals_in_signature()))

        at_least_one = min_restriction(cardinality=1, property=prop, filler=filler)
        s_any = set(self.instances(at_least_one, engine=engine))
        s_zero = set(self._ontology.individuals_in_signature()) - s_any

        if n == 0:
            # Max/Exact cardinality 0: satisfied only by individuals with no matching relation.
            return iter(s_zero)

        at_least_n_plus_one = min_restriction(cardinality=n + 1, property=prop, filler=filler)
        s_too_many = set(self.instances(at_least_n_plus_one, engine=engine))
        s_in_range = s_any - s_too_many

        if isinstance(ce, (OWLObjectExactCardinality, OWLDataExactCardinality)):
            return iter(s_in_range)
        return iter(s_in_range | s_zero)

    def _instances_of_class(self, cls: OWLClass) -> Iterable[OWLNamedIndividual]:
        """Get instances of a named class using SPARQL."""
        # Check cache first
        if self._class_cache_enabled and cls in self._cls_to_ind:
            return iter(self._cls_to_ind[cls])

        if cls.is_owl_thing():
            # owl:Thing matches every individual; individuals are essentially never explicitly
            # asserted rdf:type owl:Thing, so a `?ind a owl:Thing` SPARQL query would wrongly
            # return nothing. individuals_in_signature() is the reliable source of truth here.
            individuals = frozenset(self._ontology.individuals_in_signature())
            if self._class_cache_enabled:
                self._cls_to_ind[cls] = individuals
            return iter(individuals)

        # Individuals may be typed only at a subclass of cls (e.g. a specific atom-type subclass
        # rather than the general `Atom` class) -- expand via a bounded VALUES list rather than a
        # flat `?ind a <cls>` triple, which would silently miss them.
        classes = [cls] + list(self.sub_classes(cls, direct=False))
        values = " ".join(f"<{c.str}>" for c in classes)

        # SPARQL query for instances
        query = f"""
        SELECT DISTINCT ?ind
        WHERE {{
            ?ind a ?type .
            VALUES ?type {{ {values} }}
            FILTER(isIRI(?ind))
        }}
        """

        results = self._graph.query(query)
        individuals = frozenset(
            OWLNamedIndividual(IRI.create(str(row.ind)))
            for row in results
        )

        # Cache results
        if self._class_cache_enabled:
            self._cls_to_ind[cls] = individuals

        return iter(individuals)

    def _sub_property_resolver(self, prop):
        """Resolver passed to owl_expression_to_sparql when sub_properties=True."""
        if isinstance(prop, OWLObjectProperty):
            return self.sub_object_properties(prop, direct=False)
        return self.sub_data_properties(prop, direct=False)

    def _inverse_properties(self, prop: OWLObjectProperty) -> Iterable[OWLObjectProperty]:
        """Declared owl:inverseOf partner(s) of prop (bidirectional -- only one direction may be
        physically asserted). Always passed as inverse_property_resolver to owl_expression_to_sparql
        -- this fills in missing OWL entailment, it isn't an opt-in StructuralReasoner-parity flag."""
        if self._inverse_cache_size != len(self._graph):  # the graph changed without flush()
            self._inverse_cache, self._inverse_cache_size = {}, len(self._graph)
        cached = self._inverse_cache.get(prop)
        if cached is not None:
            return cached
        prop_uri = URIRef(prop.str)
        query = f"""
        SELECT DISTINCT ?inv
        WHERE {{
            {{ <{prop_uri}> owl:inverseOf ?inv }}
            UNION
            {{ ?inv owl:inverseOf <{prop_uri}> }}
            FILTER(isIRI(?inv) && ?inv != <{prop_uri}>)
        }}
        """
        results = self._graph.query(query)
        inverses = tuple(OWLObjectProperty(IRI.create(str(row.inv))) for row in results)
        self._inverse_cache[prop] = inverses
        return inverses

    def _instances_manual(self, ce: OWLClassExpression) -> Iterable[OWLNamedIndividual]:
        """Manual instance checking for complex expressions (fallback)."""
        # Get all individuals and filter
        query = """
        SELECT DISTINCT ?ind
        WHERE {
            ?ind a ?type .
            FILTER(isIRI(?ind))
        }
        """
        self._graph.query(query)

        # This is a placeholder - proper implementation would check
        # each individual against the class expression semantics
        # For now, return empty to avoid incorrect results
        logger.warning("Manual instance checking not fully implemented for complex expressions")
        return iter([])

    def sub_classes(
        self,
        ce: OWLClassExpression,
        direct: bool = False,
        only_named: bool = True
    ) -> Iterable[OWLClassExpression]:
        """
        Get subclasses of the specified class expression.

        Args:
            ce: The class expression whose subclasses are to be retrieved.
            direct: If True, only direct subclasses; if False, all descendant subclasses.
            only_named: If True, only return named classes (OWLClass instances).

        Returns:
            Iterable of subclass expressions.
        """
        if not isinstance(ce, OWLClass):
            logger.warning("sub_classes for complex expressions not fully implemented")
            return iter([])

        if ce.is_owl_thing():
            # owl:Thing is the implicit root: every named class is below it, and those without an
            # asserted named superclass are directly below it (as in StructuralReasoner/OWL API).
            return iter(self._thing_subclasses(direct))
        if direct:
            return self._direct_subclasses(ce)
        else:
            return self._all_subclasses(ce)

    def _named_classes(self) -> Set[OWLClass]:
        return {c for c in self._ontology.classes_in_signature() if not (c.is_owl_thing() or c.is_owl_nothing())}

    def _thing_subclasses(self, direct: bool) -> Set[OWLClass]:
        named = self._named_classes()
        if not direct:
            return named
        return {c for c in named if not any(not s.is_owl_thing() for s in self._direct_superclasses(c))}

    def _direct_subclasses(self, cls: OWLClass) -> Iterable[OWLClass]:
        """Get direct subclasses using cache or a direct graph lookup."""
        # Check cache
        if cls in self._subclass_cache:
            return iter(self._subclass_cache[cls])

        subclasses = {
            OWLClass(IRI.create(str(sub)))
            for sub in self._graph.subjects(RDFS.subClassOf, URIRef(cls.str))
            if isinstance(sub, URIRef)
        }

        # Update cache
        self._subclass_cache[cls] = subclasses

        return iter(subclasses)

    def _all_subclasses(self, cls: OWLClass) -> Iterable[OWLClass]:
        """Get all descendant subclasses recursively."""
        seen = set()
        yielded = set()  # Track what we've already yielded to prevent duplicates
        to_process = {cls}

        while to_process:
            current = to_process.pop()
            if current in seen:
                continue
            seen.add(current)

            # Get direct subclasses
            direct_subs = set(self._direct_subclasses(current))

            # Add to processing queue
            to_process.update(direct_subs - seen)

            # Yield subclasses (excluding the original class) only once
            for sub in direct_subs:
                if sub != cls and sub not in yielded:
                    yielded.add(sub)
                    yield sub

    def super_classes(
        self,
        ce: OWLClassExpression,
        direct: bool = False,
        only_named: bool = True
    ) -> Iterable[OWLClassExpression]:
        """
        Get superclasses of the specified class expression.

        Args:
            ce: The class expression whose superclasses are to be retrieved.
            direct: If True, only direct superclasses; if False, all ancestor superclasses.
            only_named: If True, only return named classes (OWLClass instances).

        Returns:
            Iterable of superclass expressions.
        """
        if not isinstance(ce, OWLClass):
            logger.warning("super_classes for complex expressions not fully implemented")
            return iter([])

        if ce.is_owl_thing():
            return iter([])
        # owl:Thing is a superclass of every class, and the direct one of a class without an asserted
        # named superclass (as in StructuralReasoner/OWL API).
        if direct:
            supers = {s for s in self._direct_superclasses(ce) if not s.is_owl_thing()}
            return iter(supers or {OWLThing})
        return iter({s for s in self._all_superclasses(ce) if not s.is_owl_thing()} | {OWLThing})

    def _direct_superclasses(self, cls: OWLClass) -> Iterable[OWLClass]:
        """Get direct superclasses using cache or a direct graph lookup."""
        # Check cache
        if cls in self._superclass_cache:
            return iter(self._superclass_cache[cls])

        superclasses = {
            OWLClass(IRI.create(str(sup)))
            for sup in self._graph.objects(URIRef(cls.str), RDFS.subClassOf)
            if isinstance(sup, URIRef)
        }

        # Update cache
        self._superclass_cache[cls] = superclasses

        return iter(superclasses)

    def _all_superclasses(self, cls: OWLClass) -> Iterable[OWLClass]:
        """Get all ancestor superclasses recursively."""
        seen = set()
        yielded = set()  # Track what we've already yielded to prevent duplicates
        to_process = {cls}

        while to_process:
            current = to_process.pop()
            if current in seen:
                continue
            seen.add(current)

            # Get direct superclasses
            direct_supers = set(self._direct_superclasses(current))

            # Add to processing queue
            to_process.update(direct_supers - seen)

            # Yield superclasses (excluding the original class) only once
            for sup in direct_supers:
                if sup != cls and sup not in yielded:
                    yielded.add(sup)
                    yield sup

    def equivalent_classes(
        self,
        ce: OWLClassExpression,
        only_named: bool = True
    ) -> Iterable[OWLClassExpression]:
        """
        Get classes equivalent to the specified class expression.

        Args:
            ce: The class expression.
            only_named: If True, only return named classes.

        Returns:
            Iterable of equivalent class expressions.
        """
        if not isinstance(ce, OWLClass):
            return iter([])

        linked = self._linked_iris(URIRef(ce.str), OWL.equivalentClass)
        return (OWLClass(IRI.create(str(iri))) for iri in linked)

    def disjoint_classes(
        self,
        ce: OWLClassExpression,
        only_named: bool = True
    ) -> Iterable[OWLClassExpression]:
        """
        Get classes disjoint with the specified class expression.

        Args:
            ce: The class expression.
            only_named: If True, only return named classes.

        Returns:
            Iterable of disjoint class expressions.
        """
        if not isinstance(ce, OWLClass):
            return iter([])

        linked = self._linked_iris(URIRef(ce.str), OWL.disjointWith)
        return (OWLClass(IRI.create(str(iri))) for iri in linked)

    def _linked_iris(self, node: URIRef, predicate: URIRef) -> Dict[URIRef, None]:
        """IRIs linked to node by predicate in either direction, without node itself.

        A direct graph lookup (the SPARQL UNION it replaces cost milliseconds per call). Evaluated
        eagerly, like the query was, so the caller's generator sees the graph as of the call.
        Returned as an insertion-ordered dict used as an ordered set.
        """
        linked = dict.fromkeys(o for o in self._graph.objects(node, predicate) if isinstance(o, URIRef))
        linked.update(dict.fromkeys(s for s in self._graph.subjects(predicate, node) if isinstance(s, URIRef)))
        linked.pop(node, None)
        return linked

    def object_property_values(
        self,
        ind: OWLNamedIndividual,
        pe: OWLObjectPropertyExpression,
        direct: bool = True
    ) -> Iterable[OWLNamedIndividual]:
        """
        Get object property values for an individual.

        Args:
            ind: The individual.
            pe: The object property expression.
            direct: Whether to consider only direct assertions.

        Returns:
            Iterable of individuals that are values of the property for ind.
        """
        if not isinstance(pe, (OWLObjectProperty, OWLObjectInverseOf)):
            logger.warning("Complex property expressions not fully supported")
            return iter([])
        if self._engine == "index":
            return iter(self._instance_index().property_values(ind, pe))
        if isinstance(pe, OWLObjectInverseOf):
            return self._object_property_values_query(ind, pe.get_named_property(), forward=False)

        return self._object_property_values_query(ind, pe, forward=True)

    def _object_property_values_query(self, ind: OWLNamedIndividual, prop: OWLObjectProperty, forward: bool) \
            -> Iterable[OWLNamedIndividual]:
        ind_uri = URIRef(ind.str)
        # Expand the predicate with a reverse (`^`) alternative for each declared owl:inverseOf
        # partner, so prop is matched even if it has no physically-asserted triples of its own but
        # a declared inverse does (mirrors the same expansion done in converter.py's render()).
        alternatives = [f"<{prop.str}>"] + [f"^<{inv.str}>" for inv in self._inverse_properties(prop)]
        predicate = "(" + "|".join(alternatives) + ")"
        triple = f"<{ind_uri}> {predicate} ?value ." if forward else f"?value {predicate} <{ind_uri}> ."

        query = f"""
        SELECT DISTINCT ?value
        WHERE {{
            {triple}
            FILTER(isIRI(?value))
        }}
        """

        results = self._graph.query(query)
        return (
            OWLNamedIndividual(IRI.create(str(row.value)))
            for row in results
        )

    def flush(self) -> None:
        """Flush all cached data and reload the ontology."""
        self._cls_to_ind.clear()
        self._subclass_cache.clear()
        self._superclass_cache.clear()
        self._sub_obj_prop_cache.clear()
        self._super_obj_prop_cache.clear()
        self._sub_data_prop_cache.clear()
        self._super_data_prop_cache.clear()
        self._init_graph()

    def get_root_ontology(self) -> AbstractOWLOntology:
        """Gets the root ontology that is loaded into this reasoner."""
        return self._ontology

    def types(self, ind: OWLNamedIndividual, direct: bool = False) -> Iterable[OWLClass]:
        """
        Gets the named classes which are (potentially direct) types of the specified named individual.

        Args:
            ind: The individual whose types are to be retrieved.
            direct: If True, only direct types; if False, all types.

        Returns:
            Iterable of OWLClass representing the types of the individual.
        """
        # A direct triple lookup rather than a one-pattern SPARQL query: parsing the query costs ~10 ms
        # per call, which dominated Ontolearn's EvoLearner (#310). Same result: distinct IRI types.
        types_list = [OWLClass(IRI.create(str(t)))
                      for t in dict.fromkeys(self._graph.objects(URIRef(ind.str), RDF.type)) if isinstance(t, URIRef)]

        if direct:
            # For direct types, filter out those that have subclass relationships
            direct_types = []
            for t in types_list:
                is_direct = True
                for other in types_list:
                    if t != other and other in self.sub_classes(t, direct=False):
                        is_direct = False
                        break
                if is_direct:
                    direct_types.append(t)
            return iter(direct_types)

        return iter(types_list)

    def _property_domains_or_ranges(self, pe, direct: bool, predicate: str) -> Iterable[OWLClassExpression]:
        """Shared SPARQL/semantics for {data,object}_property_domains and object_property_ranges.

        Mirrors StructuralReasoner's actual behavior (owl_reasoner.py): direct=True yields only the
        asserted domain/range classes that are not themselves a subclass of another asserted class;
        direct=False additionally yields every subclass of each asserted class. A property without
        an asserted domain/range has owl:Thing (every domain/range is entailed to be a subclass of
        it); StructuralReasoner yields it too, and Ontolearn's KnowledgeBase indexes [0] (#310).
        """
        prop_uri = URIRef(pe.str)
        query = f"""
        SELECT DISTINCT ?cls
        WHERE {{
            <{prop_uri}> {predicate} ?cls .
        }}
        """
        values = [row.cls for row in self._graph.query(query)]
        # Only named classes are returned; a complex domain/range (a blank node) is skipped, but still
        # counts as declared, so it doesn't fall back to owl:Thing.
        asserted = {OWLClass(IRI.create(str(v))) for v in values if isinstance(v, URIRef)}
        if not values:
            asserted = {OWLThing}

        sub_of_asserted = set()
        for c in asserted:
            sub_of_asserted.update(self.sub_classes(c, direct=False))

        yield from asserted - sub_of_asserted
        if not direct:
            yield from sub_of_asserted

    def data_property_domains(self, pe: OWLDataProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        """Gets the class expressions that are the domains of this data property."""
        return self._property_domains_or_ranges(pe, direct, "rdfs:domain")

    def object_property_domains(self, pe: OWLObjectProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        """Gets the class expressions that are the domains of this object property."""
        return self._property_domains_or_ranges(pe, direct, "rdfs:domain")

    def object_property_ranges(self, pe: OWLObjectProperty, direct: bool = False) -> Iterable[OWLClassExpression]:
        """Gets the class expressions that are the ranges of this object property."""
        return self._property_domains_or_ranges(pe, direct, "rdfs:range")

    def data_property_values(self, e: OWLNamedIndividual, pe: OWLDataProperty) -> Iterable[OWLLiteral]:
        """Gets the data property values for the specified entity and data property."""
        # A direct triple lookup, deduplicated by term identity like the SPARQL DISTINCT it replaces.
        literals = dict.fromkeys(
            o for o in self._graph.objects(URIRef(e.str), URIRef(pe.str)) if isinstance(o, RDFLiteral))
        for lit in literals:
            try:
                yield OWLLiteral(lit.toPython())
            except NotImplementedError:
                # Datatypes rdflib can't map to a native Python type (e.g. xsd:duration, or a
                # custom/unrecognized datatype URI, which toPython() returns unchanged) fall back
                # to a plain string literal rather than dropping the value.
                yield OWLLiteral(str(lit), StringOWLDatatype)

    def different_individuals(self, ind: OWLNamedIndividual) -> Iterable[OWLNamedIndividual]:
        """Gets the individuals that are different from the specified individual."""
        ind_uri = URIRef(ind.str)
        others = self._linked_iris(ind_uri, OWL.differentFrom)
        for list_node in self._all_different_lists_containing(ind_uri):
            for member in self._rdf_list_members(list_node):
                if isinstance(member, URIRef) and member != ind_uri:
                    others[member] = None
        return (OWLNamedIndividual(IRI.create(str(iri))) for iri in others)

    def _all_different_lists_containing(self, member: URIRef) -> Set:
        """List nodes ?list of an owl:AllDifferent (owl:distinctMembers/owl:members) with
        `?list rdf:rest*/rdf:first member`.

        Starts from the list cells whose rdf:first is member and climbs rdf:rest backwards, so the cost
        depends on how often member occurs, not on how many AllDifferent axioms the graph has.
        """
        graph = self._graph
        reaching: Set = set()
        stack = list(graph.subjects(RDF.first, member))
        while stack:
            node = stack.pop()
            if node not in reaching:
                reaching.add(node)
                stack.extend(graph.subjects(RDF.rest, node))
        return {
            node for node in reaching
            for predicate in (OWL.distinctMembers, OWL.members)
            for axiom in graph.subjects(predicate, node)
            if (axiom, RDF.type, OWL.AllDifferent) in graph
        }

    def _rdf_list_members(self, head) -> list:
        """Every rdf:first reachable from head via rdf:rest* (as the `rdf:rest*/rdf:first` path does)."""
        members, seen, stack = [], set(), [head]
        while stack:
            node = stack.pop()
            if node not in seen:
                seen.add(node)
                members.extend(self._graph.objects(node, RDF.first))
                stack.extend(self._graph.objects(node, RDF.rest))
        return members

    def same_individuals(self, ind: OWLNamedIndividual):
        """Gets the individuals that are the same as the specified individual."""
        linked = self._linked_iris(URIRef(ind.str), OWL.sameAs)
        return (OWLNamedIndividual(IRI.create(str(iri))) for iri in linked)

    def _equivalent_properties(self, pe, wrap_cls) -> Iterable:
        """Shared SPARQL for equivalent_object_properties/equivalent_data_properties."""
        if not isinstance(pe, wrap_cls):
            logger.warning("equivalent properties for non-named property expressions not fully implemented")
            return iter([])

        prop_uri = URIRef(pe.str)
        query = f"""
        SELECT DISTINCT ?equiv
        WHERE {{
            {{ <{prop_uri}> owl:equivalentProperty ?equiv }}
            UNION
            {{ ?equiv owl:equivalentProperty <{prop_uri}> }}
            FILTER(isIRI(?equiv) && ?equiv != <{prop_uri}>)
        }}
        """
        results = self._graph.query(query)
        return (wrap_cls(IRI.create(str(row.equiv))) for row in results)

    def equivalent_object_properties(self, op: OWLObjectPropertyExpression) -> Iterable[OWLObjectPropertyExpression]:
        """Gets the object properties that are equivalent to the specified object property."""
        return self._equivalent_properties(op, OWLObjectProperty)

    def equivalent_data_properties(self, dp: OWLDataProperty) -> Iterable[OWLDataProperty]:
        """Gets the data properties that are equivalent to the specified data property."""
        return self._equivalent_properties(dp, OWLDataProperty)

    def _disjoint_properties(self, pe, wrap_cls) -> Iterable:
        """Shared SPARQL for disjoint_object_properties/disjoint_data_properties.

        Handles both pairwise owl:propertyDisjointWith triples and the RDF-list-based
        owl:AllDisjointProperties/owl:members form (the only form seen in this repo's test
        ontologies), using the `rdf:rest*/rdf:first` property-path trick to test list membership
        without walking the RDF collection in Python.
        """
        if not isinstance(pe, wrap_cls):
            logger.warning("disjoint properties for non-named property expressions not fully implemented")
            return iter([])

        prop_uri = URIRef(pe.str)
        query = f"""
        SELECT DISTINCT ?other
        WHERE {{
            {{ <{prop_uri}> owl:propertyDisjointWith ?other }}
            UNION
            {{ ?other owl:propertyDisjointWith <{prop_uri}> }}
            UNION
            {{
                ?axiom a owl:AllDisjointProperties ;
                       owl:members ?list .
                ?list rdf:rest*/rdf:first <{prop_uri}> .
                ?list rdf:rest*/rdf:first ?other .
            }}
            FILTER(isIRI(?other) && ?other != <{prop_uri}>)
        }}
        """
        results = self._graph.query(query)
        return (wrap_cls(IRI.create(str(row.other))) for row in results)

    def disjoint_object_properties(self, op: OWLObjectPropertyExpression) -> Iterable[OWLObjectPropertyExpression]:
        """Gets the object properties that are disjoint with the specified object property."""
        return self._disjoint_properties(op, OWLObjectProperty)

    def disjoint_data_properties(self, dp: OWLDataProperty) -> Iterable[OWLDataProperty]:
        """Gets the data properties that are disjoint with the specified data property."""
        return self._disjoint_properties(dp, OWLDataProperty)

    def _direct_sub_properties(self, prop, wrap_cls, cache: Dict) -> Set:
        """Direct rdfs:subPropertyOf children of prop, using cache."""
        if self._property_cache_enabled and prop in cache:
            return cache[prop]

        prop_uri = URIRef(prop.str)
        query = f"""
        SELECT DISTINCT ?sub
        WHERE {{
            ?sub rdfs:subPropertyOf <{prop_uri}> .
            FILTER(isIRI(?sub))
        }}
        """
        results = self._graph.query(query)
        subs = {wrap_cls(IRI.create(str(row.sub))) for row in results}

        if self._property_cache_enabled:
            cache[prop] = subs
        return subs

    def _direct_super_properties(self, prop, wrap_cls, cache: Dict) -> Set:
        """Direct rdfs:subPropertyOf parents of prop, using cache."""
        if self._property_cache_enabled and prop in cache:
            return cache[prop]

        prop_uri = URIRef(prop.str)
        query = f"""
        SELECT DISTINCT ?super
        WHERE {{
            <{prop_uri}> rdfs:subPropertyOf ?super .
            FILTER(isIRI(?super))
        }}
        """
        results = self._graph.query(query)
        supers = {wrap_cls(IRI.create(str(row.super))) for row in results}

        if self._property_cache_enabled:
            cache[prop] = supers
        return supers

    def _all_related_properties(self, prop, direct_fn) -> Iterable:
        """Iterative (non-recursive) transitive closure over a direct sub/super relation.

        Mirrors _all_subclasses/_all_superclasses: no recursion (avoids stack-overflow/circular
        dependency issues), and de-duplicates yielded results.
        """
        seen = set()
        yielded = set()
        to_process = {prop}

        while to_process:
            current = to_process.pop()
            if current in seen:
                continue
            seen.add(current)

            direct = direct_fn(current)
            to_process.update(direct - seen)

            for item in direct:
                if item != prop and item not in yielded:
                    yielded.add(item)
                    yield item

    def sub_object_properties(self, op: OWLObjectPropertyExpression, direct: bool = False) \
            -> Iterable[OWLObjectPropertyExpression]:
        """Gets the sub object properties of the specified object property."""
        if not isinstance(op, OWLObjectProperty):
            logger.warning("sub_object_properties for non-named property expressions not fully implemented")
            return iter([])

        def direct_fn(p):
            return self._direct_sub_properties(p, OWLObjectProperty, self._sub_obj_prop_cache)

        return iter(direct_fn(op)) if direct else self._all_related_properties(op, direct_fn)

    def super_object_properties(self, op: OWLObjectPropertyExpression, direct: bool = False) \
            -> Iterable[OWLObjectPropertyExpression]:
        """Gets the super object properties of the specified object property."""
        if not isinstance(op, OWLObjectProperty):
            logger.warning("super_object_properties for non-named property expressions not fully implemented")
            return iter([])

        def direct_fn(p):
            return self._direct_super_properties(p, OWLObjectProperty, self._super_obj_prop_cache)

        return iter(direct_fn(op)) if direct else self._all_related_properties(op, direct_fn)

    def sub_data_properties(self, dp: OWLDataProperty, direct: bool = False) -> Iterable[OWLDataProperty]:
        """Gets the sub data properties of the specified data property."""
        def direct_fn(p):
            return self._direct_sub_properties(p, OWLDataProperty, self._sub_data_prop_cache)

        return iter(direct_fn(dp)) if direct else self._all_related_properties(dp, direct_fn)

    def super_data_properties(self, dp: OWLDataProperty, direct: bool = False) -> Iterable[OWLDataProperty]:
        """Gets the super data properties of the specified data property."""
        def direct_fn(p):
            return self._direct_super_properties(p, OWLDataProperty, self._super_data_prop_cache)

        return iter(direct_fn(dp)) if direct else self._all_related_properties(dp, direct_fn)

    def __repr__(self):
        return f"RDFLibReasoner({self._ontology})"


def _check_engine(engine) -> None:
    if engine not in _INSTANCES_ENGINES:
        raise ValueError(f"engine must be one of {_INSTANCES_ENGINES}, got {engine!r}")


def _check_class_expression(ce) -> None:
    """Raise a TypeError unless ce is an OWLClassExpression. Also used by SyncReasoner."""
    if isinstance(ce, OWLClassExpression):
        return
    message = f"instances() expects an OWLClassExpression, got {type(ce).__name__}: {ce!r}."
    if isinstance(ce, str):
        message += (" Parse a string first with owlapy.dl_to_owl_expression(expression, namespace) or "
                    "owlapy.manchester_to_owl_expression(expression, namespace), or wrap the full IRI of a "
                    "named class in OWLClass(iri).")
    raise TypeError(message)
