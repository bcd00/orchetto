"""Integration tests for the pipeline loader (Phase 3).

These tests exercise :func:`orchetto.loader.load_pipeline_from_module` against
real files on disk, including the shared fixture at
``tests/fixtures/basic_pipeline.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from orchetto.errors import LoaderError
from orchetto.loader import load_pipeline_from_module
from orchetto.model.defs import PipelineDef

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
BASIC_PIPELINE = FIXTURES / "basic_pipeline.py"


def test_load_basic_pipeline_fixture() -> None:
    pipeline = load_pipeline_from_module(str(BASIC_PIPELINE))
    assert isinstance(pipeline, PipelineDef)
    assert pipeline.name == "sample"
    assert len(pipeline.steps) == 4
    assert len(pipeline.external_assets) == 2
    step_names = {s.name for s in pipeline.steps}
    assert step_names == {"clean_customers", "clean_orders", "merge", "report"}


def test_load_basic_pipeline_accepts_str_path() -> None:
    pipeline = load_pipeline_from_module(str(BASIC_PIPELINE))
    assert pipeline.name == "sample"


def test_load_basic_pipeline_step_kinds() -> None:
    pipeline = load_pipeline_from_module(str(BASIC_PIPELINE))
    kinds = {s.name: s.kind for s in pipeline.steps}
    assert kinds["clean_customers"] == "python"
    assert kinds["clean_orders"] == "python"
    assert kinds["merge"] == "bash"
    assert kinds["report"] == "notebook"


# ---------------------------------------------------------------------------
# Error paths
# ---------------------------------------------------------------------------


def test_load_missing_file_raises_clean_error(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.py"
    with pytest.raises(LoaderError, match="not found"):
        load_pipeline_from_module(str(missing))


def test_load_directory_raises_clean_error(tmp_path: Path) -> None:
    with pytest.raises(LoaderError, match="not a file"):
        load_pipeline_from_module(str(tmp_path))


def test_load_non_python_file_raises_clean_error(tmp_path: Path) -> None:
    other = tmp_path / "pipeline.txt"
    other.write_text("not python")
    with pytest.raises(LoaderError, match="Python file"):
        load_pipeline_from_module(str(other))


def test_load_module_without_pipeline_attribute(tmp_path: Path) -> None:
    module = tmp_path / "no_pipeline.py"
    module.write_text("x = 1\n")
    with pytest.raises(LoaderError, match="does not define a pipeline"):
        load_pipeline_from_module(str(module))


def test_load_module_with_wrong_type(tmp_path: Path) -> None:
    module = tmp_path / "wrong_type.py"
    module.write_text("pipeline = {'name': 'not a PipelineDef'}\n")
    with pytest.raises(LoaderError, match="expected PipelineDef"):
        load_pipeline_from_module(str(module))


def test_load_module_with_import_error(tmp_path: Path) -> None:
    module = tmp_path / "broken.py"
    module.write_text("import this_module_does_not_exist_xyz\n")
    with pytest.raises(LoaderError, match="Failed to import"):
        load_pipeline_from_module(str(module))


def test_load_module_with_pipe_alias(tmp_path: Path) -> None:
    module = tmp_path / "alias.py"
    module.write_text("from orchetto import Pipeline\npipe = Pipeline(name='aliased')\n")
    pipeline = load_pipeline_from_module(str(module))
    assert pipeline.name == "aliased"


def test_load_module_pipeline_wins_over_pipe(tmp_path: Path) -> None:
    module = tmp_path / "both.py"
    module.write_text(
        "from orchetto import Pipeline\n"
        "pipe = Pipeline(name='from_pipe')\n"
        "pipeline = Pipeline(name='from_pipeline')\n"
    )
    pipeline = load_pipeline_from_module(str(module))
    assert pipeline.name == "from_pipeline"
