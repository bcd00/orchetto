"""Unit tests for Phase 16: Notebook step executor.

Covers the acceptance criteria:

* a notebook step can call ``load()`` and ``save()``
* executed notebook is stored
* console shows cell output
* failing cell traceback is visible
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("nbformat")
pytest.importorskip("nbclient")
pytest.importorskip("ipykernel")

import nbformat  # noqa: E402

from orchetto.errors import ExecutionError  # noqa: E402
from orchetto.executors.notebook import NotebookStepExecutor  # noqa: E402
from orchetto.model.defs import ExternalAssetDef, PipelineDef, StepDef  # noqa: E402
from orchetto.runtime.context import StepContext, write_step_context  # noqa: E402
from orchetto.runtime.engine import execute_plan, get_executor  # noqa: E402
from orchetto.runtime.planner import plan_execution  # noqa: E402
from orchetto.storage import StoragePaths, read_events, setup_storage  # noqa: E402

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

    ctx = create_run(paths, "test_pipeline", targets=["step_a"])
    return ctx.record.run_id


def _make_step_context(
    paths: StoragePaths,
    run_id: str,
    step_name: str = "step_a",
    inputs: dict[str, str] | None = None,
    outputs: dict[str, str] | None = None,
) -> StepContext:
    return StepContext(
        run_id=run_id,
        step_name=step_name,
        params={},
        inputs=inputs or {},
        outputs=outputs or {},
        orchetto_dir=str(paths.pipeline_root),
        workspace_root=str(paths.workspace_root),
    )


def _write_notebook(tmp_path: Path, name: str, cells: list) -> Path:
    """Write a .ipynb notebook with the given code cells and return its path.

    Each entry in *cells* is either a string (code cell source) or a
    tuple ``(source, cell_type)``.
    """
    notebooks = tmp_path / "notebooks"
    notebooks.mkdir(exist_ok=True)
    nb = nbformat.v4.new_notebook()
    for entry in cells:
        if isinstance(entry, tuple):
            source, cell_type = entry
        else:
            source, cell_type = entry, "code"
        if cell_type == "markdown":
            nb.cells.append(nbformat.v4.new_markdown_cell(source=source))
        else:
            nb.cells.append(nbformat.v4.new_code_cell(source=source))
    path = notebooks / f"{name}.ipynb"
    nbformat.write(nb, str(path))
    return path


# ---------------------------------------------------------------------------
# Basic execution
# ---------------------------------------------------------------------------


def test_notebook_executor_prints_output(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A notebook step can print output visible in the result."""
    nb_path = _write_notebook(tmp_path, "hello", ['print("hello from notebook")'])
    step = StepDef(name="step_a", kind="notebook", source=str(nb_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert result.returncode == 0
    assert "hello from notebook" in result.stdout


def test_notebook_executor_executed_notebook_saved(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """The executed notebook is saved to .orchetto/runs/<run_id>/executed/."""
    nb_path = _write_notebook(tmp_path, "saved", ['print("executed")'])
    step = StepDef(name="step_a", kind="notebook", source=str(nb_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    executed_path = result.extra.get("executed_notebook")
    assert executed_path is not None
    assert Path(executed_path).exists()
    # The executed notebook should contain outputs.
    executed_nb = nbformat.read(executed_path, as_version=4)
    # The init cell + the print cell = 2 cells.
    assert len(executed_nb.cells) == 2
    # The print cell should have a stream output.
    print_cell = executed_nb.cells[1]
    outputs = print_cell.get("outputs", [])
    assert any(o.get("output_type") == "stream" for o in outputs)


def test_notebook_executor_log_file_persisted(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Logs are persisted under .orchetto/runs/<run_id>/logs/."""
    nb_path = _write_notebook(tmp_path, "logged", ['print("log line 1")'])
    step = StepDef(name="step_a", kind="notebook", source=str(nb_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert log_file.exists()
    content = log_file.read_text()
    assert "log line 1" in content
    assert "Exit code: 0" in content


# ---------------------------------------------------------------------------
# Runtime API (load/save)
# ---------------------------------------------------------------------------


def test_notebook_executor_can_call_save(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A notebook step can call save() to register an artefact."""
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    nb_path = _write_notebook(
        tmp_path,
        "save_test",
        [f'save("{asset_name}", {{"value": 42}})'],
    )
    step = StepDef(
        name="step_a",
        kind="notebook",
        source=str(nb_path),
        outputs={"out": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    data_file = version_dir / "data.json"
    assert data_file.exists()
    assert json.loads(data_file.read_text()) == {"value": 42}
    # Metadata should be registered.
    assert paths.artefact_metadata_file(asset_name, run_id).exists()


def test_notebook_executor_can_call_load(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A notebook step can call load() to read an upstream artefact."""
    upstream_asset = "upstream.data"
    upstream_dir = paths.artefact_version_dir(upstream_asset, run_id)
    upstream_dir.mkdir(parents=True, exist_ok=True)
    upstream_file = upstream_dir / "data.json"
    upstream_file.write_text(json.dumps({"msg": "hello"}))

    nb_path = _write_notebook(
        tmp_path,
        "load_test",
        [
            f'data = load("{upstream_asset}")',
            'print(data["msg"])',
        ],
    )
    step = StepDef(
        name="step_a",
        kind="notebook",
        source=str(nb_path),
        inputs={"raw": upstream_asset},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="step_a",
        inputs={upstream_asset: str(upstream_file)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "hello" in result.stdout


# ---------------------------------------------------------------------------
# Failure handling
# ---------------------------------------------------------------------------


def test_notebook_executor_failing_cell_traceback_visible(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A failing cell produces a visible traceback in stderr."""
    nb_path = _write_notebook(
        tmp_path,
        "failing",
        [
            'print("before error")',
            'raise ValueError("boom!")',
        ],
    )
    step = StepDef(name="step_a", kind="notebook", source=str(nb_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is False
    assert result.returncode == 1
    # The traceback should be in stderr.
    assert "ValueError" in result.stderr
    assert "boom" in result.stderr
    # Output from the first cell should still be visible.
    assert "before error" in result.stdout


def test_notebook_executor_partial_notebook_saved_on_failure(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """On failure, the partial notebook is still saved."""
    nb_path = _write_notebook(
        tmp_path,
        "partial",
        [
            'print("cell 1 ok")',
            'raise RuntimeError("fail in cell 2")',
        ],
    )
    step = StepDef(name="step_a", kind="notebook", source=str(nb_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is False
    executed_path = result.extra.get("executed_notebook")
    assert executed_path is not None
    assert Path(executed_path).exists()
    # The partial notebook should have the init cell + 2 user cells.
    executed_nb = nbformat.read(executed_path, as_version=4)
    assert len(executed_nb.cells) == 3
    # Cell 1 (index 1) should have output.
    cell1 = executed_nb.cells[1]
    assert any(o.get("output_type") == "stream" for o in cell1.get("outputs", []))


# ---------------------------------------------------------------------------
# Error cases
# ---------------------------------------------------------------------------


def test_notebook_executor_missing_source_raises(
    paths: StoragePaths,
    run_id: str,
) -> None:
    step = StepDef(name="step_a", kind="notebook", source="nonexistent.ipynb")
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    with pytest.raises(ExecutionError, match="does not exist"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_notebook_executor_wrong_kind_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    nb_path = _write_notebook(tmp_path, "wrong_kind", ['print("hi")'])
    step = StepDef(name="step_a", kind="python", source=str(nb_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    with pytest.raises(ExecutionError, match="cannot execute"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_notebook_executor_no_source_raises(
    paths: StoragePaths,
    run_id: str,
) -> None:
    step = StepDef(name="step_a", kind="notebook")
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    with pytest.raises(ExecutionError, match="no 'source'"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_notebook_executor_py_source_via_jupytext(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A .py text notebook is converted via Jupytext and executed."""
    pytest.importorskip("jupytext")
    py_path = tmp_path / "notebooks" / "text_nb.py"
    py_path.parent.mkdir(exist_ok=True)
    py_path.write_text('# %%\nprint("hello from text notebook")\n')
    step = StepDef(name="step_a", kind="notebook", source=str(py_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "hello from text notebook" in result.stdout
    # The executed notebook should still be saved as .ipynb.
    executed_path = result.extra.get("executed_notebook")
    assert executed_path is not None
    assert Path(executed_path).exists()


def test_notebook_executor_unsupported_extension_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A non-notebook, non-Jupytext format is rejected with a clear error."""
    pytest.importorskip("jupytext")
    bad_path = tmp_path / "data.json"
    bad_path.write_text("{}")
    step = StepDef(name="step_a", kind="notebook", source=str(bad_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    with pytest.raises(ExecutionError, match="Failed to read text notebook"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


# ---------------------------------------------------------------------------
# get_executor
# ---------------------------------------------------------------------------


def test_get_executor_notebook() -> None:
    step = StepDef(name="s", kind="notebook", source="test.ipynb")
    executor = get_executor(step)
    assert isinstance(executor, NotebookStepExecutor)


# ---------------------------------------------------------------------------
# Cell boundary visibility
# ---------------------------------------------------------------------------


def test_notebook_executor_cell_boundaries_in_log(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Cell boundaries are visible in the log file."""
    nb_path = _write_notebook(
        tmp_path,
        "boundaries",
        [
            'print("cell 1")',
            'print("cell 2")',
        ],
    )
    step = StepDef(name="step_a", kind="notebook", source=str(nb_path))
    ctx = _make_step_context(paths, run_id, step_name="step_a")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "step_a.log"
    executor = NotebookStepExecutor()
    executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    content = log_file.read_text()
    assert "--- Cell" in content
    assert "cell 1" in content
    assert "cell 2" in content


# ---------------------------------------------------------------------------
# execute_plan – end-to-end
# ---------------------------------------------------------------------------


def test_execute_plan_single_notebook_step(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a notebook step prints output visible in the event stream."""
    nb_path = _write_notebook(tmp_path, "e2e", ['print("hello from notebook")'])
    step = StepDef(name="hello", kind="notebook", source=str(nb_path))
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["hello"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("hello") == "success"

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_started" in types
    assert "step_finished" in types
    assert "step_stdout" in types

    # The executed notebook should be saved.
    import hashlib

    from orchetto.storage.paths import normalize_asset_name

    name_hash = hashlib.sha256(b"hello").hexdigest()[:8]
    executed_path = (
        paths.executed_dir(run_id) / f"{normalize_asset_name('hello')}_{name_hash}.ipynb"
    )
    assert executed_path.exists()


def test_execute_plan_notebook_produces_artefact(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a notebook step produces an artefact via save()."""
    nb_path = _write_notebook(
        tmp_path,
        "producer",
        ['save("x.produced", {"count": 5})'],
    )
    step = StepDef(
        name="producer",
        kind="notebook",
        source=str(nb_path),
        outputs={"o": "x.produced"},
    )
    pipeline = PipelineDef(name="test", steps=(step,))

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
    assert "x.produced" in record.produced_artifacts

    version_dir = paths.artefact_version_dir("x.produced", run_id)
    data_file = version_dir / "data.json"
    assert data_file.exists()
    assert json.loads(data_file.read_text()) == {"count": 5}
    assert paths.artefact_metadata_file("x.produced", run_id).exists()


def test_execute_plan_notebook_failure_stops(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A failing notebook step stops downstream execution."""
    nb_fail = _write_notebook(
        tmp_path,
        "fail",
        ['raise ValueError("fail!")'],
    )
    nb_after = _write_notebook(
        tmp_path,
        "after",
        ['print("should not run")'],
    )
    steps = (
        StepDef(
            name="fail",
            kind="notebook",
            source=str(nb_fail),
            outputs={"o": "x.fail"},
        ),
        StepDef(
            name="after",
            kind="notebook",
            source=str(nb_after),
            inputs={"i": "x.fail"},
            outputs={"o": "x.after"},
        ),
    )
    pipeline = PipelineDef(name="test", steps=steps)

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["after"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("fail") == "failed"
    assert "after" not in record.steps

    # The failing cell's traceback should be in the event stream.
    events = read_events(paths, run_id)
    stderr_events = [e for e in events if e["type"] == "step_stderr"]
    assert any("ValueError" in e["line"] for e in stderr_events)


def test_execute_plan_notebook_with_external_input(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A notebook step with an external asset input can load() it."""
    ext_file = tmp_path / "data.json"
    ext_file.write_text(json.dumps({"value": 77}))

    nb_path = _write_notebook(
        tmp_path,
        "consumer",
        [
            'data = load("raw.data")',
            'print(data["value"])',
        ],
    )
    step = StepDef(
        name="consumer",
        kind="notebook",
        source=str(nb_path),
        inputs={"raw": "raw.data"},
    )
    pipeline = PipelineDef(
        name="test",
        steps=(step,),
        external_assets=(ExternalAssetDef(name="raw.data", uri="data.json"),),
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
    events = read_events(paths, run_id)
    stdout_events = [e for e in events if e["type"] == "step_stdout"]
    assert any("77" in e["line"] for e in stdout_events)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_graph(pipeline: PipelineDef):
    from orchetto.graph.builder import build_graphs

    step_graph, _ = build_graphs(pipeline)
    return step_graph
