#!/usr/bin/env bash
# Merge sales and customer JSON files into a summary report.
set -euo pipefail

sales_file="$1"
customers_file="$2"
output_file="$3"

mkdir -p "$(dirname "$output_file")"

python3 -c "
import json, sys

with open('$sales_file') as f:
    sales = json.load(f)
with open('$customers_file') as f:
    customers = json.load(f)

total_revenue = sum(float(s['amount']) for s in sales)
avg_order_value = total_revenue / len(sales) if sales else 0
top_product = max(sales, key=lambda s: float(s['amount']))['product'] if sales else 'N/A'

report = {
    'summary': {
        'total_sales': len(sales),
        'total_revenue': round(total_revenue, 2),
        'avg_order_value': round(avg_order_value, 2),
        'top_product': top_product,
    },
    'active_customers': len(customers),
    'customers': [c['name'] for c in customers],
}

with open('$output_file', 'w') as f:
    json.dump(report, f, indent=2)

print('Merged report generated:')
print(f'  Total sales: {len(sales)}')
print(f'  Total revenue: \${total_revenue:.2f}')
print(f'  Active customers: {len(customers)}')
"
