# PII Detection & Data Quality Validation Pipeline

A Python pipeline that profiles a messy customer file, detects PII, validates data quality, cleans the data, masks the PII and reports on every step.

## Setup and run

```bash
pip install -r requirements-dev.txt
python src/pipeline.py                                  # runs on data/customers_raw.csv
python src/pipeline.py other_file.csv                   # another file with the same schema
python src/pipeline.py --as-of 2026-12-03               # fixed reference date: repeatable results
python src/pipeline.py --max-flagged-pct 30             # stricter quality gate (default 50)
python -m pytest -q                                     # tests
```

One run regenerates every report and data file in `output/`. The steps are `load -> profile -> clean -> validate -> quality gate -> detect PII -> mask -> save`.

| Exit code | Meaning |
|---|---|
| 0 | success |
| 1 | a step failed (later steps are SKIPPED, the report is still written) |
| 2 | bad command-line arguments |
| 3 | quality gate: more than `--max-flagged-pct` of rows are flagged or quarantined |

`notebooks/walkthrough.ipynb` runs the same stages one at a time and shows a table after each. It only calls functions from `src/`; open it in VS Code or Jupyter with the project's Python environment.

Each stage also runs on its own and writes its own report:

```bash
python src/profiler.py       # output/data_quality_report.txt
python src/pii_detector.py   # output/pii_detection_report.txt
python src/validator.py      # output/validation_results.txt
python src/cleaner.py        # output/cleaning_log.txt, customers_cleaned.csv, customers_quarantine.csv
python src/masker.py         # output/masked_sample.txt, output/customers_masked.csv
```

## Project layout

```
data/customers_raw.csv       input
src/config.py                paths, validation rules, regex patterns
src/profiler.py              Part 1: data quality profiling
src/pii_detector.py          Part 2: PII inventory, regex scan, risk
src/validator.py             Part 3: one check function per column
src/cleaner.py               Part 4: normalize, blank, flag, quarantine
src/masker.py                Part 5: PII masking
src/pipeline.py              Part 6: end-to-end orchestration
notebooks/walkthrough.ipynb  step-by-step walkthrough of every stage
tests/                       pytest: checks, cleaner, masker, pipeline, reports
output/                      reports, cleaned, quarantine and masked CSV files, run log
reflection.md                Part 7: reflection and governance
```

## Key decisions

- **Blank, never guess.** A value that cannot be fixed by formatting is emptied and recorded in the row's `dq_flags` column. No rows are deleted: each is either in the cleaned file or the quarantine file.
- **Duplicate `customer_id`:** the first occurrence is kept; later ones are quarantined, meaning moved unchanged to `output/customers_quarantine.csv` for manual review, not blanked.
- **Ambiguous dates:** dash-separated dates are read day-first (`04-05-1990` is 4 May), slash-separated dates month-first (`04/05/1990` is 5 April).
- **Masking safety gate:** the masked file is only written if no unmasked email, phone, name, address or date of birth is left in it.
- **Masked is not anonymous.** Income and `customer_id` are left unchanged, so most records are still unique. The re-identification section of the reports shows by how much.
- **Quality gate:** the run fails (exit 3) if too many rows are flagged or quarantined, and no masked file is written.
- **Logs hold counts only,** never PII values.

## Data handling

The sample data is synthetic, so the raw file and `customers_cleaned.csv` are committed because the lab lists them as deliverables. With real customer data, add `data/` and `output/customers_cleaned.csv` to `.gitignore` and share only `customers_masked.csv`. The notebook saves its output tables, so with real data clear its outputs before committing.

## Known limitations

- Without `--as-of`, "today" in the age and future-date checks is the run date, so results can differ between days.
- A run stopped by the quality gate or a failed step leaves files from earlier runs in `output/`; the execution report lists only what that run wrote.
- Reports with PII values (cleaning log, validation results, masked sample, cleaned and quarantine files) are internal only.