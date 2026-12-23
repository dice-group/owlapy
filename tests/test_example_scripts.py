"""Smoke test: the offline examples run without errors from any directory (#340).

Examples that need an LLM, a server or a SPARQL endpoint, and the long benchmarks, are left out.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FAMILY = str(ROOT / "KGs/Family/family-benchmark_rich_background.owl")

EXAMPLES = {
    "ce_simplification_example.py": [],
    "create_and_convert_expressions.py": [],
    "ontology_contrastive_explanation.py": [],
    "ontology_engineering.py": [],
    "ontology_justification.py": ["--ontology_path", FAMILY, "--namespace", "http://www.benchmark.org/family#",
                                  "--individual_name", "F1F2", "--class_expression", "∃ hasChild.Female"],
    "ontology_reasoning.py": [],
    "ontology_reasoning_retrieval.py": [],
    "ontology_reasoning_retrieval_agreements.py": [],
    "parse_expressions.py": [],
    "property_query_example.py": [],
    "rdflib_reasoner_example.py": [],
    "swrl_example.py": [],
    "using_owlapi_adaptor.py": [],
}


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_runs(name, tmp_path):
    # Run in an empty directory: paths must not depend on it, and files the examples write stay out of the repo.
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"}
    result = subprocess.run([sys.executable, str(ROOT / "examples" / name), *EXAMPLES[name]], cwd=tmp_path, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert result.returncode == 0, result.stderr[-3000:]
