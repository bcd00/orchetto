"""Playground pipeline for orchetto.

A self-contained example demonstrating external assets, Python steps
with params, Bash steps, and validation.

Run with:

    cd playground
    orchetto --module pipeline.py run
"""

from __future__ import annotations

from orchetto import Pipeline, bash, external, param, python_step
from orchetto.validation.builtins import file_exists, row_count

pipeline = Pipeline(
    name="playground_demo",
    external_assets=[
        external("raw.sales", "playground/data/sales.csv", format="csv"),
        external("raw.customers", "playground/data/customers.csv", format="csv"),
    ],
    steps=[
        python_step(
            "transform_sales",
            source="playground/scripts/transform_sales.py",
            inputs={"raw": "raw.sales"},
            outputs={"out": "sales.transformed"},
            params={
                "min_amount": param.float(default=50.0, description="Minimum sale amount to keep"),
            },
            validators={
                "out": [file_exists(), row_count(min=1)],
            },
        ),
        python_step(
            "filter_customers",
            source="playground/scripts/filter_customers.py",
            inputs={"raw": "raw.customers"},
            outputs={"out": "customers.filtered"},
            params={
                "min_orders": param.int(default=2, description="Minimum orders per customer"),
            },
            validators={
                "out": [file_exists(), row_count(min=1)],
            },
        ),
        bash(
            "merge",
            command=(
                "bash playground/scripts/merge.sh"
                ' "$ORCHETTO_INPUT_SALES"'
                ' "$ORCHETTO_INPUT_CUSTOMERS"'
                ' "$ORCHETTO_OUTPUT_REPORT/report.json"'
            ),
            inputs={"sales": "sales.transformed", "customers": "customers.filtered"},
            outputs={"report": "report.merged"},
        ),
    ],
)
