import pytest

from owlapy.class_expression import OWLClass
from owlapy.owl_axiom import (
    OWLClassAssertionAxiom,
    OWLDisjointClassesAxiom,
    OWLObjectPropertyAssertionAxiom,
)
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_ontology import SyncOntology
from owlapy.owl_property import OWLObjectProperty
from owlapy.owl_reasoner import SyncReasoner
from owlapy.swrl import ClassAtom, IVariable, ObjectPropertyAtom, Rule


@pytest.mark.parametrize("reasoner_name", ["HermiT", "Openllet"])
def test_swrl_rule_add_retrieve_serialize_and_reason(tmp_path, reasoner_name):
    namespace = "http://example.org/swrl-integration#"
    source = OWLClass(namespace + "Source")
    target = OWLClass(namespace + "Target")
    related = OWLObjectProperty(namespace + "related")
    subject = OWLNamedIndividual(namespace + "subject")
    object_ = OWLNamedIndividual(namespace + "object")
    x = IVariable(namespace + "rule-variable-x")
    y = IVariable(namespace + "rule-variable-y")

    ontology = SyncOntology(namespace + "ontology", load=False)
    rule = Rule(
        [ClassAtom(source, x), ObjectPropertyAtom(related, x, y)],
        [ClassAtom(target, y)],
    )
    ontology.add_axiom(
        [
            OWLClassAssertionAxiom(subject, source),
            OWLObjectPropertyAssertionAxiom(subject, related, object_),
            rule,
        ]
    )

    assert list(ontology.get_swrl_rules()) == [rule]
    assert rule in ontology.get_axioms()
    assert ontology.contains_axiom(rule)
    with SyncReasoner(ontology, reasoner=reasoner_name) as reasoner:
        assert set(reasoner.instances(target)) == {object_}

    output_path = str(tmp_path / "swrl-rule.owl")
    ontology.save(output_path)
    loaded = SyncOntology(output_path)
    assert list(loaded.get_swrl_rules()) == [rule]


def test_prefixed_swrl_rule_reasoning_across_namespaces():
    family_ns = "http://example.org/family#"
    schema_ns = "https://schema.org/"
    person = OWLClass(family_ns + "Person")
    derived_person = OWLClass(schema_ns + "Person")
    individual = OWLNamedIndividual(family_ns + "alice")
    prefixes = {"fam": family_ns, "schema": schema_ns}
    rule = Rule.from_string("fam:Person(?p) -> schema:Person(?p)", prefixes=prefixes)
    ontology = SyncOntology(family_ns + "prefix-reasoning", load=False)
    ontology.add_axiom([OWLClassAssertionAxiom(individual, person), rule])

    with SyncReasoner(ontology, reasoner="HermiT") as reasoner:
        assert set(reasoner.instances(derived_person)) == {individual}
        assert reasoner.is_entailed(OWLClassAssertionAxiom(individual, derived_person))


def test_swrl_rule_is_in_entailment_justification():
    namespace = "http://example.org/swrl-justification#"
    prefixes = {"source": namespace, "result": "https://example.net/result#"}
    source = OWLClass(namespace + "Source")
    result = OWLClass("https://example.net/result#Derived")
    individual = OWLNamedIndividual(namespace + "individual")
    rule = Rule.from_string(
        "source:Source(?x) -> result:Derived(?x)", prefixes=prefixes
    )
    ontology = SyncOntology(namespace + "entailment-justification", load=False)
    assertion = OWLClassAssertionAxiom(individual, source)
    ontology.add_axiom([assertion, rule])

    with SyncReasoner(ontology, reasoner="HermiT") as reasoner:
        conclusion = OWLClassAssertionAxiom(individual, result)
        assert reasoner.is_entailed(conclusion)
        justifications = reasoner.create_axiom_justifications(
            conclusion, n_max_justifications=2, timeout=30
        )

    assert justifications
    assert any(
        rule in justification and assertion in justification
        for justification in justifications
    )


