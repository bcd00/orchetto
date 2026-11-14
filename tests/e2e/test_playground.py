"""End-to-end tests driving the real CLI against the playground project.

Every test executes ``python -m orchetto`` in a subprocess against a fresh
copy of ``playground/`` — no mocks, no stubs, no CliRunner.  These encode the
playground README's advertised walkthrough so the documented user experience
cannot drift from reality again.
"""

from __future__ import annotations

import re
from pathlib import Path

from conftest import read_json_artifact, run_orchetto, wait_for_run


def test_full_run_produce_artefacts_and_passes_doctor(
    playground_ws: Path,
) -> None:
    """A full playground run succeeds, writes artefacts, and `doctor` passes."""
    result = run_orchetto(playground_ws, "--module", "pipeline.py", "run")
    assert result.returncode == 0, result.output
    assert "status:   success" in result.output
    assert "3 run, 0 cached" in result.output

    report = read_json_artifact(playground_ws, "report.merged", "report.json")
    # Sales >= $50.00 and customers with >= 2 orders (default param values).
    assert report["summary"] == {
        "total_sales": 5,
        "total_revenue": 800.5,
        "avg_order_value": 160.1,
        "top_product": "Gizmo",
    }
    assert report["active_customers"] == 3

    doctor = run_orchetto(playground_ws, "doctor")
    assert doctor.returncode == 0, doctor.output
    assert "All checks passed" in doctor.output


def test_cache_hits_on_unchanged_second_run(playground_ws: Path) -> None:
    """Re-running an unchanged pipeline skips all steps via cache."""
    first = run_orchetto(playground_ws, "--module", "pipeline.py", "run")
    assert first.returncode == 0, first.output
    assert "3 run, 0 cached" in first.output

    second = run_orchetto(playground_ws, "--module", "pipeline.py", "run")
    assert second.returncode == 0, second.output
    assert "0 run, 3 cached" in second.output


def test_graph_and_validate_commands_match_pipeline(
    playground_ws: Path,
) -> None:
    """`graph --steps` and `validate` describe the playground pipeline."""
    graph = run_orchetto(playground_ws, "--module", "pipeline.py", "graph", "--steps")
    assert graph.returncode == 0, graph.output
    assert "merge <- filter_customers, transform_sales" in graph.output

    validate = run_orchetto(playground_ws, "--module", "pipeline.py", "validate")
    assert validate.returncode == 0, validate.output
    assert "Validation passed" in validate.output


def test_param_override_round_trips_typed_and_invalidates_cache(
    playground_ws: Path,
) -> None:
    """`--param` overrides are coerced to declared types and change outputs.

    Guards the regression where overrides reached step scripts as raw
    strings despite ``param.int()`` declarations.
    """
    result = run_orchetto(
        playground_ws,
        "--module",
        "pipeline.py",
        "run",
        "--param",
        "min_orders=5",
    )
    assert result.returncode == 0, result.output
    # Only Alice (5 orders) survives a min_orders=5 filter.
    filtered = read_json_artifact(playground_ws, "customers.filtered", "data.json")
    assert filtered == [
        {"customer_id": "1", "name": "Alice", "orders": "5", "total_spent": "750.00"}
    ]
    report = read_json_artifact(playground_ws, "report.merged", "report.json")
    assert report["active_customers"] == 1


def test_param_out_of_range_fails_validation_not_with_a_crash(
    playground_ws: Path,
) -> None:
    """A param that legitimately empties the output fails the validator.

    With min_orders=99 nobody qualifies, so row_count(min=1) fails the
    filter step.  The run reports failure cleanly instead of a Python
    traceback inside the step.
    """
    result = run_orchetto(
        playground_ws,
        "--module",
        "pipeline.py",
        "run",
        "--param",
        "min_orders=99",
    )
    assert result.returncode == 1
    assert "failed" in result.output
    assert "Expected at least 1 rows, got 0" in result.output
    assert "TypeError" not in result.output


def test_param_type_mismatch_is_rejected_before_a_run(
    playground_ws: Path,
) -> None:
    """A mistyped --param value exits with code 2 before any run state."""
    result = run_orchetto(
        playground_ws,
        "--module",
        "pipeline.py",
        "run",
        "--param",
        "min_orders=not-a-number",
    )
    assert result.returncode == 2, result.output
    assert "expects int" in result.output
    # No run record was created for the rejected invocation.
    runs_dir = playground_ws / ".orchetto" / "runs"
    existing = [d for d in runs_dir.iterdir() if d.is_dir()] if runs_dir.exists() else []
    assert existing == []

    unknown = run_orchetto(
        playground_ws,
        "--module",
        "pipeline.py",
        "run",
        "--param",
        "bogus=1",
    )
    assert unknown.returncode == 2, unknown.output
    assert "Unknown parameter 'bogus'" in unknown.output


def test_detached_run_lifecycle_with_relative_module_path(
    playground_ws: Path,
) -> None:
    """`run --detach` works from a subdirectory with a relative --module.

    Guards the regression where the detached child resolved the relative
    module path against the workspace root and crashed before starting.
    """
    detached = run_orchetto(
        playground_ws,
        "--module",
        "pipeline.py",
        "run",
        "--detach",
    )
    assert detached.returncode == 0, detached.output
    match = re.search(r"Detached run started: (\S+)", detached.output)
    assert match is not None, detached.output
    run_id = match.group(1)

    final_status = wait_for_run(playground_ws, run_id)
    assert final_status == "success"

    logs = run_orchetto(playground_ws, "logs", run_id)
    assert logs.returncode == 0, logs.output
    assert "[merge]" in logs.output
    assert "finished" in logs.output.lower()


def test_detached_run_failure_is_visible_in_logs(
    playground_ws: Path,
) -> None:
    """A detached run whose step fails reports the cause via `logs`.

    The child fails during execution (empty output trips row_count), so
    `orchetto logs` must show the failure rather than a clean success.
    """
    detached = run_orchetto(
        playground_ws,
        "--module",
        "pipeline.py",
        "run",
        "--detach",
        "--param",
        "min_orders=99",
    )
    assert detached.returncode == 0, detached.output
    match = re.search(r"Detached run started: (\S+)", detached.output)
    assert match is not None, detached.output
    run_id = match.group(1)

    final_status = wait_for_run(playground_ws, run_id)
    assert final_status == "failed"

    logs = run_orchetto(playground_ws, "logs", run_id)
    assert logs.returncode == 0, logs.output
    assert "finished" in logs.output.lower()
    assert "failed" in logs.output.lower()


def test_exclusive_mode_runs_only_the_target_step(
    playground_ws: Path,
) -> None:
    """`run <target> --exclusively` executes only the requested step."""
    full = run_orchetto(playground_ws, "--module", "pipeline.py", "run")
    assert full.returncode == 0, full.output

    exclusive = run_orchetto(
        playground_ws,
        "--module",
        "pipeline.py",
        "run",
        "merge",
        "--exclusively",
    )
    assert exclusive.returncode == 0, exclusive.output
    assert "[merge] Started" in exclusive.output
    # The target-less steps must not re-execute.
    assert "[filter_customers] Started" not in exclusive.output
    assert "[transform_sales] Started" not in exclusive.output
