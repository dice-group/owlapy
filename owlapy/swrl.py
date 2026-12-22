import ast
import json
import re
from abc import ABCMeta, abstractmethod
from decimal import Decimal
from typing import Iterable, List, Mapping, Optional, Union

from owlapy.class_expression import OWLClass, OWLClassExpression
from owlapy.iri import IRI
from owlapy.owl_axiom import OWLLogicalAxiom
from owlapy.owl_data_ranges import OWLDataRange
from owlapy.owl_datatype import OWLDatatype
from owlapy.owl_individual import OWLNamedIndividual
from owlapy.owl_literal import BooleanOWLDatatype, DecimalOWLDatatype, DoubleOWLDatatype, FloatOWLDatatype, OWLLiteral, lexical_literal
from owlapy.owl_property import OWLDataProperty, OWLObjectProperty

BUILTINS = ["add", "subtract", "multiply", "divide", "mod", "pow", "abs", "round", "floor", "ceiling",
            "equal", "notEqual", "greaterThan", "lessThan", "greaterThanOrEqual", "lessThanOrEqual",
            "stringConcat", "substring", "contains", "startsWith", "endsWith", "stringLength",
            "matches", "normalizeSpace", "lowerCase", "upperCase", "dateTime", "addDayTimeDuration",
            "subtractDateTimes", "year", "month", "day", "hour", "isInteger", "isString", "isDateTime",
            "isBoolean", "isNumeric"]

DATATYPES = ["decimal", "integer", "nonNegativeInteger", "nonPositiveInteger", "positiveInteger", "negativeInteger",
             "long", "double", "float", "boolean", "string", "date", "dateTime", "dateTimeStamp", "duration",
             "time", "gYearMonth", "gMonthDay", "gYear", "gMonth", "gDay"]

SWRL = "http://www.w3.org/2003/11/swrl#"
SWRLB = "http://www.w3.org/2003/11/swrlb#"
XSD = "http://www.w3.org/2001/XMLSchema#"


def _resolve_iri(name: str, namespace: str, prefixes: Optional[Mapping[str, str]] = None) -> str:
    """Expand a QName, full IRI, or legacy unprefixed local name."""
    name = name.strip()
    if name.startswith("<") and name.endswith(">"):
        return name[1:-1]

    prefix_map = {"xsd": XSD, "swrlb": SWRLB, "swrl": SWRL}
    prefix_map.update({key.rstrip(":"): value for key, value in (prefixes or {}).items()})
    if name.startswith(":"):
        return prefix_map.get("", namespace) + name[1:]

    if ":" in name:
        prefix, local_name = name.split(":", 1)
        if prefix in prefix_map:
            return prefix_map[prefix] + local_name
        # A URI with an authority or a non-hierarchical standard scheme is already a full IRI.
        if "://" in name or prefix.lower() in {"urn", "mailto", "data", "tag"}:
            return name
        raise ValueError(f"Unknown SWRL prefix '{prefix}:' in {name!r}; pass it in prefixes.")

    return namespace + name


def _iri_remainder(iri: str) -> str:
    return re.split(r"[/#:]", iri)[-1]


def _split_arguments(raw_args: str) -> List[str]:
    """Split comma-separated arguments without splitting inside quoted values or ``<IRI>`` tokens."""
    return [arg for arg in _split_top_level(raw_args, ",") if arg]


def _split_top_level(text: str, delimiter: str) -> List[str]:
    """Split on a delimiter outside quoted strings and angle-bracketed IRIs."""
    parts = []
    start = 0
    quote = None
    escaped = False
    in_iri = False
    index = 0
    while index < len(text):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\" and quote is not None:
            escaped = True
        elif quote is not None:
            if char == quote:
                quote = None
        elif in_iri:
            if char == ">":
                in_iri = False
        elif char in ("'", '"'):
            quote = char
        elif char == "<":
            in_iri = True
        elif delimiter == "^" and text.startswith("^^", index):
            index += 2
            continue
        elif text.startswith(delimiter, index):
            parts.append(text[start:index].strip())
            index += len(delimiter)
            start = index
            continue
        index += 1
    parts.append(text[start:].strip())
    return parts


