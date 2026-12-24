# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- The common classes can now be imported from `owlapy` itself, e.g. `from owlapy import OWLClass, OWLSubClassOfAxiom, SyncOntology`: `IRI`, the entities, `OWLLiteral`, the class expression constructors, the common axioms, `RDFLibOntology`, `SyncOntology` and `SyncReasoner` (imported on first access). Existing import paths keep working, and `import owlapy` takes the same time as before and doesn't start the JVM (#336)
- Class expressions can be combined with Python operators: `A & B` is `OWLObjectIntersectionOf([A, B])`, `A | B` is `OWLObjectUnionOf([A, B])` and `~A` is `OWLObjectComplementOf(A)`. Chains are flat (`A & B & C` has three operands, in order), and operands that are not class expressions raise `TypeError` (#337)
- Tests for `LRUCache` (`owlapy.utils.cache`), including regression tests that a cached function runs once per distinct key and that its hit/miss statistics and evictions match `functools.lru_cache`. `LRUCache` is now documented (class and method docstrings) and `cache_info()` returns a module-level `CacheInfo` named tuple

### Fixed
- Examples and README: the justification example uses `create_axiom_justifications()`, and the contrastive explanation example and README snippets load an ontology included in `KGs` (#340)
- Examples find `KGs` relative to their own location, so they run from any directory, and no longer download it or move it out of the repository. `tests/test_example_scripts.py` runs the offline examples in CI (#340)
- Invalid reasoner input now raises a clear error instead of giving an empty result or an unrelated one. `SyncReasoner.instances()` and `RDFLibReasoner.instances()` raise a `TypeError` for anything that isn't an `OWLClassExpression` (for strings, it points to `dl_to_owl_expression`/`manchester_to_owl_expression`), `SyncReasoner(...)` raises a `TypeError` for unsupported ontology types such as `RDFLibOntology`, and `OWLAPIMapper.map_` raises a `TypeError` for `str`/`bytes` instead of recursing forever. Both reasoners accept `os.PathLike`. `infer_axioms`/`infer_axioms_and_save` raise a `ValueError` for unknown inference types, which were silently skipped, accept a single string, and infer all types for `None`, the default. As a result, the `/infer_axioms` endpoint of `owlapy-serve`, which passes a single string, returns the inferred axioms instead of always an empty list (#338)
- `simplify_class_expression` (`CESimplifier`) now returns the same result for every `PYTHONHASHSEED` and for every order of the operands. The order in which a `set` was iterated decided which common operand was factorized first, so results of different processes could differ in form and length (they were equivalent). The operands of the result are now sorted on every level (#341)
- `simplify_class_expression` returned expressions that were not equivalent to the input, or failed: `A ⊔ ¬A ⊔ B` became `B` and `¬{a} ⊔ ¬{b} ⊔ B` became `B` instead of `⊤`, and a union left with one operand after removing `⊥` raised an `AssertionError`. The negation normal form of `¬(≥ 0 r.C)` is now `⊥` instead of `≤ 0 r.C` (#341)
- `LRUCache`: assigning to a key that is already cached now replaces its value and marks it as most recently used, like a normal mapping. Before, `c['a'] = 1; c['a'] = 99` silently kept `1`
- Clearer errors for common first mistakes (#339):
  - `RDFLibOntology` and `SyncOntology` raise `FileNotFoundError` with the path for a missing file, instead of an empty `AssertionError` and a Java exception. If the path looks like an IRI, the message mentions `load=False`
  - `SyncOntology` accepts `os.PathLike` paths, and so does `RDFLibOntology.save()`. An `RDFLibOntology` loaded from a `Path` now equals one loaded from the same path as a string
  - `IRI.create` (and so `OWLClass("urn:x:male")` etc.) accepts IRIs without a `/`. For a bare name like `"male"`, the `ValueError` says that a full IRI is needed and shows an example, and for an unexpanded `owl:`, `rdf:`, `rdfs:` or `xsd:` name such as `"owl:Thing"`, it gives the full IRI
  - The DL and Manchester parsers check `namespace` before parsing and raise a `ValueError` if it doesn't end in `#`, `/` or `:`, even if the expression only contains full IRIs. `None` and `""` still mean no namespace
### Changed
- `RDFLibReasoner`: `data_property_values`, `equivalent_classes`, `disjoint_classes`, `same_individuals`, `different_individuals` (including `owl:AllDifferent` lists) and the cache-miss path of `sub_classes(direct=True)`/`_direct_superclasses` answer from direct rdflib graph lookups instead of one SPARQL query per call (2.5-9.4 ms each on Carcinogenesis). Results are unchanged; the sub/superclass caches and `flush()` behave as before
### Added
- OWLAPI-backed SWRL support: `Rule` is now a logical axiom that `SyncOntology` can add, retrieve with `get_swrl_rules()`, and serialize; `OWLAPIMapper` converts rules and their supported atoms/arguments in both directions. `Rule.from_string()` and `Atom.from_string()` resolve prefixed names using a prefix map, while `Rule.to_string()` renders a lossless mixed-prefix form. HermiT/Openllet integration tests cover rule-driven inference, and HermiT tests cover rule-containing entailment/inconsistency justifications (#331, #332)

### Deprecated
- `RDFLibReasoner`'s `infer_property_values` and `infer_data_property_values` arguments now emit a `DeprecationWarning` and will be removed in owlapy 2.0. They were stored but never read, so passing them never had an effect; `sub_properties=True` matches sub-property assertions in `instances()`. `docs/RDFLibReasoner.md` now lists the actual constructor arguments (#326)
### Changed
- `IRI`, `OWLClass` and `OWLNamedIndividual` compute their hash once, on construction, instead of on every set/dict use. Instance retrieval builds sets of thousands of individuals, so 3,000 random class expressions on Carcinogenesis now take 9.8 s instead of 13.9 s with `RDFLibReasoner`. The hash values are unchanged (#325)
- `StructuralReasoner.instances()` is faster on repeated retrieval, e.g. during concept learning (Ontolearn's EvoLearner fits about 4× faster on Mutagenesis and Carcinogenesis and 1.3–1.7× on Family and Lymphography, with identical results), and on one-off queries containing `¬C`, `∀r.C` or `≤n r.C`:
  - the set of all individuals, needed for every `¬C`, `∀r.C` and `≤n r.C`, is computed once instead of being rebuilt from the ontology on each retrieval;
  - instances of complex class expressions, including nested sub-expressions, are memoised in a bounded LRU cache. Its size is set with the new constructor argument `StructuralReasoner(..., expression_cache_size=1024)`; `0` turns the memo off. Named classes keep their existing cache and are not memoised twice. Both new caches follow `class_cache`, are cleared by `reset()`, and are cleared and disabled (like the existing caches) once the ontology is modified through `add_axiom`/`remove_axiom`. Edits made directly through owlready2 objects are not detected; call `reset()` after them. Caching and its memory cost are documented in `markdown_docs/10_migrating_from_owlready2.md`;
  - for subclasses and downstream code: type-specific retrieval is now registered on `StructuralReasoner._compute_instances` (a `singledispatchmethod`); `_find_instances` keeps its name and signature but is now the memoising wrapper, so register new expression types on `_compute_instances` (#301)

### Fixed
- `OWLAPIMapper` now preserves the order of lists when mapping between owlapy and OWLAPI. Previously it reversed property chains, causing Java-backed reasoners to infer from the wrong chain; existing ontologies saved with a reversed chain may need correction. Ordering of mapped sets remains unspecified.
- An `IRI` that went through `pickle` (e.g. when sent to a `multiprocessing` worker), and every entity or class expression containing one, no longer compared equal to the original: unpickling restored the namespace string without interning it, and `IRI.__eq__` compares namespaces by identity. Unpickling now goes through the constructor and returns the same interned `IRI` (#325)
- SWRL follow-ups to #332: `get_swrl_rules()` no longer fails with `RuntimeError: Inconsistent hierarchy` on an annotated rule read back from a file, because the mapper now handles OWLAPI's `OWLAnnotationImplNotAnnotated`. `Rule.to_string(prefixes)` output can now be parsed back when a typed literal's datatype uses a prefix from `prefixes` (e.g. `"5"^^fam:myType`, or `xsd` bound to another name). A property whose local name is also a built-in, such as `fam:equal(?x, ?y)`, now parses as a property atom instead of raising `ValueError`. Commas inside `<IRI>` arguments no longer split them
- SWRL rules whose class atom uses a class expression (e.g. Protégé's `(hasChild some Person)(?x)`) or whose data-range atom uses a data range such as `xsd:integer[>= 18]` no longer fail to load: `ClassAtom` now accepts any `OWLClassExpression` and `DataRangeAtom` any `OWLDataRange`. `Rule.to_string()` raises a clear `TypeError` for these, since SWRL rule syntax cannot spell anonymous predicates; `str(rule)` shows them in DL syntax. `Rule.to_string()` also prints variables in the default namespace as `?x` instead of `?swrl:x`

## [1.7.0] - 2026-11-23

### Added
- `RDFLibReasoner.instances()` has a new default engine, `engine="index"`, which indexes the graph once and evaluates class expressions with set operations, like `StructuralReasoner`. The previous behaviour, translating each expression to SPARQL and running it with rdflib, stays available as `engine="sparql"`, per call or as `RDFLibReasoner(..., engine="sparql")`. rdflib evaluates joins as nested loops, so the SPARQL engine is 10–1000× slower on the #310 benchmarks. The two engines return the same individuals, except that rdflib mis-evaluates `¬(¬A ⊔ ¬B)` and returns every individual. With the index engine, `object_property_values()` is answered from the same indexes, and `types()` no longer runs a SPARQL query for each individual (parsing it alone took ~10 ms). On Family, Ontolearn's CELOE and EvoLearner now run 2–3× faster on `RDFLibReasoner` than on `StructuralReasoner`, down from 140–200× slower for CELOE and more than an hour per problem for EvoLearner (#310)
- Extra jars can now be put on the JVM classpath, via the `OWLAPY_EXTRA_CLASSPATH` environment variable (`os.pathsep`-separated jar files/directories) or `startJVM(extra_jars=...)`, so packages building on `SyncOntology` can bring their own Java dependencies without restarting the JVM (#299)
- Extension packages can now register their jars through the `owlapy.jars` entry-point group (a no-arg callable returning jar files/directories, declared in the extension's `pyproject.toml`). `startJVM()` discovers every installed extension automatically, regardless of which code starts the JVM, so extensions no longer need their own JVM-start helper and several of them can be used together. Entry-point jars come after `extra_jars` and `OWLAPY_EXTRA_CLASSPATH`, duplicate classpath entries are dropped, and a failing entry point is skipped with a `RuntimeWarning` (#299)
- `InferredPropertyAssertionGenerator` is now an available inference type for `SyncReasoner.infer_axioms`/`infer_axioms_and_save`, enabling inferred object and data property assertions (#303)
- `RDFLibOntology.add_axiom()` now writes axioms with *complex* class expressions and data ranges (restrictions, boolean combinations, qualified and unqualified cardinalities, nominals, `ObjectHasSelf`, inverse properties inside restrictions, datatype restrictions and data `oneOf`/union/intersection/complement): `SubClassOf` (including general class axioms), `EquivalentClasses`, `DisjointClasses`, class assertions and property domains/ranges. They are serialized following the W3C OWL 2 → RDF mapping, and the OWL API reads them back unchanged. Removing such axioms is not supported yet (#310)
- `RDFLibOntology` now reads axioms with complex class expressions and data ranges back from their blank-node RDF structures: `get_tbox_axioms()` and `equivalent_classes_axioms()` include `SubClassOf`/`EquivalentClasses`/`DisjointClasses` axioms with complex operands, `get_tbox_axioms()` also reads `owl:AllDisjointClasses`, property domain/range methods return complex domains and ranges instead of logging a warning and skipping them, and `get_abox_axioms()` includes class assertions to complex classes. On Biopax, Carcinogenesis and Family it now reports exactly the class axioms the OWL API does. An axiom whose expression can't be read (e.g. one using an anonymous individual) is skipped, with one logged warning per call (#310)
- `RDFLibOntology.add_axiom()`/`remove_axiom()` now support annotation axioms: `OWLAnnotationAssertionAxiom` (an IRI subject with an IRI or literal value, e.g. `rdfs:label`/`rdfs:comment`), `OWLSubAnnotationPropertyOfAxiom` and `OWLAnnotationPropertyDomainAxiom`/`OWLAnnotationPropertyRangeAxiom`, as well as declaring an `OWLAnnotationProperty`. A custom annotation property is declared `owl:AnnotationProperty` automatically, so its assertions aren't read back as data property assertions; built-in ones such as `rdfs:label` are not declared, matching the OWL API. Anonymous individuals as subject or value raise `NotImplementedError` (#310)
- `InferredPropertyAssertionGenerator` is now also accepted by the `owlapy-serve` `/infer_axioms` endpoint (and included in `"all"`) and the `owlapy` CLI inference types, with test coverage (#303)

### Changed
- `RDFLibOntology.general_class_axioms()` now returns the general class axioms instead of raising `NotImplementedError`. Like the OWL API, it returns `SubClassOf` axioms with a complex subclass and `EquivalentClasses`/`DisjointClasses` axioms without a named operand (#310)
- The README, `markdown_docs/`, the Sphinx usage guides and `examples/` now use `RDFLibOntology`/`RDFLibReasoner` (or `SyncOntology`/`SyncReasoner`) throughout. The deprecated owlready2-backed classes are covered only by the new migration guide, `markdown_docs/10_migrating_from_owlready2.md`, which maps each one to its replacement and lists the behaviour differences to check (#310). `examples/runtime_benchmark_results.py` still benchmarks `StructuralReasoner` for the 2.0 performance comparison
- `make_kb_incomplete`, `make_kb_incomplete_ass` and `make_kb_inconsistent` (`owlapy.util_owl_static_funcs`) are now implemented with rdflib instead of owlready2, so they work without the `owlready2` extra (#310). The same `seed` now selects different statements than before. The helpers use their own random generator instead of reseeding Python's global `random` module. `make_kb_incomplete` now returns the IRIs of the removed individuals, as its `Set[str]` annotation always said; it used to return `None`. `make_kb_incomplete_ass` now removes only object and data property assertions of individuals, and `make_kb_inconsistent` skips object property assertions when the KB has no object properties instead of failing
- `save_owl_class_expressions` (`owlapy.util_owl_static_funcs`) now builds and writes its ontology with `RDFLibOntology` instead of the owlready2-backed `Ontology`, so it works without the `owlready2` extra (#310). The OWL API reads back the same equivalence axioms as before. The file no longer contains the redundant `rdfs:subClassOf owl:Thing` triples or the duplicated reverse `owl:equivalentClass` triple that owlready2 added

### Deprecated
- `AGenKG.generate_ontology()`, `OpenGraphExtractor.generate_ontology()` and `DomainGraphExtractor.generate_ontology()` take a new `ontology` argument, the ontology to fill. Without it they still build an owlready2-backed `Ontology` but now emit a `FutureWarning`: owlapy 2.0 will build an `RDFLibOntology`. Pass `ontology=RDFLibOntology("http://example.com/ontogen", load=False)` to opt in now (#310)
- Code paths that build an owlready2-backed object on the caller's behalf now emit a `FutureWarning`, which, unlike `DeprecationWarning`, Python shows by default. `create_ontology(..., with_owlapi=False)` will return an `RDFLibOntology` in 2.0, and `NIRReasoner("path")` will load an `RDFLibOntology` with an `RDFLibReasoner` fallback. `StructuralReasoner("path")` warns that it and `Ontology` are removed in 2.0. To opt in to the new behaviour now, pass an `RDFLibOntology` or `SyncOntology` yourself (#310)
- `Ontology`, `ToOwlready2` and `FromOwlready2` now emit a `DeprecationWarning` (like `StructuralReasoner` already did), and all four owlready2-backed classes now state that they will be removed in owlapy 2.0. Use `RDFLibOntology`/`RDFLibReasoner` (pure Python) or `SyncOntology`/`SyncReasoner` (OWL API) instead. The full deprecation plan is tracked in #310

### Fixed
- `owl_expression_to_sparql(..., named_individuals=True)` dropped a whole `UNION` branch holding a top-level `OWLDataAllValuesFrom` (e.g. `A ⊔ ∀ age.xsd:integer` returned only `A`'s members): the branch has no binding for the subject, so its `FILTER NOT EXISTS` ran unbound (#310)
- `RDFLibReasoner` now treats `owl:Thing` as the root of the class hierarchy and as the domain/range of a property that declares none, as `StructuralReasoner` and the OWL API reasoners do: `sub_classes(OWLThing)` returns the named classes (directly: those without a named superclass), `super_classes(C)` includes `owl:Thing`, and `object_property_domains`/`object_property_ranges`/`data_property_domains` yield `owl:Thing` instead of nothing. Ontolearn's `KnowledgeBase` crashed on the empty domains/ranges (#310)
- `AGenKG.generate_ontology()` no longer fails when owlready2 isn't installed, as with `pip install owlapy[agentic]`. It used to make every LLM call and then raise an `ImportError` while building the ontology. It now builds an `RDFLibOntology` in that case (#310)
- The `DomainGraphExtractor` example in `markdown_docs/09_api_reference.md` passed an `ontology_type` argument that `DomainGraphExtractor.generate_ontology()` doesn't accept
- Package classifiers now match `python_requires='>=3.11'`: the stale `Python :: 3.10` classifier was replaced by `Python :: 3.11` and `Python :: 3.12` (the versions tested in CI)
- Loading an ontology of 8 MB or more through the owlready2-backed `Ontology`/`StructuralReasoner` (and the `util_owl_static_funcs` helpers) could hang forever: owlready2 0.50 parses such files in a `fork`ed child process and waits for it without a timeout, and forking a process that already runs the JVM and other threads can leave that child stuck. owlapy now always has owlready2 parse local files in-process. This was the cause of the intermittent CI hangs in `test_ce_simplifier.py` on both Python 3.11 and 3.12

## [1.6.7] - 2026-10-07

### Added
- `SyncOntology` now exposes several previously Java-only OWL API methods requested in #278: `get_axioms()`/`contains_axiom()` (all axioms in the ontology, and O(1) membership checks, instead of scanning `get_abox_axioms()`/`get_tbox_axioms()`/`get_rbox_axioms()` by hand), `contains_class_in_signature()`/`contains_object_property_in_signature()`/`contains_data_property_in_signature()`/`contains_annotation_property_in_signature()`/`contains_individual_in_signature()` (each accepting either the named entity or its IRI/IRI string), `is_declared()`, and `get_punned_iris()` -- all with an `include_imports_closure` flag matching the existing `get_abox_axioms()`-style methods (#278)
- `SyncOntology.annotation_assertion_axioms(entity)` and `RDFLibOntology.annotation_assertion_axioms(entity)`, for retrieving an entity's annotations (e.g. `rdfs:label`/`rdfs:comment`) directly through owlapy's Python API instead of dropping down to the OWLAPI Java object or loading the ontology a second time with rdflib -- `get_tbox_axioms()`/`get_abox_axioms()` never surfaced annotation assertions, since OWLAPI itself doesn't categorize them as TBox/ABox/RBox. `RDFLibOntology`'s implementation recognizes the well-known annotation predicates (`rdfs:label`, `rdfs:comment`, `rdfs:seeAlso`, `rdfs:isDefinedBy`, `owl:versionInfo`, `owl:deprecated`, `owl:priorVersion`, `owl:backwardCompatibleWith`, `owl:incompatibleWith`) plus any predicate explicitly declared `rdf:type owl:AnnotationProperty` in the loaded graph (#268)
- Python-side type checks for `owlapy.iri.IRI` (`__init__`/`create`, converting bare `-O`-strippable `assert`s to clear `TypeError`/`ValueError`), `owlapy.owl_individual.OWLAnonymousIndividual` (`node_id`), and `owlapy.owl_ontology.OWLOntologyID` (`ontology_iri`/`version_iri`) -- a broader sweep beyond #271's explicitly-tracked scope, covering the same silent-Python-success-then-opaque-JVM-failure pattern for the identity type nearly every OWL entity is built from (#271)
- Python-side type checks for `owlapy.swrl` (`Variable`/`IVariable`/`DVariable`, `ClassAtom`, `DataRangeAtom`, `ObjectPropertyAtom`, `DataPropertyAtom`, `SameAsAtom`, `DifferentFromAtom`, `BuiltInAtom`, `Rule`), the last unvalidated Python-Java mapping flagged in #271. Also fixed a latent bug in `Atom.from_string`'s built-in-predicate parsing branch where a misplaced `return` inside the arg-conversion loop silently left every argument but the first as a raw, unconverted string, and non-variable arguments were wrapped as `OWLNamedIndividual` instead of `OWLLiteral` (#271)
- Python-side type checks for `owlapy.owl_data_ranges`'s `OWLNaryDataRange`/`OWLDataComplementOf`, deliberately left out of the two PRs above: operands are validated against `OWLPropertyRange` (the common base of `OWLDataRange` and `OWLClassExpression`) rather than `OWLDataRange` itself, since `owlapy.utils.nnf.NNF` deliberately reuses these constructors to wrap data-side class expressions (e.g. `OWLDataSomeValuesFrom`) during negation. This closes out the remaining scope of #271 (all Python-Java mappings now have Python-side validation)
- Python-side type checks for the `owlapy.class_expression.restriction` constructors #272 missed: `OWLObjectSomeValuesFrom`/`OWLObjectAllValuesFrom` (property/filler), `OWLObjectHasSelf` (property), `OWLObjectHasValue` (property/individual), `OWLDataCardinalityRestriction` (`OWLDataMinCardinality`/`Max`/`Exact`, cardinality/property -- its `OWLObjectCardinalityRestriction` sibling already had this from #272), `OWLDataSomeValuesFrom`/`OWLDataAllValuesFrom` (property), `OWLDataHasValue` (property/value), `OWLObjectOneOf`/`OWLDataOneOf` (element type, now raising `TypeError` instead of a bare, `-O`-strippable `assert`), `OWLDatatypeRestriction` (datatype/facet restrictions), and `OWLFacetRestriction` (facet). `owlapy.owl_data_ranges`'s `OWLNaryDataRange`/`OWLDataComplementOf` were deliberately left unchanged -- they're reused by `owlapy.utils.nnf.NNF` to wrap data-side class expressions (e.g. `OWLDataSomeValuesFrom`) during negation, not just genuine `OWLDataRange` instances, so a strict `OWLDataRange` check there would break NNF (#271)
- Python-side type checks across OWL construct constructors (`owlapy.owl_axiom`, `owlapy.class_expression`, `owlapy.owl_property`, `owlapy.owl_individual`, `owlapy.owl_datatype`, `owlapy.owl_literal`, `owlapy.namespaces`): constructing an OWL axiom/class expression/entity with an argument of the wrong type (e.g. an `OWLSubClassOfAxiom` given object properties instead of class expressions) now raises a clear `TypeError`/`ValueError` immediately, instead of succeeding silently and only failing later -- as an opaque Java exception -- once the construct is used with a JVM-backed ontology (#271, #272)
- Additional regression tests for the `owlapy.owl_axiom` type checks above, covering `OWLSubClassOfAxiom`, `OWLClassAssertionAxiom`, `OWLEquivalentClassesAxiom`, `OWLObjectPropertyAssertionAxiom`, `OWLObjectPropertyDomainAxiom`, `OWLFunctionalObjectPropertyAxiom`, and `OWLDeclarationAxiom` (#271)

### Fixed
- README logo and `markdown_docs/` links now use absolute GitHub URLs, so they render on the PyPI project page instead of 404ing (#267).
- Literals read from or written to an ontology through the OWL API now keep their XSD datatype instead of being collapsed to `xsd:double`/`xsd:integer`/`xsd:string`: `xsd:float`, `decimal`, `int`, `long`, `short`/`byte`/`unsigned*`, `date`/`dateTime`/`time` get native Python values, and every other datatype (`duration`, `g*`, binary, `anyURI`, string-derived, custom datatypes) keeps its lexical form with its own datatype. Literals of any such datatype can also be written back (previously `NotImplementedError`), language-tagged literals no longer crash with `RuntimeError: Inconsistent hierarchy` (the language tag itself is not retained), and `LongOWLDatatype` and `owl_literal.lexical_literal` were added (#292).
- `Ontology.save` now accepts the documented `"turtle"`/`"ttl"` formats (#293).
- Preserved floating-point values and consistent hashes for reordered axioms (#291).
- Corrected data universals, empty-string enumerations, datatype membership, and facet handling in SPARQL (#291).
- Consistent hashes for reordered class expressions and data ranges (#283).
- Cardinality queries count distinct values and include individuals with zero matching values (#284, #285).
- Escaped string literals in SPARQL conversion (#286).
- RDFLib retrieves individuals without explicit declarations and excludes annotations from ABox assertions (#287, #289).
- Long raw text no longer raises filesystem errors in `UniversalTextLoader` (#288).
- Sentence and paragraph chunk overlap respects `chunk_size` (#290).
- Corrected the OntoSource installation description in the README (#282).
- `SyncOntology.get_punned_iris()` raised `RuntimeError: Inconsistent hierarchy` whenever the ontology actually contained a punned IRI: `OWLAPIMapper.map_()` (a `functools.singledispatchmethod`) had no registered handler for `java.util.HashSet` -- the concrete type `getPunnedIRIs()` returns when non-empty -- so it fell through to MRO-based dispatch, which JPype's dynamic Java-class proxies can't always resolve. Registered `HashSet` directly (the same fix already applied to `LinkedHashSet` for the same underlying issue), which lets `singledispatch` hit its exact-type fast path instead (#278)

## [1.6.6] - 2026-08-05

### Added
- README's "Production-Ready Reasoning" bullets and the `markdown_docs`/`.claude/rules` reasoner docs now link out to per-reasoner sections instead of naming reasoners as plain text, and document the previously-undocumented `EBR` (Embedding-Based Reasoner) and its `NeuralOntology` counterpart, which weren't mentioned anywhere outside code docstrings. The README's "Python-native Reasoners" bullet also gained a link to `RDFLibReasoner`, which it previously omitted entirely despite being the recommended pure-Python reasoner.
- `RDFLibOntology` now implements a write API: `add_axiom()`/`remove_axiom()` (accepting a single `OWLAxiom` or an iterable) support declarations, class/object-property/data-property assertions, `SubClassOf`, `EquivalentClasses`, `DisjointClasses`, sub-property axioms, property domain/range axioms, and the property characteristic axioms (Functional/InverseFunctional/Symmetric/Asymmetric/Transitive/Reflexive/Irreflexive) between/on *named* entities -- axiom types or complex (blank-node) expressions it can't represent raise `NotImplementedError` naming what's supported. Adding an axiom auto-declares any entity it references that isn't already declared, so it's immediately visible to the read API. `save()` serializes via rdflib's own writer (`document_format` accepts rdflib's native format names plus the OWL-API-style aliases `Ontology`/`SyncOntology`'s `save()` already use). `RDFLibOntology(iri, load=False)` now creates a blank ontology at the given IRI instead of raising `NotImplementedError` (#205)
- `RDFLibOntology`/`RDFLibReasoner` are now documented and repositioned as the actively-maintained, owlready2/JVM-free path (`markdown_docs/02_core_concepts.md`, `05_reasoning.md`, `09_api_reference.md`, `.claude/rules/reasoning.md`, `.claude/rules/ontology-management.md`), including a previously-missing `RDFLibOntology` entry in the API reference and a correction of `SyncOntology`'s documented backend (Java OWL API, not owlready2). `StructuralReasoner`/`Ontology` (owlready2-backed) are now explicitly marked legacy, pointing at `RDFLibReasoner`/`RDFLibOntology` (#205). Constructing a `StructuralReasoner` now emits a `DeprecationWarning`.
- `RDFLibOntology` now implements its full read API: `classes_in_signature`, `data_properties_in_signature`, `object_properties_in_signature`, `properties_in_signature`, `individuals_in_signature`, `get_abox_axioms_between_individuals`, `get_abox_axioms_between_individuals_and_classes`, `equivalent_classes_axioms`, `data_property_domain_axioms`/`range_axioms`, `object_property_domain_axioms`/`range_axioms`, and `get_ontology_id`, plus `__eq__`/`__hash__`/`__repr__` (previously hard stubs raising `NotImplementedError`). `general_class_axioms()` still raises `NotImplementedError`, since it would require reconstructing complex class expressions from blank-node RDF structures, which this triple-based loader does not support. The write API (`add_axiom`/`remove_axiom`/`save`) remains unimplemented.
- CI step in `.github/workflows/test.yml` that fails the build if `owlapy/__init__.py`'s `__version__` and `setup.py`'s `version=` disagree, enforcing the dual-source-of-truth documented in `CLAUDE.md` (IMPROVEMENTS.md 5.2)
- The ontology generation pipeline now supports (#219):
  - `rdfs:label` annotations, deterministically computed from entity IRIs
  - `rdfs:comment` annotations, generated via LLM
- Test coverage for `TextChunker` and `DomainExamplesCache` in `agen_kg` (#224)
- `OWLAnonymousIndividual` class for representing anonymous (blank-node) individuals, with a `NodeID` helper for node-id generation/normalization, and OWLAPI bridge mapping so anonymous individuals no longer break `get_abox_axioms()`/class/property assertion retrieval (#217)
- `owlapy.marked_entity_generator_converter`: `QueryGenerator` (subclass of `Owl2SparqlConverter`) and `owl_expression_to_class_query`/`owl_expression_to_negated_class_query`/`owl_expression_to_property_query` helpers, which generate SPARQL queries that *discover* classes/properties (with positive/negative hit counts) at a marked position in a class expression, ported from DL-Learner's Java `Suggestor`. Backs PruneCEL's oracle-based refinement operator.
- `axiom.signature()` / `class_expression.signature()`, returning the set of named entities (classes, object/data properties, individuals, datatypes) referenced by an `OWLAxiom`/`OWLClassExpression`/`OWLDataRange`, via the new `owlapy.utils.SignatureExtractor`. Covers all class expression/data range constructs and every `OWLAxiom` subtype, including property characteristics, sub-property/property-chain axioms, has-key, disjoint union, datatype definition, (un)equal individuals, and annotation axioms (#230, #231)
- `SyncOntology.get_prefixes()`/`set_prefix()`/`remove_prefix()` for declaring, modifying and removing prefix -> namespace IRI mappings, honoured by `save()` for both OWL API–backed formats (RDF/XML, OWL/XML, Turtle, Functional Syntax, Manchester Syntax) and rdflib-backed formats (Turtle, N3, TriG, JSON-LD) (#229)
- `DLSyntaxParser`/`ManchesterOWLSyntaxParser` (and `dl_to_owl_expression`/`manchester_to_owl_expression`) now resolve prefixed names (`prefix:localName`), via a `prefixes` argument; `owl:`, `rdf:`, `rdfs:` and `xsd:` are resolved out of the box and an empty prefix (`:localName`) falls back to the parser's default namespace (#229)
- `RDFLibReasoner` now implements the full `AbstractOWLReasoner` interface: `sub/super_object_properties`, `sub/super_data_properties`, `data_property_domains`, `object_property_domains`, `object_property_ranges`, `equivalent_object_properties`, `equivalent_data_properties`, `disjoint_object_properties`, `disjoint_data_properties`, `different_individuals`, and `data_property_values` (previously hard stubs returning `iter([])`), including support for both pairwise and RDF-list-based (`owl:AllDisjointProperties`/`owl:AllDifferent`) axiom forms. Brings it to parity with `StructuralReasoner` without owlready2's punning-related crashes (#242, #205)
- `RDFLibReasoner` constructor gains `negation_default` (open- vs closed-world handling of `OWLObjectComplementOf` in `instances()`) and `sub_properties` (whether `instances()` also matches individuals connected via a sub-property of the property used in a restriction), matching `StructuralReasoner`'s equivalent constructor parameters (#242)
- `owl_expression_to_sparql`/`Owl2SparqlConverter` gain optional `negation_default`, `sub_property_resolver`, `inverse_property_resolver`, and `subclass_resolver` parameters backing `RDFLibReasoner`'s corresponding always-on/opt-in behaviors; default behavior for existing callers is unchanged (#242)
- `owl_expression_to_sparql`/`Owl2SparqlConverter` now translate `OWLDataIntersectionOf`, `OWLDataUnionOf`, and `OWLDataComplementOf` data ranges (previously unimplemented, raising `NotImplementedError`) (#242)
- `Ontology.get_abox_axioms()`, `get_tbox_axioms()`, `get_abox_axioms_between_individuals()`, and `get_abox_axioms_between_individuals_and_classes()` (the owlready2-backed ontology class) are now implemented instead of raising `NotImplementedError("will be implemented in future")`. `get_tbox_axioms()` returns class declarations, `SubClassOf` (including general class axioms), `EquivalentClasses`, and `DisjointClasses` axioms; `get_abox_axioms()` returns class assertions plus object- and data-property assertions (#205)

### Changed
- `owlready2` is now an optional install extra (`pip install owlapy[owlready2]`) rather than a hard dependency of `pip install owlapy` (#205). It backs only the legacy `Ontology`/`StructuralReasoner` classes and a couple of `util_owl_static_funcs` helpers (`make_kb_incomplete`/`make_kb_incomplete_ass`/`make_kb_inconsistent`) -- `owlapy`, `owl_ontology.py`, `owl_reasoner.py`, `owl_reasoner_rdflib.py`, and `util_owl_static_funcs.py` all import fine without it now, via a lazy-loading shim (`owlapy/_lazy_owlready2.py`) that makes `owlready2`-typed annotations/module-level references resolve harmlessly; only actually constructing/calling owlready2-backed functionality without it installed raises a clear `ImportError` pointing at the extra. `RDFLibOntology`/`RDFLibReasoner`/`SyncOntology`/`SyncReasoner` are unaffected either way. `owlready2` remains in the `dev`/`all` extras so the test suite still exercises the owlready2-backed classes.
- `owlready2` dependency in `setup.py` gains an upper bound (`>=0.40,<0.51`), pinned to the version this release's `StructuralReasoner`/`Ontology` code paths and their punning workarounds (#236, #242) were actually verified against, so a future owlready2 release can't silently reintroduce breakage in the legacy owlready2-backed classes before it's been checked.
- `examples/runtime_benchmark_results.py` rewritten: now materializes each reasoner's result (`set(reasoner.instances(ce))`) before recording its runtime -- previously `StructuralReasoner`'s column measured only generator-creation time, not real evaluation, since `StructuralReasoner.instances()`'s underlying `_instances()` is a generator function that was never actually iterated by the benchmark, making its numbers ~10-100x faster than reality (confirmed: 0.0007s unmaterialized vs 0.0067s materialized for the same query). Also adds: a script-level hard timeout (`--timeout_seconds`, default 1000s) enforced via a daemon-thread wrapper independent of each reasoner's own `timeout` support, so no single class expression can block the whole benchmark -- timed-out cells are reported as `TIMEOUT(>Ns)` rather than a misleading elapsed time (note: `StructuralReasoner.instances(timeout=...)` and `RDFLibReasoner.instances(timeout=...)` don't actually enforce anything themselves -- only `SyncReasoner`'s does -- this is why the script-level wrapper exists); `RDFLibReasoner` added as a benchmarked reasoner; removal of a `global sync_reasoners` mutation that silently emptied the reasoner list for later `record_runtime()` calls in the same process after a `single_reasoner="StructuralReasoner"` call; and timestamped progress logging (`[HH:MM:SS] <reasoner>: i/n done (Xs) -- <class expression>`) for each reasoner/class-expression pair, since some individual Carcinogenesis queries (e.g. HermiT) take tens of minutes with no other indication of progress.
- README's "Reasoners Runtime Benchmark" tables refreshed with numbers from the rewritten `examples/runtime_benchmark_results.py`: adds an `RDFLibReasoner` column, corrects `StructuralReasoner` numbers per the materialization fix above, marks timed-out cells as `TIMEOUT(>1000s)` instead of a misleading elapsed time (two Carcinogenesis/HermiT cells and one Carcinogenesis/RDFLibReasoner cell hit this), and adds a note on each reasoner's closed-/open-world semantics linking to `markdown_docs/05_reasoning.md`'s reasoner comparison table.
- `markdown_docs/05_reasoning.md`'s reasoner comparison table now documents each reasoner's world assumption (closed- vs open-world) and adds explicit guidance: use `RDFLibReasoner` for closed-world/complete-data use cases, `SyncReasoner` with `HermiT` for open-world/incomplete-data use cases requiring real OWL 2 DL entailment, and avoid `StructuralReasoner` for new closed-world code in favor of `RDFLibReasoner`.
- `owlapy/utils.py` (1989 LOC) is now the package `owlapy/utils/`, split by concern into `similarity.py`, `length.py`, `ordering.py`, `nnf.py`, `simplify.py`, `signature.py`, and `cache.py`. `owlapy.utils`'s `__init__.py` re-exports every name that was genuinely part of `owlapy.utils`'s own API, plus `HasFiller`/`HasCardinality`/`HasOperands`/`OWLDataOneOf` since downstream code (e.g. Ontolearn's `tree_learner.py`) imports those from here specifically even though they're defined elsewhere; other names only reachable from the old flat module as a side effect of *its own* unrelated top-level imports (stdlib `typing` names, or other OWL entity/axiom classes) are not re-exported -- import those from their own module (IMPROVEMENTS.md 1.2)
- `RDFLibReasoner` ontology ingestion no longer touches `owlready2`/the JVM for its most common inputs: a `str` path is now parsed directly into an `rdflib.Graph` (via `RDFLibOntology`), and an `RDFLibOntology` instance has its `.rdflib_graph` reused directly instead of being round-tripped through `.save()` + reparse. Previously a `str` path was routed through `SyncOntology`, starting the JVM unconditionally. `Ontology`/`SyncOntology` inputs keep the existing save-then-reparse path for back-compat (#205)
- Core library now emits diagnostics through the standard `logging` module instead of `print()`. Progress/status messages log at `INFO`, recoverable issues at `WARNING`, and low-level dumps at `DEBUG`, across `owl_ontology.py`, `owl_reasoner.py`, `render.py`, `utils.py`, and `util_owl_static_funcs.py`. A `NullHandler` is attached to the top-level `owlapy` logger so nothing is printed unless the host application configures logging (opt in via `logging.getLogger("owlapy").setLevel(logging.INFO)`).
- The `agen_kg` LLM pipeline now also logs through the `logging` module instead of `print()`. The existing `enable_logging` flag keeps its meaning: when set, progress messages are emitted via per-module loggers under `owlapy.agen_kg` and a console handler is attached so output stays visible without extra configuration; `except`-block diagnostics now use `logger.exception(...)` and include tracebacks. Host applications that configure logging themselves can control verbosity via the `owlapy` logger hierarchy.
- Added `IMPROVEMENTS.md`, a prioritized plan of readability, performance, documentation, and feature improvements for the library
- Ignored generated/scratch artifacts (`demo.owl`, `inferred_axioms_ontology.owl`, `iris_dataset.csv`, `tests/saved_formats/`) that examples and tests write to the repo root
- `class_expression/restriction.py`'s 10 repeated `# @TODO: CD: property shows the in-built function` comments consolidated into a single module-level docstring note; removed a stray, obsolete `# TODO: XXX` in `owl_axiom.py` whose actual gap is already documented in `signature()`'s docstring (IMPROVEMENTS.md 1.1)

### Fixed
- `SyncReasoner.equivalent_data_properties()` no longer always raises `AttributeError` (#237). It called `self._owlapi_reasoner.getEquivalentDataProperties(...)`, but that returns an OWLAPI `Node<OWLDataProperty>` (old-style API), not a `java.util.stream.Stream`, and `mapper.to_list()` unconditionally calls `.collect(Collectors.toList())`, which `Node` doesn't have. Now calls the Stream-returning `equivalentDataProperties(...)`, matching the correct pattern already used by `equivalent_object_properties()`.
- `StructuralReasoner.instances(ce, timeout=...)` now genuinely enforces its timeout instead of silently never triggering (#260). Two compounding bugs: (1) `_instances()` was a generator function, so `run_with_timeout()` only ever timed how long it took to *create* the generator (near-instant) -- the real work (`_find_instances()`) only ran once the caller iterated the result, outside the timeout-protected region; `_instances()` now returns eagerly. (2) `run_with_timeout()` used `with ThreadPoolExecutor() as executor:`, whose `__exit__` calls `shutdown(wait=True)` unconditionally, so even a caught `TimeoutError` still blocked the caller for the full task duration before returning -- it now calls `shutdown(wait=False)` explicitly. A reasoner that hasn't finished within the timeout now returns an empty result promptly instead of either ignoring the timeout entirely or blocking for the full duration anyway.
- `OWLEquivalentClassesAxiom.contains_owl_nothing()`/`contains_owl_thing()` no longer always raise `TypeError`. `OWLNothing`/`OWLThing` are singleton `OWLClass` *instances*, not types, so `isinstance(ce, OWLNothing)`/`isinstance(ce, OWLThing)` was invalid for any input; both methods now compare via `==` against the singletons (#237)
- `OWLDisjointUnionAxiom.get_owl_equivalent_classes_axiom()` no longer always raises `TypeError`. It called `OWLEquivalentClassesAxiom(self._cls, OWLObjectUnionOf(self._class_expressions))` with two positional args, but `OWLEquivalentClassesAxiom.__init__` expects a single `class_expressions: List[...]`; it now passes `[self._cls, OWLObjectUnionOf(self._class_expressions)]` (#237)
- `RDFLibOntology.get_tbox_axioms()`/`get_abox_axioms()` no longer crash on real-world ontologies: previously any annotation on a class (`rdfs:label`, `rdfs:comment`, ...) raised `NotImplementedError` from `get_tbox_axioms()`, and any individual with an rdf:type target that wasn't independently declared `owl:Class`, or an object-property target that wasn't independently declared `owl:NamedIndividual`, raised `RuntimeError`/`NotImplementedError` from `get_abox_axioms()` — even though neither omission makes the underlying RDF invalid OWL. Both methods now compare rdflib terms directly instead of doing fragile string-matching on `n3()`-serialized predicate IRIs, silently skip predicates that aren't TBox structure, and no longer require independent declarations to represent a class/object-property assertion. `get_tbox_axioms()` also now returns `OWLDisjointClassesAxiom`s (`owl:disjointWith`), which it previously didn't recognize at all. Verified against every ontology under `KGs/` (father, family-benchmark, biopax, carcinogenesis, mutagenesis, lymphography, nctrer) with no exceptions.
- `RDFLibOntology.get_abox_axioms()` no longer raises `NotImplementedError` on individuals with literal-valued (data property) assertions; it now yields a proper `OWLDataPropertyAssertionAxiom` instead.
- `SyncReasoner`'s Java-level timeout helper (`_execute_with_java_timeout`, backing `has_consistent_ontology()`, `is_entailed()`, `is_satisfiable()`, `unsatisfiable_classes()`) waited in **milliseconds** instead of the documented **seconds**, so the default `timeout=1000` only gave the JVM ~1 real second before raising `TimeoutError` — a flaky failure under any CI/machine load. Now correctly waits `timeout` seconds.
- `StructuralReasoner.object_property_values()` no longer crashes with `AttributeError: 'Or' object has no attribute 'iri'` on ontologies that illegally pun an entity as multiple property types (e.g. `KGs/Biopax/biopax.owl`, where `glycolysis#DELTA-G` is declared as both `owl:ObjectProperty` and `owl:AnnotationProperty`). owlready2's load-time punning repair can make values of unrelated properties come back as internal class-expression nodes (`owlready2.Or`) instead of individuals; these are now skipped with a warning (emitted once per property) that points at the punning as the root cause, instead of crashing or silently dropping values (#242, supersedes #236)
- `owl_expression_to_sparql` no longer requires individuals to be explicitly asserted `rdf:type owl:Thing` when `OWLThing` is used as a nested filler (e.g. `∃r.⊤`), which previously made such queries wrongly return no results; also fixes `RDFLibReasoner.instances(OWLThing)`, which now returns `individuals_in_signature()` instead of an always-empty SPARQL query (#242)
- `RDFLibReasoner.instances(SomeClass)` (and every named-class membership check inside a larger expression) previously silently returned too few results whenever `SomeClass` had subclasses and individuals were typed only at the leaf level (confirmed on `KGs/Mutagenesis/mutagenesis.owl`'s `Atom` class, 64 subclasses, 0 direct matches). Now expands to the full subclass closure via a bounded SPARQL `VALUES` clause (#242)
- `OWLObjectInverseOf` is now entailed via a declared `owl:inverseOf` axiom even when the inverse property has no physically-asserted triples of its own, in both `RDFLibReasoner.instances()` and `object_property_values()` (#242)
- `OWLObjectMaxCardinality` (and any cardinality restriction with `cardinality=0`) no longer times out on non-trivial ontologies. The `FILTER NOT EXISTS`/`OPTIONAL` pattern needed to detect "zero matching relations" is evaluated by rdflib's SPARQL engine as an expensive per-candidate correlated check; this is now computed set-theoretically in Python using only the fast, uncorrelated `OWLObjectMinCardinality` path (#242)
- Corrupted (mojibake) emoji in the README "Documentation" and "Examples" section headers, and stale version badges (now 1.6.6)
- Guarded `rdfs:comment` batch generation against LLM call failures, so a single failed batch no longer aborts the whole ontology generation pipeline (#223)
- Fixed an infinite loop in `TextChunker`'s fixed-size chunking strategy that could occur with `overlap > 0` once the cursor reached the end of the text (#224)
- `map_datarange` now degrades gracefully to the top datatype instead of raising `ValueError` on unrecognized data-range fillers (e.g. `owl:Thing` used where a datatype is expected), so a single malformed axiom no longer aborts hierarchy traversal in `super_classes`/`sub_classes`/`object_property_ranges` (#225, #226)
- `OWLLiteral((year, month), GYearMonthOWLDatatype)` / `OWLLiteral((month, day), GMonthDayOWLDatatype)` no longer always raise `ValueError` on tuple input; `_OWLGDatesInterface.__init__` was unconditionally falling through to its string-parsing branch's `else: raise ValueError(...)` for any non-string value, including tuples it had just validated as length-2. Only string input (e.g. `"2020-05"`) worked before this fix. (#237)

## [1.6.5] - 2026-05-26

### Added
- Timeout support for `SyncReasoner.instances()` method with configurable timeout parameter (default: 1000 seconds)
- Timeout support for `create_axiom_justifications()` method with cooperative cancellation via Java thread interruption
- Timeout support for `create_laconic_axiom_justifications()` method
- Java ExecutorService-based timeout mechanism for proper interruption of Java reasoning tasks
- Comprehensive test suite for timeout functionality in `tests/test_reasoner_timeout.py`
- CHANGELOG.md to track version history
- CONTRIBUTING.md with contributor guidelines
- CODE_OF_CONDUCT.md for community standards
- Pre-commit hooks configuration via .pre-commit-config.yaml
- Type hints support with py.typed marker
- mypy configuration for static type checking

### Changed
- Updated dependency version constraints for better compatibility
- Improved CI/CD pipeline with coverage reporting
- Modernized Python packaging configuration
- Reorganized Copilot agent files under .github/agents/owlapy/
- Refactored reasoning methods to use shared single-threaded Java executor to prevent "ExtensionManager is not reentrant" errors

### Fixed
- Resolved merge conflicts with develop branch maintaining timeout functionality
- Fixed import ordering to comply with ruff linting standards
- Resolved Python version inconsistencies in documentation and setup
- Fixed coverage report generation in CI pipeline
- Prevented concurrent Java thread access issues in HermiT and other reasoners

## [1.6.4] - 2025-05-20

### Added
- Automated ontology generation (AGen-KG) with LLM-powered knowledge extraction
- DomainGraphExtractor and OpenGraphExtractor for scalable KG generation
- Support for chunking and merging strategies for large documents
- Enhanced documentation with comprehensive examples

### Changed
- Updated dependencies to latest stable versions
- Improved class expression simplification algorithms
- Enhanced SPARQL conversion capabilities

### Fixed
- Various bug fixes in ontology reasoning
- Improved error handling in OWLAPI adaptor

## [1.6.3] - Earlier Release

### Added
- Contrastive explanation support
- Justification creation for axioms
- Embedding-based reasoner (EBR)

### Changed
- Performance optimizations for structural reasoner
- Enhanced SWRL rule support

## [1.6.2] - Earlier Release

### Added
- Class expression simplification utilities
- Neural ontology support
- Extended SPARQL conversion features

## [1.6.1] - Earlier Release

### Added
- Support for Python 3.11
- Enhanced synchronization with Java reasoners
- Improved ontology management capabilities

## [1.6.0] - Earlier Release

### Added
- SyncOntology class for thread-safe ontology operations
- Support for multiple OWL reasoners (HermiT, Pellet, JFact, Openllet, ELK)
- CSV to RDF knowledge graph conversion
- Command-line interface for ontology reasoning

### Changed
- Major refactoring of ontology API
- Improved class expression handling

---

## How to Update This Changelog

When making changes:

1. Add entries under `[Unreleased]` section
2. Use categories: `Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, `Security`
3. Before release, move `[Unreleased]` items to new version section with date
4. Follow format: `- Description of change (#PR-number if applicable)`

Example:
```markdown
## [1.6.5] - 2025-06-15

### Added
- New feature X for better ontology handling (#123)

### Fixed
- Bug in reasoner initialization (#124)
```
