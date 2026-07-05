"""Sample pipeline definition for integration tests and import verification.

This file demonstrates the public API by constructing a small pipeline with
external assets, a Python step, a Bash step, and a notebook step.
"""

from __future__ import annotations

from orchetto import Pipeline, bash, external, notebook, param, python_step

pipeline = Pipeline(
    name="sample",
    external_assets=[
        external("raw.customers", "data/raw/customers.parquet", format="parquet"),
        external("raw.orders", "data/raw/orders.parquet", format="parquet"),
    ],
    steps=[
        python_step(
            "clean_customers",
            source="scripts/clean_customers.py",
            inputs={"customers": "raw.customers"},
            outputs={"cleaned": "customers.cleaned"},
            params={"min_age": param.int(default=18, description="Minimum customer age")},
        ),
        python_step(
            "clean_orders",
            source="scripts/clean_orders.py",
            inputs={"orders": "raw.orders"},
            outputs={"cleaned": "orders.cleaned"},
        ),
        bash(
            "merge",
            command="python scripts/merge.py",
            inputs=["customers.cleaned", "orders.cleaned"],
            outputs={"merged": "data.merged"},
        ),
        notebook(
            "report",
            source="notebooks/report.ipynb",
            inputs={"data": "data.merged"},
            outputs={"report": "reports.monthly"},
            renders=["ipynb", "html"],
            tags=["reporting", "monthly"],
        ),
    ],
    settings={"workspace": "demo"},
)
