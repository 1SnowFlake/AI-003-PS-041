"""Meta-test ensuring every BR ID in docs/design.md is covered by at least one test."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESIGN_MD = ROOT / "docs" / "design.md"
TESTS_DIR = ROOT / "tests"
BR_PATTERN = re.compile(r"BR-\d{2}")


def _extract_design_br_ids() -> set[str]:
    text = DESIGN_MD.read_text(encoding="utf-8")
    return set(re.findall(r"\|\s*\*\*(BR-\d{2})\*\*\s*\|", text))


def _extract_tested_br_ids() -> set[str]:
    covered: set[str] = set()
    for test_file in sorted(TESTS_DIR.glob("test_*.py")):
        if test_file.name == "test_rule_coverage.py":
            continue
        tree = ast.parse(test_file.read_text(encoding="utf-8"), filename=str(test_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                covered.update(BR_PATTERN.findall(node.name.upper().replace("BR", "BR-")))
                doc = ast.get_docstring(node) or ""
                covered.update(BR_PATTERN.findall(doc))
    return covered


def test_every_business_rule_has_a_test():
    """Fail if any BR ID in docs/design.md lacks a test referencing it in name or docstring."""
    design_ids = _extract_design_br_ids()
    assert design_ids, "No BR IDs found in docs/design.md"
    tested_ids = _extract_tested_br_ids()
    missing = sorted(design_ids - tested_ids)
    assert not missing, f"Business rules missing test coverage: {missing}"
