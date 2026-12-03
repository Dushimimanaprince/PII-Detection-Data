"""End-to-end PII detection and data quality pipeline.

Usage (from the project root):
    python src/pipeline.py [path/to/customers.csv] [--as-of YYYY-MM-DD] [--max-flagged-pct N]

    --as-of            reference date for age and "created in the future" checks
                       (default: today), so a run can be repeated exactly
    --max-flagged-pct  fail the run if more than N% of rows are flagged or quarantined
                       (default: 50)

Steps, in order:
    load -> profile -> clean -> validate -> quality_gate -> detect_pii -> mask -> save

One run regenerates every report in output/:
    data_quality_report.txt, cleaning_log.txt, validation_results.txt,
    pii_detection_report.txt, masked_sample.txt, pipeline_execution_report.txt,
    plus customers_cleaned.csv, customers_quarantine.csv, customers_masked.csv
    and pipeline.log (counts only, never PII values).

Exit codes:
    0  success
    1  a step failed (the remaining steps are SKIPPED, the report is still written)
    2  bad command-line arguments
    3  quality gate: too many rows flagged or quarantined

The masked file is only written if masking passed the leak check, so unmasked
PII can never end up in customers_masked.csv.
"""

import argparse
import logging
import sys
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd

import config
import cleaner
import masker
import pii_detector
import profiler
import validator
from cleaner import QUARANTINE_FILE, clean
from masker import MASKED_FILE, counts_section, find_leaks, leak_lines, mask, reidentification_lines
from pii_detector import breach_impact
from validator import CROSS_FIELD_RULE, validate

CLEANED_FILE = config.OUTPUT_DIR / "customers_cleaned.csv"
REPORT_FILE = config.OUTPUT_DIR / "pipeline_execution_report.txt"
LOG_FILE = config.OUTPUT_DIR / "pipeline.log"

DEFAULT_MAX_FLAGGED_PCT = 50.0
EXIT_OK, EXIT_FAILED, EXIT_QUALITY_GATE = 0, 1, 3
SENSITIVE_OUTPUTS = {
    CLEANED_FILE.name, QUARANTINE_FILE.name, "cleaning_log.txt",
    "validation_results.txt", "masked_sample.txt",
}

log = logging.getLogger("pipeline")


class PipelineError(Exception):
    """Raised when a step cannot continue for a known, explainable reason."""


class QualityGateError(PipelineError):
    """Raised when too many rows are flagged or quarantined."""


