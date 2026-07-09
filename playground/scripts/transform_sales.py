"""Transform sales data: filter by minimum amount and save as JSON."""

from __future__ import annotations

import csv

from orchetto.runtime_api import ctx, input_path, save

min_amount = ctx.params.get("min_amount", 50.0)

with open(input_path("raw.sales")) as f:
    reader = csv.DictReader(f)
    rows = [r for r in reader if float(r["amount"]) >= min_amount]

print(f"Loaded {len(rows)} sales records (min_amount={min_amount})")
for row in rows:
    print(f"  {row['date']}  {row['product']:<8}  ${row['amount']:<8}  qty={row['quantity']}")

save("sales.transformed", rows)
print(f"Saved {len(rows)} filtered records")