def test_swrl_rule_not_dl_safe():
    """Test a rule that cannot be written in OWL but can be rewritten in SWRL."""
    # hasTopping(?x, ?y) => hasIngredient(?x, ?y) (sub-property axiom)
    # hasIngredient(?x, ?y) ^ Topping(?y) => hasTopping(?x, ?y) (DL-safe rule)
    from owlapy.class_expression import (
        OWLObjectAllValuesFrom,
        OWLObjectIntersectionOf,
        OWLObjectSomeValuesFrom,
        OWLObjectUnionOf,
    )
    from owlapy.owl_axiom import (
        OWLDisjointClassesAxiom,
        OWLDisjointUnionAxiom,
        OWLEquivalentClassesAxiom,
        OWLObjectPropertyAssertionAxiom,
        OWLObjectPropertyDomainAxiom,
        OWLObjectPropertyRangeAxiom,
        OWLSubClassOfAxiom,
        OWLSubObjectPropertyOfAxiom,
    )

    default_ns = "http://example.org/swrl-dl-safety#"
    has_topping = OWLObjectProperty(default_ns + "hasTopping")
    has_base = OWLObjectProperty(default_ns + "hasBase")
    has_ingredient = OWLObjectProperty(default_ns + "hasIngredient")
    ingredient = OWLClass(default_ns + "Ingredient")
    topping = OWLClass(default_ns + "Topping")
    pizza = OWLClass(default_ns + "Pizza")
    pizza_base = OWLClass(default_ns + "PizzaBase")

    cheese_topping = OWLClass(default_ns + "CheeseTopping")
    tomato_topping = OWLClass(default_ns + "TomatoTopping")
    fruit_topping = OWLClass(default_ns + "FruitTopping")
    meat_topping = OWLClass(default_ns + "MeatTopping")

    meat = OWLClass(default_ns + "Meat")
    seafood = OWLClass(default_ns + "Seafood")
    seafood_topping = OWLClass(default_ns + "SeafoodTopping")

    ontology = SyncOntology(default_ns + "pizza-ontology", load=False)

    # Domain-range axioms
    ontology.add_axiom(
        [
            OWLObjectPropertyDomainAxiom(has_topping, pizza),
            OWLObjectPropertyRangeAxiom(has_topping, topping),
            OWLObjectPropertyDomainAxiom(has_base, pizza),
            OWLObjectPropertyRangeAxiom(has_base, pizza_base),
            OWLObjectPropertyDomainAxiom(has_ingredient, pizza),
            OWLObjectPropertyRangeAxiom(has_ingredient, ingredient),
        ]
    )

    # subclass axioms for toppings and ingredients
    ontology.add_axiom(
        [
            OWLSubClassOfAxiom(topping, ingredient),
            OWLSubClassOfAxiom(cheese_topping, topping),
            OWLSubClassOfAxiom(tomato_topping, topping),
            OWLSubClassOfAxiom(fruit_topping, topping),
        ]
    )

    # meat topping = topping and meat, same for seafood
    ontology.add_axiom(
        [
            OWLEquivalentClassesAxiom(
                [
                    meat_topping,
                    OWLObjectIntersectionOf([topping, meat]),
                ]
            ),
            OWLEquivalentClassesAxiom(
                [
                    seafood_topping,
                    OWLObjectIntersectionOf([topping, seafood]),
                ]
            ),
        ]
    )

    # pizza consists of only pizza base and toppings
    ontology.add_axiom(
        OWLSubClassOfAxiom(
            pizza,
            OWLObjectIntersectionOf(
                [
                    OWLObjectSomeValuesFrom(has_base, pizza_base),
                    OWLObjectAllValuesFrom(
                        has_ingredient, OWLObjectUnionOf([topping, pizza_base])
                    ),
                ]
            ),
        )
    )

    # sub-property axiom: hasTopping is a sub-property of hasIngredient
    ontology.add_axiom(OWLSubObjectPropertyOfAxiom(has_topping, has_ingredient))
    # sub-property axiom: hasBase is a sub-property of hasIngredient
    ontology.add_axiom(OWLSubObjectPropertyOfAxiom(has_base, has_ingredient))

    # DL-safe rule: hasIngredient(?x, ?y) ^ Topping(?y) => hasTopping(?x, ?y)
    x = IVariable(default_ns + "x")
    y = IVariable(default_ns + "y")
    rule = Rule(
        [ObjectPropertyAtom(has_ingredient, x, y), ClassAtom(topping, y)],
        [ObjectPropertyAtom(has_topping, x, y)],
    )
    ontology.add_axiom(rule)
    # DL-safe rule: hasIngredient(?x, ?y) ^ PizzaBase(?y) => hasBase(?x, ?y)
    rule2 = Rule(
        [ObjectPropertyAtom(has_ingredient, x, y), ClassAtom(pizza_base, y)],
        [ObjectPropertyAtom(has_base, x, y)],
    )
    ontology.add_axiom(rule2)

    # vegetarian ingredients
    vegetarian_ingredient = OWLClass(default_ns + "VegetarianIngredient")
    non_vegetarian_ingredient = OWLClass(default_ns + "NonVegetarianIngredient")
    ontology.add_axiom(
        [
            OWLDisjointUnionAxiom(
                ingredient, [vegetarian_ingredient, non_vegetarian_ingredient]
            ),
            OWLDisjointUnionAxiom(non_vegetarian_ingredient, [meat, seafood]),
        ]
    )

    vegetarian_topping = OWLClass(default_ns + "VegetarianTopping")
    ontology.add_axiom(
        OWLEquivalentClassesAxiom(
            [
                vegetarian_topping,
                OWLObjectIntersectionOf([topping, vegetarian_ingredient]),
            ]
        )
    )
    # vegetarian pizza
    vegetarian_pizza = OWLClass(default_ns + "VegetarianPizza")
    ontology.add_axiom(
        OWLEquivalentClassesAxiom(
            [
                vegetarian_pizza,
                OWLObjectIntersectionOf(
                    [
                        pizza,
                        OWLObjectAllValuesFrom(has_ingredient, vegetarian_ingredient),
                        # OWLObjectSomeValuesFrom(
                        #     has_ingredient,
                        #     vegetarian_ingredient.get_object_complement_of(),
                        # ).get_object_complement_of(),
                    ]
                ),
            ]
        )
    )
    # base is always vegetarian anyway
    ontology.add_axiom(OWLSubClassOfAxiom(pizza_base, vegetarian_ingredient))

    # Topping disjointness
    ontology.add_axiom(
        OWLDisjointClassesAxiom(
            [
                cheese_topping,
                tomato_topping,
                fruit_topping,
                non_vegetarian_ingredient,
            ]
        )
    )

    # margherita has at least the following toppings: cheese topping, tomato topping
    # margherita has at most all the following toppings: cheese topping, tomato topping, fruit topping
    margherita = OWLClass(default_ns + "Margherita")
    ontology.add_axiom(
        [
            OWLSubClassOfAxiom(
                margherita,
                OWLObjectSomeValuesFrom(has_topping, cheese_topping),
            ),
            OWLSubClassOfAxiom(
                margherita,
                OWLObjectSomeValuesFrom(has_topping, tomato_topping),
            ),
            OWLSubClassOfAxiom(
                margherita,
                OWLObjectAllValuesFrom(
                    has_topping,
                    OWLObjectUnionOf([cheese_topping, tomato_topping, fruit_topping]),
                ),
            ),
        ]
    )
    pepperoni = OWLClass(default_ns + "Pepperoni")
    ontology.add_axiom(
        [
            OWLSubClassOfAxiom(
                pepperoni, OWLObjectSomeValuesFrom(has_topping, meat_topping)
            ),
            OWLSubClassOfAxiom(
                pepperoni,
                OWLObjectSomeValuesFrom(has_topping, cheese_topping),
            ),
            OWLSubClassOfAxiom(
                pepperoni,
                OWLObjectAllValuesFrom(
                    has_topping,
                    OWLObjectUnionOf([meat_topping, cheese_topping, tomato_topping]),
                ),
            ),
        ]
    )

    my_fancy_pizza = OWLNamedIndividual(default_ns + "myFancyPizza")
    my_meat_topping = OWLNamedIndividual(default_ns + "myMeatTopping")

    ontology.add_axiom(
        [
            OWLClassAssertionAxiom(my_fancy_pizza, pizza),
            OWLClassAssertionAxiom(my_meat_topping, meat_topping),
            OWLObjectPropertyAssertionAxiom(
                my_fancy_pizza, has_ingredient, my_meat_topping
            ),
        ]
    )
    ontology.add_axiom(
        [
            OWLClassAssertionAxiom(my_meat_topping, meat_topping),
            OWLObjectPropertyAssertionAxiom(
                my_fancy_pizza, has_topping, my_meat_topping
            ),
        ]
    )

    # Now if everything is right it should follow that margherita is vegetarian, and pepperoni is not
    # Due to the rule, we cannot have, something like,
    # my_margherita -- hasTopping --> my_cheese_topping
    # my_margherita -- hasTopping --> my_tomato_topping
    # my_margherita -- hasIngredient --> my_salami_topping
    # since it would otherwise follow:
    # my_margherita -- hasTopping --> my_salami_topping
    # Try to serialize the ontology
    ontology.set_prefix(
        prefix="",
        namespace=default_ns,
    )
    ontology.set_prefix(
        prefix="swrl",
        namespace="http://www.w3.org/2003/11/swrl#",
    )
    # ontology.save("swrl-dl-safety.ttl", None, "ttl")

    # print("Ontology content:")
    # renderer = OWLAPIDLSyntaxRenderer()
    # for ax in ontology.get_axioms():
    #     if ax.is_logical_axiom():
    #         if isinstance(ax, Rule):
    #             print("Rule:", ax.to_string(prefixes=ontology.get_prefixes()))
    #         else:
    #             print("Axiom:", renderer.render(ax))
    # print("Ontology saved to swrl-dl-safety.ttl")

    with SyncReasoner(ontology, reasoner="HermiT") as reasoner:
        # There should be no unsatisfiable class, other than owl:Nothing
        unsatisfiable_classes = list(reasoner.unsatisfiable_classes())
        if len(unsatisfiable_classes) == 1:
            uc: OWLClass = unsatisfiable_classes[0]
            assert uc.is_owl_nothing()
        else:
            raise AssertionError(
                f"Expected only owl:Nothing to be unsatisfiable, but found: {unsatisfiable_classes}"
            )
        # It should first follow that they are both pizzas
        assert reasoner.is_entailed(OWLSubClassOfAxiom(margherita, pizza))
        assert reasoner.is_entailed(OWLSubClassOfAxiom(pepperoni, pizza))
        # It should follow that non-vegetarian topping = meat topping or seafood topping
        assert reasoner.is_entailed(
            OWLEquivalentClassesAxiom(
                [
                    OWLObjectIntersectionOf([topping, non_vegetarian_ingredient]),
                    OWLObjectUnionOf([meat_topping, seafood_topping]),
                ]
            )
        )
        # It should follow that cheese, tomato, and fruit toppings are vegetarian

        # Proof:
        # cheese topping is a topping
        # cheese topping is disjoint with non-vegetarian ingredient
        # cheese topping is an ingredient (by virtue of being a topping)
        # cheese topping is a vegetarian ingredient (by virtue of being an ingredient and not a non-vegetarian ingredient)
        assert reasoner.is_entailed(
            OWLSubClassOfAxiom(cheese_topping, vegetarian_topping)
        )
        assert reasoner.is_entailed(
            OWLSubClassOfAxiom(tomato_topping, vegetarian_topping)
        )
        assert reasoner.is_entailed(
            OWLSubClassOfAxiom(fruit_topping, vegetarian_topping)
        )
        # It should follow that my fancy pizza has-topping some meat topping
        # by virtue of the rule hasIngredient(?x, ?y) ^ Topping(?y) => hasTopping(?x, ?y)
        assert reasoner.is_entailed(
            OWLObjectPropertyAssertionAxiom(
                my_fancy_pizza, has_topping, my_meat_topping
            )
        )
        # Then it should follow that margherita is vegetarian, and pepperoni is not

        # Proof:
        # Margherita SubClassOf Pizza
        # Margherita SubClassOf hasTopping only (CheeseTopping or TomatoTopping or FruitTopping)

        # CheeseTopping SubClassOf VegetarianTopping (established earlier)
        # TomatoTopping SubClassOf VegetarianTopping (established earlier)
        # FruitTopping SubClassOf VegetarianTopping (established earlier)

        # Margherita SubClassOf hasIngredient only (PizzaBase or Topping) (by virtue of being a pizza)
        # Margherita(x) => forall y. hasIngredient(x, y) => (PizzaBase(y) or Topping(y))
        # Margherita(x) => forall y. hasTopping(x, y) => (CheeseTopping(y) or TomatoTopping(y) or FruitTopping(y))
        # VegetarianTopping(x) <=> Topping(x) and VegetarianIngredient(x)
        # Let x a Margherita. It already follows that x is a Pizza.
        # Let y be an Ingredient such that hasIngredient(x, y). We want to show that y is a VegetarianIngredient.
        # We know that y is either a PizzaBase or a Topping.
        # If y is a PizzaBase, then it is a VegetarianIngredient (established earlier).
        # If y is a Topping, then hasIngredient(x, y) and Topping(y), therefore by the rule, hasTopping(x, y).
        # Therefore, y is either a CheeseTopping, TomatoTopping, or FruitTopping (by virtue of being a topping of a Margherita).
        # Therefore, y is a VegetarianTopping (established earlier), and thus a Topping and a VegetarianIngredient.
        assert reasoner.is_entailed(
            OWLSubClassOfAxiom(
                pepperoni,
                OWLObjectIntersectionOf(
                    [pizza, vegetarian_pizza.get_object_complement_of()]
                ),
            )
        )

        # Unfortunately, a SWRL limitation prevents this inference under DL-safe reasoning.
        # The rule's named-individual scope cannot guarantee the result for every possible Margherita instance and filler.
        # Basically, the SWRL rule is never able to ground the variables to the specific margherita instances and topping instances,
        # since there aren't any.
        # To evidence this limitation, we later take an instance of Margherita,
        # then assert that it has a non-vegetarian ingredient, and show that the ontology becomes inconsistent.

        # assert reasoner.is_entailed(OWLSubClassOfAxiom(margherita, vegetarian_pizza))

    my_margherita = OWLNamedIndividual(default_ns + "myMargherita")
    my_non_vegetarian_ingredient = OWLNamedIndividual(
        default_ns + "myNonVegetarianIngredient"
    )
    ontology.add_axiom(
        [
            OWLClassAssertionAxiom(my_margherita, margherita),
        ]
    )

    # DL-safe rules cannot derive this from the existential class restrictions alone.
    with SyncReasoner(ontology, reasoner="HermiT") as reasoner:
        assert not reasoner.is_entailed(
            OWLClassAssertionAxiom(my_margherita, vegetarian_pizza)
        )

    ontology.add_axiom(
        [
            OWLClassAssertionAxiom(
                my_non_vegetarian_ingredient, non_vegetarian_ingredient
            ),
            OWLObjectPropertyAssertionAxiom(
                my_margherita, has_ingredient, my_non_vegetarian_ingredient
            ),
        ]
    )

    with SyncReasoner(ontology, reasoner="HermiT") as reasoner:
        # The ontology should be inconsistent
        assert not reasoner.has_consistent_ontology()
        # # Explain the inconsistency
        # justifications = reasoner.create_inconsistency_justifications(
        #     n_max_justifications=1, timeout=30_000
        # )
        # renderer = OWLAPIDLSyntaxRenderer()
        # for justification in justifications:
        #     for ax in justification:
        #         if isinstance(ax, Rule):
        #             print(
        #                 "Rule:",
        #                 ax.to_string(prefixes=ontology.get_prefixes()),
        #             )
        #         else:
        #             print("Axiom:", renderer.render(ax))


