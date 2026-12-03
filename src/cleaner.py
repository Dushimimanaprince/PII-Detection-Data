import re

import pandas as pd

import config
from profiler import PLACEHOLDERS, load_raw, parse_date
from validator import CHECKS, CROSS_FIELD_RULE, under_18_at_creation, validate

ACTIONS = [
    ("normalized", "NORMALIZED (fixed automatically)"),
    ("blanked", "BLANKED (could not be fixed: value removed and flagged)"),
    ("missing", "MISSING (already empty: flagged)"),
    ("flagged", "FLAGGED (kept as is: two fields contradict each other, so we cannot tell which is wrong)"),
    ("quarantined", "QUARANTINED (duplicate customer_id: row moved out of the cleaned file)"),
]
QUARANTINE_REASON = "duplicate customer_id (first occurrence kept)"
QUARANTINE_FILE = config.OUTPUT_DIR / "customers_quarantine.csv"


def squash(v):
    return " ".join(v.split())


def normalize_name(v):
    name = squash(v).title()
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), name)


def normalize_phone(v):
    if re.search(r"[A-Za-z]", v):
        return v
    digits = re.sub(r"\D", "", v)
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return v


def normalize_date(v):
    parsed = parse_date(v)
    return parsed.isoformat() if parsed else v


NORMALIZERS = {
    "first_name": normalize_name,
    "last_name": normalize_name,
    "phone": normalize_phone,
    "date_of_birth": normalize_date,
    "created_date": normalize_date,
    "account_status": lambda v: v.strip().lower(),
    "address": squash,
}


def clean_cell(col, raw):
    if raw.strip().lower() in PLACEHOLDERS:
        return "", "missing", "missing value"
    value = NORMALIZERS.get(col, str.strip)(raw)
    problems = CHECKS[col](value)
    if problems:
        return "", "blanked", "; ".join(problems)
    if value != raw:
        return value, "normalized", "formatting normalized"
    return value, None, None


def clean(df):
    cleaned = df.copy()
    changes = []
    flags = {idx: [] for idx in df.index}

    def record(idx, col, before, after, action, reason):
        changes.append({
            "line": idx + 2,
            "customer_id": df.at[idx, "customer_id"],
            "column": col,
            "before": before,
            "after": after,
            "action": action,
            "reason": reason,
        })
        if action in ("blanked", "missing", "flagged"):
            flags[idx].append(f"{col}: {reason}")

    for col in config.EXPECTED_COLUMNS:
        for idx, raw in df[col].items():
            value, action, reason = clean_cell(col, raw)
            cleaned.at[idx, col] = value
            if action:
                record(idx, col, raw, value, action, reason)

    for idx in df.index:
        created = cleaned.at[idx, "created_date"]
        if under_18_at_creation(cleaned.at[idx, "date_of_birth"], created):
            record(idx, "created_date", created, created, "flagged", CROSS_FIELD_RULE)

    ids = cleaned["customer_id"]
    duplicate = (ids != "") & ids.duplicated(keep="first")
    moved = set(df.index[duplicate])
    changes = [c for c in changes if c["line"] - 2 not in moved]
    for idx in sorted(moved):
        record(idx, "customer_id", ids[idx], "", "quarantined", QUARANTINE_REASON)

    quarantine = df.loc[sorted(moved)].copy()
    quarantine.insert(0, "source_line", [idx + 2 for idx in quarantine.index])
    quarantine["quarantine_reason"] = QUARANTINE_REASON
    cleaned = cleaned.drop(index=sorted(moved))

    cleaned["dq_flags"] = pd.Series({idx: "; ".join(flags[idx]) for idx in cleaned.index})
    changes = pd.DataFrame(
        changes, columns=["line", "customer_id", "column", "before", "after", "action", "reason"]
    )
    return cleaned, changes, quarantine.reset_index(drop=True)