def display_path(path):
    try:
        return Path(path).resolve().relative_to(config.PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def write_output(ctx, name, text):
    (config.OUTPUT_DIR / name).write_text(text, encoding="utf-8")
    ctx.setdefault("written", []).append(name)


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


def step_load(ctx):
    """Read the CSV as text and check that the file and its schema are usable."""
    path = ctx["input_path"]
    if not path.exists():
        raise PipelineError(f"input file not found: {display_path(path)}")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in config.EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        raise PipelineError(f"missing expected columns: {missing}")
    if df.empty:
        raise PipelineError("input file has no rows")
    ctx["raw"] = df
    return f"{len(df)} rows, {len(df.columns)} columns"


def step_profile(ctx):
    """Profile the raw data and write the data quality report."""
    write_output(ctx, "data_quality_report.txt", profiler.build_report(ctx["raw"]))
    return "data_quality_report.txt written"


def step_clean(ctx):
    """Normalize fixable values, blank unfixable ones, quarantine duplicate IDs and flag every gap."""
    cleaned, changes, quarantine = clean(ctx["raw"])
    ctx["cleaned"], ctx["changes"], ctx["quarantine"] = cleaned, changes, quarantine
    write_output(ctx, "cleaning_log.txt", cleaner.build_report(ctx["raw"], cleaned, changes, quarantine))
    actions = changes["action"].value_counts()
    return "normalized {}, blanked {}, missing {}, flagged {}, quarantined {}".format(
        int(actions.get("normalized", 0)), int(actions.get("blanked", 0)),
        int(actions.get("missing", 0)), int(actions.get("flagged", 0)), len(quarantine),
    )


def step_validate(ctx):
    """Validate the raw and the cleaned data so the effect of cleaning is measurable."""
    before = validate(ctx["raw"])
    after = validate(ctx["cleaned"])
    ctx["failures_before"], ctx["failures_after"] = before, after
    write_output(ctx, "validation_results.txt", validator.build_report(ctx["raw"], before))
    unexpected = int((~after["rule"].isin(["missing value", CROSS_FIELD_RULE])).sum())
    if unexpected:
        log.warning("%d failures remain after cleaning that are not 'missing value'", unexpected)
    return f"failures {len(before)} -> {len(after)}"


def step_quality_gate(ctx):
    """Fail the run if too many rows are flagged or quarantined."""
    rows = len(ctx["raw"])
    bad = int((ctx["cleaned"]["dq_flags"] != "").sum()) + len(ctx["quarantine"])
    pct, limit = bad / rows * 100, ctx["max_flagged_pct"]
    ctx["gate"] = (bad, rows, pct, limit)
    detail = f"{bad} of {rows} rows flagged or quarantined ({pct:.1f}%), limit {limit:.1f}%"
    if pct > limit:
        raise QualityGateError(detail)
    return detail


def step_detect_pii(ctx):
    """Write the PII detection report (raw data) and assess exposure on the cleaned data."""
    write_output(ctx, "pii_detection_report.txt", pii_detector.build_report(ctx["raw"]))
    ctx["breach_lines"] = breach_impact(ctx["cleaned"])
    return "pii_detection_report.txt written, exposure assessed on cleaned data"


def step_mask(ctx):
    """Mask PII and refuse to continue if any unmasked PII survives."""
    masked = mask(ctx["cleaned"])
    leaks = find_leaks(masked)
    ctx["leaks"] = leaks
    failed = {label: n for label, n in leaks.items() if n}
    if failed:
        raise PipelineError(f"masking leak check failed: {failed}")
    ctx["masked"] = masked
    ctx["reid_lines"] = reidentification_lines(masked)
    return f"leak check passed (0 leaks across {len(leaks)} checks)"


def step_save(ctx):
    """Write the cleaned, quarantine and masked CSV files and the masked sample."""
    ctx["cleaned"].to_csv(CLEANED_FILE, index=False)
    ctx["quarantine"].to_csv(QUARANTINE_FILE, index=False)
    ctx["masked"].to_csv(MASKED_FILE, index=False)
    ctx["written"] += [CLEANED_FILE.name, QUARANTINE_FILE.name, MASKED_FILE.name]
    sample = masker.build_report(
        ctx["cleaned"].reset_index(drop=True), ctx["masked"].reset_index(drop=True))
    write_output(ctx, "masked_sample.txt", sample)
    return f"wrote {len(ctx['written'])} files in total"


STEPS = [
    ("load", step_load),
    ("profile", step_profile),
    ("clean", step_clean),
    ("validate", step_validate),
    ("quality_gate", step_quality_gate),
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
        if isinstance(exc, PipelineError):
            log.error("FAILED %s: %s", name, exc)
        else:
            log.exception("FAILED %s", name)
        ctx["gate_failed"] = isinstance(exc, QualityGateError)
        results.append({"step": name, "status": "FAILED", "seconds": seconds,
                        "detail": f"{type(exc).__name__}: {exc}"})
        return False
    seconds = time.perf_counter() - start
    log.info("DONE  %s (%.2fs) %s", name, seconds, detail)
    results.append({"step": name, "status": "SUCCESS", "seconds": seconds, "detail": detail})
    return True


def steps_section(results):
    lines = [f"{'step':<14}{'status':<9}{'seconds':>8}  detail"]
    for r in results:
        lines.append(f"{r['step']:<14}{r['status']:<9}{r['seconds']:>8.2f}  {r['detail']}")
    return lines


def quality_section(ctx):
    lines = []
    if "cleaned" in ctx:
        actions = ctx["changes"]["action"].value_counts()
        lines += [
            f"Rows loaded: {len(ctx['raw'])}",
            f"Rows after cleaning: {len(ctx['cleaned'])}",
            f"Rows quarantined (duplicate customer_id): {len(ctx['quarantine'])}",
            f"Cells normalized: {int(actions.get('normalized', 0))}",
            f"Cells blanked (unfixable): {int(actions.get('blanked', 0))}",
            f"Cells missing (flagged): {int(actions.get('missing', 0))}",
            f"Cells flagged and kept as is (cross-field): {int(actions.get('flagged', 0))}",
            f"Rows carrying a dq_flags entry: {int((ctx['cleaned']['dq_flags'] != '').sum())}",
        ]
    if "gate" in ctx:
        bad, rows, pct, limit = ctx["gate"]
        verdict = "EXCEEDED" if pct > limit else "within limit"
        lines += [f"Quality gate: {bad} of {rows} rows flagged or quarantined = {pct:.1f}% (limit {limit:.1f}%): {verdict}"]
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
    lines = counts_section(ctx["cleaned"], ctx["masked"])
    lines += ["", "Leak check on the masked data:"]
    lines += ["  " + line for line in leak_lines(ctx["leaks"])]
    return lines


def outputs_section(ctx):
    written = ctx.get("written", [])
    if not written:
        return ["No output files were written by this run."]
    lines = []
    for name in written:
        note = "contains PII values: internal use only" if name in SENSITIVE_OUTPUTS else ""
        if name == MASKED_FILE.name:
            note = "direct identifiers masked; read section 5 before sharing"
        lines.append(f"{name:<32}{note}".rstrip())
    lines.append(f"{LOG_FILE.name:<32}full run log, counts only")
    return lines


def build_report(ctx, results, started, finished):
    outcome = "SUCCESS" if all(r["status"] == "SUCCESS" for r in results) else "FAILED"
    out = [
        "PIPELINE EXECUTION REPORT",
        f"Started:  {started:%Y-%m-%d %H:%M:%S}",
        f"Finished: {finished:%Y-%m-%d %H:%M:%S} ({(finished - started).total_seconds():.2f}s)",
        f"Input:    {display_path(ctx['input_path'])}",
        f"As of:    {config.TODAY}",
        f"Outcome:  {outcome}",
    ]
    sections = [
        ("1. STEPS", steps_section(results)),
        ("2. DATA QUALITY", quality_section(ctx)),
        ("3. PII EXPOSURE (cleaned data, before masking)", ctx.get("breach_lines", ["Not reached."])),
        ("4. MASKING", masking_section(ctx)),
        ("5. RE-IDENTIFICATION RISK OF THE MASKED FILE", ctx.get("reid_lines", ["Not reached."])),
        ("6. OUTPUT FILES", outputs_section(ctx)),
    ]
    for title, lines in sections:
        out += ["", title, "=" * len(title)]
        out += lines
    return "\n".join(out) + "\n", outcome


def parse_args(argv):
    parser = argparse.ArgumentParser(description="PII detection and data quality pipeline.")
    parser.add_argument("input", nargs="?", type=Path, default=config.RAW_FILE,
                        help="CSV file to process (default: data/customers_raw.csv)")
    parser.add_argument("--as-of", type=date.fromisoformat, default=None, metavar="YYYY-MM-DD",
                        help="reference date for age and future-date checks (default: today)")
    parser.add_argument("--max-flagged-pct", type=float, default=DEFAULT_MAX_FLAGGED_PCT, metavar="N",
                        help="fail if more than N%% of rows are flagged or quarantined (default: 50)")
    return parser.parse_args(argv)


def main(argv):
    """Run all steps, write every report and return the process exit code."""
    args = parse_args(argv)
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    setup_logging()
    config.RAW_FILE = args.input
    config.TODAY = args.as_of or date.today()
    ctx = {"input_path": args.input, "max_flagged_pct": args.max_flagged_pct}
    results = []
    started = datetime.now()
    log.info("Pipeline started, input: %s, as of %s, max flagged %.1f%%",
             display_path(args.input), config.TODAY, args.max_flagged_pct)

    for index, (name, func) in enumerate(STEPS):
        if not run_step(name, func, ctx, results):
            for later_name, _ in STEPS[index + 1:]:
                results.append({"step": later_name, "status": "SKIPPED", "seconds": 0.0,
                                "detail": "an earlier step failed"})
            break

    report, outcome = build_report(ctx, results, started, datetime.now())
    write_output(ctx, REPORT_FILE.name, report)
    log.info("Pipeline finished: %s. Report written to %s", outcome, REPORT_FILE.name)
    if outcome == "SUCCESS":
        return EXIT_OK
    return EXIT_QUALITY_GATE if ctx.get("gate_failed") else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))