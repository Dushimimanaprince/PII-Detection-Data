import math
import re

import pandas as pd

import config
from profiler import age_on, age_today, classify_date, is_missing, load_raw, parse_date

DATE_OK = "valid ISO (YYYY-MM-DD)"
FAILURE_COLUMNS = ["line", "customer_id", "column", "value", "rule"]
CROSS_FIELD_RULE = f"created before customer turned {config.MIN_AGE_AT_CREATION}"


def check_customer_id(v):
    if not re.fullmatch(r"-?\d+", v):
        return ["not an integer"]
    return ["not positive"] if int(v) <= 0 else []


def check_name(v):
    fails = []
    if not config.NAME_MIN_LEN <= len(v) <= config.NAME_MAX_LEN:
        fails.append(f"length outside {config.NAME_MIN_LEN}-{config.NAME_MAX_LEN}")
    if not config.NAME_REGEX.match(v):
        fails.append("not alphabetic")
    return fails


def check_email(v):
    return [] if config.EMAIL_REGEX.match(v) else ["invalid email format"]


def check_phone(v):
    return [] if config.PHONE_STANDARD_REGEX.match(v) else ["not in XXX-XXX-XXXX format"]


def date_failure(v):
    kind = classify_date(v)
    if kind == DATE_OK:
        return None
    if kind == "ISO shape but impossible date":
        return "not a real calendar date"
    return "not in YYYY-MM-DD format"


def check_dob(v):
    problem = date_failure(v)
    if problem:
        return [problem]
    age = age_today(parse_date(v))
    if age < 0:
        return ["date of birth in the future"]
    if age > config.MAX_AGE:
        return [f"age over {config.MAX_AGE}"]
    return []


def check_created_date(v):
    problem = date_failure(v)
    if problem:
        return [problem]
    if parse_date(v) > config.TODAY:
        return ["created date in the future"]
    return []


def under_18_at_creation(dob, created):
    if check_dob(dob) or check_created_date(created):
        return False
    return age_on(parse_date(dob), parse_date(created)) < config.MIN_AGE_AT_CREATION


def check_address(v):
    if config.ADDRESS_MIN_LEN <= len(v) <= config.ADDRESS_MAX_LEN:
        return []
    return [f"length outside {config.ADDRESS_MIN_LEN}-{config.ADDRESS_MAX_LEN}"]


def check_income(v):
    try:
        amount = float(v)
    except ValueError:
        return ["not numeric"]
    if not math.isfinite(amount):
        return ["not numeric"]
    if amount < config.INCOME_MIN:
        return ["negative income"]
    if amount > config.INCOME_MAX:
        return [f"income above {config.INCOME_MAX:,}"]
    return []


def check_status(v):
    if v in config.VALID_STATUSES:
        return []
    return ["not one of active / inactive / suspended"]


CHECKS = {
    "customer_id": check_customer_id,
    "first_name": check_name,
    "last_name": check_name,
    "email": check_email,
    "phone": check_phone,
    "date_of_birth": check_dob,
    "address": check_address,
    "income": check_income,
    "account_status": check_status,
    "created_date": check_created_date,
}


def validate(df):
    records = []

    def add(idx, col, value, rule):
        records.append({
            "line": idx + 2,
            "customer_id": df.at[idx, "customer_id"],
            "column": col,
            "value": value,
            "rule": rule,
        })

    for col in config.EXPECTED_COLUMNS:
        missing = is_missing(df[col])
        for idx, raw in df[col].items():
            if missing[idx]:
                add(idx, col, raw, "missing value")
                continue
            if raw != raw.strip():
                add(idx, col, raw, "leading/trailing whitespace")
            for rule in CHECKS[col](raw.strip()):
                add(idx, col, raw, rule)

    ids = df["customer_id"].str.strip()
    duplicated = ~is_missing(df["customer_id"]) & ids.duplicated(keep=False)
    for idx in df.index[duplicated]:
        add(idx, "customer_id", df.at[idx, "customer_id"], "duplicate customer_id")

    for idx in df.index:
        dob = df.at[idx, "date_of_birth"].strip()
        created = df.at[idx, "created_date"].strip()
        if under_18_at_creation(dob, created):
            add(idx, "created_date", df.at[idx, "created_date"], CROSS_FIELD_RULE)

    failures = pd.DataFrame(records, columns=FAILURE_COLUMNS)
    return failures.sort_values("line", kind="stable").reset_index(drop=True)


def summary(df, failures):
    failing_rows = failures["line"].nunique()
    lines = [
        f"Rows validated: {len(df)}",
        f"Rows passing every rule: {len(df) - failing_rows}",
        f"Rows with at least one failure: {failing_rows}",
        f"Total rule failures: {len(failures)}",
        "",
        f"{'column':<16}{'failures':>9}",
    ]
    per_column = failures["column"].value_counts()
    for col in config.EXPECTED_COLUMNS:
        lines.append(f"{col:<16}{int(per_column.get(col, 0)):>9}")
    return lines


def details(failures):
    lines = []
    for col in config.EXPECTED_COLUMNS:
        sub = failures[failures["column"] == col]
        lines.append(f"{col}: {len(sub)} failures")
        for rule, group in sub.groupby("rule", sort=False):
            lines.append(f"  {rule} ({len(group)})")
            for row in group.itertuples():
                lines.append(f"    line {row.line} (customer_id {row.customer_id}): {row.value!r}")
        lines.append("")
    return lines


def build_report(df, failures):
    out = [
        "VALIDATION RESULTS",
        f"Source: {config.RAW_FILE.name}",
        "Line numbers refer to lines in the CSV file (header = line 1).",
        "A row can fail several rules; each failure is listed separately.",
        "",
        "1. SUMMARY",
        "==========",
    ]
    out += summary(df, failures)
    out += ["", "2. FAILURES BY COLUMN AND RULE", "=============================="]
    out += details(failures)
    return "\n".join(out) + "\n"


def main():
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    df = load_raw()
    failures = validate(df)
    report = build_report(df, failures)
    (config.OUTPUT_DIR / "validation_results.txt").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()