def strategy():
    return [
        "Fixable formatting problems are corrected automatically:",
        "  - whitespace trimmed in every column",
        "  - names converted to Title Case (Mc prefix handled: Mcdonald -> McDonald;",
        "    Mac prefix is left alone because Mack, Mace and Macy are real names)",
        "  - phones converted to XXX-XXX-XXXX (leading country code 1 removed)",
        "  - dates converted to YYYY-MM-DD from the formats listed in config.py",
        "    ambiguous dates: dash-separated values are read day-first (04-05-1990 = 4 May),",
        "    slash-separated values month-first (04/05/1990 = 5 April)",
        "  - account_status trimmed and lowercased",
        "A value that still fails validation after formatting is BLANKED, never guessed.",
        "Already-empty values and N/A placeholders stay empty (MISSING).",
        f"Cross-field check: a created_date before the customer's {config.MIN_AGE_AT_CREATION}th birthday is FLAGGED and kept as is,",
        "because the date of birth or the creation date could be the wrong one.",
        "Duplicate customer_id: the first occurrence stays in the cleaned file; later ones are",
        "QUARANTINED, meaning moved unchanged to customers_quarantine.csv for manual review.",
        "Every blanked or missing cell is recorded in the row's dq_flags column.",
        "Rows are never deleted: each one is either in the cleaned file or in the quarantine file.",
    ]


def summary(df, cleaned, changes, quarantine):
    flagged = int((cleaned["dq_flags"] != "").sum())
    lines = [
        f"Rows in: {len(df)}",
        f"Rows out: {len(cleaned)} cleaned + {len(quarantine)} quarantined (no rows deleted)",
        f"Rows with at least one dq_flags entry: {flagged}",
        "",
        f"{'column':<16}" + "".join(f"{a:>13}" for a, _ in ACTIONS),
    ]
    counts = changes.groupby(["column", "action"]).size()
    totals = [0] * len(ACTIONS)
    for col in config.EXPECTED_COLUMNS:
        row = [int(counts.get((col, a), 0)) for a, _ in ACTIONS]
        totals = [t + n for t, n in zip(totals, row)]
        lines.append(f"{col:<16}" + "".join(f"{n:>13}" for n in row))
    lines.append(f"{'total':<16}" + "".join(f"{n:>13}" for n in totals))
    return lines


def details(changes):
    lines = []
    for action, title in ACTIONS:
        subset = changes[changes["action"] == action]
        lines += ["", f"{title}: {len(subset)}"]
        for col in config.EXPECTED_COLUMNS:
            part = subset[subset["column"] == col]
            if part.empty:
                continue
            lines.append(f"  {col} ({len(part)})")
            for row in part.itertuples():
                text = f"    line {row.line} (customer_id {row.customer_id}): {row.before!r} -> {row.after!r}"
                if action != "normalized":
                    text += f"   [{row.reason}]"
                lines.append(text)
    return lines


def post_validation(df, cleaned):
    before = validate(df)
    after = validate(cleaned)
    lines = [
        f"{'':<10}{'rows failing':>14}{'total failures':>16}",
        f"{'before':<10}{before['line'].nunique():>14}{len(before):>16}",
        f"{'after':<10}{after['line'].nunique():>14}{len(after):>16}",
        "",
        "Remaining failures by column and rule:",
    ]
    for (col, rule), n in after.groupby(["column", "rule"]).size().items():
        lines.append(f"  {col}: {rule} ({n})")
    other = int((after["rule"] != "missing value").sum())
    cross = int((after["rule"] == CROSS_FIELD_RULE).sum())
    lines.append("")
    lines.append(f"Remaining failures that are not 'missing value': {other} ({cross} cross-field flags kept as is)")
    lines.append("Every remaining failure is recorded in the row's dq_flags column.")
    return lines


def build_report(df, cleaned, changes, quarantine):
    out = [
        "CLEANING LOG",
        f"Source: {config.RAW_FILE.name}",
        "Line numbers refer to lines in the raw CSV file (header = line 1).",
    ]
    sections = [
        ("1. STRATEGY", lambda: strategy()),
        ("2. SUMMARY", lambda: summary(df, cleaned, changes, quarantine)),
        ("3. POST-VALIDATION", lambda: post_validation(df, cleaned)),
        ("4. EVERY CHANGE", lambda: details(changes)),
    ]
    for title, func in sections:
        out += ["", title, "=" * len(title)]
        out += func()
    return "\n".join(out) + "\n"


def main():
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    df = load_raw()
    cleaned, changes, quarantine = clean(df)
    cleaned.to_csv(config.OUTPUT_DIR / "customers_cleaned.csv", index=False)
    quarantine.to_csv(QUARANTINE_FILE, index=False)
    report = build_report(df, cleaned, changes, quarantine)
    (config.OUTPUT_DIR / "cleaning_log.txt").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()