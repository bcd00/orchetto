"""Tests for the console renderer (Phase 19: live logging and event streaming UX)."""

from __future__ import annotations

import io

from orchetto.console import ConsoleRenderer, replay_events


def test_render_run_started() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "run_started", "run_id": "r1", "pipeline": "my_pipe"})
    assert "r1" in err.getvalue()
    assert "my_pipe" in err.getvalue()
    assert "started" in err.getvalue()


def test_render_run_finished_success() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "run_finished", "run_id": "r1", "status": "success"})
    assert "r1" in err.getvalue()
    assert "success" in err.getvalue()


def test_render_run_finished_failed() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "run_finished", "run_id": "r1", "status": "failed"})
    assert "r1" in err.getvalue()
    assert "failed" in err.getvalue()


def test_render_step_started() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_started", "step": "my_step", "kind": "python"})
    assert "my_step" in err.getvalue()
    assert "python" in err.getvalue()
    assert "Started" in err.getvalue()


def test_render_step_finished() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_finished", "step": "my_step", "returncode": 0})
    assert "my_step" in err.getvalue()
    assert "Finished" in err.getvalue()
    assert "0" in err.getvalue()


def test_render_step_failed() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_failed", "step": "my_step", "error": "boom"})
    assert "my_step" in err.getvalue()
    assert "Failed" in err.getvalue()
    assert "boom" in err.getvalue()


def test_render_step_stdout() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_stdout", "step": "s1", "line": "hello world"})
    assert "s1" in out.getvalue()
    assert "hello world" in out.getvalue()
    assert err.getvalue() == ""


def test_render_step_stderr() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_stderr", "step": "s1", "line": "warning"})
    assert "s1" in err.getvalue()
    assert "warning" in err.getvalue()
    assert "STDERR" in err.getvalue()
    assert out.getvalue() == ""


def test_render_step_stdout_with_cell() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_stdout", "step": "nb", "line": "result", "cell": 3})
    assert "nb" in out.getvalue()
    assert "cell 3" in out.getvalue()
    assert "result" in out.getvalue()


def test_render_step_stderr_with_cell() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_stderr", "step": "nb", "line": "error", "cell": 5})
    assert "cell 5" in err.getvalue()
    assert "error" in err.getvalue()


def test_render_validation_passed() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r(
        {
            "type": "validation_passed",
            "step": "s1",
            "validator": "not_empty",
            "target": "x.data",
            "summary": "OK",
        }
    )
    assert "s1" in err.getvalue()
    assert "not_empty" in err.getvalue()
    assert "OK" in err.getvalue()


def test_render_validation_failed() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r(
        {
            "type": "validation_failed",
            "step": "s1",
            "validator": "not_empty",
            "target": "x.data",
            "summary": "file is empty",
        }
    )
    assert "s1" in err.getvalue()
    assert "not_empty" in err.getvalue()
    assert "file is empty" in err.getvalue()


def test_render_artefact_registered() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r(
        {
            "type": "artefact_registered",
            "step": "s1",
            "asset": "x.data",
            "path": "/tmp/x",
        }
    )
    assert "s1" in err.getvalue()
    assert "x.data" in err.getvalue()
    assert "/tmp/x" in err.getvalue()


def test_render_unknown_event_is_noop() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "unknown_event", "data": "test"})
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def test_replay_events() -> None:
    events = [
        {"type": "run_started", "run_id": "r1", "pipeline": "p"},
        {"type": "step_started", "step": "s1", "kind": "python"},
        {"type": "step_stdout", "step": "s1", "line": "hello"},
        {"type": "step_finished", "step": "s1", "returncode": 0},
        {"type": "run_finished", "run_id": "r1", "status": "success"},
    ]
    # Just verify it doesn't crash.
    replay_events(events)


def test_console_renderer_is_callable() -> None:
    out = io.StringIO()
    err = io.StringIO()
    r = ConsoleRenderer(stdout=out, stderr=err, use_colors=False)
    r({"type": "step_stdout", "step": "s1", "line": "test"})
    assert "test" in out.getvalue()