def test_swrl_rule_is_in_inconsistency_justification():
    namespace = "http://example.org/swrl-inconsistency#"
    source = OWLClass(namespace + "Source")
    derived = OWLClass("https://example.net/result#Derived")
    incompatible = OWLClass(namespace + "Incompatible")
    individual = OWLNamedIndividual(namespace + "individual")
    prefixes = {"local": namespace, "result": "https://example.net/result#"}
    rule = Rule.from_string("local:Source(?x) -> result:Derived(?x)", prefixes=prefixes)
    source_assertion = OWLClassAssertionAxiom(individual, source)
    incompatible_assertion = OWLClassAssertionAxiom(individual, incompatible)
    disjoint_axiom = OWLDisjointClassesAxiom([derived, incompatible])
    ontology = SyncOntology(namespace + "inconsistent-ontology", load=False)
    ontology.add_axiom([source_assertion, incompatible_assertion, disjoint_axiom, rule])

    with SyncReasoner(ontology, reasoner="HermiT") as reasoner:
        assert not reasoner.has_consistent_ontology()
        justifications = reasoner.create_inconsistency_justifications(
            n_max_justifications=2, timeout=30_000
        )

    assert justifications
    assert any(
        {rule, source_assertion, incompatible_assertion, disjoint_axiom}.issubset(
            justification
        )
        for justification in justifications
    )


