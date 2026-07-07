"""SQL step executor – execute ``sql`` steps against DuckDB or SQLite.

This executor implements Phase 26 of the plan.  Given a
:class:`~orchetto.model.defs.StepDef` with ``kind == "sql"``, a ``source``
path to a ``.sql`` file, and a ``connection`` string, it:

1. Parses the connection string to determine the database engine
   (``duckdb:``, ``sqlite:``, or ``client:``).
2. Opens a connection to the database (file-based, in-memory, or via a
   custom client module).
3. Reads the SQL source file and splits it into individual statements.
4. Executes each statement in order, streaming progress to the console
   and a per-step log file.
5. If the final statement is a ``SELECT`` (or any statement that returns
   a result set), the result is materialised to the declared output
   directory as a CSV file and registered as an artefact.
6. Captures errors and returns an :class:`ExecutorResult`.

Connection string formats:

* ``duckdb:/path/to/database.duckdb`` – file-based DuckDB
* ``duckdb:`` – in-memory DuckDB
* ``sqlite:/path/to/database.sqlite`` – file-based SQLite
* ``sqlite:`` – in-memory SQLite
* ``client:path/to/client.py`` – custom client module

For the ``client:`` mode, the referenced Python file must define a
``get_connection()`` function that returns a DBAPI-2.0-compatible
connection object (i.e. supports ``.execute(sql)``, ``.fetchall()``,
``.description``, and ``.close()``).  This works with SQLAlchemy
engine connections, ``psycopg2``, and any other PEP-249 driver.

DuckDB is an optional dependency (``pip install duckdb``); SQLite is
available via the Python standard library.
"""

from __future__ import annotations

import hashlib
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orchetto.errors import ExecutionError
from orchetto.executors.base import ExecutorResult, StepExecutor
from orchetto.storage.paths import utc_now_iso

__all__ = ["SqlStepExecutor"]

# Prefixes for supported database engines.
_DUCKDB_PREFIX = "duckdb:"
_SQLITE_PREFIX = "sqlite:"
_CLIENT_PREFIX = "client:"


