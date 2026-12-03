# Reflection: PII Detection & Data Quality Pipeline

## 1. Top 5 data quality issues

| # | Issue | Evidence in `customers_raw.csv` | Fix | Impact if left unfixed |
|---|-------|----------------------------------|-----|------------------------|
| 1 | Missing values | 21 empty cells (names, emails, phones, addresses, incomes) | Kept empty and flagged in `dq_flags` | Customers cannot be contacted or segmented; missing income skews any financial analysis |
| 2 | Invalid dates | 12 bad birth dates (4 impossible like `2024-02-30`, 4 ages over 150, 4 in the future) and 4 unreadable `created_date` values | 4 mixed-format dates converted to `YYYY-MM-DD`; the rest blanked, never guessed | Wrong ages break eligibility and risk checks |
| 3 | Out-of-range income | 4 negative and 4 above $10M (up to 48.6M) | Blanked and flagged | A few extreme values distort averages and any credit decision built on them |
| 4 | Duplicate `customer_id` | 4 IDs used twice (8 rows), each time by two different people | First kept, later ones moved to a quarantine file for manual review | Joins attach one person's data to another, which is also a privacy problem |
| 5 | Inconsistent formats | 4 phone styles, mixed-case and padded names and statuses | Normalized to `XXX-XXX-XXXX`, Title Case, lowercase | `active`, `ACTIVE` and ` active ` count as three groups in any report |

Rows passing every rule went from 124 of 220 to 142 of 216 (4 duplicate-ID rows were moved to quarantine). Of the 75 remaining failures, 68 are "missing value": 47 cells we blanked because they could not be fixed and 21 that were already empty. The other 7 are customers whose account was created before they turned 18, which we flag and keep because either date could be the wrong one. So the improvement means "no invalid values left", not "the data was repaired". Each gap is recorded in `dq_flags`.

## 2. Risk assessment

The data is financial-customer data, so a leak of the raw file would be high risk.
- **Highly sensitive:** email, phone, date of birth, address (they enable phishing, SIM-swap and identity theft) and income (financial status).
- **Medium:** names, which identify a person mainly when combined with other fields.
- **Low:** `customer_id`, `account_status` and `created_date`, which matter only once linked to a person.

The combinations are the real danger. In the raw data 211 of 220 records (95.9%) held name, date of birth and address together, which is enough to impersonate someone. Even without names, all 212 records with a date of birth and ZIP code were unique on that pair, so removing names alone would not anonymize anyone.

## 3. Masking trade-offs

Masking trades usefulness for privacy at every field:
- Keeping the **year of birth**, the **email domain**, the **last 4 phone digits** and the **first initial** lets analysts study age groups, email providers and support lookups. Each kept fragment is also a small leak.
- **Addresses** are fully replaced because partial addresses are too identifying.
- **Income** and `customer_id` are unchanged, because the brief did not mask them. The result is *de-identified*, not *anonymous*, and the pipeline now measures this on the masked file: every income value is unique (100%), birth year plus signup date singles out 100% of records, and birth year plus initials plus email domain singles out 98.9%.

A stricter version would turn birth dates into age bands, bucket income, and replace `customer_id` with a random token. The right level depends on who receives the file.

## 4. Validation strategy

A custom pandas validator with one small check function per column made every rule easy to read and to reuse: the cleaner calls the same checks, so each rule exists once.

**What worked:** row and column level failure reports; strict rules that make cleaning measurable (failures fell from 108 to 75); a duplicate check that caught ID collisions; pytest tests that pin every rule, with the one known gap (`MacDonald` is not corrected, because `Mac` is also the start of real names such as Mack) recorded as an expected failure.

**What it misses:** the rules check *format*, not *truth*. A well-formed but wrong phone number passes. Cross-field checks are thin: one rule (created before turning 18) exists, but corrupted last names (`Smith$`, `123456`) are still not compared with the surname visible in the email. The future-`created_date` and email rules were added after review, beyond the brief, and depend on the run date unless `--as-of` fixes it. A library such as Great Expectations would add reporting and history for larger data.

## 5. Production operations

- **Scheduling:** run the pipeline on a schedule (cron or Airflow) or when a new file arrives, since it accepts any input path.
- **Failure handling:** a failed step stops the run, skips the rest, still writes the report and returns exit code 1, so a scheduler can alert someone. Exit code 3 means the quality gate tripped, and 2 means bad arguments, so an alert can tell a data problem from a typo. Transient problems such as network or disk errors could be retried; data errors should not be.
- **Safety gate:** the masked file is only written after the leak check passes.
- **Quality gate:** `--max-flagged-pct` (default 50) fails the run when too many rows are flagged or quarantined (here 78 of 220, 35.5%). The 50% default is a judgment, not a standard: a team should set it from how much bad data downstream users can tolerate.
- **Repeatability:** `--as-of` fixes the reference date, and one run regenerates every report.
- **Still needed:** log rotation (the log is overwritten each run), tracking quality metrics over time, and access controls on the cleaned, quarantine and report files, which contain PII values.

## 6. Lessons learned

1. **Profile before cleaning.** The profiler's categories (fixable, unfixable, missing) directly decided the cleaner's design.
2. **Define each rule once.** Reusing the validator inside the cleaner removed duplicate logic.
3. **Never guess.** Blanking and flagging an unusable value is safer than inventing one. The email suffixes could have recovered the true IDs, but a guess in financial data is a risk.
4. **Removing names is not anonymizing.** Combinations of ordinary fields identify people.
5. **Test the failure paths.** Designing the cleaner exposed a validator bug with blank IDs. Automated tests for a missing file, a wrong schema, a forced masking leak and the quality gate prove the pipeline fails safely and never writes a masked file after a failure.
6. **Quarantine beats blanking for keys.** A duplicate ID cannot be repaired by guessing, and blanking it hid the row from review. Moving the row out unchanged keeps it available for a human decision.
7. **Governance is documented decisions.** Every choice here (blank over delete, keep the year of birth) is a trade-off that the logs and reports let someone else audit.