def test_all_swrl_atom_kinds_survive_save_and_reload(tmp_path):
    """Every atom kind the mapper supports, plus a rule annotation, must survive OWL/XML serialization."""
    from owlapy.iri import IRI
    from owlapy.owl_axiom import OWLAnnotation, OWLAnnotationProperty
    from owlapy.owl_literal import IntegerOWLDatatype, OWLLiteral
    from owlapy.owl_property import OWLDataProperty
    from owlapy.swrl import SWRLB, BuiltInAtom, DataPropertyAtom, DataRangeAtom, DifferentFromAtom, DVariable, SameAsAtom

    ns = "http://example.org/swrl-roundtrip#"
    person, adult = OWLClass(ns + "Person"), OWLClass(ns + "Adult")
    knows, age = OWLObjectProperty(ns + "knows"), OWLDataProperty(ns + "age")
    alice, bob = OWLNamedIndividual(ns + "alice"), OWLNamedIndividual(ns + "bob")
    x, y, a = IVariable(ns + "x"), IVariable(ns + "y"), DVariable(ns + "a")
    label = OWLAnnotation(OWLAnnotationProperty("http://www.w3.org/2000/01/rdf-schema#label"), OWLLiteral("adult rule"))
    rule = Rule(
        [ClassAtom(person, x), ObjectPropertyAtom(knows, x, y), DataPropertyAtom(age, x, a),
         DataRangeAtom(IntegerOWLDatatype, a), BuiltInAtom(IRI.create(SWRLB + "greaterThanOrEqual"), [a, OWLLiteral(18)]),
         SameAsAtom(y, bob), DifferentFromAtom(x, alice)],
        [ClassAtom(adult, x), ObjectPropertyAtom(knows, y, x)],
        annotations=[label],
    )
    ontology = SyncOntology(ns + "ontology", load=False)
    ontology.add_axiom(rule)
    path = str(tmp_path / "all-atoms.owl")
    ontology.save(path)

    loaded = list(SyncOntology(path).get_swrl_rules())
    assert loaded == [rule]
    # OWLAPI does not preserve atom order; the data variable must still come back as a DVariable.
    (data_atom,) = [atom for atom in loaded[0].body if isinstance(atom, DataPropertyAtom)]
    assert isinstance(data_atom.argument2, DVariable)
    assert loaded[0].annotations() == [label]


