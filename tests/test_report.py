from datetime import date

import pytest

from pii_detector import breach_impact, reidentification
from profiler import age_on, classify_date, classify_phone
from test_checks import frame


@pytest.mark.parametrize("value, expected", [
    ("1990-05-17", "valid ISO (YYYY-MM-DD)"),
    ("1990-02-30", "ISO shape but impossible date"),
    ("05/17/1990", "non-standard but parseable"),
    ("17-05-1990", "non-standard but parseable"),
    ("May 17, 1990", "non-standard but parseable"),
    ("yesterday", "unparseable"),
])
def test_classify_date(value, expected):
    assert classify_date(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("450-428-3286", "standard (XXX-XXX-XXXX)"),
    ("(450) 428 3286", "non-standard but normalizable"),
    ("1-450-428-3286", "non-standard but normalizable"),
    ("450-CALL-NOW", "unusable"),
    ("12345", "unusable"),
])
def test_classify_phone(value, expected):
    assert classify_phone(value) == expected


@pytest.mark.parametrize("born, on, age", [
    (date(1990, 5, 17), date(2026, 5, 16), 35),
    (date(1990, 5, 17), date(2026, 5, 17), 36),
    (date(2000, 2, 29), date(2026, 2, 28), 25),
    (date(2000, 2, 29), date(2026, 3, 1), 26),
])
def test_age_on_counts_birthdays_exactly(born, on, age):
    assert age_on(born, on) == age


def test_reidentification_counts_unique_dob_zip_pairs():
    df = frame(
        {"customer_id": "1"},
        {"customer_id": "2"},
        {"customer_id": "3", "date_of_birth": "1980-01-01"},
    )
    lines = reidentification(df)
    assert "Records with both date_of_birth and ZIP code: 3" in lines[0]
    assert "Distinct (date_of_birth, ZIP) combinations: 2" in lines[1]
    assert "exactly one record: 1 (33.3%)" in lines[2]


def test_reidentification_reports_shared_full_names():
    lines = reidentification(frame({"customer_id": "1"}, {"customer_id": "2"}, {"customer_id": "3", "first_name": "Ada"}))
    assert "Full names shared by more than one record: 1" in lines
    assert "  Linda Smith: 2 records" in lines


def test_breach_impact_counts_records_with_an_identity_theft_kit():
    df = frame({"customer_id": "1"}, {"customer_id": "2", "address": ""}, {"customer_id": "3", "date_of_birth": "N/A"})
    lines = breach_impact(df)
    assert any("identity-theft kit): 1 (33.3%)" in l for l in lines)
    assert any("Email + phone" in l and "3 (100.0%)" in l for l in lines)
    assert lines[-4].endswith("MEDIUM")