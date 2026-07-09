"""Filter customers by minimum order count and save as JSON."""

from __future__ import annotations

import csv

from orchetto.runtime_api import ctx, input_path, save

min_orders = ctx.params.get("min_orders", 2)

with open(input_path("raw.customers")) as f:
    reader = csv.DictReader(f)
    rows = [r for r in reader if int(r["orders"]) >= min_orders]

print(f"Loaded {len(rows)} customer records (min_orders={min_orders})")
for row in rows:
    print(
        f"  {row['customer_id']}: {row['name']:<10}"
        f"  orders={row['orders']}  spent=${row['total_spent']}"
    )

save("customers.filtered", rows)
print(f"Saved {len(rows)} filtered customers")
