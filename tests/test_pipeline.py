from datetime import date

import pytest

import config
import masker
import pipeline
from test_checks import frame

REPORTS = [
    "data_quality_report.txt", "cleaning_log.txt", "validation_results.txt",
    "pii_detection_report.txt", "masked_sample.txt", "pipeline_execution_report.txt",
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    out = tmp_path / "output"
    monkeypatch.setattr(config, "OUTPUT_DIR", out)
    for name, file in [("CLEANED_FILE", "customers_cleaned.csv"),
                       ("QUARANTINE_FILE", "customers_quarantine.csv"),
                       ("MASKED_FILE", "customers_masked.csv"),
                       ("REPORT_FILE", "pipeline_execution_report.txt"),
                       ("LOG_FILE", "pipeline.log")]:
        monkeypatch.setattr(pipeline, name, out / file)
    monkeypatch.setattr(config, "RAW_FILE", config.RAW_FILE)
    monkeypatch.setattr(config, "TODAY", date(2026, 12, 3))
    monkeypatch.setattr(pipeline.log, "handlers", [])
    yield tmp_path
    for handler in list(pipeline.log.handlers):
        handler.close()


def run(env, df, *args):
    path = env / "input.csv"
    df.to_csv(path, index=False)
    return pipeline.main([str(path), *args])


def out(env, name):
    return env / "output" / name


def report(env):
    return out(env, "pipeline_execution_report.txt").read_text(encoding="utf-8")


def test_clean_run_succeeds_and_writes_every_output(env):
    assert run(env, frame({"customer_id": "1"}, {"customer_id": "2"})) == 0
    for name in REPORTS + ["customers_cleaned.csv", "customers_quarantine.csv", "customers_masked.csv", "pipeline.log"]:
        assert out(env, name).exists(), name
    assert "Outcome:  SUCCESS" in report(env)


def test_masked_file_contains_no_raw_pii(env):
    run(env, frame({}))
    masked = out(env, "customers_masked.csv").read_text(encoding="utf-8")
    assert "linda@example.com" not in masked
    assert "450-428-3286" not in masked
    assert "Oak Avenue" not in masked


def test_log_holds_no_pii_values(env):
    run(env, frame({}))
    log = out(env, "pipeline.log").read_text(encoding="utf-8")
    assert "linda@example.com" not in log
    assert "Linda" not in log


def test_missing_input_file_fails_with_exit_1_and_skips_later_steps(env):
    assert pipeline.main([str(env / "nope.csv")]) == 1
    text = report(env)
    assert "input file not found" in text
    assert "SKIPPED" in text
    assert not out(env, "customers_masked.csv").exists()


def test_missing_columns_fail_the_load_step(env):
    assert run(env, frame({}).drop(columns=["email"])) == 1
    assert "missing expected columns" in report(env)


def test_empty_file_fails_the_load_step(env):
    assert run(env, frame({}).iloc[0:0]) == 1
    assert "no rows" in report(env)


def test_forced_leak_stops_the_run_before_the_masked_file_is_written(env, monkeypatch):
    monkeypatch.setattr(pipeline, "mask", lambda df: df)
    assert run(env, frame({})) == 1
    assert "masking leak check failed" in report(env)
    assert not out(env, "customers_masked.csv").exists()


BAD_EMAIL = {"email": "not-an-email"}


def test_quality_gate_trips_above_the_threshold(env):
    df = frame({"customer_id": "1"}, {"customer_id": "2"}, {"customer_id": "3", **BAD_EMAIL}, {"customer_id": "4", **BAD_EMAIL})
    assert run(env, df, "--max-flagged-pct", "10") == 3
    text = report(env)
    assert "Quality gate: 2 of 4 rows flagged or quarantined = 50.0% (limit 10.0%): EXCEEDED" in text
    assert not out(env, "customers_masked.csv").exists()
    assert out(env, "validation_results.txt").exists()


def test_quality_gate_passes_at_the_threshold(env):
    df = frame({"customer_id": "1"}, {"customer_id": "2"}, {"customer_id": "3", **BAD_EMAIL}, {"customer_id": "4", **BAD_EMAIL})
    assert run(env, df, "--max-flagged-pct", "50") == 0


def test_quarantined_rows_count_towards_the_gate_and_are_written(env):
    assert run(env, frame({}, {"first_name": "Grace"})) == 0
    assert "1 of 2 rows flagged or quarantined" in report(env)
    quarantine = out(env, "customers_quarantine.csv").read_text(encoding="utf-8")
    assert "Grace" in quarantine
    assert "Grace" not in out(env, "customers_cleaned.csv").read_text(encoding="utf-8")


def test_as_of_changes_the_future_date_rule(env):
    df = frame({"created_date": "2026-12-01"})
    run(env, df, "--as-of", "2026-12-03")
    assert "created date in the future" not in out(env, "validation_results.txt").read_text(encoding="utf-8")
    run(env, df, "--as-of", "2026-11-01")
    assert "created date in the future" in out(env, "validation_results.txt").read_text(encoding="utf-8")
    assert "As of:    2026-11-01" in report(env)


def test_bad_as_of_value_is_a_usage_error(env):
    with pytest.raises(SystemExit) as exc:
        pipeline.main(["--as-of", "03-12-2026"])
    assert exc.value.code == 2


def test_standalone_masker_report_matches_the_pipeline_report(env):
    run(env, frame({"customer_id": "1"}, {"customer_id": "2", "email": ""}))
    from_csv = masker.pd.read_csv(out(env, "customers_cleaned.csv"), dtype=str, keep_default_na=False)
    expected = masker.build_report(from_csv, masker.mask(from_csv))
    assert out(env, "masked_sample.txt").read_text(encoding="utf-8") == expected