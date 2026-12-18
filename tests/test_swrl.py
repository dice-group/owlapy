import unittest

import pytest

from owlapy.class_expression import OWLClass
from owlapy.iri import IRI
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_literal import IntegerOWLDatatype, OWLLiteral
from owlapy.owl_property import OWLDataProperty, OWLObjectProperty
from owlapy.swrl import (
    SWRL,
    SWRLB,
    Atom,
    BuiltInAtom,
    ClassAtom,
    DataPropertyAtom,
    DataRangeAtom,
    DifferentFromAtom,
    DVariable,
    IVariable,
    ObjectPropertyAtom,
    Rule,
    SameAsAtom,
)


class TestSWRL(unittest.TestCase):
    x = IVariable(SWRL + "x")
    y = IVariable(SWRL + "y")
    z = IVariable(SWRL + "z")
    a = DVariable(SWRL + "a")
    b = DVariable(SWRL + "b")
    NS = "http://www.benchmark.org/family#"
    ind1 = OWLNamedIndividual(NS + "matthias")
    ind2 = OWLNamedIndividual(NS + "anna")
    grandfather_rule = None

    def test_rule_creation_and_printing(self):
        male = OWLClass(self.NS + "male")
        has_child = OWLObjectProperty(self.NS + "hasChild")
        has_age = OWLDataProperty(self.NS + "hasAge")
        father = OWLClass(self.NS + "Father")
        grandfather = OWLClass(self.NS + "Grandfather")

        atom1 = ClassAtom(male, self.x)
        atom2 = ObjectPropertyAtom(has_child, self.x, self.y)
        atom3 = ClassAtom(father, self.x)

        rule = Rule([atom1, atom2], [atom3])

        self.assertEqual(str(rule), "male(?x) ^ hasChild(?x, ?y) -> Father(?x)")

        atom1 = ClassAtom(male, self.x)
        atom2 = ObjectPropertyAtom(has_child, self.x, self.y)
        atom3 = ObjectPropertyAtom(has_child, self.y, self.z)
        atom4 = DataPropertyAtom(has_age, self.x, self.a)
        atom5 = DataRangeAtom(IntegerOWLDatatype, self.a)
        atom6 = BuiltInAtom(
            IRI.create(SWRLB + "greaterThanOrEqual"), [self.x, OWLLiteral(40)]
        )
        atom7 = ClassAtom(grandfather, self.x)

        rule = Rule([atom1, atom2, atom3, atom4, atom5, atom6], [atom7])

        self.assertEqual(
            str(rule),
            "male(?x) ^ hasChild(?x, ?y) ^ hasChild(?y, ?z) ^ hasAge(?x, ?a) ^ integer(?a) ^ greaterThanOrEqual(?x, 40) -> Grandfather(?x)",
        )

    def test_rule_parsing(self):

        rule = Rule.from_string(
            "male(?x) ^ hasChild(?x, ?y) ^ hasChild(?y, ?z) ^ hasAge(?x, ?a) ^ integer(?a) ^ greaterThanOrEqual(?x, 40) -> Grandfather(?x)",
            namespace=self.NS,
            dp_predicates=["hasAge"],
        )
        self.assertEqual(len(rule.body), 6)
        self.assertIsInstance(rule.body[0], ClassAtom)
        self.assertEqual(rule.body[3].argument2, DVariable(SWRL + "a"))
        self.assertEqual(rule.body[4].argument1, DVariable(SWRL + "a"))
        self.assertEqual(
            rule.body[5].arguments, [DVariable(SWRL + "x"), OWLLiteral(40)]
        )
        self.assertEqual(rule.head[0].cls, OWLClass(self.NS + "Grandfather"))


class TestVariable(unittest.TestCase):
    NS = "http://www.benchmark.org/family#"

    def test_is_i_variable_and_is_d_variable(self):
        x = IVariable(SWRL + "x")
        a = DVariable(SWRL + "a")
        self.assertTrue(x.is_i_variable())
        self.assertFalse(x.is_d_variable())
        self.assertTrue(a.is_d_variable())
        self.assertFalse(a.is_i_variable())

    def test_variable_str_and_repr(self):
        x = IVariable(SWRL + "x")
        self.assertEqual(str(x), "?x")
        self.assertEqual(repr(x), f"IVariable({x.iri})")
        a = DVariable(SWRL + "a")
        self.assertEqual(repr(a), f"DVariable({a.iri})")

    def test_variable_equality_and_hash(self):
        x1 = IVariable(SWRL + "x")
        x2 = IVariable(SWRL + "x")
        a = DVariable(SWRL + "x")
        self.assertEqual(x1, x2)
        self.assertEqual(hash(x1), hash(x2))
        # Different Variable subclass with the same IRI is not equal.
        self.assertNotEqual(x1, a)
        # Different type entirely.
        self.assertNotEqual(x1, "not a variable")

    def test_variable_accepts_string_iri(self):
        x = IVariable(SWRL + "x")
        y = IVariable(str(SWRL + "x"))
        self.assertEqual(x, y)


