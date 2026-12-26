"""Guards on module boundaries: the hidden truth must stay hidden."""

import ast
import re
from pathlib import Path

import pytest

from pricepilot.database.models import Base

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "pricepilot"
TRUTH_MODULES = ("parameters", "truth", "market", "evaluation", "backtest", "strategies")
# Orchestration may run the simulator; model code may not.
ORCHESTRATION = {PACKAGE / "cli.py", PACKAGE / "services" / "pipeline.py"}


def _imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def _model_code() -> list[Path]:
    files = [p for p in PACKAGE.rglob("*.py") if "simulation" not in p.parts]
    files += [*ROOT.joinpath("api").rglob("*.py"), *ROOT.joinpath("dashboard").rglob("*.py")]
    return [p for p in files if p not in ORCHESTRATION]


@pytest.mark.parametrize("path", _model_code(), ids=lambda p: str(p.relative_to(ROOT)))
def test_model_code_cannot_import_ground_truth(path: Path) -> None:
    forbidden = {f"pricepilot.simulation.{name}" for name in TRUTH_MODULES}
    leaks = {i for i in _imports(path) if any(i == f or i.startswith(f + ".") for f in forbidden)}
    assert not leaks


def test_ground_truth_never_reaches_the_database_schema() -> None:
    from pricepilot.database.models import Base

    columns = {f"{t.name}.{c.name}" for t in Base.metadata.sorted_tables for c in t.columns}
    assert not [c for c in columns if "true" in c or "truth" in c or "latent" in c]


def test_observable_tables_exclude_hidden_columns(tables) -> None:
    hidden = {"elasticity", "cross_elasticity", "markup", "market_markup", "base_units", "activity"}
    for name, frame in tables.items():
        assert not hidden & set(frame.columns), name


def test_ci_runs_every_test_file() -> None:
    """A new integration test must be added to a group, or it would never run on GitHub."""
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    missing = [
        path.name
        for path in (root / "tests" / "integration").glob("test_*.py")
        if f"tests/integration/{path.name}" not in workflow
    ]
    assert missing == []


def test_the_data_dictionary_describes_every_table_and_column() -> None:
    """A new column must be explained in the same change that adds it."""
    text = (ROOT / "docs/data_dictionary.md").read_text(encoding="utf-8")
    sections = dict(re.findall(r"^### `(\w+)`$(.*?)(?=^##|\Z)", text, re.M | re.S))
    missing = [
        f"{name}.{column.name}"
        for name, table in Base.metadata.tables.items()
        for column in table.columns
        if f"`{column.name}`" not in sections.get(name, "")
    ]
    assert not missing
