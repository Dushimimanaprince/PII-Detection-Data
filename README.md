# PII Detection & Data Quality Validation Pipeline

A Python pipeline that profiles a messy customer file, detects PII, validates data quality, cleans the data, masks the PII and reports on every step.

## Setup and run

```bash
pip install -r requirements.txt
python src/pipeline.py                 # runs on data/customers_raw.csv
python src/pipeline.py other_file.csv  # runs on another file with the same schema
```

The pipeline runs `load -> clean -> validate -> detect PII -> mask -> save -> report`. It exits with code 0 on success and 1 if any step fails.

Each earlier step also runs on its own and writes its own report:

```bash
python src/profiler.py       # output/data_quality_report.txt
python src/pii_detector.py   # output/pii_detection_report.txt
python src/validator.py      # output/validation_results.txt
python src/cleaner.py        # output/cleaning_log.txt, output/customers_cleaned.csv
python src/masker.py         # output/masked_sample.txt, output/customers_masked.csv
```

## Project layout

```
data/customers_raw.csv       input
src/config.py                paths, validation rules, regex patterns
src/profiler.py              Part 1: data quality profiling
src/pii_detector.py          Part 2: PII inventory, regex scan, risk
src/validator.py             Part 3: one check function per column
src/cleaner.py               Part 4: normalize, blank, flag
src/masker.py                Part 5: PII masking
src/pipeline.py              Part 6: end-to-end orchestration
output/                      reports, cleaned and masked CSV files, run log
reflection.md                Part 7: reflection and governance
```

## Key decisions

- **Blank, never guess.** A value that cannot be fixed by formatting is emptied and recorded in the row's `dq_flags` column. No rows are deleted.
- **Duplicate `customer_id`:** the first occurrence is kept, later ones are blanked and flagged.
- **Ambiguous dates:** dash-separated dates are read day-first (`04-05-1990` is 4 May), slash-separated dates month-first (`04/05/1990` is 5 April).
- **Masking safety gate:** the masked file is only written if no full email or phone number is left in it.
- **Logs hold counts only,** never PII values.

## Data handling

The sample data is synthetic, so the raw file and `customers_cleaned.csv` are committed because the lab lists them as deliverables. With real customer data, add `data/` and `output/customers_cleaned.csv` to `.gitignore` and share only `customers_masked.csv`.

## Known limitations

- "Today" in the age and future-date checks is the run date, so results can differ between days.
- There are no automated tests.
- The pipeline writes its own execution report and the cleaned and masked files, but does not regenerate the other reports.
- The pipeline does not fail a run when many rows are flagged.