class SqlStepExecutor(StepExecutor):
    """Execute SQL steps against DuckDB or SQLite.

    The executor runs SQL in-process (not in a subprocess) since both
    DuckDB and SQLite provide Python bindings that execute in the host
    process.  Output streaming is handled via the ``emit`` closure,
    mirroring the pattern used by the notebook executor.

    If the final SQL statement returns a result set, it is saved as
    ``data.csv`` in the declared output directory and registered as an
    artefact.  Intermediate ``CREATE TABLE`` statements persist in the
    database (for file-based connections), satisfying the "named table"
    acceptance criterion.
    """

    def execute(
        self,
        step: Any,
        ctx: Any,
        *,
        log_file: Path,
        stream_to_console: bool = True,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ExecutorResult:
        """Execute a SQL step in-process.

        Args:
            step: The :class:`~orchetto.model.defs.StepDef` to execute.
                Must have ``kind == "sql"``, ``source`` set, and
                ``connection`` set.
            ctx: The :class:`~orchetto.runtime.context.StepContext` for
                this step.
            log_file: Path to the per-step log file.
            stream_to_console: If ``True``, echo output to the console.
            env: Additional env vars (unused by SQL executor but accepted
                for interface compatibility).
            timeout: Optional timeout in seconds (not yet implemented for
                in-process SQL execution).
            on_event: Optional callback for each stdout/stderr line.

        Returns:
            An :class:`ExecutorResult`.  On success, ``extra`` contains
            ``"rows_affected"`` and ``"output_file"`` (if a result set
            was materialised).

        Raises:
            ExecutionError: If the step is not a SQL step, the source
                file does not exist, the connection string is
                unrecognised, or the required database driver is not
                installed.
        """
        from orchetto.model.defs import STEP_SQL

        if step.kind != STEP_SQL:
            raise ExecutionError(
                f"SqlStepExecutor cannot execute step {step.name!r} of kind {step.kind!r}"
            )
        if not step.source:
            raise ExecutionError(f"Step {step.name!r} has no 'source'")
        if not step.connection:
            raise ExecutionError(f"Step {step.name!r} has no 'connection'")

        # Resolve the source path relative to the workspace root.
        workspace_root = Path(ctx.workspace_root)
        source_path = Path(step.source)
        if not source_path.is_absolute():
            source_path = workspace_root / source_path
        source_path = source_path.resolve()

        if not source_path.is_file():
            raise ExecutionError(
                f"SQL step {step.name!r} source file does not exist: {source_path}"
            )

        # Parse the connection string.
        engine, db_path = _parse_connection_string(step.connection)

        # Read the SQL source.
        sql_text = source_path.read_text(encoding="utf-8")
        statements = _split_sql_statements(sql_text)
        if not statements:
            raise ExecutionError(
                f"SQL step {step.name!r} source file contains no statements: {source_path}"
            )

        # Prepare the log file directory.
        log_file.parent.mkdir(parents=True, exist_ok=True)

        prefix = f"[{ctx.step_name}] "
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        log_lock = threading.Lock()

        def emit(line: str, *, label: str = "") -> None:
            """Write *line* to log, capture list, and optionally console."""
            with log_lock:
                log_fh.write(line + "\n")
                log_fh.flush()
            (stderr_lines if label else stdout_lines).append(line)
            if on_event is not None:
                on_event(
                    {
                        "type": "step_stderr" if label else "step_stdout",
                        "step": ctx.step_name,
                        "line": line,
                    }
                )
            elif stream_to_console:
                p = f"{prefix}{label}: " if label else prefix
                print(f"{p}{line}", file=sys.stderr if label else sys.stdout)

        with open(log_file, "w", encoding="utf-8") as log_fh:
            log_fh.write(f"=== Step: {ctx.step_name} (run {ctx.run_id}) ===\n")
            log_fh.write(f"=== SQL source: {source_path} ===\n")
            log_fh.write(f"=== Connection: {step.connection} ===\n")
            log_fh.flush()

            # Open the database connection.
            # ExecutionError (e.g. missing driver, bad client module) is
            # re-raised so it propagates to the engine; other exceptions are
            # captured as a failed ExecutorResult.
            try:
                conn = _open_connection(engine, db_path, workspace_root)
            except ExecutionError:
                raise
            except Exception as exc:
                msg = f"Failed to open {engine} connection: {exc}"
                log_fh.write(f"=== Error: {msg} ===\n")
                emit(msg, label="STDERR")
                return ExecutorResult(
                    success=False,
                    returncode=1,
                    stdout="\n".join(stdout_lines),
                    stderr="\n".join(stderr_lines),
                    log_file=log_file,
                    error=msg,
                )

            output_file: Path | None = None
            rows_affected_total = 0
            last_result: dict[str, Any] | None = None
            try:
                for i, stmt in enumerate(statements, 1):
                    stmt_preview = stmt.strip()
                    if len(stmt_preview) > 120:
                        stmt_preview = stmt_preview[:117] + "..."
                    emit(f"--- Statement {i}/{len(statements)} ---")
                    emit(stmt_preview)

                    try:
                        result = _execute_statement(conn, engine, stmt)
                    except Exception as exc:
                        msg = f"SQL error in statement {i}: {exc}"
                        log_fh.write(f"=== Error: {msg} ===\n")
                        emit(msg, label="STDERR")
                        return ExecutorResult(
                            success=False,
                            returncode=1,
                            stdout="\n".join(stdout_lines),
                            stderr="\n".join(stderr_lines),
                            log_file=log_file,
                            error=msg,
                        )

                    last_result = result
                    if result["type"] == "rows":
                        row_count = result["row_count"]
                        rows_affected_total += row_count
                        emit(f"  → {row_count} row(s) returned")
                    elif result["type"] == "update":
                        rows_affected_total += result["rows_affected"]
                        emit(f"  → {result['rows_affected']} row(s) affected")

                # Materialise the final result set if the last statement
                # returned rows and there are declared outputs.
                if last_result is not None and last_result["type"] == "rows" and step.outputs:
                    output_file = _materialise_result(last_result, step, ctx, emit)

            finally:
                try:
                    conn.close()
                except Exception:
                    pass

            log_fh.write("=== Exit code: 0 ===\n")

        extra: dict[str, Any] = {"rows_affected": rows_affected_total}
        if output_file is not None:
            extra["output_file"] = str(output_file)

        return ExecutorResult(
            success=True,
            returncode=0,
            stdout="\n".join(stdout_lines),
            stderr="\n".join(stderr_lines),
            log_file=log_file,
            extra=extra,
        )


# ---------------------------------------------------------------------------
# Internal: connection string parsing
# ---------------------------------------------------------------------------


def _parse_connection_string(connection: str) -> tuple[str, str]:
    """Parse a connection string into ``(engine, db_path)``.

    Supported formats:
    * ``duckdb:/path/to/db`` or ``duckdb:`` (in-memory)
    * ``sqlite:/path/to/db`` or ``sqlite:`` (in-memory)
    * ``client:path/to/client.py`` – custom client module

    Returns:
        A tuple of ``(engine_name, db_path)`` where *db_path* is an
        empty string for in-memory databases, or the client module path
        for ``client:`` mode.

    Raises:
        ExecutionError: If the connection string is not recognised.
    """
    if connection.startswith(_DUCKDB_PREFIX):
        path = connection[len(_DUCKDB_PREFIX) :]
        return "duckdb", path
    if connection.startswith(_SQLITE_PREFIX):
        path = connection[len(_SQLITE_PREFIX) :]
        return "sqlite", path
    if connection.startswith(_CLIENT_PREFIX):
        path = connection[len(_CLIENT_PREFIX) :]
        return "client", path
    raise ExecutionError(
        f"Unrecognised SQL connection string {connection!r}. "
        f"Expected 'duckdb:<path>', 'sqlite:<path>', or 'client:<path>'."
    )


def _open_connection(engine: str, db_path: str, workspace_root: Path) -> Any:
    """Open a database connection for the given engine.

    Args:
        engine: ``"duckdb"``, ``"sqlite"``, or ``"client"``.
        db_path: File path, empty string for in-memory, or client module
            path for ``client:`` mode.
        workspace_root: Used to resolve relative paths.

    Returns:
        A database connection object.

    Raises:
        ExecutionError: If the driver is not installed, the client module
            cannot be loaded, or the connection cannot be opened.
    """
    if engine == "sqlite":
        import sqlite3

        target = db_path if db_path else ":memory:"
        if db_path and not Path(db_path).is_absolute():
            target = str(workspace_root / db_path)
        return sqlite3.connect(target)

    if engine == "duckdb":
        try:
            import duckdb
        except ImportError:
            raise ExecutionError(
                "duckdb is required for DuckDB SQL steps. Install with: pip install duckdb"
            ) from None

        target = db_path if db_path else ":memory:"
        if db_path and not Path(db_path).is_absolute():
            target = str(workspace_root / db_path)
        return duckdb.connect(target)

    if engine == "client":
        return _load_client_connection(db_path, workspace_root)

    raise ExecutionError(f"Unsupported SQL engine: {engine!r}")


def _load_client_connection(client_path: str, workspace_root: Path) -> Any:
    """Load a custom client module and call its ``get_connection()``.

    The *client_path* is resolved relative to *workspace_root* if not
    absolute.  The module is loaded via :mod:`importlib.util` and must
    define a ``get_connection()`` callable that returns a DBAPI-2.0
    compatible connection object.

    Raises:
        ExecutionError: If the file does not exist, the module cannot be
            loaded, or ``get_connection`` is not defined.
    """
    import importlib.util

    path = Path(client_path)
    if not path.is_absolute():
        path = workspace_root / path
    path = path.resolve()

    if not path.is_file():
        raise ExecutionError(f"SQL client module file does not exist: {path}")

    module_name = f"_orchetto_sql_client_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise ExecutionError(f"Failed to load SQL client module from {path}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise ExecutionError(f"Error loading SQL client module {path}: {exc}") from exc

    get_connection = getattr(module, "get_connection", None)
    if not callable(get_connection):
        raise ExecutionError(f"SQL client module {path} must define a 'get_connection()' function")

    try:
        return get_connection()
    except Exception as exc:
        raise ExecutionError(f"get_connection() in {path} raised an error: {exc}") from exc


# ---------------------------------------------------------------------------
# Internal: SQL statement splitting and execution
# ---------------------------------------------------------------------------


def _split_sql_statements(sql: str) -> list[str]:
    """Split SQL text into individual statements on semicolons.

    Semicolons inside single-quoted strings or double-quoted identifiers
    are preserved.  Line comments (``--``) and block comments
    (``/* ... */``) are stripped, but only when outside string literals.
    """
    statements: list[str] = []
    current: list[str] = []
    in_single = False
    in_double = False
    i = 0
    while i < len(sql):
        ch = sql[i]

        # Handle string literals — everything inside is preserved verbatim.
        if ch == "'" and not in_double:
            in_single = not in_single
            current.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            current.append(ch)
            i += 1
            continue

        # Only strip comments and split on semicolons outside strings.
        if not in_single and not in_double:
            # Line comment: -- ... \n
            if ch == "-" and i + 1 < len(sql) and sql[i + 1] == "-":
                # Skip to end of line.
                while i < len(sql) and sql[i] != "\n":
                    i += 1
                continue
            # Block comment: /* ... */
            if ch == "/" and i + 1 < len(sql) and sql[i + 1] == "*":
                i += 2
                while i + 1 < len(sql) and not (sql[i] == "*" and sql[i + 1] == "/"):
                    i += 1
                i += 2  # skip closing */
                continue
            # Statement separator
            if ch == ";":
                stmt = "".join(current).strip()
                if stmt:
                    statements.append(stmt)
                current = []
                i += 1
                continue

        current.append(ch)
        i += 1

    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def _execute_statement(conn: Any, engine: str, stmt: str) -> dict[str, Any]:
    """Execute a single SQL statement and return a result descriptor.

    Returns:
        A dict with ``type`` being ``"rows"`` (for queries returning a
        result set) or ``"update"`` (for DDL/DML).  For ``"rows"``,
        ``row_count`` is the number of rows.  For ``"update"``,
        ``rows_affected`` is the number of affected rows.
    """
    stmt_upper = stmt.strip().lstrip("(").strip().upper()

    # MVP limitation: Only SELECT and WITH are recognised as statements that
    # return a result set.  Other statement types that can return rows
    # (EXPLAIN, SHOW, PRAGMA, TABLE, DESCRIBE, CALL) are classified as
    # "update" and their result sets are silently discarded.  This is an
    # intentional narrowing for the initial SQL support; a future enhancement
    # could use cursor.description is not None (DBAPI-2.0) to detect result
    # sets generically.
    is_result_set = stmt_upper.startswith("SELECT") or stmt_upper.startswith("WITH")

    if engine == "duckdb":
        # DuckDB's execute() returns a relation with fetchall().
        result = conn.execute(stmt)
        if is_result_set:
            rows = result.fetchall()
            col_names = [d[0] for d in result.description] if result.description else []
            return {
                "type": "rows",
                "row_count": len(rows),
                "rows": rows,
                "col_names": col_names,
            }
        # DuckDB DML (INSERT/UPDATE/DELETE) returns a relation with the
        # affected rows; fetch them to get an accurate count.
        try:
            rows = result.fetchall()
            return {"type": "update", "rows_affected": len(rows)}
        except Exception:
            return {"type": "update", "rows_affected": 0}

    # SQLite and client: both follow the DBAPI-2.0 cursor pattern.
    cursor = conn.execute(stmt)
    if is_result_set:
        rows = cursor.fetchall()
        col_names = [d[0] for d in cursor.description] if cursor.description else []
        return {
            "type": "rows",
            "row_count": len(rows),
            "rows": rows,
            "col_names": col_names,
        }
    rowcount = cursor.rowcount if cursor.rowcount != -1 else 0
    return {"type": "update", "rows_affected": rowcount}


# ---------------------------------------------------------------------------
# Internal: result materialisation
# ---------------------------------------------------------------------------


def _materialise_result(
    last_result: dict[str, Any],
    step: Any,
    ctx: Any,
    emit: Callable[..., None],
) -> Path | None:
    """Save the result set from *last_result* as ``data.csv`` in the first output dir.

    Uses the already-fetched rows and column names from *last_result*
    to avoid re-executing the statement.

    Returns the path to the written CSV file, or ``None`` if no output
    directory was allocated.
    """
    # Find the first declared output that has an allocated directory.
    output_dir: Path | None = None
    asset_name: str | None = None
    for _port, name in step.outputs.items():
        dir_str = ctx.outputs.get(name)
        if dir_str:
            output_dir = Path(dir_str)
            asset_name = name
            break

    if output_dir is None or asset_name is None:
        return None

    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "data.csv"

    rows = last_result.get("rows", [])
    col_names = last_result.get("col_names", [])

    import csv as csv_mod

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv_mod.writer(f)
        if col_names:
            writer.writerow(col_names)
        writer.writerows(rows)

    emit(f"  → Materialised result to {csv_path}")

    # Register the artefact.
    _register_artefact(asset_name, csv_path, ctx, step)

    return csv_path


def _register_artefact(asset_name: str, data_file: Path, ctx: Any, step: Any) -> None:
    """Register a file-based artefact after successful SQL execution."""
    from orchetto.model.artefact import ArtefactRecord
    from orchetto.storage import StoragePaths, register_artefact

    paths = StoragePaths(Path(ctx.workspace_root))
    file_entry = _hash_file(data_file)
    fmt = data_file.suffix.lstrip(".") or "bin"

    record = ArtefactRecord(
        asset_name=asset_name,
        run_id=ctx.run_id,
        producer_step=ctx.step_name,
        path=str(data_file),
        format=fmt,
        hash=file_entry["hash"],
        size_bytes=file_entry["size_bytes"],
        created_at=utc_now_iso(),
        metadata={"file_count": 1},
        files=[file_entry],
    )
    try:
        register_artefact(paths, record)
    except Exception as exc:
        raise ExecutionError(f"Failed to register artefact {asset_name!r}: {exc}") from exc


def _hash_file(path: Path) -> dict[str, Any]:
    """Compute SHA-256 hash and size for *path* and return a metadata dict."""
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
            size += len(chunk)
    return {
        "path": str(path),
        "format": path.suffix.lstrip(".") or "bin",
        "hash": f"sha256:{h.hexdigest()}",
        "size_bytes": size,
    }