class TestAtomTypePredicatesAndDunders(unittest.TestCase):
    NS = "http://www.benchmark.org/family#"
    x = IVariable(SWRL + "x")
    y = IVariable(SWRL + "y")
    a = DVariable(SWRL + "a")

    def test_class_atom_predicates_str_hash_eq(self):
        male = OWLClass(self.NS + "male")
        atom = ClassAtom(male, self.x)
        self.assertTrue(atom.is_class_assertion())
        self.assertFalse(atom.is_property_assertion())
        self.assertFalse(atom.is_same_as())
        self.assertFalse(atom.is_different_from())
        self.assertFalse(atom.is_builtin())
        self.assertEqual(str(atom), "male(?x)")
        self.assertEqual(hash(atom), hash(ClassAtom(male, self.x)))
        self.assertEqual(atom, ClassAtom(male, self.x))
        self.assertNotEqual(atom, ClassAtom(OWLClass(self.NS + "female"), self.x))
        self.assertNotEqual(atom, "not an atom")

    def test_data_range_atom_predicates_str_hash_eq(self):
        atom = DataRangeAtom(IntegerOWLDatatype, self.a)
        self.assertTrue(atom.is_class_assertion())
        self.assertFalse(atom.is_property_assertion())
        self.assertFalse(atom.is_same_as())
        self.assertFalse(atom.is_different_from())
        self.assertFalse(atom.is_builtin())
        self.assertEqual(str(atom), "integer(?a)")
        self.assertEqual(hash(atom), hash(DataRangeAtom(IntegerOWLDatatype, self.a)))
        self.assertEqual(atom, DataRangeAtom(IntegerOWLDatatype, self.a))
        self.assertNotEqual(
            atom, DataRangeAtom(IntegerOWLDatatype, DVariable(SWRL + "b"))
        )

    def test_object_property_atom_predicates_hash_eq(self):
        has_child = OWLObjectProperty(self.NS + "hasChild")
        atom = ObjectPropertyAtom(has_child, self.x, self.y)
        self.assertFalse(atom.is_class_assertion())
        self.assertTrue(atom.is_property_assertion())
        self.assertFalse(atom.is_same_as())
        self.assertFalse(atom.is_different_from())
        self.assertFalse(atom.is_builtin())
        self.assertEqual(
            hash(atom), hash(ObjectPropertyAtom(has_child, self.x, self.y))
        )
        self.assertEqual(atom, ObjectPropertyAtom(has_child, self.x, self.y))
        self.assertNotEqual(atom, ObjectPropertyAtom(has_child, self.y, self.x))
        self.assertNotEqual(atom, "not an atom")

    def test_data_property_atom_predicates_hash_eq(self):
        has_age = OWLDataProperty(self.NS + "hasAge")
        atom = DataPropertyAtom(has_age, self.x, self.a)
        self.assertFalse(atom.is_class_assertion())
        self.assertTrue(atom.is_property_assertion())
        self.assertEqual(hash(atom), hash(DataPropertyAtom(has_age, self.x, self.a)))
        self.assertEqual(atom, DataPropertyAtom(has_age, self.x, self.a))
        self.assertNotEqual(
            atom, DataPropertyAtom(has_age, self.x, DVariable(SWRL + "b"))
        )

    def test_same_as_atom_full(self):
        atom = SameAsAtom(self.x, self.y)
        self.assertFalse(atom.is_class_assertion())
        self.assertFalse(atom.is_property_assertion())
        self.assertTrue(atom.is_same_as())
        self.assertFalse(atom.is_different_from())
        self.assertFalse(atom.is_builtin())
        self.assertEqual(str(atom), "sameAs(?x, ?y)")
        self.assertEqual(
            repr(atom),
            f"SameAs(IVariable({self.x.iri.str}), IVariable({self.y.iri.str}))",
        )
        self.assertEqual(hash(atom), hash(SameAsAtom(self.x, self.y)))
        self.assertEqual(atom, SameAsAtom(self.x, self.y))
        self.assertNotEqual(atom, SameAsAtom(self.y, self.x))
        self.assertNotEqual(atom, "not an atom")

    def test_different_from_atom_full(self):
        atom = DifferentFromAtom(self.x, self.y)
        self.assertFalse(atom.is_class_assertion())
        self.assertFalse(atom.is_property_assertion())
        self.assertFalse(atom.is_same_as())
        self.assertTrue(atom.is_different_from())
        self.assertFalse(atom.is_builtin())
        self.assertEqual(str(atom), "differentFrom(?x, ?y)")
        self.assertEqual(
            repr(atom),
            f"DifferentFrom(IVariable({self.x.iri.str}), IVariable({self.y.iri.str}))",
        )
        self.assertEqual(hash(atom), hash(DifferentFromAtom(self.x, self.y)))
        self.assertEqual(atom, DifferentFromAtom(self.x, self.y))
        self.assertNotEqual(atom, DifferentFromAtom(self.y, self.x))

    def test_builtin_atom_predicates_str_with_literal_and_variable_args(self):
        atom = BuiltInAtom(IRI.create(SWRLB + "greaterThan"), [self.x, OWLLiteral(40)])
        self.assertFalse(atom.is_class_assertion())
        self.assertFalse(atom.is_property_assertion())
        self.assertFalse(atom.is_same_as())
        self.assertFalse(atom.is_different_from())
        self.assertTrue(atom.is_builtin())
        self.assertEqual(str(atom), "greaterThan(?x, 40)")
        self.assertEqual(
            hash(atom),
            hash(
                BuiltInAtom(IRI.create(SWRLB + "greaterThan"), [self.x, OWLLiteral(40)])
            ),
        )
        self.assertEqual(
            atom,
            BuiltInAtom(IRI.create(SWRLB + "greaterThan"), [self.x, OWLLiteral(40)]),
        )
        self.assertNotEqual(
            atom, BuiltInAtom(IRI.create(SWRLB + "lessThan"), [self.x, OWLLiteral(40)])
        )


