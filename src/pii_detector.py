import pandas as pd

import config
from profiler import classify_phone, is_missing, load_raw

PII_INVENTORY = [
    ("customer_id", "Internal identifier", "Low", "Meaningless alone, but links a person's records across systems"),
    ("first_name", "Direct identifier", "Medium", "Identifies a person, especially together with last_name"),
    ("last_name", "Direct identifier", "Medium", "Identifies a person, especially together with first_name"),
    ("email", "Direct identifier / contact", "High", "Unique to one person; enables phishing and account takeover"),
    ("phone", "Direct identifier / contact", "High", "Enables smishing, SIM-swap and social engineering"),
    ("date_of_birth", "Quasi-identifier", "High", "Used as a security answer; permanent and cannot be changed"),
    ("address", "Quasi-identifier / contact", "High", "Physical location; with name and DOB enables identity theft"),
    ("income", "Sensitive financial", "High", "Financial status; sensitive once linked to a named person"),
    ("account_status", "Business attribute", "Low", "Reveals account standing only when linked to a person"),
    ("created_date", "Business attribute", "Low", "Reveals customer tenure only when linked to a person"),
]

SCAN_COLUMNS = ["first_name", "last_name", "email", "phone", "address", "account_status"]


def inventory(df):
    lines = [f"{'column':<16}{'category':<30}{'risk':<8}reason"]
    for col, category, risk, reason in PII_INVENTORY:
        lines.append(f"{col:<16}{category:<30}{risk:<8}{reason}")
    return lines


def regex_scan(df):
    lines = [f"{'column':<16}{'emails found':>14}{'phones found':>14}"]
    for col in SCAN_COLUMNS:
        emails = int(df[col].str.contains(config.EMAIL_FIND_REGEX).sum())
        phones = int(df[col].str.contains(config.PHONE_LOOSE_REGEX).sum())
        lines.append(f"{col:<16}{emails:>14}{phones:>14}")

    email_present = ~is_missing(df["email"])
    email_hit = df["email"].str.contains(config.EMAIL_FIND_REGEX)
    missed = email_present & ~email_hit
    lines.append("")
    lines.append(f"Email column: {int(email_present.sum())} values present, {int(email_hit.sum())} matched, {int(missed.sum())} not matched:")
    lines += [f"    line {i + 2}: {df.at[i, 'email']!r}" for i in df.index[missed]]

    partial = email_present & email_hit & ~df["email"].str.match(config.EMAIL_REGEX)
    lines.append("")
    lines.append(f"Matched only partly by the find pattern (strict validation rejects them): {int(partial.sum())}")
    lines.append("  The unanchored pattern finds a valid email inside the value, so detection counts it.")
    lines += [f"    line {i + 2}: {df.at[i, 'email']!r}" for i in df.index[partial]]

    phone_present = ~is_missing(df["phone"])
    phone_hit = df["phone"].str.contains(config.PHONE_LOOSE_REGEX)
    unusable = df["phone"].map(classify_phone) == "unusable"
    false_hit = phone_present & phone_hit & unusable
    lines.append("")
    lines.append(f"Phone column: {int(phone_present.sum())} values present, {int(phone_hit.sum())} matched.")
    lines.append(f"Matched by the loose pattern but not a real phone: {int(false_hit.sum())}")
    lines += [f"    line {i + 2}: {df.at[i, 'phone']!r}" for i in df.index[false_hit]]
    return lines


def populated_matrix(df):
    return pd.DataFrame({c: ~is_missing(df[c]) for c in config.PII_COLUMNS})


def exposure(df):
    populated = populated_matrix(df)
    lines = [f"{'column':<16}{'records':>9}{'%':>8}"]
    for col in config.PII_COLUMNS:
        n = int(populated[col].sum())
        lines.append(f"{col:<16}{n:>9}{n / len(df) * 100:>7.1f}%")

    per_record = populated.sum(axis=1)
    lines.append("")
    lines.append("PII fields populated per record (out of 6):")
    for k, n in per_record.value_counts().sort_index(ascending=False).items():
        lines.append(f"  {k} fields: {n} records")
    return lines


def reidentification(df):
    zip_code = df["address"].str.extract(r"\b(\d{5})\s*$")[0]
    dob_ok = ~is_missing(df["date_of_birth"])
    usable = zip_code.notna() & dob_ok
    combo = (df["date_of_birth"].str.strip() + "|" + zip_code)[usable]
    counts = combo.value_counts()
    unique = int((counts == 1).sum())

    lines = [
        f"Records with both date_of_birth and ZIP code: {int(usable.sum())}",
        f"Distinct (date_of_birth, ZIP) combinations: {len(counts)}",
        f"Combinations belonging to exactly one record: {unique} ({unique / max(int(usable.sum()), 1) * 100:.1f}%)",
        "A combination shared by only one record singles that person out even with names removed.",
    ]

    both = ~is_missing(df["first_name"]) & ~is_missing(df["last_name"])
    full = (df["first_name"].str.strip().str.title() + " " + df["last_name"].str.strip().str.title())[both]
    repeated = full[full.duplicated(keep=False)]
    lines.append("")
    lines.append(f"Full names shared by more than one record: {repeated.nunique()}")
    for name, n in repeated.value_counts().items():
        lines.append(f"  {name}: {n} records")
    return lines


def breach_impact(df):
    populated = populated_matrix(df)
    total = len(df)
    id_kit = populated[["first_name", "last_name", "date_of_birth", "address"]].all(axis=1)
    contact = populated[["email", "phone"]].all(axis=1)
    income_linked = ~is_missing(df["income"]) & populated[["first_name", "last_name"]].all(axis=1)
    everything = populated.all(axis=1)

    def pct(n):
        return f"{int(n)} ({n / total * 100:.1f}%)"

    lines = [
        f"Records in file: {total}",
        f"Name + date of birth + address (identity-theft kit): {pct(id_kit.sum())}",
        f"Email + phone (phishing / social engineering): {pct(contact.sum())}",
        f"Income linked to a named person: {pct(income_linked.sum())}",
        f"All 6 PII fields present: {pct(everything.sum())}",
    ]
    level = "HIGH" if id_kit.sum() / total > 0.5 else "MEDIUM"
    lines.append("")
    lines.append(f"Overall breach risk if this file leaked unmasked: {level}")
    lines.append("Reason: most records carry enough combined fields to impersonate the person,")
    lines.append("and the data is financial-customer data, so impact includes fraud, regulatory")
    lines.append("exposure under personal data protection laws, and loss of customer trust.")
    return lines


def build_report(df):
    out = [
        "PII DETECTION REPORT",
        f"Source: {config.RAW_FILE.name}",
        f"Records: {len(df)}",
        "Line numbers refer to lines in the CSV file (header = line 1).",
    ]
    sections = [
        ("1. PII INVENTORY", inventory),
        ("2. REGEX DETECTION", regex_scan),
        ("3. EXPOSURE PER COLUMN", exposure),
        ("4. RE-IDENTIFICATION RISK", reidentification),
        ("5. BREACH IMPACT", breach_impact),
    ]
    for title, func in sections:
        out += ["", title, "=" * len(title)]
        out += func(df)
    return "\n".join(out) + "\n"


def main():
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    report = build_report(load_raw())
    (config.OUTPUT_DIR / "pii_detection_report.txt").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()