def _normalize_prefixes(prefixes: Optional[Mapping[str, str]]) -> dict:
    normalized = {"xsd": XSD, "swrlb": SWRLB, "swrl": SWRL}
    normalized.update({key.rstrip(":"): value for key, value in (prefixes or {}).items()})
    return normalized


def _render_iri(iri: str, prefixes: Optional[Mapping[str, str]] = None) -> str:
    """Render an IRI as the longest matching QName, or as an absolute IRI token."""
    matching = [(prefix, namespace) for prefix, namespace in _normalize_prefixes(prefixes).items()
                if namespace and iri.startswith(namespace)]
    for prefix, namespace in sorted(matching, key=lambda item: (-len(item[1]), item[0])):
        local_name = iri[len(namespace):]
        if local_name and re.fullmatch(r"[A-Za-z_][\w.-]*", local_name):
            return f"{prefix}:{local_name}"
    return f"<{iri}>"


def _render_variable(variable: "Variable", prefixes: Optional[Mapping[str, str]] = None) -> str:
    iri = variable.iri.str
    local_name = iri[len(SWRL):]
    # Unprefixed ``?x`` parses as ``swrl#x``, so the default namespace needs no prefix.
    if iri.startswith(SWRL) and re.fullmatch(r"[A-Za-z_][\w.-]*", local_name):
        return "?" + local_name
    return "?" + _render_iri(iri, prefixes)


def _render_argument(argument, prefixes: Optional[Mapping[str, str]] = None) -> str:
    if isinstance(argument, Variable):
        return _render_variable(argument, prefixes)
    if isinstance(argument, OWLNamedIndividual):
        return _render_iri(argument.iri.str, prefixes)
    if isinstance(argument, OWLLiteral):
        lexical = json.dumps(argument.get_literal(), ensure_ascii=False)
        return f"{lexical}^^{_render_iri(argument.get_datatype().str, prefixes)}"
    raise TypeError(f"Unsupported SWRL argument: {argument!r}")


def _literal_argument(value: str, datatype_iri: Optional[str] = None,
                      prefixes: Optional[Mapping[str, str]] = None) -> OWLLiteral:
    """Parse a simple SWRL literal, retaining explicit datatype IRIs when supplied."""
    value = value.strip()
    typed_literal = re.fullmatch(r"(.+)\^\^(.+)", value)
    if typed_literal:
        value = typed_literal.group(1).strip()
        datatype_iri = _resolve_iri(typed_literal.group(2).strip(), "", prefixes)
    if value.startswith(("'", '"')):
        try:
            parsed = ast.literal_eval(value)
        except (SyntaxError, ValueError) as error:
            raise ValueError(f"Invalid quoted SWRL literal: {value}") from error
        if not isinstance(parsed, str):
            raise ValueError(f"Quoted SWRL literal must be a string: {value}")
        value = parsed

    datatype = OWLDatatype(datatype_iri) if datatype_iri is not None else None
    local_type = _iri_remainder(datatype_iri) if datatype_iri is not None else ""
    integer_types = {
        "integer", "int", "long", "short", "byte", "nonNegativeInteger", "nonPositiveInteger",
        "positiveInteger", "negativeInteger", "unsignedLong", "unsignedInt", "unsignedShort", "unsignedByte",
    }

    if datatype_iri is not None and local_type == "string":
        return OWLLiteral(value, type_=datatype)
    if datatype_iri is not None and local_type in integer_types:
        return OWLLiteral(int(value), type_=datatype)
    if datatype_iri is not None and local_type == "decimal":
        return OWLLiteral(Decimal(value), type_=datatype or DecimalOWLDatatype)
    if datatype_iri is not None and local_type in ("float", "double"):
        literal_type = datatype or (FloatOWLDatatype if local_type == "float" else DoubleOWLDatatype)
        return OWLLiteral(float(value), type_=literal_type)
    if datatype_iri is not None and local_type == "boolean":
        normalized = value.lower()
        if normalized not in ("true", "false", "1", "0"):
            raise ValueError(f"Invalid xsd:boolean SWRL literal: {value}")
        return OWLLiteral(normalized in ("true", "1"), type_=datatype or BooleanOWLDatatype)

    if datatype_iri is not None:
        if local_type in DATATYPES and local_type not in integer_types:
            try:
                if local_type == "decimal":
                    return OWLLiteral(Decimal(value), type_=datatype)
                if local_type in ("float", "double"):
                    return OWLLiteral(float(value), type_=datatype)
            except (ArithmeticError, ValueError):
                pass
        return lexical_literal(value, datatype)

    normalized = value.lower()
    if normalized in ("true", "false"):
        return OWLLiteral(normalized == "true")
    if re.fullmatch(r"[+-]?\d+", value):
        return OWLLiteral(int(value))
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|[+-]?\d+[eE][+-]?\d+", value):
        return OWLLiteral(float(value))
    return OWLLiteral(value)

