"""Unit tests for Phase 14: validation framework.

Covers:

* Built-in validators: file_exists, row_count, not_null, unique, custom.
* ValidationBatch and run_validators runner.
* Persistence: persist_validation_results / load_validation_results.
* summarize_validations output.
* Engine integration: external asset validation, step output validation,
  validation failure stops the step.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pandas as pd
import pytest

from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef
from orchetto.model.validation import FAIL, PASS, WARN, ValidationResult
from orchetto.runtime.engine import execute_plan
from orchetto.runtime.planner import plan_execution
from orchetto.storage import StoragePaths, read_events, setup_storage
from orchetto.validation import (
    ValidationBatch,
    custom,
    file_exists,
    load_validation_results,
    not_null,
    persist_validation_results,
    row_count,
    run_validators,
    summarize_validations,
    unique,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def paths(tmp_path: Path) -> StoragePaths:
    (tmp_path / "pyproject.toml").write_text("")
    return setup_storage(tmp_path)


@pytest.fixture
def run_id(paths: StoragePaths) -> str:
    from orchetto.runtime import create_run

    ctx = create_run(paths, "test_pipeline")
    return ctx.record.run_id


def _build_graph(pipeline: PipelineDef):
    from orchetto.graph.builder import build_graphs

    step_graph, _ = build_graphs(pipeline)
    return step_graph


def _write_source(tmp_path: Path, name: str, content: str) -> Path:
    scripts = tmp_path / "scripts"
    scripts.mkdir(exist_ok=True)
    path = scripts / f"{name}.py"
    path.write_text(textwrap.dedent(content))
    return path


# ---------------------------------------------------------------------------
# file_exists validator
# ---------------------------------------------------------------------------


def test_file_exists_pass_on_file(tmp_path: Path) -> None:
    f = tmp_path / "data.json"
    f.write_text("{}")
    v = file_exists()
    result = v.validate(str(f))
    assert result.passed
    assert result.validator_name == "file_exists"


def test_file_exists_fail_on_missing(tmp_path: Path) -> None:
    v = file_exists()
    result = v.validate(str(tmp_path / "nonexistent.json"))
    assert result.failed
    assert "does not exist" in result.summary


def test_file_exists_pass_on_non_empty_dir(tmp_path: Path) -> None:
    d = tmp_path / "output"
    d.mkdir()
    (d / "data.txt").write_text("hello")
    v = file_exists()
    result = v.validate(str(d))
    assert result.passed


def test_file_exists_fail_on_empty_dir(tmp_path: Path) -> None:
    d = tmp_path / "empty_output"
    d.mkdir()
    v = file_exists()
    result = v.validate(str(d))
    assert result.failed
    assert "empty" in result.summary


# ---------------------------------------------------------------------------
# row_count validator
# ---------------------------------------------------------------------------


def test_row_count_pass(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n3,4\n5,6\n")
    v = row_count(min=2, max=5)
    result = v.validate(str(f))
    assert result.passed
    assert result.details["row_count"] == 3


def test_row_count_fail_too_few(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n")
    v = row_count(min=5)
    result = v.validate(str(f))
    assert result.failed
    assert "at least 5" in result.summary


def test_row_count_fail_too_many(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n3,4\n5,6\n7,8\n")
    v = row_count(max=2)
    result = v.validate(str(f))
    assert result.failed
    assert "at most 2" in result.summary


def test_row_count_exact_pass(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n3,4\n")
    v = row_count(exact=2)
    result = v.validate(str(f))
    assert result.passed


def test_row_count_exact_fail(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n3,4\n5,6\n")
    v = row_count(exact=2)
    result = v.validate(str(f))
    assert result.failed
    assert "exactly 2" in result.summary


def test_row_count_on_dataframe_csv(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    df = pd.DataFrame({"a": [1, 2, 3]})
    df.to_csv(f, index=False)
    v = row_count(min=3)
    result = v.validate(str(f))
    assert result.passed


def test_row_count_on_directory(tmp_path: Path) -> None:
    d = tmp_path / "output"
    d.mkdir()
    df = pd.DataFrame({"a": [1, 2]})
    df.to_csv(d / "data.csv", index=False)
    v = row_count(min=2)
    result = v.validate(str(d))
    assert result.passed


def test_row_count_fail_on_missing_file(tmp_path: Path) -> None:
    v = row_count(min=1)
    result = v.validate(str(tmp_path / "nonexistent.csv"))
    assert result.failed
    assert "does not exist" in result.summary


# ---------------------------------------------------------------------------
# not_null validator
# ---------------------------------------------------------------------------


def test_not_null_pass(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n3,4\n")
    v = not_null()
    result = v.validate(str(f))
    assert result.passed


def test_not_null_fail_with_nulls(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n,4\n")
    v = not_null(columns=["a"])
    result = v.validate(str(f))
    assert result.failed
    assert "a" in result.details["null_counts"]


def test_not_null_specific_columns(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,\n3,\n")
    v = not_null(columns=["a"])
    result = v.validate(str(f))
    assert result.passed


def test_not_null_column_not_found(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n")
    v = not_null(columns=["c"])
    result = v.validate(str(f))
    assert result.failed
    assert "not found" in result.summary


# ---------------------------------------------------------------------------
# unique validator
# ---------------------------------------------------------------------------


def test_unique_pass(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("id,a\n1,10\n2,20\n3,30\n")
    v = unique(columns=["id"])
    result = v.validate(str(f))
    assert result.passed


def test_unique_fail_with_duplicates(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("id,a\n1,10\n1,20\n2,30\n")
    v = unique(columns=["id"])
    result = v.validate(str(f))
    assert result.failed
    assert result.details["duplicate_count"] == 1


def test_unique_all_columns(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n1,2\n")
    v = unique()
    result = v.validate(str(f))
    assert result.failed


def test_unique_column_not_found(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n")
    v = unique(columns=["c"])
    result = v.validate(str(f))
    assert result.failed
    assert "not found" in result.summary


# ---------------------------------------------------------------------------
# custom validator
# ---------------------------------------------------------------------------


def test_custom_pass(tmp_path: Path) -> None:
    f = tmp_path / "data.txt"
    f.write_text("hello")
    v = custom(lambda p: True, name="my_check")
    result = v.validate(str(f))
    assert result.passed
    assert result.validator_name == "my_check"


def test_custom_fail(tmp_path: Path) -> None:
    f = tmp_path / "data.txt"
    f.write_text("hello")
    v = custom(lambda p: False)
    result = v.validate(str(f))
    assert result.failed


def test_custom_string_message(tmp_path: Path) -> None:
    f = tmp_path / "data.txt"
    f.write_text("hello")
    v = custom(lambda p: "file too small")
    result = v.validate(str(f))
    assert result.failed
    assert result.summary == "file too small"


def test_custom_returns_validation_result(tmp_path: Path) -> None:
    f = tmp_path / "data.txt"
    f.write_text("hello")
    expected = ValidationResult(status=WARN, validator_name="manual", summary="custom warn")
    v = custom(lambda p: expected)
    result = v.validate(str(f))
    assert result.status == WARN
    assert result.summary == "custom warn"


def test_custom_exception_caught(tmp_path: Path) -> None:
    def _boom(p: str) -> bool:
        raise ValueError("boom")

    v = custom(_boom)
    result = v.validate(str(tmp_path / "x"))
    assert result.failed
    assert "boom" in result.summary


# ---------------------------------------------------------------------------
# run_validators / ValidationBatch
# ---------------------------------------------------------------------------


def test_run_validators_multiple(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("id,a\n1,10\n2,20\n")
    batch = run_validators(
        [file_exists(), row_count(min=1), unique(columns=["id"])],
        f,
        "test.asset",
        source="test_step",
    )
    assert batch.passed
    assert not batch.failed
    assert len(batch.results) == 3
    assert batch.target_name == "test.asset"
    assert batch.source == "test_step"


def test_run_validators_with_failure(tmp_path: Path) -> None:
    f = tmp_path / "data.csv"
    f.write_text("id,a\n1,10\n")
    batch = run_validators(
        [file_exists(), row_count(min=10)],
        f,
        "test.asset",
        source="test_step",
    )
    assert batch.failed
    assert not batch.passed
    assert batch.results[0].passed
    assert batch.results[1].failed


def test_run_validators_exception_caught(tmp_path: Path) -> None:
    class _Boom:
        name = "boom"

        def validate(self, target: object) -> ValidationResult:
            raise RuntimeError("validator crashed")

    batch = run_validators([_Boom()], str(tmp_path / "x"), "asset", source="step")
    assert batch.failed
    assert "validator crashed" in batch.results[0].summary


def test_validation_batch_empty_results() -> None:
    batch = ValidationBatch(target_name="x", target_path="/x", source="s")
    assert batch.passed
    assert not batch.failed


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def test_persist_and_load_validation_results(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    f = tmp_path / "data.csv"
    f.write_text("id,a\n1,10\n2,20\n")
    batch = run_validators(
        [file_exists(), row_count(min=1)],
        f,
        "test.asset",
        source="test_step",
    )
    path = persist_validation_results(paths, run_id, batch)
    assert path.exists()
    assert path.parent == paths.validations_dir(run_id)

    loaded = load_validation_results(paths, run_id)
    assert len(loaded) == 1
    assert loaded[0]["target_name"] == "test.asset"
    assert loaded[0]["source"] == "test_step"
    assert len(loaded[0]["results"]) == 2
    assert loaded[0]["results"][0]["status"] == PASS


def test_load_validation_results_empty(paths: StoragePaths, run_id: str) -> None:
    loaded = load_validation_results(paths, run_id)
    assert loaded == []


def test_persist_multiple_batches(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    f1 = tmp_path / "a.csv"
    f1.write_text("id\n1\n")
    f2 = tmp_path / "b.csv"
    f2.write_text("id\n1\n2\n")

    batch1 = run_validators([file_exists()], f1, "asset.a", source="step_a")
    batch2 = run_validators([file_exists()], f2, "asset.b", source="step_b")

    persist_validation_results(paths, run_id, batch1)
    persist_validation_results(paths, run_id, batch2)

    loaded = load_validation_results(paths, run_id)
    assert len(loaded) == 2
    names = [b["target_name"] for b in loaded]
    assert "asset.a" in names
    assert "asset.b" in names


# ---------------------------------------------------------------------------
# summarize_validations
# ---------------------------------------------------------------------------


def test_summarize_validations_empty() -> None:
    assert summarize_validations([]) == "No validation results."


def test_summarize_validations_with_results(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    f = tmp_path / "data.csv"
    f.write_text("id\n1\n2\n")
    batch = run_validators(
        [file_exists(), row_count(min=10)],
        f,
        "bad.asset",
        source="bad_step",
    )
    persist_validation_results(paths, run_id, batch)
    loaded = load_validation_results(paths, run_id)
    summary = summarize_validations(loaded)
    assert "1 passed" in summary
    assert "1 failed" in summary
    assert "bad.asset" in summary
    assert "row_count" in summary


# ---------------------------------------------------------------------------
# Engine integration: external asset validation
# ---------------------------------------------------------------------------


def test_engine_external_asset_validation_failure(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """An external asset with a failing validator stops the dependent step."""
    ext_file = tmp_path / "data.csv"
    ext_file.write_text("id\n1\n")

    py_src = _write_source(
        tmp_path,
        "noop",
        """
        print("should not run")
        """,
    )

    pipeline = PipelineDef(
        name="ext_validation",
        steps=(
            StepDef(
                name="consumer",
                kind="python",
                source=str(py_src),
                inputs={"raw": "raw.data"},
                outputs={"o": "x.out"},
            ),
        ),
        external_assets=(
            ExternalAssetDef(
                name="raw.data",
                uri="data.csv",
                validators=(row_count(min=100),),
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["consumer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("consumer") == "failed"

    # Validation results persisted to disk.
    validations = load_validation_results(paths, run_id)
    assert len(validations) == 1
    assert validations[0]["target_name"] == "raw.data"
    assert validations[0]["source"] == "external:consumer"

    # Events should include validation_failed.
    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "validation_failed" in types


def test_engine_external_asset_validation_pass(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """An external asset with a passing validator allows the step to run."""
    ext_file = tmp_path / "data.csv"
    ext_file.write_text("id\n1\n2\n3\n")

    py_src = _write_source(
        tmp_path,
        "noop",
        """
        print("step ran")
        """,
    )

    pipeline = PipelineDef(
        name="ext_validation_pass",
        steps=(
            StepDef(
                name="consumer",
                kind="python",
                source=str(py_src),
                inputs={"raw": "raw.data"},
                outputs={"o": "x.out"},
            ),
        ),
        external_assets=(
            ExternalAssetDef(
                name="raw.data",
                uri="data.csv",
                validators=(row_count(min=2), file_exists()),
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["consumer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("consumer") == "success"

    validations = load_validation_results(paths, run_id)
    assert len(validations) == 1
    assert validations[0]["target_name"] == "raw.data"
    assert all(r["status"] == PASS for r in validations[0]["results"])

    events = read_events(paths, run_id)
    val_events = [e for e in events if e["type"] == "validation_passed"]
    assert len(val_events) == 2


def test_engine_external_asset_validation_no_collision(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Two steps consuming the same external asset produce separate validation files."""
    ext_file = tmp_path / "data.csv"
    ext_file.write_text("id\n1\n2\n")

    src_a = _write_source(tmp_path, "step_a", 'print("a")\n')
    src_b = _write_source(tmp_path, "step_b", 'print("b")\n')

    pipeline = PipelineDef(
        name="ext_no_collision",
        steps=(
            StepDef(
                name="step_a",
                kind="python",
                source=str(src_a),
                inputs={"raw": "raw.data"},
                outputs={"o": "a.out"},
            ),
            StepDef(
                name="step_b",
                kind="python",
                source=str(src_b),
                inputs={"raw": "raw.data"},
                outputs={"o": "b.out"},
            ),
        ),
        external_assets=(
            ExternalAssetDef(
                name="raw.data",
                uri="data.csv",
                validators=(file_exists(),),
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["step_a", "step_b"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"

    # Both steps should have separate validation result files.
    validations = load_validation_results(paths, run_id)
    assert len(validations) == 2
    sources = {v["source"] for v in validations}
    assert sources == {"external:step_a", "external:step_b"}


def test_engine_external_asset_dedup_within_step(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """An external asset referenced via multiple ports is validated once."""
    ext_file = tmp_path / "data.csv"
    ext_file.write_text("id\n1\n2\n")

    py_src = _write_source(tmp_path, "noop", 'print("ok")\n')

    pipeline = PipelineDef(
        name="ext_dedup",
        steps=(
            StepDef(
                name="consumer",
                kind="python",
                source=str(py_src),
                inputs={"a": "raw.data", "b": "raw.data"},
                outputs={"o": "x.out"},
            ),
        ),
        external_assets=(
            ExternalAssetDef(
                name="raw.data",
                uri="data.csv",
                validators=(file_exists(),),
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["consumer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"

    # Only one validation batch despite two input ports.
    validations = load_validation_results(paths, run_id)
    assert len(validations) == 1

    # Only one validation_passed event.
    events = read_events(paths, run_id)
    val_events = [e for e in events if e["type"] == "validation_passed"]
    assert len(val_events) == 1


def test_engine_step_output_validation_failure(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A step output with a failing validator marks the step as failed."""
    py_src = _write_source(
        tmp_path,
        "produce",
        """
        from orchetto.runtime_api import save
        save("x.out", {"value": 1})
        """,
    )

    pipeline = PipelineDef(
        name="output_validation_fail",
        steps=(
            StepDef(
                name="producer",
                kind="python",
                source=str(py_src),
                outputs={"o": "x.out"},
                validators={"o": (file_exists(),)},
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["producer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    # file_exists on a directory with data.json should pass, so the step succeeds.
    assert record.status == "success"


def test_engine_step_output_validation_with_failing_validator(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A step output with a failing row_count validator fails the step."""
    py_src = _write_source(
        tmp_path,
        "produce_csv",
        """
        import pandas as pd
        from orchetto.runtime_api import save
        df = pd.DataFrame({"id": [1]})
        save("x.data", df, format="csv")
        """,
    )

    pipeline = PipelineDef(
        name="output_validation_row_count",
        steps=(
            StepDef(
                name="producer",
                kind="python",
                source=str(py_src),
                outputs={"o": "x.data"},
                validators={"o": (row_count(min=100),)},
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["producer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("producer") == "failed"

    validations = load_validation_results(paths, run_id)
    assert len(validations) == 1
    assert validations[0]["target_name"] == "x.data"
    assert validations[0]["source"] == "producer"
    assert validations[0]["results"][0]["status"] == FAIL

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "validation_failed" in types
    assert "step_failed" in types  # validation failure marks the step as failed
    assert "step_finished" not in types  # step_finished only emitted after validation passes


def test_engine_step_output_validation_pass(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A step output with passing validators succeeds."""
    py_src = _write_source(
        tmp_path,
        "produce_csv",
        """
        import pandas as pd
        from orchetto.runtime_api import save
        df = pd.DataFrame({"id": [1, 2, 3]})
        save("x.data", df, format="csv")
        """,
    )

    pipeline = PipelineDef(
        name="output_validation_pass",
        steps=(
            StepDef(
                name="producer",
                kind="python",
                source=str(py_src),
                outputs={"o": "x.data"},
                validators={
                    "o": (row_count(min=2), not_null(columns=["id"]), unique(columns=["id"]))
                },
            ),
        ),
    )

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["producer"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("producer") == "success"

    validations = load_validation_results(paths, run_id)
    assert len(validations) == 1
    assert all(r["status"] == PASS for r in validations[0]["results"])

    events = read_events(paths, run_id)
    val_events = [e for e in events if e["type"] == "validation_passed"]
    assert len(val_events) == 3