class TestAtomFromString(unittest.TestCase):
    NS = "http://www.benchmark.org/family#"

    def test_single_arg_data_range_atom_with_literal(self):
        atom = Atom.from_string("integer(5)", namespace=self.NS)
        self.assertIsInstance(atom, DataRangeAtom)
        self.assertEqual(atom.argument1, OWLLiteral(5))

    def test_single_arg_data_range_atom_with_variable(self):
        atom = Atom.from_string("integer(?a)", namespace=self.NS)
        self.assertIsInstance(atom, DataRangeAtom)
        self.assertEqual(atom.argument1, DVariable(SWRL + "a"))

    def test_single_arg_class_atom_with_individual(self):
        atom = Atom.from_string("male(bob)", namespace=self.NS)
        self.assertIsInstance(atom, ClassAtom)
        self.assertEqual(atom.argument1, OWLNamedIndividual(self.NS + "bob"))

    def test_single_arg_class_atom_with_variable(self):
        atom = Atom.from_string("male(?x)", namespace=self.NS)
        self.assertIsInstance(atom, ClassAtom)
        self.assertEqual(atom.argument1, IVariable(SWRL + "x"))

    def test_data_property_atom_with_concrete_individual_and_literal(self):
        atom = Atom.from_string(
            "hasAge(bob, 30)", namespace=self.NS, dp_predicates=["hasAge"]
        )
        self.assertIsInstance(atom, DataPropertyAtom)
        self.assertEqual(atom.argument1, OWLNamedIndividual(self.NS + "bob"))
        self.assertEqual(atom.argument2, OWLLiteral(30))

    def test_prefixed_names_across_multiple_namespaces(self):
        prefixes = {
            "fam:": self.NS,
            "schema": "https://schema.org/",
        }
        rule = Rule.from_string(
            'fam:People(?p) ^ fam:age(?p, "42") ^ xsd:integer(?age) ^ '
            "swrlb:greaterThan(?age, 18) -> schema:Person(?p)",
            prefixes=prefixes,
            dp_predicates=["fam:age"],
        )

        self.assertIsInstance(rule.body[0], ClassAtom)
        self.assertEqual(rule.body[0].cls, OWLClass(self.NS + "People"))
        self.assertIsInstance(rule.body[1], DataPropertyAtom)
        self.assertEqual(rule.body[1].prop, OWLDataProperty(self.NS + "age"))
        self.assertEqual(rule.body[1].argument1, IVariable(SWRL + "p"))
        self.assertEqual(
            rule.body[2], DataRangeAtom(IntegerOWLDatatype, DVariable(SWRL + "age"))
        )
        self.assertEqual(rule.body[3].predicate, IRI.create(SWRLB + "greaterThan"))
        self.assertEqual(rule.head[0].cls, OWLClass("https://schema.org/Person"))
        self.assertEqual(rule.head[0].argument1, IVariable(SWRL + "p"))

    def test_prefix_aware_rule_rendering_round_trips(self):
        prefixes = {
            "fam": self.NS,
            "schema": "https://schema.org/",
            "custom": "https://example.net/custom/",
        }
        rule = Rule.from_string(
            'fam:Person(?swrl:x) ^ fam:label(?swrl:x, "a, b -> c ^ d") ^ '
            'swrlb:equal(?swrl:value, "7"^^xsd:integer) -> schema:Person(?swrl:x)',
            prefixes=prefixes,
            dp_predicates=["fam:label"],
        )
        rendered = rule.to_string(prefixes)

        self.assertIn("fam:Person", rendered)
        self.assertIn("schema:Person", rendered)
        self.assertIn('"a, b -> c ^ d"', rendered)
        self.assertEqual(Rule.from_string(rendered, prefixes=prefixes, dp_predicates=["fam:label"]), rule)

    def test_rule_rendering_uses_full_ir_is_when_no_prefix_matches(self):
        rule = Rule.from_string(
            "<https://example.org/a#Person>(?x) -> <https://example.net/b#Person>(?x)"
        )
        rendered = rule.to_string()
        self.assertEqual(
            Rule.from_string(rendered),
            rule,
        )

    def test_object_property_atom_with_concrete_individuals(self):
        atom = Atom.from_string("married(bob, alice)", namespace=self.NS)
        self.assertIsInstance(atom, ObjectPropertyAtom)
        self.assertEqual(atom.argument1, OWLNamedIndividual(self.NS + "bob"))
        self.assertEqual(atom.argument2, OWLNamedIndividual(self.NS + "alice"))

    def test_same_as_atom_with_variables(self):
        atom = Atom.from_string("sameAs(?x, ?y)", namespace=self.NS)
        self.assertIsInstance(atom, SameAsAtom)
        self.assertEqual(atom.argument1, IVariable(SWRL + "x"))
        self.assertEqual(atom.argument2, IVariable(SWRL + "y"))

    def test_same_as_atom_with_individuals(self):
        atom = Atom.from_string("sameAs(bob, alice)", namespace=self.NS)
        self.assertIsInstance(atom, SameAsAtom)
        self.assertEqual(atom.argument1, OWLNamedIndividual(self.NS + "bob"))
        self.assertEqual(atom.argument2, OWLNamedIndividual(self.NS + "alice"))

    def test_different_from_atom_with_variables(self):
        atom = Atom.from_string("differentFrom(?x, ?y)", namespace=self.NS)
        self.assertIsInstance(atom, DifferentFromAtom)

    def test_different_from_atom_with_individuals(self):
        atom = Atom.from_string("differentFrom(bob, alice)", namespace=self.NS)
        self.assertIsInstance(atom, DifferentFromAtom)
        self.assertEqual(atom.argument1, OWLNamedIndividual(self.NS + "bob"))
        self.assertEqual(atom.argument2, OWLNamedIndividual(self.NS + "alice"))

    def test_builtin_atom_with_non_variable_first_argument(self):
        atom = Atom.from_string("add(5, 3)", namespace=self.NS)
        self.assertIsInstance(atom, BuiltInAtom)
        self.assertEqual(atom.predicate, IRI.create(SWRLB + "add"))
        self.assertEqual(atom.arguments, [OWLLiteral(5), OWLLiteral(3)])

    def test_invalid_atom_string_raises_value_error(self):
        with pytest.raises(ValueError):
            Atom.from_string("not a valid atom!!!", namespace=self.NS)

    def test_unrecognized_predicate_arity_raises_value_error(self):
        with pytest.raises(ValueError):
            Atom.from_string("foo(?x, ?y, ?z)", namespace=self.NS)


