# orchetto playground

A self-contained example pipeline you can run immediately to explore
orchetto's features.

## Quick start

```bash
cd playground
orchetto --module pipeline.py run
```

## What it demonstrates

| Feature | Where |
|---|---|
| External assets | `data/sales.csv` and `data/customers.csv` |
| Python step with `load()`/`save()` | `scripts/transform_sales.py` |
| Python step with params | `scripts/filter_customers.py` (uses `min_orders` param) |
| Bash step with env vars | `scripts/merge.sh` |
| Validation | `file_exists` and `row_count` validators on outputs |
| Caching | Re-run without changes to see cache hits |
| Exclusive mode | `orchetto --module pipeline.py run report --exclusively` |
| Detached mode | `orchetto --module pipeline.py run --detach` |

## Try these commands

```bash
# full pipeline run
orchetto --module pipeline.py run

# run a specific target
orchetto --module pipeline.py run merge

# run with a custom param
orchetto --module pipeline.py run --param min_orders=5

# force re-execution (skip cache)
orchetto --module pipeline.py run --force

# run in background
orchetto --module pipeline.py run --detach
orchetto logs <run_id> -f

# inspect results
orchetto runs
orchetto inspect run <run_id>
orchetto inspect asset sales.transformed
orchetto diff run <run_a> <run_b>

# graph and validation
orchetto --module pipeline.py graph --steps
orchetto --module pipeline.py graph --assets
orchetto --module pipeline.py validate

# maintenance
orchetto doctor
orchetto clean cache --dry-run
orchetto clean runs --keep 1
```

## Layout

```text
playground/
  pipeline.py              pipeline definition
  data/
    sales.csv              external asset (raw sales data)
    customers.csv          external asset (raw customer data)
  scripts/
    transform_sales.py     Python step: reads CSV, filters, saves JSON
    filter_customers.py    Python step: reads CSV, filters by param, saves JSON
    merge.sh               Bash step: merges two JSON files into a report
```