class Variable(metaclass=ABCMeta):
    """Represents a variable in SWRL syntax"""
    iri: IRI # should have the correct namespace, e.g: http://www.w3.org/2003/11/swrl#x

    def __init__(self, iri:Union[IRI, str]):
        if isinstance(iri, str):
            self.iri = IRI.create(iri)
        elif isinstance(iri, IRI):
            self.iri = iri
        else:
            raise TypeError(f"Expected 'iri' to be an instance of IRI or str, got {type(iri).__name__} instead ({iri!r}).")

    def is_i_variable(self):
        if isinstance(self, IVariable):
            return True
        return False

    def is_d_variable(self):
        if isinstance(self, DVariable):
            return True
        return False

    def __repr__(self):
        return f"{type(self).__name__}({self.iri})"

    def __eq__(self, other):
        if type(other) is type(self):
            return self.iri == other.iri
        return False

    def __str__(self):
        return "?" + self.iri.remainder

    def __hash__(self):
        return hash((type(self).__name__, self.iri))


class DVariable(Variable):
    """Represents a data variable in SWRL syntax"""
    def __repr__(self):
        return f"DVariable({self.iri})"


class IVariable(Variable):
    """Represents a individual variable in SWRL syntax"""

    def __repr__(self):
        return f"IVariable({self.iri})"