class TestRuleEqualityAndParsing(unittest.TestCase):
    NS = "http://www.benchmark.org/family#"
    x = IVariable(SWRL + "x")

    def test_rule_equality_and_hash(self):
        male = OWLClass(self.NS + "male")
        father = OWLClass(self.NS + "Father")
        atom1 = ClassAtom(male, self.x)
        atom2 = ClassAtom(father, self.x)
        rule_a = Rule([atom1], [atom2])
        rule_b = Rule([atom1], [atom2])
        self.assertEqual(rule_a, rule_b)
        self.assertEqual(hash(rule_a), hash(rule_b))
        self.assertNotEqual(rule_a, Rule([atom2], [atom1]))
        self.assertNotEqual(rule_a, "not a rule")
        self.assertTrue(rule_a.is_logical_axiom())
        self.assertEqual(Rule(atom1, atom2).body, [atom1])
        self.assertEqual(Rule([atom1, atom2], [atom2]), Rule([atom2, atom1], [atom2]))
        self.assertEqual(rule_a.signature(), {male, father})

    def test_rule_from_string_with_same_as_and_different_from(self):
        rule = Rule.from_string(
            "male(?x) ^ sameAs(?x, ?y) ^ differentFrom(?x, ?z) -> male(?y)",
            namespace=self.NS,
        )
        self.assertEqual(len(rule.body), 3)
        self.assertIsInstance(rule.body[1], SameAsAtom)
        self.assertIsInstance(rule.body[2], DifferentFromAtom)


