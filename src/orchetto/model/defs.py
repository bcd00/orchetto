"""Core pipeline definition dataclasses.

This module is the *stable internal data layer*.  It contains:

* :class:`AssetDef` – logical asset declaration.
* :class:`ExternalAssetDef` – external source declaration.
* :class:`StepDef` – executable step declaration.
* :class:`PipelineDef` – top-level pipeline container.
* :func:`validate_step_def` / :func:`validate_pipeline_def` – explicit
  validation helpers that reject invalid combinations.

Design rules (per ADR):

* Frozen dataclasses where possible.
* Fields normalized to plain built-in types (``str``, ``dict``, ``tuple``).
* No runtime behaviour – no filesystem access, no subprocess, no network.
* Validation is performed via *explicit helpers*, not in constructors, so
  that the model can represent partially-constructed or test-fixture data
  without raising.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orchetto.errors import DefinitionError, GraphError
from orchetto.model.validation import Validator

# ---------------------------------------------------------------------------
# Known step kinds
# ---------------------------------------------------------------------------

STEP_NOTEBOOK = "notebook"
STEP_PYTHON = "python"
STEP_SQL = "sql"
STEP_BASH = "bash"

_KNOWN_STEP_KINDS = frozenset({STEP_NOTEBOOK, STEP_PYTHON, STEP_SQL, STEP_BASH})

# File extensions accepted for notebook step sources.  ``.ipynb`` is read
# directly by nbformat; the rest are text-notebook formats converted to
# notebook form by Jupytext at execution time.
_NOTEBOOK_SOURCE_EXTENSIONS = frozenset({".ipynb", ".py", ".md", ".Rmd", ".R", ".jl", ".qmd"})


# ---------------------------------------------------------------------------
# Asset definitions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AssetDef:
    """Logical asset declaration produced by a step.

    Attributes:
        name: Dotted logical name, e.g. ``customers.cleaned``.
        kind: Asset category – ``"data"``, ``"report"``, etc.
        format: File/content format hint, e.g. ``"parquet"``, ``"ipynb"``.
        path_template: Optional override for materialisation path.
        metadata: Free-form metadata dict (normalized to ``dict``).
    """

    name: str
    kind: str = "data"
    format: str | None = None
    path_template: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExternalAssetDef:
    """External asset declaration – a dependency the pipeline does not build.

    Attributes:
        name: Dotted logical name.
        uri: Location string, e.g. ``data/raw/customers.parquet``.
        kind: External kind – ``"external"``, ``"file"``, ``"table"``.
        format: Optional format hint.
        metadata: Free-form metadata dict.
        validators: Tuple of validators to run on this asset.
    """

    name: str
    uri: str
    kind: str = "external"
    format: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    validators: tuple[Validator, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.validators, tuple):
            object.__setattr__(self, "validators", tuple(self.validators))


# ---------------------------------------------------------------------------
# Step definition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StepDef:
    """Executable step declaration.

    The ``inputs`` and ``outputs`` mappings use *local port names* as keys
    and *asset names* as values.  This keeps the model decoupled from
    :class:`AssetDef` / :class:`ExternalAssetDef` instances.

    Attributes:
        name: Unique step name within a pipeline.
        kind: One of ``"notebook"``, ``"python"``, ``"sql"``, ``"bash"``.
        source: Path to a source file.  For ``notebook`` steps this can be
            a ``.ipynb`` file or a Jupytext text format (``.py``, ``.md``,
            ``.R``, ``.Rmd``, ``.jl``, ``.qmd``); for ``python`` steps a
            ``.py`` file; for ``sql`` steps a ``.sql`` file; for ``bash``
            steps a ``.sh`` file.
        callable: Dotted callable reference for ``python`` steps.
        command: Inline bash command string.
        connection: Connection string for ``sql`` steps.
        inputs: Mapping of local port name -> asset name.
        outputs: Mapping of local port name -> asset name.
        params: Mapping of param name -> value or ``ParamDef``.
        validators: Mapping of output port name -> tuple of validators.
        renders: Tuple of render format names (e.g. ``"ipynb"``, ``"pdf"``).
        tags: Tuple of arbitrary string tags.
    """

    name: str
    kind: str
    source: str | None = None
    callable: str | None = None
    command: str | None = None
    connection: str | None = None
    inputs: dict[str, str] = field(default_factory=dict)
    outputs: dict[str, str] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    validators: dict[str, tuple[Validator, ...]] = field(default_factory=dict)
    renders: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # Normalize list/sequence fields to tuples so the frozen dataclass
        # stays hashable and immutable in spirit.
        if not isinstance(self.renders, tuple):
            object.__setattr__(self, "renders", tuple(self.renders))
        if not isinstance(self.tags, tuple):
            object.__setattr__(self, "tags", tuple(self.tags))
        # Normalize validator dict values to tuples.
        _normalise_validators(self)
        # Normalize inputs/outputs to plain dicts (in case MappingProxy or
        # custom mapping is passed).
        if not isinstance(self.inputs, dict):
            object.__setattr__(self, "inputs", dict(self.inputs))
        if not isinstance(self.outputs, dict):
            object.__setattr__(self, "outputs", dict(self.outputs))


# ---------------------------------------------------------------------------
# Pipeline definition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PipelineDef:
    """Top-level pipeline container.

    Attributes:
        name: Pipeline name.
        steps: Tuple of :class:`StepDef` instances.
        external_assets: Tuple of :class:`ExternalAssetDef` instances.
        settings: Free-form project-level settings dict.
    """

    name: str
    steps: tuple[StepDef, ...] = ()
    external_assets: tuple[ExternalAssetDef, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.steps, tuple):
            object.__setattr__(self, "steps", tuple(self.steps))
        if not isinstance(self.external_assets, tuple):
            object.__setattr__(self, "external_assets", tuple(self.external_assets))


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _normalise_validators(step: StepDef) -> None:
    """Convert validator dict values to tuples in-place on a frozen dataclass."""
    changed = False
    new_validators: dict[str, tuple[Validator, ...]] = {}
    for port, vals in step.validators.items():
        if isinstance(vals, tuple):
            new_validators[port] = vals
        else:
            new_validators[port] = tuple(vals)
            changed = True
    if changed or list(new_validators.keys()) != list(step.validators.keys()):
        object.__setattr__(step, "validators", new_validators)


def validate_step_def(step: StepDef) -> None:
    """Validate a single :class:`StepDef` for kind-specific rules.

    Raises:
        DefinitionError: If the step definition is invalid.
    """
    if step.kind not in _KNOWN_STEP_KINDS:
        raise DefinitionError(
            f"Step {step.name!r} has unknown kind {step.kind!r}. "
            f"Expected one of {sorted(_KNOWN_STEP_KINDS)}."
        )

    if step.kind == STEP_NOTEBOOK:
        if not step.source:
            raise DefinitionError(f"Step {step.name!r} of kind 'notebook' requires 'source'.")
        ext = Path(step.source).suffix
        if ext not in _NOTEBOOK_SOURCE_EXTENSIONS:
            raise DefinitionError(
                f"Step {step.name!r} of kind 'notebook' source must be a notebook file "
                f"(.ipynb or a Jupytext text format: "
                f"{', '.join(sorted(e for e in _NOTEBOOK_SOURCE_EXTENSIONS if e != '.ipynb'))}). "
                f"Got {step.source!r}."
            )

    elif step.kind == STEP_PYTHON:
        if bool(step.source) == bool(step.callable):
            raise DefinitionError(
                f"Step {step.name!r} of kind 'python' must have exactly one "
                f"of 'source' or 'callable' (got source={step.source!r}, "
                f"callable={step.callable!r})."
            )

    elif step.kind == STEP_BASH:
        if bool(step.command) == bool(step.source):
            raise DefinitionError(
                f"Step {step.name!r} of kind 'bash' must have exactly one "
                f"of 'command' or 'source' (got command={step.command!r}, "
                f"source={step.source!r})."
            )

    elif step.kind == STEP_SQL:
        if not step.source:
            raise DefinitionError(f"Step {step.name!r} of kind 'sql' requires 'source'.")
        if not step.connection:
            raise DefinitionError(f"Step {step.name!r} of kind 'sql' requires 'connection'.")


def validate_pipeline_def(pipeline: PipelineDef) -> None:
    """Validate a :class:`PipelineDef` for structural integrity.

    Checks performed:
    * Each step passes :func:`validate_step_def`.
    * Step names are unique.
    * Output asset names are unique across all steps.
    * External asset names are unique.

    Raises:
        DefinitionError: If any step definition is invalid.
        GraphError: If step names or output asset names are duplicated.
    """
    # 1. Validate each step individually.
    for step in pipeline.steps:
        validate_step_def(step)

    # 2. Unique step names.
    step_names = [s.name for s in pipeline.steps]
    _check_unique(step_names, "step", GraphError)

    # 3. Unique output asset names across all steps.
    output_assets: list[str] = []
    for step in pipeline.steps:
        output_assets.extend(step.outputs.values())
    _check_unique(output_assets, "output asset", GraphError)

    # 4. Unique external asset names.
    ext_names = [a.name for a in pipeline.external_assets]
    _check_unique(ext_names, "external asset", GraphError)


def _check_unique(names: list[str], label: str, exc_cls: type[Exception]) -> None:
    """Raise *exc_cls* if any name in *names* appears more than once."""
    counts = Counter(names)
    duplicates = sorted(n for n, c in counts.items() if c > 1)
    if duplicates:
        raise exc_cls(f"Duplicate {label} name(s): {duplicates}")
