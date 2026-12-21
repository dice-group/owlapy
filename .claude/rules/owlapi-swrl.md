---
paths:
  - "owlapy/swrl.py"
  - "owlapy/owlapi_mapper.py"
  - "owlapy/owlapi_dlsyntax.py"
  - "owlapy/static_funcs.py"
  - "tests/test_swrl.py"
  - "tests/test_owlapi_dlsyntax.py"
  - "tests/test_owlapi_mapper.py"
---

# OWLAPI Bridge and SWRL Rules

## JVM Lifecycle

```python
from owlapy.static_funcs import startJVM, stopJVM
startJVM()   # optional: SyncOntology starts it automatically when needed
stopJVM()    # call when done with OWLAPI-backed operations
```

```python
from owlapy.owl_ontology import SyncOntology

onto = SyncOntology("http://example.org/family/ontology", load=False)  # starts JVM as needed
```

## SWRL

`Rule` is an `OWLLogicalAxiom`; `SyncOntology.add_axiom()` maps it to OWLAPI's core SWRL model (no SWRLAPI dependency).
The mapper supports class, object/data property, data-range, built-in, same-individual and different-individual atoms.
Use the context's `IVariable`/`DVariable` atom positions to preserve OWLAPI's shared SWRL-variable representation.

```python
from owlapy.class_expression import OWLClass
from owlapy.iri import IRI
from owlapy.owl_axiom import OWLClassAssertionAxiom, OWLObjectPropertyAssertionAxiom
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_ontology import SyncOntology
from owlapy.owl_property import OWLObjectProperty
from owlapy.owl_reasoner import SyncReasoner
from owlapy.static_funcs import stopJVM
from owlapy.swrl import Rule, ClassAtom, ObjectPropertyAtom, IVariable

ns = "http://example.org/family#"
try:
  onto = SyncOntology(ns + "ontology", load=False)

  person = OWLClass(ns + "Person")
  parent = OWLClass(ns + "Parent")
  has_child = OWLObjectProperty(ns + "hasChild")
  alice = OWLNamedIndividual(ns + "alice")
  bob = OWLNamedIndividual(ns + "bob")
  x = IVariable(IRI.create(ns, "rule-x"))
  y = IVariable(IRI.create(ns, "rule-y"))

  rule = Rule([ClassAtom(person, x), ObjectPropertyAtom(has_child, x, y)], [ClassAtom(parent, x)])
  onto.add_axiom([
    OWLClassAssertionAxiom(alice, person),
    OWLObjectPropertyAssertionAxiom(alice, has_child, bob),
    rule,
  ])

  # Reasoners must be created after the rule has been added.
  with SyncReasoner(onto, reasoner="HermiT") as reasoner:
    assert set(reasoner.instances(parent)) == {alice}

  onto.save("family-with-rules.owl")
  assert list(SyncOntology("family-with-rules.owl").get_swrl_rules()) == [rule]
finally:
  stopJVM()
```

### Prefix-aware parsing

```python
from owlapy.swrl import Rule

rule = Rule.from_string(
    "fam:People(?p) -> schema:Person(?p)",
    prefixes={"fam": "http://example.org/family#", "schema": "https://schema.org/"},
)
serialized = rule.to_string({"fam": "http://example.org/family#", "schema": "https://schema.org/"})
assert Rule.from_string(serialized, prefixes={"fam": "http://example.org/family#", "schema": "https://schema.org/"}) == rule
```

`prefixes` is a prefix-to-namespace mapping (with or without trailing `:`). The legacy `namespace` argument remains
the default for unprefixed local names. `xsd:` and `swrlb:` are predefined. Data-property names still need to be
identified with `dp_predicates=[...]`, since a predicate's spelling alone cannot distinguish object/data properties.
For parsers built around an ontology, use `onto.get_prefixes()` as the `prefixes` mapping when it contains the desired
prefixes. Use `rule.to_string(prefixes)` for lossless rendering: matching IRIs use QNames, and unmatched IRIs plus
variable IRIs outside the default `swrl#` namespace use a QName or `<absolute-IRI>` token (`?x` stays `?x`).
`ClassAtom`/`DataRangeAtom` accept any class expression/data range, but `to_string()` raises `TypeError` for anonymous
predicates (SWRL rule syntax cannot spell them); `str(rule)` displays them in DL syntax. `str(rule)` remains a compact display form and only
prints local names, so it is not safe for mixed namespaces or round-tripping.

Use `onto.get_swrl_rules()` to retrieve SWRL rules; they are not TBox axioms. `axiom.body` and `axiom.head` are lists.
`OWLAPIMapper` can also map a rule or any supported SWRL atom to/from its OWLAPI counterpart.

## Constraints

- OWLAPI-backed SWRL insertion/retrieval and reasoning use `SyncOntology`/`SyncReasoner`; `RDFLibOntology`,
  `RDFLibReasoner`, and structural reasoners do not execute SWRL rules
- `HermiT` and `Openllet` are covered by integration tests for simple class/object-property rules; support for built-ins
  and other rule constructs depends on the selected reasoner
- Variable IRIs must be unique within a rule; variables are rule-scoped, so the same IRI may be reused in another rule
- Use `IVariable` for individual/object arguments and `DVariable` for data arguments. OWLAPI represents both as
  `SWRLVariable`; the mapper restores their owlapy subtype from the containing atom's argument position
- `stopJVM()` is process-wide; call it only when the application is finished with all OWLAPI-backed operations