def test_swrl_data_property_builtin_rule_is_executed():
    from owlapy.owl_axiom import OWLDataPropertyAssertionAxiom
    from owlapy.owl_literal import OWLLiteral
    from owlapy.owl_property import OWLDataProperty

    ns = "http://example.org/swrl-builtin#"
    adult, age = OWLClass(ns + "Adult"), OWLDataProperty(ns + "age")
    alice, bob = OWLNamedIndividual(ns + "alice"), OWLNamedIndividual(ns + "bob")
    rule = Rule.from_string("ex:age(?p, ?a) ^ swrlb:greaterThanOrEqual(?a, 18) -> ex:Adult(?p)",
                            dp_predicates=["ex:age"], prefixes={"ex": ns})
    ontology = SyncOntology(ns + "ontology", load=False)
    ontology.add_axiom([OWLDataPropertyAssertionAxiom(alice, age, OWLLiteral(30)),
                        OWLDataPropertyAssertionAxiom(bob, age, OWLLiteral(12)), rule])
    with SyncReasoner(ontology, reasoner="Openllet") as reasoner:
        assert set(reasoner.instances(adult)) == {alice}


def test_anonymous_class_and_data_range_atoms_map_save_and_reason(tmp_path):
    """OWLAPI allows class expressions and data ranges as SWRL atom predicates (e.g. rules written in Protégé)."""
    from owlapy.class_expression import OWLDatatypeRestriction, OWLFacetRestriction, OWLObjectSomeValuesFrom
    from owlapy.owl_axiom import OWLDataPropertyAssertionAxiom
    from owlapy.owl_literal import IntegerOWLDatatype, OWLLiteral
    from owlapy.owl_property import OWLDataProperty
    from owlapy.owlapi_mapper import OWLAPIMapper
    from owlapy.swrl import DataPropertyAtom, DataRangeAtom, DVariable
    from owlapy.vocab import OWLFacet

    ns = "http://example.org/swrl-anonymous#"
    person, parent, adult = OWLClass(ns + "Person"), OWLClass(ns + "Parent"), OWLClass(ns + "Adult")
    has_child, age = OWLObjectProperty(ns + "hasChild"), OWLDataProperty(ns + "age")
    alice, bob, carol = (OWLNamedIndividual(ns + name) for name in ("alice", "bob", "carol"))
    x, a = IVariable(ns + "x"), DVariable(ns + "a")
    parent_rule = Rule([ClassAtom(OWLObjectSomeValuesFrom(has_child, person), x)], [ClassAtom(parent, x)])
    adult_ages = OWLDatatypeRestriction(IntegerOWLDatatype, OWLFacetRestriction(OWLFacet.MIN_INCLUSIVE, 18))
    adult_rule = Rule([DataPropertyAtom(age, x, a), DataRangeAtom(adult_ages, a)], [ClassAtom(adult, x)])

    ontology = SyncOntology(ns + "ontology", load=False)
    mapper = OWLAPIMapper()
    assert mapper.map_(mapper.map_(parent_rule)) == parent_rule
    assert mapper.map_(mapper.map_(adult_rule)) == adult_rule

    ontology.add_axiom([
        OWLClassAssertionAxiom(bob, person), OWLObjectPropertyAssertionAxiom(alice, has_child, bob),
        OWLDataPropertyAssertionAxiom(alice, age, OWLLiteral(40)),
        OWLDataPropertyAssertionAxiom(carol, age, OWLLiteral(7)),
        parent_rule, adult_rule,
    ])
    path = str(tmp_path / "anonymous-atoms.owl")
    ontology.save(path)
    loaded = SyncOntology(path)
    assert set(loaded.get_swrl_rules()) == {parent_rule, adult_rule}

    with SyncReasoner(loaded, reasoner="HermiT") as reasoner:
        assert set(reasoner.instances(parent)) == {alice}