class Atom(metaclass=ABCMeta):
    """Represents an Atom in SWRL syntax"""

    def to_string(self, prefixes: Optional[Mapping[str, str]] = None) -> str:
        """Render this atom with QNames where *prefixes* match, otherwise full IRIs."""
        return _render_atom(self, prefixes)

    def __eq__(self, other):
        if type(other) is type(self):
            return self.__repr__() == other.__repr__()
        return False

    @staticmethod
    def from_string(atom_str: str, namespace: str = "", dp_predicates: List[str] = None,
                    prefixes: Mapping[str, str] = None):
        """
        Parses a SWRL atom like 'parent(?x, ?y)' or 'person(?x)'.

        Returns:
            An Atom object.
        """
        # Predicate accepts a QName, a full IRI, or a <full IRI>.
        pattern = r'^\s*(<[^>]+>|[^\s(]+)\s*\((.*)\)\s*$'
        match = re.match(pattern, atom_str)

        if not match:
            raise ValueError(f"Invalid SWRL atom: {atom_str}")

        predicate = match.group(1)
        args = _split_arguments(match.group(2))
        resolved_predicate = _resolve_iri(predicate, namespace, prefixes)
        local_predicate = _iri_remainder(resolved_predicate)
        same_as = predicate == "sameAs" or resolved_predicate == "http://www.w3.org/2002/07/owl#sameAs"
        different_from = predicate == "differentFrom" or resolved_predicate == "http://www.w3.org/2002/07/owl#differentFrom"

        def individual_argument(value: str):
            if value.startswith("?"):
                return IVariable(_resolve_iri(value[1:], SWRL, prefixes))
            return OWLNamedIndividual(_resolve_iri(value, namespace, prefixes))

        def data_argument(value: str):
            if value.startswith("?"):
                return DVariable(_resolve_iri(value[1:], SWRL, prefixes))
            return _literal_argument(value, prefixes=prefixes)

        is_datatype = predicate.strip("<>") in DATATYPES or resolved_predicate.startswith(XSD)
        if len(args) == 1 and is_datatype:
            datatype_iri = resolved_predicate if ":" in predicate or predicate.startswith("<") else XSD + predicate
            argument = DVariable(_resolve_iri(args[0][1:], SWRL, prefixes)) if args[0].startswith("?") else _literal_argument(args[0], datatype_iri, prefixes)
            return DataRangeAtom(OWLDatatype(datatype_iri), argument)
        if len(args) == 1:
            return ClassAtom(OWLClass(resolved_predicate), individual_argument(args[0]))

        is_builtin = local_predicate in BUILTINS and (predicate in BUILTINS or resolved_predicate.startswith(SWRLB))
        if len(args) == 2 and not same_as and not different_from and not is_builtin:
            data_predicates = set(dp_predicates or [])
            data_predicates.update(_resolve_iri(item, namespace, prefixes) for item in (dp_predicates or []))
            if predicate in data_predicates or resolved_predicate in data_predicates or local_predicate in data_predicates:
                return DataPropertyAtom(OWLDataProperty(resolved_predicate), individual_argument(args[0]), data_argument(args[1]))
            return ObjectPropertyAtom(OWLObjectProperty(resolved_predicate),
                                      individual_argument(args[0]), individual_argument(args[1]))

        if len(args) == 2 and (same_as or different_from):
            arguments = [individual_argument(arg) for arg in args]
            return SameAsAtom(*arguments) if same_as else DifferentFromAtom(*arguments)

        if is_builtin:
            builtin_iri = resolved_predicate if ":" in predicate or predicate.startswith("<") else SWRLB + predicate
            return BuiltInAtom(IRI.create(builtin_iri), [data_argument(arg) for arg in args])

        raise ValueError(f"Invalid SWRL atom: {atom_str}")

    @abstractmethod
    def is_class_assertion(self):
        pass

    @abstractmethod
    def is_property_assertion(self):
        pass

    @abstractmethod
    def is_same_as(self):
        pass

    @abstractmethod
    def is_different_from(self):
        pass

    @abstractmethod
    def is_builtin(self):
        pass

def r(argument):
    """Returns the right string format of a given argument depending on its type"""
    if isinstance(argument, Variable):
        return str(argument)
    if isinstance(argument, OWLLiteral):
        return str(argument.get_literal())
    if not hasattr(argument, "iri"):
        from owlapy.render import owl_expression_to_dl
        return f"({owl_expression_to_dl(argument)})"
    return argument.iri.remainder

def t(argument):
    """Returns the representation for a given argument"""
    if not hasattr(argument, "iri"):
        return repr(argument)
    return f"{type(argument).__name__}({argument.iri.str})"

class ClassAtom(Atom):
    """Represents a class atom in SWRL syntax"""
    argument1: Union[IVariable, OWLNamedIndividual]
    cls: OWLClassExpression

    def __init__(self, cls: OWLClassExpression, argument1: Union[IVariable, OWLNamedIndividual]):
        # SWRL allows any class expression here (e.g. Protégé's ``(hasChild some Person)(?x)``).
        if not isinstance(cls, OWLClassExpression):
            raise TypeError(f"Expected 'cls' to be an instance of OWLClassExpression, got {type(cls).__name__} instead ({cls!r}).")
        if not isinstance(argument1, (IVariable, OWLNamedIndividual)):
            raise TypeError(f"Expected 'argument1' to be an instance of IVariable or OWLNamedIndividual, got {type(argument1).__name__} instead ({argument1!r}).")
        self.cls = cls
        self.argument1 = argument1

    def is_class_assertion(self):
        return True

    def is_property_assertion(self):
        return False

    def is_same_as(self):
        return False

    def is_different_from(self):
        return False

    def is_builtin(self):
        return False

    def __str__(self):
        return f"{r(self.cls)}({r(self.argument1)})"

    def __repr__(self):
        return f"ClassAtom({t(self.cls)}, {t(self.argument1)})"

    def __hash__(self):
        return hash(("ClassAtom",self.cls, self.argument1))

    def __eq__(self, other):
        if type(other) is type(self):
            return self.cls == other.cls and self.argument1 == other.argument1
        return False

