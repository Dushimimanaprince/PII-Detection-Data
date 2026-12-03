"""End-to-end PII detection and data quality pipeline.

Usage (from the project root):
    python src/pipeline.py [path/to/customers.csv]

If no path is given, data/customers_raw.csv is used.

Steps, in order:
    load -> clean -> validate -> detect PII -> mask -> save -> report

Outputs, written to output/:
    customers_cleaned.csv           cleaned data (unmasked, internal use only)
    customers_masked.csv            masked data, safe to share
    pipeline_execution_report.txt   what ran, what changed, what failed
    pipeline.log                    timestamped log (counts only, never PII values)

Failure behaviour:
    A step that raises an error is logged with its traceback, the remaining steps
    are marked SKIPPED, the report is still written, and the exit code is 1.
    The masked file is only written if masking passed the leak check, so unmasked
    PII can never end up in customers_masked.csv.
"""

import logging
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

import config
from cleaner import clean
from masker import MASKED_FILE, counts_section, mask
from pii_detector import breach_impact
from validator import CROSS_FIELD_RULE, validate

CLEANED_FILE = config.OUTPUT_DIR / "customers_cleaned.csv"
REPORT_FILE = config.OUTPUT_DIR / "pipeline_execution_report.txt"
LOG_FILE = config.OUTPUT_DIR / "pipeline.log"

log = logging.getLogger("pipeline")


class PipelineError(Exception):
    """Raised when a step cannot continue for a known, explainable reason."""


def setup_logging():
    """Log to the console and to output/pipeline.log with timestamps."""
    if log.handlers:
        return
    log.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s")
    for handler in (
        logging.FileHandler(LOG_FILE, mode="w", encoding="utf-8"),
        logging.StreamHandler(),
    ):
        handler.setFormatter(formatter)
        log.addHandler(handler)


def count_leaks(masked):
    """Count full emails and phone numbers still visible in the masked PII columns."""
    emails = sum(int(masked[c].str.contains(config.EMAIL_FIND_REGEX).sum()) for c in config.PII_COLUMNS)
    phones = sum(int(masked[c].str.contains(config.PHONE_LOOSE_REGEX).sum()) for c in config.PII_COLUMNS)
    return emails, phones


def step_load(ctx):
    """Read the CSV as text and check that the file and its schema are usable."""
    path = ctx["input_path"]
    if not path.exists():
        raise PipelineError(f"input file not found: {path}")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in config.EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        raise PipelineError(f"missing expected columns: {missing}")
    if df.empty:
        raise PipelineError("input file has no rows")
    ctx["raw"] = df
    return f"{len(df)} rows, {len(df.columns)} columns"


def step_clean(ctx):
    """Normalize fixable values, blank unfixable ones and flag every gap."""
    cleaned, changes = clean(ctx["raw"])
    ctx["cleaned"], ctx["changes"] = cleaned, changes
    actions = changes["action"].value_counts()
    return "normalized {}, blanked {}, missing {}, flagged {}".format(
        int(actions.get("normalized", 0)), int(actions.get("blanked", 0)),
        int(actions.get("missing", 0)), int(actions.get("flagged", 0)),
    )


def step_validate(ctx):
    """Validate the raw and the cleaned data so the effect of cleaning is measurable."""
    before = validate(ctx["raw"])
    after = validate(ctx["cleaned"])
    ctx["failures_before"], ctx["failures_after"] = before, after
    unexpected = int((~after["rule"].isin(["missing value", CROSS_FIELD_RULE])).sum())
    if unexpected:
        log.warning("%d failures remain after cleaning that are not 'missing value'", unexpected)
    return f"failures {len(before)} -> {len(after)}"


def step_detect_pii(ctx):
    """Assess PII exposure on the cleaned data, before masking."""
    ctx["breach_lines"] = breach_impact(ctx["cleaned"])
    return "exposure assessed on cleaned data"


def step_mask(ctx):
    """Mask PII and refuse to continue if any full email or phone survives."""
    masked = mask(ctx["cleaned"])
    emails, phones = count_leaks(masked)
    ctx["leaks"] = (emails, phones)
    if emails or phones:
        raise PipelineError(f"masking leak check failed: {emails} emails, {phones} phones still visible")
    ctx["masked"] = masked
    return "leak check passed (0 emails, 0 phones visible)"


def step_save(ctx):
    """Write the cleaned and masked CSV files."""
    ctx["cleaned"].to_csv(CLEANED_FILE, index=False)
    ctx["masked"].to_csv(MASKED_FILE, index=False)
    return f"wrote {CLEANED_FILE.name} and {MASKED_FILE.name}"


STEPS = [
    ("load", step_load),
    ("clean", step_clean),
    ("validate", step_validate),
    ("detect_pii", step_detect_pii),
    ("mask", step_mask),
    ("save", step_save),
]


