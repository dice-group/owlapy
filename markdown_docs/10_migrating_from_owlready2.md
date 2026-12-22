# Migrating from owlready2

owlapy's owlready2-backed classes are **deprecated and removed in owlapy 2.0** (tracked in
[#310](https://github.com/dice-group/owlapy/issues/310)). This page lists their replacements.

Why they are going away: owlready2 caused intermittent hangs when it parsed large files (it
forks a parser process and waits for it without a timeout), and some of its correctness bugs
(general class axioms, equivalent object properties) can't be fixed on owlapy's side. The
replacements below cover the same functionality without owlready2.

## What is deprecated

| Deprecated (removed in 2.0) | Warning today |
|---|---|
| `owlapy.owl_ontology.Ontology` | `DeprecationWarning` on construction |
| `owlapy.owl_reasoner.StructuralReasoner` | `DeprecationWarning` on construction; `FutureWarning` when given a path |
| `owlapy.owl_ontology.ToOwlready2` / `FromOwlready2` | `DeprecationWarning` on construction |
| `create_ontology(iri)` / `create_ontology(iri, with_owlapi=False)` | `FutureWarning`: returns `RDFLibOntology` in 2.0 |
| `NIRReasoner("path", ...)` | `FutureWarning`: loads an `RDFLibOntology` in 2.0 |
| The `owlready2` install extra (`pip install owlapy[owlready2]`) | removed in 2.0 |

Python hides `DeprecationWarning` outside `__main__` by default. To see every warning your code
triggers, run it with `python -W default::DeprecationWarning ...`.

## Mapping

| Before | After |
|---|---|
| `Ontology(path)` | `RDFLibOntology(path)` (pure Python), or `SyncOntology(path)` if you need OWL API features |
| `Ontology(iri, load=False)` | `RDFLibOntology(iri, load=False)` |
| `create_ontology(iri)` | `RDFLibOntology(iri, load=False)`, or `create_ontology(iri, with_owlapi=True)` for a `SyncOntology` |
| `StructuralReasoner(onto)` | `RDFLibReasoner(onto)` (pure Python), or `SyncReasoner(onto, reasoner="HermiT")` for complete OWL 2 DL reasoning |
| `StructuralReasoner("path")` | `RDFLibReasoner(RDFLibOntology("path"))`, or `RDFLibReasoner("path")` |
| `NIRReasoner("path", ...)` | `NIRReasoner(RDFLibOntology("path"), ...)` (its fallback is then an `RDFLibReasoner`) |
| `Ontology(..., world_store=...)` | none; persist with `RDFLibOntology.save()` and load the file again |
| `StructuralReasoner.reset()` / `reset_and_disable_cache()` | construct a new reasoner, or pass `class_cache=False` / `property_cache=False` |
| `ToOwlready2` / `FromOwlready2` | none; use owlapy objects directly, or `owlapy.owlapi_mapper` for OWL API objects |

`RDFLibReasoner` takes the same keyword arguments as `StructuralReasoner`: `class_cache`,
`property_cache`, `negation_default` and `sub_properties`. `StructuralReasoner`'s
`expression_cache_size` (see [Caching in `StructuralReasoner`](#caching-in-structuralreasoner))
has no counterpart; drop it when you switch.

### Before

```python
from owlapy.owl_ontology import Ontology
from owlapy.owl_reasoner import StructuralReasoner
from owlapy.class_expression import OWLClass

onto = Ontology("KGs/Family/family-benchmark_rich_background.owl")
reasoner = StructuralReasoner(onto, negation_default=True)
males = set(reasoner.instances(OWLClass("http://www.benchmark.org/family#Male")))
```

### After

```python
from owlapy.owl_ontology import RDFLibOntology
from owlapy.owl_reasoner_rdflib import RDFLibReasoner
from owlapy.class_expression import OWLClass

onto = RDFLibOntology("KGs/Family/family-benchmark_rich_background.owl")
reasoner = RDFLibReasoner(onto, negation_default=True)
males = set(reasoner.instances(OWLClass("http://www.benchmark.org/family#Male")))
```

Neither version needs the JVM or `stopJVM()`.

## Differences to check

- **Complex TBox axioms.** `RDFLibOntology` reads and writes axioms with complex class
  expressions (e.g. `A ⊑ ∃r.B`, `∃r.B ⊑ C`). `general_class_axioms()` follows the OWL API's
  definition, so it also returns `EquivalentClasses`/`DisjointClasses` axioms without a named
  operand, which `Ontology` never did. An axiom using an anonymous individual is skipped with a
  logged warning.
- **Removing complex axioms.** `RDFLibOntology.remove_axiom()` raises `NotImplementedError` on an
  axiom with a complex operand.
- **Annotations.** `RDFLibOntology` reads and writes annotation assertions (e.g. `rdfs:label`,
  `rdfs:comment`) on IRIs, with IRI or literal values. Anonymous individuals as subject or value
  aren't supported, and annotations *on axioms* are dropped. Use `SyncOntology` for those.
- **Methods without a replacement.** `Ontology.get_original_iri()` and
  `StructuralReasoner.get_instances_from_owl_class()` have no counterpart.
- **Ontology changes after construction.** `RDFLibReasoner` takes a snapshot of the ontology when
  it is constructed. If you call `onto.add_axiom()`/`remove_axiom()` afterwards, call
  `reasoner.flush()` before the next query. `StructuralReasoner` read the live owlready2 world.
- **Reasoning results.** `RDFLibReasoner` is closed-world like `StructuralReasoner`, and
  `tests/test_rdflib_reasoner_structural_parity.py` runs `StructuralReasoner`'s test assertions
  against it. It is not bug-for-bug compatible: for example, it has no circular
  `sub_classes()`/`super_classes()` dependency, and that test file documents the known remaining
  gap. Compare results on your own data when you switch.
- **AGenKG.** `AGenKG.generate_ontology()` (via `DomainGraphExtractor`/`OpenGraphExtractor`)
  still builds an owlready2-backed `Ontology` by default and emits a `FutureWarning`. Pass
  `ontology=RDFLibOntology("http://example.com/ontogen", load=False)` to opt in to owlapy 2.0's
  default now. Without owlready2 installed it already uses an `RDFLibOntology`.

## Caching in `StructuralReasoner`

Until you migrate, this is how `StructuralReasoner` caches retrieval results. With
`class_cache=True` (the default) it keeps:

| Cache | Holds | Bound |
|-------|-------|-------|
| Named classes | instances of each `OWLClass` | unbounded |
| All individuals | the set of all named individuals, needed by every `¬C`, `∀r.C` and `≤n r.C` | one set |
| Expression memo | instances of complex class expressions, including the nested sub-expressions visited during retrieval | `expression_cache_size` entries (default 1024), least recently used evicted first |

The expression memo pays off when many related expressions are retrieved, as concept learners
do (Ontolearn's EvoLearner fits about 4× faster on Mutagenesis and Carcinogenesis). Each entry
holds a frozenset of individuals, so memory grows with ontology size: about +60 to +100 MB at the
default size on ontologies with 14k–22k individuals.

```python
StructuralReasoner(onto, expression_cache_size=256)  # smaller memo
StructuralReasoner(onto, expression_cache_size=0)    # memo off (other caches stay on)
StructuralReasoner(onto, class_cache=False)          # no retrieval caches at all
reasoner.reset()                                     # free the caches; they stay enabled
```

**Lifecycle and invalidation.** Caches are keyed by structural equality of class expressions.

- Modifying the ontology through `add_axiom()`/`remove_axiom()` sets `is_modified`. The next
  retrieval then clears all caches and **disables caching for the lifetime of the reasoner**
  (`reset_and_disable_cache()`). Create a new reasoner to cache again.
- `reset()` clears the caches but keeps them enabled.
- Edits made directly through owlready2 objects (e.g. `world[iri].is_a.append(...)`) do not set
  `is_modified` and are **not detected**: cached results stay stale until you call `reset()`.

## Related

- [Ontology Management](03_ontology_management.md)
- [Reasoning](05_reasoning.md)
- [API Reference](09_api_reference.md)
