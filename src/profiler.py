import re
from datetime import datetime

import pandas as pd

import config

PLACEHOLDERS = {"", "n/a", "na", "null", "none"}


def load_raw():
    return pd.read_csv(config.RAW_FILE, dtype=str, keep_default_na=False)


def is_missing(series):
    return series.str.strip().str.lower().isin(PLACEHOLDERS)


def parse_date(value):
    for fmt in config.DATE_PARSE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def classify_date(value):
    v = value.strip()
    if config.DATE_ISO_REGEX.match(v):
        try:
            datetime.strptime(v, "%Y-%m-%d")
            return "valid ISO (YYYY-MM-DD)"
        except ValueError:
            return "ISO shape but impossible date"
    if parse_date(v):
        return "non-standard but parseable"
    return "unparseable"


def classify_phone(value):
    v = value.strip()
    if config.PHONE_STANDARD_REGEX.match(v):
        return "standard (XXX-XXX-XXXX)"
    digits = re.sub(r"\D", "", v)
    has_letters = re.search(r"[A-Za-z]", v)
    if not has_letters and (len(digits) == 10 or (len(digits) == 11 and digits[0] == "1")):
        return "non-standard but normalizable"
    return "unusable"


def age_on(born, on):
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def age_today(d):
    return age_on(d, config.TODAY)


def sample(df, mask, col, limit=15):
    lines = [f"    line {i + 2}: {df.at[i, col]!r}" for i in df.index[mask][:limit]]
    extra = int(mask.sum()) - limit
    if extra > 0:
        lines.append(f"    ... and {extra} more")
    return lines


def completeness(df):
    lines = [f"{'column':<16}{'missing':>8}{'%':>8}"]
    for col in config.EXPECTED_COLUMNS:
        n = int(is_missing(df[col]).sum())
        lines.append(f"{col:<16}{n:>8}{n / len(df) * 100:>7.1f}%")
    lines.append("Missing = blank or placeholder (N/A, null, none).")
    return lines


def data_types(df):
    lines = ["pandas default inference (read_csv without dtype=str):"]
    inferred = pd.read_csv(config.RAW_FILE).dtypes
    lines += [f"  {col:<16}{inferred[col]}" for col in config.EXPECTED_COLUMNS]
    lines.append("")
    lines.append("Values that convert to the expected type (non-missing only):")

    def conforms(col, test):
        vals = df.loc[~is_missing(df[col]), col]
        return int(vals.map(test).sum()), len(vals)

    def is_int(v):
        return v.strip().isdigit()

    def is_float(v):
        try:
            float(v)
            return True
        except ValueError:
            return False

    def is_iso(v):
        return classify_date(v).startswith("valid ISO")

    checks = [
        ("customer_id", "integer", is_int),
        ("income", "numeric", is_float),
        ("date_of_birth", "date", is_iso),
        ("created_date", "date", is_iso),
    ]
    for col, expected, test in checks:
        ok, total = conforms(col, test)
        lines.append(f"  {col:<16}expected {expected:<8}{ok}/{total} conform")
    lines.append("Date columns are plain strings (object), not datetime.")
    return lines


def format_issues(df):
    lines = ["Phone formats:"]
    phones = df["phone"].where(~is_missing(df["phone"]))
    kinds = phones.dropna().map(classify_phone)
    for kind, n in kinds.value_counts().items():
        lines.append(f"  {kind}: {n}")
    for kind in ("non-standard but normalizable", "unusable"):
        mask = df.index.isin(kinds[kinds == kind].index)
        lines.append(f"  {kind} rows:")
        lines += sample(df, mask, "phone")

    for col in ("date_of_birth", "created_date"):
        lines.append("")
        lines.append(f"{col} formats:")
        kinds = df.loc[~is_missing(df[col]), col].map(classify_date)
        for kind, n in kinds.value_counts().items():
            lines.append(f"  {kind}: {n}")
        for kind in kinds.unique():
            if kind.startswith("valid ISO"):
                continue
            mask = df.index.isin(kinds[kinds == kind].index)
            lines.append(f"  {kind} rows:")
            lines += sample(df, mask, col)
    return lines


def uniqueness(df):
    ids = df["customer_id"]
    dup_mask = ids.duplicated(keep=False)
    lines = [
        f"Total rows: {len(df)}",
        f"Unique customer_id values: {ids.nunique()}",
        f"Rows involved in duplicates: {int(dup_mask.sum())}",
    ]
    for cid, group in df[dup_mask].groupby("customer_id"):
        lines.append(f"  customer_id {cid}: lines {[i + 2 for i in group.index]}")
    non_positive = ~ids.str.strip().str.isdigit() | (ids.str.strip() == "0")
    lines.append(f"Non-positive or non-integer ids: {int(non_positive.sum())}")
    return lines


