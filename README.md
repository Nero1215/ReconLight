# ReconLight

A small, local CSV reconciliation tool built with Python and SQLite. It compares a source ledger with a settlement file, preserves row-level evidence and generates a readable HTML exception report. All included data is fictional; this is a local demo, not a banking system.

## Run

Requires Python 3.12 or newer. No third-party packages, account, API key or cloud resource is needed. Run commands from this directory:

```sh
python -m reconlight samples/source.csv samples/settlement.csv
python -m http.server 8090 --bind 127.0.0.1 --directory reports
```

Open http://127.0.0.1:8090/latest.html or open `reports/latest.html` directly. Stop the optional preview server with Ctrl+C. The CLI never opens a browser by itself.

```sh
python -m unittest discover -s tests -v
python -m reconlight samples/source.csv samples/settlement.csv --database data/custom.db --output reports/custom.html
```

The SQLite database is created under `data/`. Repeating the exact ordered file pair reuses the existing run. The report is regenerated and atomically replaces the chosen output file. Inputs, database and output must resolve to four distinct paths. Choose a dedicated output path: replacing an existing report is intentional. A report export failure does not roll back an already committed import; rerun the same pair to regenerate it.

## Demo

The sample has seven distinct references: two matches and one each of amount mismatch, missing settlement, unexpected settlement, date mismatch and duplicate. Source total is CAD 229.09, settlement CAD 207.59, difference CAD -21.50. Use the report selector to show all references, exceptions only, or matched only. Empty inputs with headers are supported.

## Input contract

Exact UTF-8 (optional BOM) headers, in order:

```csv
reference,date,amount,currency
R-100,2026-10-01,19.95,CAD
```

References are case-sensitive, 1–40 ASCII letters/digits/underscore/hyphen, starting with a letter or digit. Surrounding field whitespace is stripped. Dates must be valid canonical YYYY-MM-DD. Amounts are nonnegative, at most 9999999.99, plain decimal with up to two fractional digits (no exponent, signs, thousands separators or leading zero padding). Zero is allowed. Only CAD is supported. Each file is limited to 2 MB and 10,000 data records. CSV blank lines are ignored by Python's CSV reader; quoted CSV fields are supported. A malformed row rejects the whole import, with no new run written.

## Design

`read_csv` parses and validates both files before a database write. Decimal input becomes integer cents before persistence, comparison, totals and formatting. SHA-256 identifies original file bytes; whitespace, line ending or row-order changes intentionally create a new run. Identity is an ordered source/settlement pair, not a semantic file deduplication system.

An immediate SQLite transaction checks the unique fingerprint pair and inserts both sides together. Concurrent exact retries serialize; the schema also enforces uniqueness. All matching uses exact reference keys. Any duplicate key on either side is classified as ambiguous before matching, even if its total equals the opposite side. Otherwise precedence is missing/unexpected, amount mismatch, date mismatch, matched. When both amount and date differ, the primary status is amount mismatch; the evidence still shows both fields. Totals include every imported row and do not override reference-level exceptions.

Schema version 1 uses `runs` and `entries` with foreign keys. Unknown newer schema versions are refused. Reports read immutable stored runs and HTML-escape displayed values. No external scripts/fonts are loaded. The report is a snapshot, not a live database browser.

## Limits

No authentication, uploads, FX conversion, fuzzy matching, date tolerance, refunds/negative amounts, split/partial settlements, scheduling, multi-user service, financial advice or AWS deployment. SQLite lock wait is bounded; exhausted locks fail rather than silently dropping data. Files are bounded but imported in memory. A SHA-256 fingerprint is provenance, not a digital signature. Do not import private bank data or serve reports on a public interface. The optional standard-library HTTP server is for local preview only.

## Project scope

This is an AI-assisted portfolio project for local use with sample data.
