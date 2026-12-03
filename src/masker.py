import pandas as pd

import config

CLEANED_FILE = config.OUTPUT_DIR / "customers_cleaned.csv"
MASKED_FILE = config.OUTPUT_DIR / "customers_masked.csv"

RULES = [
    ("first_name", "John -> J***"),
    ("last_name", "Doe -> D***"),
    ("email", "john.doe@gmail.com -> j***@gmail.com"),
    ("phone", "555-123-4567 -> ***-***-4567"),
    ("address", "any address -> [MASKED ADDRESS]"),
    ("date_of_birth", "1985-03-15 -> 1985-**-**"),
]


def mask_name(v):
    return v[0] + "***" if v else v


def mask_email(v):
    if not v:
        return v
    if "@" not in v:
        return "***"
    local, _, domain = v.partition("@")
    return f"{local[0]}***@{domain}"


def mask_phone(v):
    return "***-***-" + v[-4:] if v else v


def mask_address(v):
    return "[MASKED ADDRESS]" if v else v


def mask_dob(v):
    return v[:4] + "-**-**" if v else v


MASKERS = {
    "first_name": mask_name,
    "last_name": mask_name,
    "email": mask_email,
    "phone": mask_phone,
    "address": mask_address,
    "date_of_birth": mask_dob,
}


def load_cleaned():
    return pd.read_csv(CLEANED_FILE, dtype=str, keep_default_na=False)


def mask(df):
    masked = df.copy()
    for col, func in MASKERS.items():
        masked[col] = df[col].map(func)
    return masked


def sample_rows(original):
    picks = list(original.index[:5])
    for col in config.PII_COLUMNS:
        blanks = original.index[original[col] == ""]
        if len(blanks) and blanks[0] not in picks:
            picks.append(blanks[0])
    return picks


def rules_section():
    return [f"{col:<16}{rule}" for col, rule in RULES] + [
        "",
        "Left unchanged: customer_id, income, account_status, created_date, dq_flags",
        "Empty cells stay empty: masking never invents a value.",
    ]


def comparison_section(original, masked):
    lines = []
    for idx in sample_rows(original):
        cid = original.at[idx, "customer_id"] or "blank"
        lines.append(f"line {idx + 2} (customer_id {cid})")
        for col in config.PII_COLUMNS:
            before = original.at[idx, col] or "(empty)"
            after = masked.at[idx, col] or "(empty)"
            lines.append(f"  {col:<15}{before:<48}-> {after}")
        lines.append("")
    return lines


def counts_section(original, masked):
    lines = [f"{'column':<16}{'masked cells':>13}{'empty (left empty)':>20}"]
    for col in config.PII_COLUMNS:
        filled = int((original[col] != "").sum())
        lines.append(f"{col:<16}{filled:>13}{len(original) - filled:>20}")
    return lines


def leak_check_section(masked):
    emails = sum(int(masked[c].str.contains(config.EMAIL_FIND_REGEX).sum()) for c in config.PII_COLUMNS)
    phones = sum(int(masked[c].str.contains(config.PHONE_LOOSE_REGEX).sum()) for c in config.PII_COLUMNS)
    return [
        "The Part 2 detection patterns were run over every PII column of the masked data.",
        f"Full email addresses found: {emails}",
        f"Full phone numbers found: {phones}",
    ]


def build_report(original, masked):
    out = ["MASKED SAMPLE", f"Source: {CLEANED_FILE.name}", f"Output: {MASKED_FILE.name}"]
    sections = [
        ("1. MASKING RULES", rules_section()),
        ("2. BEFORE / AFTER", comparison_section(original, masked)),
        ("3. CELLS MASKED", counts_section(original, masked)),
        ("4. LEAK CHECK", leak_check_section(masked)),
    ]
    for title, lines in sections:
        out += ["", title, "=" * len(title)]
        out += lines
    return "\n".join(out) + "\n"


def main():
    original = load_cleaned()
    masked = mask(original)
    masked.to_csv(MASKED_FILE, index=False)
    report = build_report(original, masked)
    (config.OUTPUT_DIR / "masked_sample.txt").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()