class DataRangeAtom(Atom):
    """Represents a data range atom in SWRL syntax"""
    argument1: Union[DVariable, OWLLiteral]
    datatype: OWLDataRange

    def __init__(self, datatype: OWLDataRange, argument1: Union[DVariable, OWLLiteral]):
        # SWRL allows any data range here (e.g. ``{1, 2}`` or ``xsd:integer[>= 18]``).
        if not isinstance(datatype, OWLDataRange):
            raise TypeError(f"Expected 'datatype' to be an instance of OWLDataRange, got {type(datatype).__name__} instead ({datatype!r}).")
        if not isinstance(argument1, (DVariable, OWLLiteral)):
            raise TypeError(f"Expected 'argument1' to be an instance of DVariable or OWLLiteral, got {type(argument1).__name__} instead ({argument1!r}).")
        self.datatype = datatype
        self.argument1 = argument1

    def is_class_assertion(self):
        return True

    def is_property_assertion(self):
        return False

    def is_same_as(self):
        return False

    def is_different_from(self):
        return False

    def is_builtin(self):
        return False

    def __str__(self):
        return f"{r(self.datatype)}({r(self.argument1)})"

    def __repr__(self):
        return f"DataRangeAtom({t(self.datatype)} {t(self.argument1)})"

    def __hash__(self):
        return hash(("DataRangeAtom",self.datatype, self.argument1))

    def __eq__(self, other):
        if type(other) is type(self):
            return self.datatype == other.datatype and self.argument1 == other.argument1
        return False


class PropertyAtom(Atom, metaclass=ABCMeta):
    """Represents a property atom in SWRL syntax"""
    def __init__(self, prop: Union[OWLObjectProperty, OWLDataProperty], argument1, argument2):
        self.argument1 = argument1
        self.argument2 = argument2
        self.prop = prop

    def is_class_assertion(self):
        return False

    def is_property_assertion(self):
        return True

    def is_same_as(self):
        return False

    def is_different_from(self):
        return False

    def is_builtin(self):
        return False

    def __str__(self):
        return f"{r(self.prop)}({r(self.argument1)}, {r(self.argument2)})"


class ObjectPropertyAtom(PropertyAtom):
    """Represents an object property atom in SWRL syntax"""
    argument1: Union[OWLNamedIndividual, IVariable]
    argument2: Union[OWLNamedIndividual, IVariable]
    prop: OWLObjectProperty

    def __init__(self, prop: OWLObjectProperty, argument1: Union[OWLNamedIndividual, IVariable],
                 argument2: Union[OWLNamedIndividual, IVariable]):
        if not isinstance(prop, OWLObjectProperty):
            raise TypeError(f"Expected 'prop' to be an instance of OWLObjectProperty, got {type(prop).__name__} instead ({prop!r}).")
        if not isinstance(argument1, (OWLNamedIndividual, IVariable)):
            raise TypeError(f"Expected 'argument1' to be an instance of OWLNamedIndividual or IVariable, got {type(argument1).__name__} instead ({argument1!r}).")
        if not isinstance(argument2, (OWLNamedIndividual, IVariable)):
            raise TypeError(f"Expected 'argument2' to be an instance of OWLNamedIndividual or IVariable, got {type(argument2).__name__} instead ({argument2!r}).")
        super().__init__(prop, argument1, argument2)

    def __repr__(self):
        return f"ObjectPropertyAtom({t(self.prop)}, {t(self.argument1)}, {t(self.argument2)})"

    def __hash__(self):
        return hash(("ObjectPropertyAtom",self.prop, self.argument1, self.argument2))

    def __eq__(self, other):
        if type(other) is type(self):
            return self.prop == other.prop and self.argument1 == other.argument1 and self.argument2 == other.argument2
        return False