def invalid_values(df):
    lines = []

    dob = df["date_of_birth"].map(lambda v: parse_date(v) if v.strip() else None)
    ages = dob.map(lambda d: age_today(d) if d else None)
    over = ages.map(lambda a: a is not None and a > config.MAX_AGE)
    future = ages.map(lambda a: a is not None and a < 0)
    impossible = df["date_of_birth"].map(
        lambda v: classify_date(v) in ("ISO shape but impossible date", "unparseable")
    ) & ~is_missing(df["date_of_birth"])

    lines.append(f"date_of_birth impossible or unparseable: {int(impossible.sum())}")
    lines += sample(df, impossible, "date_of_birth")
    lines.append(f"date_of_birth giving age > {config.MAX_AGE}: {int(over.sum())}")
    lines += sample(df, over, "date_of_birth")
    lines.append(f"date_of_birth in the future: {int(future.sum())}")
    lines += sample(df, future, "date_of_birth")

    created = df["created_date"].map(lambda v: parse_date(v) if v.strip() else None)
    created_future = created.map(lambda d: d is not None and d > config.TODAY)
    created_bad = df["created_date"].map(
        lambda v: classify_date(v) in ("ISO shape but impossible date", "unparseable")
    ) & ~is_missing(df["created_date"])
    lines.append(f"created_date impossible or unparseable: {int(created_bad.sum())}")
    lines += sample(df, created_bad, "created_date")
    lines.append(f"created_date in the future: {int(created_future.sum())}")
    lines += sample(df, created_future, "created_date")

    income = pd.to_numeric(df["income"], errors="coerce")
    negative = income < config.INCOME_MIN
    too_high = income > config.INCOME_MAX
    lines.append(f"income negative: {int(negative.sum())}")
    lines += sample(df, negative.fillna(False), "income")
    lines.append(f"income above {config.INCOME_MAX:,}: {int(too_high.sum())}")
    lines += sample(df, too_high.fillna(False), "income")
    return lines


def categorical(df):
    status = df["account_status"]
    lines = ["account_status raw values:"]
    for value, n in status.value_counts().items():
        lines.append(f"  {value!r}: {n}")
    exact = status.isin(config.VALID_STATUSES)
    fixable = ~exact & status.str.strip().str.lower().isin(config.VALID_STATUSES)
    invalid = ~exact & ~fixable
    lines.append(f"Exactly valid: {int(exact.sum())}")
    lines.append(f"Valid after trim/lowercase: {int(fixable.sum())}")
    lines.append(f"Invalid (not fixable by formatting): {int(invalid.sum())}")
    lines += sample(df, invalid, "account_status")
    return lines


def other_checks(df):
    lines = []
    emails = df["email"]
    present = ~is_missing(emails)
    bad_email = present & ~emails.str.match(config.EMAIL_REGEX)
    lines.append(f"email invalid format: {int(bad_email.sum())}")
    lines += sample(df, bad_email, "email")

    for col in ("first_name", "last_name"):
        vals = df[col]
        present = ~is_missing(vals)
        stripped = vals.str.strip()
        bad_chars = present & ~stripped.str.match(config.NAME_REGEX)
        bad_len = present & ~stripped.str.len().between(config.NAME_MIN_LEN, config.NAME_MAX_LEN)
        padded = present & (vals != stripped)
        casing = present & (stripped != stripped.str.title()) & ~bad_chars
        lines.append(f"{col} non-alphabetic: {int(bad_chars.sum())}")
        lines += sample(df, bad_chars, col)
        lines.append(f"{col} length outside {config.NAME_MIN_LEN}-{config.NAME_MAX_LEN}: {int(bad_len.sum())}")
        lines += sample(df, bad_len, col)
        lines.append(f"{col} with extra spaces: {int(padded.sum())}")
        lines.append(f"{col} not in Title Case: {int(casing.sum())}")

    addr = df["address"]
    present = ~is_missing(addr)
    placeholder = addr.str.strip().str.lower().isin(PLACEHOLDERS - {""})
    bad_len = present & ~addr.str.len().between(config.ADDRESS_MIN_LEN, config.ADDRESS_MAX_LEN)
    lines.append(f"address placeholder values (N/A...): {int(placeholder.sum())}")
    lines.append(f"address length outside {config.ADDRESS_MIN_LEN}-{config.ADDRESS_MAX_LEN}: {int(bad_len.sum())}")
    lines += sample(df, bad_len, "address")
    return lines


def build_report(df):
    out = [
        "DATA QUALITY REPORT",
        f"Source: {config.RAW_FILE.name}",
        f"Rows: {len(df)}   Columns: {len(df.columns)}",
        f"Reference date: {config.TODAY}",
        "Line numbers refer to lines in the CSV file (header = line 1).",
    ]
    missing_cols = [c for c in config.EXPECTED_COLUMNS if c not in df.columns]
    out.append(f"Missing expected columns: {missing_cols or 'none'}")

    sections = [
        ("1. COMPLETENESS", completeness),
        ("2. DATA TYPES", data_types),
        ("3. FORMAT ISSUES", format_issues),
        ("4. UNIQUENESS", uniqueness),
        ("5. INVALID VALUES", invalid_values),
        ("6. CATEGORICAL VALIDITY", categorical),
        ("7. OTHER FIELD CHECKS", other_checks),
    ]
    for title, func in sections:
        out += ["", title, "=" * len(title)]
        out += func(df)
    return "\n".join(out) + "\n"


def main():
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    report = build_report(load_raw())
    path = config.OUTPUT_DIR / "data_quality_report.txt"
    path.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()