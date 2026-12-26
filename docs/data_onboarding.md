# Using your own data

PricePilot reads CSV files, one Excel workbook, or tables in a PostgreSQL database. Files stay on your computer and in your own database.

## In five steps

1. **Use a new database.** Your data never mixes with the simulated company. The import refuses to touch a database that holds it.

   ```powershell
   $env:PRICEPILOT_DATABASE_URL = "postgresql://user:password@localhost:5432/pricing"
   ```

2. **Get the template:** `uv run --no-sync pricepilot templates`. It writes an Excel file with one sheet per file, an explanation of every column, and example rows.
3. **Check without storing anything:**

   ```powershell
   uv run --no-sync pricepilot import sales.csv products.csv costs.csv --check-only
   ```

4. **Import** with the same command and `--company "Your company"` instead of `--check-only`.
5. **Calculate:** `uv run --no-sync pricepilot train`, then `optimize`, then open the dashboard.

The Company Data page of the dashboard does steps 3 and 4 with a file picker.

## The files

| File | Needed | Makes possible |
| --- | --- | --- |
| `sales` | Yes | History and forecasts |
| `products` | Yes | Categories and minimum prices |
| `costs` | For pricing | Margin, contribution, price sensitivity, recommendations |
| `prices` | No | Without it, list prices are read from the sales lines |
| `inventory` | No | Without it, supply is assumed unlimited |
| `competitor_prices` | No | Without it, there is no competitor limit |
| `returns` | No | Without it, one standard rate applies (`--return-rate`) |

Common headings such as *Qty*, *Part number* or *Invoice date* are recognized. Map others with `--map "sales.quantity=Qty sold"`.

## What is checked

- Missing columns, dates and numbers that cannot be read, and dates in the future
- Dates such as 03/04 that could mean two things. The import asks for `--day-first` or `--month-first` and does not guess
- Duplicate lines, zero and negative prices, quantities that are not whole numbers
- Prices more than ten times away from the product's usual price, typically a box price entered as a unit price
- Mixed currencies
- Products sold but missing from the products file

Each problem comes with the file, the row numbers and what to do. A blocking problem stops the import, and nothing is stored in part.

## What you get back

- **A quality score** out of 100 with its parts.
- **A list of what the data supports**, each marked available, limited or unavailable with the reason. For example: *Price sensitivity by product: limited. Only 41% of revenue comes from products whose cost changed at least 2 times. The rest relies on category averages.*

Missing information is never invented. Products without a cost get no recommendation.

## History and undo

```powershell
uv run --no-sync pricepilot imports
uv run --no-sync pricepilot imports --restore 3
```

Every import is kept. Restoring one brings back its data completely. Product numbers stay the same, so the approval history still fits. Recommendations made from replaced data are withdrawn.

## Limits

- Up to 5 million rows and 500 MB per file on the command line, 200 MB in the dashboard
- One currency
- Units must be single pieces, not boxes
- Customer names are not needed. Use codes