class DataPropertyAtom(PropertyAtom):
    """Represents a data property atom in SWRL syntax"""
    argument1: Union[OWLNamedIndividual, IVariable]
    argument2: Union[OWLLiteral, DVariable]
    prop: OWLDataProperty

    def __init__(self, prop: OWLDataProperty, argument1: Union[OWLNamedIndividual, IVariable],
                 argument2: Union[OWLLiteral, DVariable]):
        if not isinstance(prop, OWLDataProperty):
            raise TypeError(f"Expected 'prop' to be an instance of OWLDataProperty, got {type(prop).__name__} instead ({prop!r}).")
        if not isinstance(argument1, (OWLNamedIndividual, IVariable)):
            raise TypeError(f"Expected 'argument1' to be an instance of OWLNamedIndividual or IVariable, got {type(argument1).__name__} instead ({argument1!r}).")
        if not isinstance(argument2, (OWLLiteral, DVariable)):
            raise TypeError(f"Expected 'argument2' to be an instance of OWLLiteral or DVariable, got {type(argument2).__name__} instead ({argument2!r}).")
        super().__init__(prop, argument1, argument2)

    def __repr__(self):
        return f"DataPropertyAtom({t(self.prop)}, {t(self.argument1)}, {t(self.argument2)})"

    def __hash__(self):
        return hash(("DataPropertyAtom",self.prop, self.argument1, self.argument2))

    def __eq__(self, other):
        if type(other) is type(self):
            return self.prop == other.prop and self.argument1 == other.argument1 and self.argument2 == other.argument2
        return False

class SameAsAtom(Atom):
    """Represents a 'same-as' atom in SWRL syntax"""
    argument1: Union[IVariable, OWLNamedIndividual]
    argument2: Union[IVariable, OWLNamedIndividual]

    def __init__(self, argument1: Union[IVariable, OWLNamedIndividual], argument2: Union[IVariable, OWLNamedIndividual]):
        if not isinstance(argument1, (IVariable, OWLNamedIndividual)):
            raise TypeError(f"Expected 'argument1' to be an instance of IVariable or OWLNamedIndividual, got {type(argument1).__name__} instead ({argument1!r}).")
        if not isinstance(argument2, (IVariable, OWLNamedIndividual)):
            raise TypeError(f"Expected 'argument2' to be an instance of IVariable or OWLNamedIndividual, got {type(argument2).__name__} instead ({argument2!r}).")
        self.argument1 = argument1
        self.argument2 = argument2

    def is_class_assertion(self):
        return False

    def is_property_assertion(self):
        return False

    def is_same_as(self):
        return True

    def is_different_from(self):
        return False

    def is_builtin(self):
        return False

    def __str__(self):
        return f"sameAs({r(self.argument1)}, {r(self.argument2)})"

    def __repr__(self):
        return f"SameAs({t(self.argument1)}, {t(self.argument2)})"

    def __hash__(self):
        return hash(("SameAsAtom",self.argument1, self.argument2))

    def __eq__(self, other):
        if type(other) is type(self):
            return self.argument1 == other.argument1 and self.argument2 == other.argument2
        return False


class DifferentFromAtom(Atom):
    """Represents a 'different-from' atom in SWRL syntax"""
    argument1: Union[IVariable, OWLNamedIndividual]
    argument2: Union[IVariable, OWLNamedIndividual]

    def __init__(self, argument1: Union[IVariable, OWLNamedIndividual], argument2: Union[IVariable, OWLNamedIndividual]):
        if not isinstance(argument1, (IVariable, OWLNamedIndividual)):
            raise TypeError(f"Expected 'argument1' to be an instance of IVariable or OWLNamedIndividual, got {type(argument1).__name__} instead ({argument1!r}).")
        if not isinstance(argument2, (IVariable, OWLNamedIndividual)):
            raise TypeError(f"Expected 'argument2' to be an instance of IVariable or OWLNamedIndividual, got {type(argument2).__name__} instead ({argument2!r}).")
        self.argument1 = argument1
        self.argument2 = argument2

    def is_class_assertion(self):
        return False

    def is_property_assertion(self):
        return False

    def is_same_as(self):
        return False

    def is_different_from(self):
        return True

    def is_builtin(self):
        return False

    def __str__(self):
        return f"differentFrom({r(self.argument1)}, {r(self.argument2)})"

    def __repr__(self):
        return f"DifferentFrom({t(self.argument1)}, {t(self.argument2)})"

    def __hash__(self):
        return hash(("DifferentFromAtom",self.argument1, self.argument2))

    def __eq__(self, other):
        if type(other) is type(self):
            return self.argument1 == other.argument1 and self.argument2 == other.argument2
        return False


