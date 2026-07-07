"""Unit tests for Phase 27: Notebook renderers.

Covers the acceptance criteria:

* notebook step can declare multiple outputs (renders)
* render files appear in artefact registry
* rendering is decoupled from execution (failures don't fail the step)
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("nbformat")
pytest.importorskip("nbclient")
pytest.importorskip("ipykernel")

import nbformat  # noqa: E402

from orchetto.executors.notebook import NotebookStepExecutor  # noqa: E402
from orchetto.executors.renders import render_notebook  # noqa: E402
from orchetto.model.defs import PipelineDef, StepDef  # noqa: E402
from orchetto.runtime.context import StepContext, write_step_context  # noqa: E402
from orchetto.runtime.engine import execute_plan  # noqa: E402
from orchetto.runtime.planner import plan_execution  # noqa: E402
from orchetto.storage import StoragePaths, read_events, setup_storage  # noqa: E402
from orchetto.storage.artefacts import load_artefact_record  # noqa: E402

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
    """Write a .ipynb notebook with the given code cells and return its path."""
    notebooks = tmp_path / "notebooks"
    notebooks.mkdir(exist_ok=True)
    nb = nbformat.v4.new_notebook()
    for source in cells:
        nb.cells.append(nbformat.v4.new_code_cell(source=source))
    path = notebooks / f"{name}.ipynb"
    nbformat.write(nb, str(path))
    return path


def _execute_notebook(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
    step_name: str = "step_a",
    renders: tuple[str, ...] = (),
) -> Path:
    """Execute a simple notebook and return the executed notebook path."""
    nb_path = _write_notebook(tmp_path, step_name, ['print("hello render")'])
    step = StepDef(name=step_name, kind="notebook", source=str(nb_path), renders=renders)
    ctx = _make_step_context(paths, run_id, step_name=step_name)
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / f"{step_name}.log"
    executor = NotebookStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)
    assert result.success
    return Path(result.extra["executed_notebook"])


# ---------------------------------------------------------------------------
# render_notebook — direct unit tests
# ---------------------------------------------------------------------------


def test_render_ipynb_registers_artefact(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Rendering 'ipynb' copies the executed notebook and registers it."""
    nb_path = _write_notebook(tmp_path, "src", ['print("hi")'])
    # Simulate an executed notebook by just using the source.
    registered = render_notebook(paths, "step_a", run_id, nb_path, ("ipynb",), on_event=None)

    assert registered == ["step_a.ipynb"]
    # The artefact should be in the registry.
    record = load_artefact_record(paths, "step_a.ipynb", run_id)
    assert record.format == "ipynb"
    assert record.producer_step == "step_a"
    assert Path(record.path).exists()
    assert record.path.endswith("data.ipynb")
    # Metadata should mark it as a render.
    assert record.metadata.get("render") is True


