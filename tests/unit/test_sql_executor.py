"""Unit tests for Phase 26: SQL step executor.

Covers the acceptance criteria:

* SQL step can produce a file-based artefact or named table
* logs/errors are visible
"""

from __future__ import annotations

import csv
import textwrap
from pathlib import Path

import pytest

from orchetto.errors import ExecutionError
from orchetto.executors.sql import SqlStepExecutor, _parse_connection_string, _split_sql_statements
from orchetto.model.defs import PipelineDef, StepDef
from orchetto.runtime.context import StepContext, write_step_context
from orchetto.runtime.engine import execute_plan
from orchetto.runtime.planner import plan_execution
from orchetto.storage import StoragePaths, read_events, setup_storage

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

    ctx = create_run(paths, "test_pipeline", targets=["sql_step"])
    return ctx.record.run_id


def _write_sql(tmp_path: Path, name: str, content: str) -> Path:
    """Write a SQL source file under tmp_path/scripts/ and return its path."""
    scripts = tmp_path / "scripts"
    scripts.mkdir(exist_ok=True)
    path = scripts / f"{name}.sql"
    path.write_text(textwrap.dedent(content))
    return path


def _make_step_context(
    paths: StoragePaths,
    run_id: str,
    step_name: str = "sql_step",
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


# ---------------------------------------------------------------------------
# Connection string parsing
# ---------------------------------------------------------------------------


def test_parse_duckdb_file() -> None:
    engine, path = _parse_connection_string("duckdb:/data/test.duckdb")
    assert engine == "duckdb"
    assert path == "/data/test.duckdb"


def test_parse_duckdb_memory() -> None:
    engine, path = _parse_connection_string("duckdb:")
    assert engine == "duckdb"
    assert path == ""


def test_parse_sqlite_file() -> None:
    engine, path = _parse_connection_string("sqlite:/data/test.sqlite")
    assert engine == "sqlite"
    assert path == "/data/test.sqlite"


def test_parse_sqlite_memory() -> None:
    engine, path = _parse_connection_string("sqlite:")
    assert engine == "sqlite"
    assert path == ""


def test_parse_unrecognised_raises() -> None:
    with pytest.raises(ExecutionError, match="Unrecognised"):
        _parse_connection_string("postgres://localhost/db")


# ---------------------------------------------------------------------------
# SQL statement splitting
# ---------------------------------------------------------------------------


def test_split_simple_statements() -> None:
    stmts = _split_sql_statements("SELECT 1; SELECT 2;")
    assert len(stmts) == 2
    assert stmts[0] == "SELECT 1"
    assert stmts[1] == "SELECT 2"


def test_split_no_trailing_semicolon() -> None:
    stmts = _split_sql_statements("SELECT 1; SELECT 2")
    assert len(stmts) == 2


def test_split_preserves_semicolons_in_strings() -> None:
    stmts = _split_sql_statements("SELECT 'hello; world'; SELECT 2;")
    assert len(stmts) == 2
    assert "hello; world" in stmts[0]


def test_split_strips_line_comments() -> None:
    stmts = _split_sql_statements("-- this is a comment\nSELECT 1;")
    assert len(stmts) == 1
    assert stmts[0] == "SELECT 1"


def test_split_strips_block_comments() -> None:
    stmts = _split_sql_statements("/* block\ncomment */\nSELECT 1;")
    assert len(stmts) == 1
    assert stmts[0].strip() == "SELECT 1"


def test_split_empty_input() -> None:
    assert _split_sql_statements("") == []
    assert _split_sql_statements("-- only a comment") == []


def test_split_preserves_double_dash_in_string() -> None:
    """Regression test for Bug 1: -- inside a string literal must not be stripped."""
    stmts = _split_sql_statements("SELECT 'hello -- world'; SELECT 2;")
    assert len(stmts) == 2
    assert "'hello -- world'" in stmts[0]


def test_split_preserves_block_comment_chars_in_string() -> None:
    """Regression test for Bug 1: /* inside a string literal must not be stripped."""
    stmts = _split_sql_statements("SELECT 'a /* b */ c'; SELECT 2;")
    assert len(stmts) == 2
    assert "'a /* b */ c'" in stmts[0]


def test_split_strips_line_comment_outside_string() -> None:
    """Line comment after a statement is stripped, string content preserved."""
    stmts = _split_sql_statements("SELECT 'hello' -- comment\n; SELECT 2;")
    assert len(stmts) == 2
    assert "'hello'" in stmts[0]


def test_split_strips_block_comment_between_statements() -> None:
    """Block comment between statements is stripped."""
    stmts = _split_sql_statements("SELECT 1; /* comment */ SELECT 2;")
    assert len(stmts) == 2
    assert stmts[0] == "SELECT 1"
    assert stmts[1] == "SELECT 2"


# ---------------------------------------------------------------------------
# SqlStepExecutor – SQLite (always available)
# ---------------------------------------------------------------------------


def test_sql_executor_sqlite_select(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SQL step can execute a SELECT and produce a file-based artefact."""
    src = _write_sql(
        tmp_path,
        "select_step",
        """
        SELECT 1 AS a, 'hello' AS b
        """,
    )
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="sql_step",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert result.returncode == 0
    assert "Statement 1/1" in result.stdout
    assert "row(s) returned" in result.stdout

    # Check the CSV was written.
    csv_path = version_dir / "data.csv"
    assert csv_path.exists()
    with open(csv_path) as f:
        reader = csv.reader(f)
        rows = list(reader)
    assert rows[0] == ["a", "b"]
    assert rows[1] == ["1", "hello"]

    # Check artefact metadata was registered.
    metadata_file = paths.artefact_metadata_file(asset_name, run_id)
    assert metadata_file.exists()


def test_sql_executor_sqlite_create_table(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SQL step can create a named table (DDL) without file output."""
    src = _write_sql(
        tmp_path,
        "ddl_step",
        """
        CREATE TABLE my_table AS SELECT 1 AS a, 'test' AS b;
        """,
    )
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "row(s) affected" in result.stdout


def test_sql_executor_sqlite_multiple_statements(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Multiple SQL statements execute in order."""
    src = _write_sql(
        tmp_path,
        "multi_step",
        """
        CREATE TABLE t (x INTEGER);
        INSERT INTO t VALUES (10), (20), (30);
        SELECT * FROM t ORDER BY x;
        """,
    )
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="sql_step",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "Statement 1/3" in result.stdout
    assert "Statement 2/3" in result.stdout
    assert "Statement 3/3" in result.stdout

    csv_path = version_dir / "data.csv"
    assert csv_path.exists()
    with open(csv_path) as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["x"]
    assert rows[1] == ["10"]
    assert rows[2] == ["20"]
    assert rows[3] == ["30"]


def test_sql_executor_sqlite_error(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SQL error is captured and the step fails."""
    src = _write_sql(
        tmp_path,
        "error_step",
        """
        SELECT * FROM nonexistent_table;
        """,
    )
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is False
    assert result.returncode == 1
    assert result.error is not None
    assert "SQL error" in result.error
    assert "nonexistent_table" in result.stderr


def test_sql_executor_log_file_persisted(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Logs are persisted under .orchetto/runs/<run_id>/logs/."""
    src = _write_sql(tmp_path, "log_step", "SELECT 42 AS answer;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert log_file.exists()
    content = log_file.read_text()
    assert "SQL source:" in content
    assert "Connection:" in content
    assert "Exit code: 0" in content


def test_sql_executor_wrong_kind_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_sql(tmp_path, "not_sql", "SELECT 1;")
    step = StepDef(name="sql_step", kind="python", source=str(src))
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    with pytest.raises(ExecutionError, match="cannot execute"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_sql_executor_missing_source_raises(
    paths: StoragePaths,
    run_id: str,
) -> None:
    step = StepDef(
        name="sql_step",
        kind="sql",
        source="nonexistent.sql",
        connection="sqlite:",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    with pytest.raises(ExecutionError, match="does not exist"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_sql_executor_unrecognised_connection_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_sql(tmp_path, "bad_conn", "SELECT 1;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="postgres://localhost/db",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    with pytest.raises(ExecutionError, match="Unrecognised"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_sql_executor_empty_sql_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_sql(tmp_path, "empty", "-- just a comment\n")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    with pytest.raises(ExecutionError, match="no statements"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_sql_executor_sqlite_file_based(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A file-based SQLite connection persists tables across statements."""
    db_path = tmp_path / "test.db"
    src = _write_sql(
        tmp_path,
        "file_step",
        """
        CREATE TABLE persisted (x INTEGER);
        INSERT INTO persisted VALUES (1), (2);
        SELECT * FROM persisted ORDER BY x;
        """,
    )
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"sqlite:{db_path}",
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="sql_step",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert db_path.exists()


def test_sql_executor_no_output_no_materialisation(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SELECT with no declared outputs succeeds but doesn't write a file."""
    src = _write_sql(tmp_path, "no_output", "SELECT 1 AS a;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "output_file" not in result.extra


# ---------------------------------------------------------------------------
# End-to-end via execute_plan
# ---------------------------------------------------------------------------


def test_execute_plan_sql_step(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a SQL step produces a file-based artefact."""
    src = _write_sql(
        tmp_path,
        "e2e_sql",
        """
        SELECT 1 AS a, 'hello' AS b
        """,
    )
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
        outputs={"o": "result.data"},
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=__build_graph(pipeline),
        run_id=run_id,
        targets=["sql_step"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("sql_step") == "success"
    assert "result.data" in record.produced_artifacts

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_started" in types
    assert "step_finished" in types
    assert "step_stdout" in types
    assert "artefact_registered" in types


def test_execute_plan_sql_step_failure(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a failing SQL step stops the run."""
    src = _write_sql(tmp_path, "fail_sql", "SELECT * FROM no_such_table;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="sqlite:",
        outputs={"o": "result.data"},
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=__build_graph(pipeline),
        run_id=run_id,
        targets=["sql_step"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "failed"
    assert record.steps.get("sql_step") == "failed"

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_failed" in types


# ---------------------------------------------------------------------------
# DuckDB tests (skipped if duckdb not installed)
# ---------------------------------------------------------------------------

duckdb = pytest.importorskip("duckdb", reason="duckdb not installed")


def test_sql_executor_duckdb_select(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SQL step can execute against DuckDB."""
    src = _write_sql(
        tmp_path,
        "duckdb_step",
        """
        SELECT 1 AS a, 'hello' AS b
        """,
    )
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="duckdb:",
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="sql_step",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    csv_path = version_dir / "data.csv"
    assert csv_path.exists()
    with open(csv_path) as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["a", "b"]
    assert rows[1] == ["1", "hello"]


def test_sql_executor_duckdb_create_table(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """DuckDB DDL creates a named table."""
    src = _write_sql(
        tmp_path,
        "duckdb_ddl",
        """
        CREATE TABLE my_table AS SELECT range AS i FROM range(5);
        """,
    )
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="duckdb:",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True


# ---------------------------------------------------------------------------
# Custom client (client: connection mode)
# ---------------------------------------------------------------------------


def _write_client(tmp_path: Path, name: str, content: str) -> Path:
    """Write a Python client module under tmp_path/clients/ and return its path."""
    clients = tmp_path / "clients"
    clients.mkdir(exist_ok=True)
    path = clients / f"{name}.py"
    path.write_text(textwrap.dedent(content))
    return path


def test_parse_client() -> None:
    engine, path = _parse_connection_string("client:scripts/pg_client.py")
    assert engine == "client"
    assert path == "scripts/pg_client.py"


def test_sql_executor_client_sqlite_select(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SQL step with client: mode can execute a SELECT and produce a CSV."""
    client = _write_client(
        tmp_path,
        "sqlite_client",
        """
        import sqlite3

        def get_connection():
            return sqlite3.connect(":memory:")
        """,
    )
    src = _write_sql(
        tmp_path,
        "client_select",
        """
        SELECT 1 AS a, 'hello' AS b
        """,
    )
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client}",
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="sql_step",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    csv_path = version_dir / "data.csv"
    assert csv_path.exists()
    with open(csv_path) as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["a", "b"]
    assert rows[1] == ["1", "hello"]

    metadata_file = paths.artefact_metadata_file(asset_name, run_id)
    assert metadata_file.exists()


def test_sql_executor_client_ddl(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SQL step with client: mode can run DDL."""
    client = _write_client(
        tmp_path,
        "sqlite_ddl_client",
        """
        import sqlite3

        def get_connection():
            return sqlite3.connect(":memory:")
        """,
    )
    src = _write_sql(
        tmp_path,
        "client_ddl",
        """
        CREATE TABLE my_table (x INTEGER);
        INSERT INTO my_table VALUES (1), (2);
        """,
    )
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client}",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    assert "row(s) affected" in result.stdout


def test_sql_executor_client_multiple_statements(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Multiple SQL statements execute in order via client: mode."""
    client = _write_client(
        tmp_path,
        "multi_client",
        """
        import sqlite3

        def get_connection():
            return sqlite3.connect(":memory:")
        """,
    )
    src = _write_sql(
        tmp_path,
        "client_multi",
        """
        CREATE TABLE t (x INTEGER);
        INSERT INTO t VALUES (10), (20), (30);
        SELECT * FROM t ORDER BY x;
        """,
    )
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client}",
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="sql_step",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    csv_path = version_dir / "data.csv"
    assert csv_path.exists()
    with open(csv_path) as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["x"]
    assert rows[1] == ["10"]
    assert rows[2] == ["20"]
    assert rows[3] == ["30"]


def test_sql_executor_client_error(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """A SQL error in client: mode is captured and the step fails."""
    client = _write_client(
        tmp_path,
        "err_client",
        """
        import sqlite3

        def get_connection():
            return sqlite3.connect(":memory:")
        """,
    )
    src = _write_sql(tmp_path, "client_err", "SELECT * FROM no_such_table;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client}",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is False
    assert result.error is not None
    assert "SQL error" in result.error
    assert "no_such_table" in result.stderr


def test_sql_executor_client_missing_file(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    src = _write_sql(tmp_path, "missing_client", "SELECT 1;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection="client:nonexistent.py",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    with pytest.raises(ExecutionError, match="does not exist"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_sql_executor_client_missing_get_connection(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    client = _write_client(
        tmp_path,
        "no_func",
        """
        x = 42
        """,
    )
    src = _write_sql(tmp_path, "no_func_sql", "SELECT 1;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client}",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    with pytest.raises(ExecutionError, match="get_connection"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_sql_executor_client_get_connection_raises(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    client = _write_client(
        tmp_path,
        "bad_conn",
        """
        def get_connection():
            raise RuntimeError("cannot connect to prod")
        """,
    )
    src = _write_sql(tmp_path, "bad_conn_sql", "SELECT 1;")
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client}",
    )
    ctx = _make_step_context(paths, run_id, step_name="sql_step")
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    with pytest.raises(ExecutionError, match="cannot connect"):
        executor.execute(step, ctx, log_file=log_file, stream_to_console=False)


def test_sql_executor_client_relative_path(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """Client path is resolved relative to the workspace root."""
    # Write the client directly in the workspace root.
    client_rel = "my_client.py"
    (paths.workspace_root / client_rel).write_text(
        textwrap.dedent(
            """
            import sqlite3

            def get_connection():
                return sqlite3.connect(":memory:")
            """
        )
    )
    src = _write_sql(tmp_path, "rel_client", "SELECT 42 AS answer;")
    asset_name = "result.data"
    version_dir = paths.artefact_version_dir(asset_name, run_id)
    version_dir.mkdir(parents=True, exist_ok=True)

    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client_rel}",
        outputs={"o": asset_name},
    )
    ctx = _make_step_context(
        paths,
        run_id,
        step_name="sql_step",
        outputs={asset_name: str(version_dir)},
    )
    write_step_context(paths, ctx)

    log_file = paths.logs_dir(run_id) / "sql_step.log"
    executor = SqlStepExecutor()
    result = executor.execute(step, ctx, log_file=log_file, stream_to_console=False)

    assert result.success is True
    csv_path = version_dir / "data.csv"
    assert csv_path.exists()
    with open(csv_path) as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["answer"]
    assert rows[1] == ["42"]


def test_execute_plan_sql_step_client(
    paths: StoragePaths,
    run_id: str,
    tmp_path: Path,
) -> None:
    """End-to-end: a SQL step with client: mode produces a file-based artefact."""
    client = _write_client(
        tmp_path,
        "e2e_client",
        """
        import sqlite3

        def get_connection():
            return sqlite3.connect(":memory:")
        """,
    )
    src = _write_sql(
        tmp_path,
        "e2e_client_sql",
        """
        SELECT 1 AS a, 'hello' AS b
        """,
    )
    step = StepDef(
        name="sql_step",
        kind="sql",
        source=str(src),
        connection=f"client:{client}",
        outputs={"o": "result.data"},
    )
    pipeline = PipelineDef(name="test", steps=(step,))

    plan = plan_execution(
        step_graph=__build_graph(pipeline),
        run_id=run_id,
        targets=["sql_step"],
    )

    record = execute_plan(
        pipeline_def=pipeline,
        plan=plan,
        workspace_root=paths.workspace_root,
        stream_to_console=False,
        paths=paths,
    )

    assert record.status == "success"
    assert record.steps.get("sql_step") == "success"
    assert "result.data" in record.produced_artifacts

    events = read_events(paths, run_id)
    types = [e["type"] for e in events]
    assert "step_started" in types
    assert "step_finished" in types
    assert "artefact_registered" in types


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def __build_graph(pipeline: PipelineDef):
    from orchetto.graph.builder import build_graphs

    step_graph, _ = build_graphs(pipeline)
    return step_graph