class BuiltInAtom(Atom):
    """Represents a built-in atom in SWRL syntax"""
    predicate: IRI # should have the correct prefix, e.g: http://www.w3.org/2003/11/swrlb#divide
    arguments: List[Union[IVariable, DVariable, OWLLiteral]]

    def __init__(self, predicate: IRI, arguments: List[Union[IVariable, DVariable, OWLLiteral]]):
        if not isinstance(predicate, IRI):
            raise TypeError(f"Expected 'predicate' to be an instance of IRI, got {type(predicate).__name__} instead ({predicate!r}).")
        arguments = list(arguments)
        for i, arg in enumerate(arguments):
            if not isinstance(arg, (IVariable, DVariable, OWLLiteral)):
                raise TypeError(f"Expected all arguments to be instances of IVariable, DVariable or OWLLiteral, got {type(arg).__name__} instead ({arg!r}) at index {i}.")
        self.predicate = predicate
        self.arguments = arguments


    def is_class_assertion(self):
        return False

    def is_property_assertion(self):
        return False

    def is_same_as(self):
        return False

    def is_different_from(self):
        return False

    def is_builtin(self):
        return True

    def __str__(self):
        args_to_print = ""
        for arg in self.arguments:
            if isinstance(arg, OWLLiteral):
                args_to_print += str(arg._v) + ", "
            else:
                args_to_print += str(arg) + ", "
        return f"{str(self.predicate.remainder)}({args_to_print[:-2]})"

    def __repr__(self):
        args_list ='['
        for arg in self.arguments:
            args_list = arg.__repr__()
        args_list += ']'
        return f'BuiltInAtom(IRI.create({self.predicate.str}), {args_list})'

    def __hash__(self):
        return hash(("BuiltInAtom", self.predicate, tuple(self.arguments)))

    def __eq__(self, other):
        if type(other) is type(self):
            return self.predicate == other.predicate and self.arguments == other.arguments
        return False


def _render_atom(atom: Atom, prefixes: Optional[Mapping[str, str]] = None) -> str:
    anonymous = (atom.cls if isinstance(atom, ClassAtom) and not isinstance(atom.cls, OWLClass) else
                 atom.datatype if isinstance(atom, DataRangeAtom) and not isinstance(atom.datatype, OWLDatatype) else None)
    if anonymous is not None:
        raise TypeError(f"SWRL rule syntax cannot express the anonymous predicate {anonymous!r}; "
                        "only named classes and datatypes can be rendered with to_string(). Use str() to display it.")
    if isinstance(atom, ClassAtom):
        predicate = _render_iri(atom.cls.str, prefixes)
        arguments = _render_argument(atom.argument1, prefixes)
    elif isinstance(atom, ObjectPropertyAtom):
        predicate = _render_iri(atom.prop.str, prefixes)
        arguments = f"{_render_argument(atom.argument1, prefixes)}, {_render_argument(atom.argument2, prefixes)}"
    elif isinstance(atom, DataPropertyAtom):
        predicate = _render_iri(atom.prop.str, prefixes)
        arguments = f"{_render_argument(atom.argument1, prefixes)}, {_render_argument(atom.argument2, prefixes)}"
    elif isinstance(atom, DataRangeAtom):
        predicate = _render_iri(atom.datatype.str, prefixes)
        arguments = _render_argument(atom.argument1, prefixes)
    elif isinstance(atom, BuiltInAtom):
        predicate = _render_iri(atom.predicate.str, prefixes)
        arguments = ", ".join(_render_argument(arg, prefixes) for arg in atom.arguments)
    elif isinstance(atom, SameAsAtom):
        predicate = "sameAs"
        arguments = f"{_render_argument(atom.argument1, prefixes)}, {_render_argument(atom.argument2, prefixes)}"
    elif isinstance(atom, DifferentFromAtom):
        predicate = "differentFrom"
        arguments = f"{_render_argument(atom.argument1, prefixes)}, {_render_argument(atom.argument2, prefixes)}"
    else:
        raise TypeError(f"Unsupported SWRL atom: {atom!r}")
    return f"{predicate}({arguments})"