def test_render_html_registers_artefact(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Rendering 'html' produces an HTML file and registers it."""
    pytest.importorskip("nbconvert")
    nb_path = _write_notebook(tmp_path, "src", ['print("hi")'])
    registered = render_notebook(paths, "step_a", run_id, nb_path, ("html",), on_event=None)

    assert registered == ["step_a.html"]
    record = load_artefact_record(paths, "step_a.html", run_id)
    assert record.format == "html"
    assert Path(record.path).exists()
    content = Path(record.path).read_text()
    assert "<html" in content.lower() or "<!doctype" in content.lower()


def test_render_multiple_formats(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Multiple render formats are all registered."""
    pytest.importorskip("nbconvert")
    nb_path = _write_notebook(tmp_path, "src", ['print("hi")'])
    registered = render_notebook(paths, "step_a", run_id, nb_path, ("ipynb", "html"), on_event=None)

    assert sorted(registered) == ["step_a.html", "step_a.ipynb"]
    for asset in registered:
        record = load_artefact_record(paths, asset, run_id)
        assert Path(record.path).exists()


def test_render_unsupported_format_skipped(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """An unsupported render format is skipped without failing."""
    nb_path = _write_notebook(tmp_path, "src", ['print("hi")'])
    events: list[dict] = []

    registered = render_notebook(
        paths,
        "step_a",
        run_id,
        nb_path,
        ("ipynb", "docx"),
        on_event=lambda e: events.append(e),
    )

    assert registered == ["step_a.ipynb"]
    # A render_failed event should have been emitted for "docx".
    render_failures = [e for e in events if e["type"] == "render_failed"]
    assert len(render_failures) == 1
    assert render_failures[0]["format"] == "docx"


def test_render_failure_does_not_raise(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A render failure (e.g. missing nbconvert) is caught, not raised."""
    events: list[dict] = []

    # Force a failure by passing a non-existent notebook path.
    registered = render_notebook(
        paths,
        "step_a",
        run_id,
        Path("/nonexistent/nb.ipynb"),
        ("ipynb",),
        on_event=lambda e: events.append(e),
    )

    assert registered == []
    render_failures = [e for e in events if e["type"] == "render_failed"]
    assert len(render_failures) == 1


# ---------------------------------------------------------------------------
# Engine integration — end-to-end
# ---------------------------------------------------------------------------


def test_execute_plan_notebook_with_renders(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a notebook step with renders produces registered artefacts."""
    pytest.importorskip("nbconvert")
    nb_path = _write_notebook(tmp_path, "rendered", ['print("render me")'])
    step = StepDef(
        name="rendered",
        kind="notebook",
        source=str(nb_path),
        renders=("ipynb", "html"),
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["rendered"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    # Render artefacts should appear in produced_artifacts.
    assert "rendered.ipynb" in record.produced_artifacts
    assert "rendered.html" in record.produced_artifacts

    # Artefact records should exist.
    ipynb_record = load_artefact_record(paths, "rendered.ipynb", run_id)
    assert ipynb_record.format == "ipynb"
    assert Path(ipynb_record.path).exists()

    html_record = load_artefact_record(paths, "rendered.html", run_id)
    assert html_record.format == "html"
    assert Path(html_record.path).exists()

    # Events should include artefact_registered for renders.
    events = read_events(paths, run_id)
    artefact_events = [e for e in events if e["type"] == "artefact_registered"]
    render_assets = {e["asset"] for e in artefact_events if e.get("render")}
    assert "rendered.ipynb" in render_assets
    assert "rendered.html" in render_assets


def test_execute_plan_notebook_render_failure_non_fatal(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A render failure does not cause the step to fail."""
    nb_path = _write_notebook(tmp_path, "render_fail", ['print("ok")'])
    # "pdf" will likely fail if LaTeX is not installed.
    step = StepDef(
        name="render_fail",
        kind="notebook",
        source=str(nb_path),
        renders=("ipynb", "pdf"),
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["render_fail"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    # Step should still succeed even if PDF render fails.
    assert record.status == "success"
    assert record.steps.get("render_fail") == "success"
    # ipynb render should have succeeded.
    assert "render_fail.ipynb" in record.produced_artifacts

    # If PDF failed, a render_failed event should be present.
    events = read_events(paths, run_id)
    render_failures = [e for e in events if e["type"] == "render_failed"]
    # PDF render may or may not fail depending on LaTeX availability,
    # but if it fails, the event should be there.
    for rf in render_failures:
        assert rf["format"] == "pdf"


def test_execute_plan_notebook_no_renders_no_artefact(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A notebook step without renders does not register render artefacts."""
    nb_path = _write_notebook(tmp_path, "no_render", ['print("no render")'])
    step = StepDef(
        name="no_render",
        kind="notebook",
        source=str(nb_path),
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["no_render"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    # No render artefacts should be in produced_artifacts.
    assert not any(a.startswith("no_render.") for a in record.produced_artifacts)


def test_execute_plan_notebook_renders_with_output(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A notebook step can have both regular outputs and renders."""
    pytest.importorskip("nbconvert")
    nb_path = _write_notebook(
        tmp_path,
        "both",
        ['save("data.result", {"value": 1})'],
    )
    step = StepDef(
        name="both",
        kind="notebook",
        source=str(nb_path),
        outputs={"out": "data.result"},
        renders=("ipynb", "html"),
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=_build_graph(pipeline),
        run_id=run_id,
        targets=["both"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    # Both the regular output and render artefacts should be registered.
    assert "data.result" in record.produced_artifacts
    assert "both.ipynb" in record.produced_artifacts
    assert "both.html" in record.produced_artifacts

    # The regular output should have its data file.
    version_dir = paths.artefact_version_dir("data.result", run_id)
    assert (version_dir / "data.json").exists()
    assert json.loads((version_dir / "data.json").read_text()) == {"value": 1}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_graph(pipeline: PipelineDef):
    from orchetto.graph.builder import build_graphs

    step_graph, _ = build_graphs(pipeline)
    return step_graph