class TestSWRLTypeChecks(unittest.TestCase):
    """Python-side type-check coverage for owlapy.swrl (#271)."""

    NS = "http://www.benchmark.org/family#"
    x = IVariable(SWRL + "x")
    y = IVariable(SWRL + "y")
    a = DVariable(SWRL + "a")
    ind1 = OWLNamedIndividual(NS + "matthias")

    def test_variable_rejects_non_iri_non_str(self):
        with pytest.raises(TypeError):
            IVariable(42)

    def test_class_atom_rejects_wrong_types(self):
        male = OWLClass(self.NS + "male")
        with pytest.raises(TypeError):
            ClassAtom("not a class", self.x)
        with pytest.raises(TypeError):
            ClassAtom(male, "not a variable or individual")

    def test_data_range_atom_rejects_wrong_types(self):
        with pytest.raises(TypeError):
            DataRangeAtom("not a datatype", self.a)
        with pytest.raises(TypeError):
            DataRangeAtom(IntegerOWLDatatype, self.x)

    def test_data_range_atom_accepts_literal_argument(self):
        atom = DataRangeAtom(IntegerOWLDatatype, OWLLiteral(5))
        self.assertEqual(atom.argument1, OWLLiteral(5))

    def test_object_property_atom_rejects_wrong_types(self):
        has_child = OWLObjectProperty(self.NS + "hasChild")
        has_age = OWLDataProperty(self.NS + "hasAge")
        with pytest.raises(TypeError):
            ObjectPropertyAtom(has_age, self.x, self.y)
        with pytest.raises(TypeError):
            ObjectPropertyAtom(has_child, self.a, self.y)

    def test_data_property_atom_rejects_wrong_types(self):
        has_child = OWLObjectProperty(self.NS + "hasChild")
        has_age = OWLDataProperty(self.NS + "hasAge")
        with pytest.raises(TypeError):
            DataPropertyAtom(has_child, self.x, self.a)
        with pytest.raises(TypeError):
            DataPropertyAtom(has_age, self.x, self.y)

    def test_same_as_and_different_from_atom_reject_wrong_types(self):
        with pytest.raises(TypeError):
            SameAsAtom(self.a, self.x)
        with pytest.raises(TypeError):
            DifferentFromAtom(self.x, "not a variable or individual")

    def test_builtin_atom_rejects_wrong_types(self):
        with pytest.raises(TypeError):
            BuiltInAtom("not an iri", [self.x])
        with pytest.raises(TypeError):
            BuiltInAtom(IRI.create(SWRLB + "add"), [self.x, "not a valid arg"])

    def test_builtin_atom_accepts_individual_variables(self):
        # BuiltInAtom arguments legitimately include IVariable, not just DVariable/OWLLiteral.
        atom = BuiltInAtom(IRI.create(SWRLB + "equal"), [self.x, self.a])
        self.assertEqual(atom.arguments, [self.x, self.a])

    def test_rule_rejects_non_atom_body_or_head(self):
        male = OWLClass(self.NS + "male")
        atom = ClassAtom(male, self.x)
        with pytest.raises(TypeError):
            Rule("not an atom", [atom])
        with pytest.raises(TypeError):
            Rule([atom], [atom, "not an atom"])

    def test_from_string_builtin_converts_all_arguments(self):
        # Regression test: Atom.from_string used to `return` from inside the arg-conversion
        # loop, so only the first argument of a multi-arg built-in predicate was converted
        # (DVariable/OWLLiteral); every later one leaked through as a raw, un-typed string.
        atom = Atom.from_string("greaterThanOrEqual(?x, 40)", namespace=self.NS)
        self.assertIsInstance(atom, BuiltInAtom)
        self.assertEqual(len(atom.arguments), 2)
        for arg in atom.arguments:
            self.assertIsInstance(arg, (DVariable, OWLLiteral))
        self.assertEqual(atom.arguments[0], DVariable(SWRL + "x"))
        self.assertEqual(atom.arguments[1], OWLLiteral(40))