class Rule(OWLLogicalAxiom):
    """Represents a rule in SWRL syntax"""
    body_atoms: List[Atom]
    head_atoms: List[Atom]

    def __init__(self, body_atoms: Union[Atom, List[Atom]], head_atoms: Union[Atom, List[Atom]],
                 annotations: Optional[Iterable] = None):
        for name, atoms in (("body_atoms", body_atoms), ("head_atoms", head_atoms)):
            if isinstance(atoms, Atom):
                continue
            if isinstance(atoms, (list, tuple)):
                for i, a in enumerate(atoms):
                    if not isinstance(a, Atom):
                        raise TypeError(f"Expected all elements of '{name}' to be instances of Atom, got {type(a).__name__} instead ({a!r}) at index {i}.")
                continue
            raise TypeError(f"Expected '{name}' to be an instance of Atom or an iterable of Atom, got {type(atoms).__name__} instead ({atoms!r}).")
        self.body_atoms = [body_atoms] if isinstance(body_atoms, Atom) else list(body_atoms)
        self.head_atoms = [head_atoms] if isinstance(head_atoms, Atom) else list(head_atoms)
        self.body = self.body_atoms
        self.head = self.head_atoms
        super().__init__(annotations=annotations)

    @staticmethod
    def from_string(rule: str, namespace: str = "", dp_predicates: List[str] = None,
                    prefixes: Mapping[str, str] = None):
        """
        Parses a SWRL rule given as a string.
        Use '^' for composition of atoms and '->' for consequent implication.
        E.g. of a valid rule: 'parent(?x,?y) ^ brother(?y,?z) -> uncle(?x,?z)'

        Args:
            rule: The SWRL rule in string format that is to be parsed
            namespace: The namespace of the ontology
            dp_predicates: (optional) List of data property predicates that will help in the correct mapping of
                        property type (by default property atoms are considered as object property atoms except when
                        specifying data property predicates in this argument)
            prefixes: Optional prefix -> namespace mapping, e.g. ``{"fam": "http://example.org/family#"}``.

        Returns:
            A SWRL Rule object.
        """
        parts = _split_top_level(rule, "->")
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise ValueError(f"Invalid SWRL rule: {rule}")
        body_str, head_str = parts
        body_atoms_str = _split_top_level(body_str, "^")
        head_atoms_str = _split_top_level(head_str, "^")

        body_atoms = [Atom.from_string(atom_str, namespace, dp_predicates, prefixes) for atom_str in body_atoms_str]
        head_atoms = [Atom.from_string(atom_str, namespace, dp_predicates, prefixes) for atom_str in head_atoms_str]

        return Rule(body_atoms, head_atoms)

    def __str__(self):
        body = " ^ ".join(map(str, self.body))
        head = " ^ ".join(map(str, self.head))
        return f"{body} -> {head}"

    def to_string(self, prefixes: Optional[Mapping[str, str]] = None) -> str:
        """Render a lossless rule string using QNames from *prefixes*.

        IRIs without a matching prefix are emitted in ``<absolute-IRI>`` form.
        Unlike ``str(rule)``, this preserves mixed namespaces and variable IRIs
        and can be parsed back with :meth:`from_string`.
        """
        body = " ^ ".join(atom.to_string(prefixes) for atom in self.body)
        head = " ^ ".join(atom.to_string(prefixes) for atom in self.head)
        return f"{body} -> {head}"

    def __repr__(self):
        return f"Rule({[a.__repr__() for a in self.body]}, {[a.__repr__() for a in self.head]})"

    def __eq__(self, other):
        if type(other) is type(self):
                return (set(self.body) == set(other.body) and set(self.head) == set(other.head)
                    and frozenset(self.annotations() or ()) == frozenset(other.annotations() or ()))
        return False

    def __hash__(self):
        return hash(("Rule", frozenset(self.body), frozenset(self.head), frozenset(self.annotations() or ())))
