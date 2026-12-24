"""Tests for the names exported from the top-level `owlapy` package (#336)."""
import importlib
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import owlapy

ROOT = Path(__file__).resolve().parent.parent


def _run(script: str, cwd=None) -> str:
    """Run in a fresh interpreter: this process has long since imported everything."""
    # Put this checkout first, so a copy of owlapy in site-packages is never tested instead.
    script = f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + textwrap.dedent(script)
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120, cwd=cwd)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("name", owlapy.__all__)
def test_every_name_in_all_is_importable(name):
    namespace = {}
    exec(f"from owlapy import {name}", namespace)
    assert namespace[name] is getattr(owlapy, name)
    assert name in dir(owlapy)


def test_all_has_no_duplicates():
    assert len(owlapy.__all__) == len(set(owlapy.__all__))


@pytest.mark.parametrize("module, name", [
    ("iri", "IRI"),
    ("class_expression", "OWLClass"),
    ("class_expression", "OWLObjectSomeValuesFrom"),
    ("owl_property", "OWLObjectProperty"),
    ("owl_property", "OWLDataProperty"),
    ("owl_individual", "OWLNamedIndividual"),
    ("owl_literal", "OWLLiteral"),
    ("owl_axiom", "OWLSubClassOfAxiom"),
    ("owl_ontology", "RDFLibOntology"),
    ("owl_ontology", "SyncOntology"),
    ("owl_reasoner", "SyncReasoner"),
])
def test_exports_are_the_same_objects_as_in_their_modules(module, name):
    assert name in owlapy.__all__
    assert getattr(owlapy, name) is getattr(importlib.import_module(f"owlapy.{module}"), name)


@pytest.mark.parametrize("name", ["Ontology", "StructuralReasoner", "ToOwlready2", "FromOwlready2"])
def test_owlready2_backed_classes_are_not_exported(name):
    assert name not in owlapy.__all__
    assert not hasattr(owlapy, name)


def test_unknown_name_raises():
    with pytest.raises(AttributeError, match="no attribute 'NoSuchClass'"):
        owlapy.NoSuchClass
    with pytest.raises(ImportError):
        exec("from owlapy import NoSuchClass")


def test_import_is_lazy_and_does_not_start_the_jvm():
    _run("""
        import jpype
        import owlapy
        assert 'owlapy.owl_reasoner' not in sys.modules
        assert 'SyncReasoner' in dir(owlapy)
        assert 'owlapy.owl_reasoner' not in sys.modules
        from owlapy import SyncReasoner
        assert SyncReasoner is sys.modules['owlapy.owl_reasoner'].SyncReasoner
        assert 'SyncReasoner' in vars(owlapy)
        from owlapy import *
        assert not jpype.isJVMStarted()
    """)


def test_all_names_importable_without_owlready2():
    _run("""
        sys.modules['owlready2'] = None  # makes `import owlready2` raise ModuleNotFoundError
        import owlapy
        for name in owlapy.__all__:
            getattr(owlapy, name)
    """)


@pytest.mark.parametrize("module", ["iri", "class_expression", "owl_axiom", "owl_property", "owl_literal", "owl_ontology", "owl_reasoner", "swrl", "utils"])
def test_submodules_can_be_imported_first(module):
    """No circular import, whichever submodule a program imports first."""
    _run(f"import owlapy.{module}")


def test_readme_knowledge_engineering_snippet(tmp_path):
    """The snippet runs as written and needs a single owlapy import."""
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("### OWL Knowledge Engineering", 1)[1]
    snippet = re.search(r"```python\n(.*?)```", section, re.DOTALL).group(1)
    assert len(re.findall(r"^(?:from|import) ", snippet, re.MULTILINE)) == 1
    (tmp_path / "snippet.py").write_text(snippet, encoding="utf-8")
    _run("exec(open('snippet.py', encoding='utf-8').read())", cwd=tmp_path)
    assert (tmp_path / "example_ontology.owl").exists()