def run_step(name, func, ctx, results):
    """Run one step with timing and logging. Returns False if it failed."""
    start = time.perf_counter()
    log.info("START %s", name)
    try:
        detail = func(ctx)
    except Exception as exc:
        seconds = time.perf_counter() - start
        log.exception("FAILED %s", name)
        results.append({"step": name, "status": "FAILED", "seconds": seconds,
                        "detail": f"{type(exc).__name__}: {exc}"})
        return False
    seconds = time.perf_counter() - start
    log.info("DONE  %s (%.2fs) %s", name, seconds, detail)
    results.append({"step": name, "status": "SUCCESS", "seconds": seconds, "detail": detail})
    return True


def steps_section(results):
    lines = [f"{'step':<12}{'status':<9}{'seconds':>8}  detail"]
    for r in results:
        lines.append(f"{r['step']:<12}{r['status']:<9}{r['seconds']:>8.2f}  {r['detail']}")
    return lines


def quality_section(ctx):
    lines = []
    if "cleaned" in ctx:
        actions = ctx["changes"]["action"].value_counts()
        lines += [
            f"Rows loaded: {len(ctx['raw'])}",
            f"Rows after cleaning: {len(ctx['cleaned'])}",
            f"Cells normalized: {int(actions.get('normalized', 0))}",
            f"Cells blanked (unfixable): {int(actions.get('blanked', 0))}",
            f"Cells missing (flagged): {int(actions.get('missing', 0))}",
            f"Cells flagged and kept as is (cross-field): {int(actions.get('flagged', 0))}",
            f"Rows carrying a dq_flags entry: {int((ctx['cleaned']['dq_flags'] != '').sum())}",
        ]
    if "failures_after" in ctx:
        before, after = ctx["failures_before"], ctx["failures_after"]
        lines += [
            "",
            f"Validation before cleaning: {before['line'].nunique()} rows failing, {len(before)} failures",
            f"Validation after cleaning:  {after['line'].nunique()} rows failing, {len(after)} failures",
            "Remaining failures by rule:",
        ]
        lines += [f"  {rule}: {n}" for rule, n in after.groupby("rule").size().items()]
    return lines or ["Not reached."]


def masking_section(ctx):
    if "masked" not in ctx:
        return ["Not reached."]
    emails, phones = ctx["leaks"]
    lines = counts_section(ctx["cleaned"], ctx["masked"])
    lines += ["", f"Leak check: {emails} full emails, {phones} full phones visible in masked data"]
    return lines


def outputs_section(ctx):
    if "masked" not in ctx or not MASKED_FILE.exists():
        return ["No output files were written by this run."]
    return [
        f"{CLEANED_FILE.name}: {len(ctx['cleaned'])} rows (contains PII: internal use only)",
        f"{MASKED_FILE.name}: {len(ctx['masked'])} rows (masked: safe to share)",
        f"{LOG_FILE.name}: full run log",
    ]


def build_report(ctx, results, started, finished):
    outcome = "SUCCESS" if all(r["status"] == "SUCCESS" for r in results) else "FAILED"
    out = [
        "PIPELINE EXECUTION REPORT",
        f"Started:  {started:%Y-%m-%d %H:%M:%S}",
        f"Finished: {finished:%Y-%m-%d %H:%M:%S} ({(finished - started).total_seconds():.2f}s)",
        f"Input:    {ctx['input_path']}",
        f"Outcome:  {outcome}",
    ]
    sections = [
        ("1. STEPS", steps_section(results)),
        ("2. DATA QUALITY", quality_section(ctx)),
        ("3. PII EXPOSURE (cleaned data, before masking)", ctx.get("breach_lines", ["Not reached."])),
        ("4. MASKING", masking_section(ctx)),
        ("5. OUTPUT FILES", outputs_section(ctx)),
    ]
    for title, lines in sections:
        out += ["", title, "=" * len(title)]
        out += lines
    return "\n".join(out) + "\n", outcome


def main(argv):
    """Run all steps, write the report and return the process exit code."""
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    setup_logging()
    input_path = Path(argv[0]) if argv else config.RAW_FILE
    ctx = {"input_path": input_path}
    results = []
    started = datetime.now()
    log.info("Pipeline started, input: %s", input_path)

    for index, (name, func) in enumerate(STEPS):
        if not run_step(name, func, ctx, results):
            for later_name, _ in STEPS[index + 1:]:
                results.append({"step": later_name, "status": "SKIPPED", "seconds": 0.0,
                                "detail": "an earlier step failed"})
            break

    report, outcome = build_report(ctx, results, started, datetime.now())
    REPORT_FILE.write_text(report, encoding="utf-8")
    log.info("Pipeline finished: %s. Report written to %s", outcome, REPORT_FILE.name)
    return 0 if outcome == "SUCCESS" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))