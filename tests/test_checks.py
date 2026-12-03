from datetime import date

import pandas as pd
import pytest

import config
from cleaner import clean, clean_cell, normalize_date, normalize_name, normalize_phone
from masker import find_leaks, mask, mask_address, mask_dob, mask_email, mask_name, mask_phone, reidentification_lines
from validator import (
    CROSS_FIELD_RULE,
    check_address,
    check_created_date,
    check_customer_id,
    check_dob,
    check_email,
    check_income,
    check_name,
    check_phone,
    check_status,
    under_18_at_creation,
    validate,
)

GOOD_ROW = {
    "customer_id": "1",
    "first_name": "Linda",
    "last_name": "Smith",
    "email": "linda@example.com",
    "phone": "450-428-3286",
    "date_of_birth": "1992-02-22",
    "address": "9035 Oak Avenue, Arlington, VA 22201",
    "income": "117447.43",
    "account_status": "active",
    "created_date": "2016-04-08",
}


def frame(*overrides):
    return pd.DataFrame([{**GOOD_ROW, **o} for o in overrides], dtype=str)


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(config, "TODAY", date(2026, 12, 3))


# ---------------------------------------------------------------- validators

@pytest.mark.parametrize("value, expected", [
    ("1", []),
    ("0", ["not positive"]),
    ("-5", ["not positive"]),
    ("abc", ["not an integer"]),
    ("1.5", ["not an integer"]),
])
def test_check_customer_id(value, expected):
    assert check_customer_id(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("Linda", []),
    ("José", []),
    ("O'Brien", []),
    ("Mary-Anne", []),
    ("A", ["length outside 2-50"]),
    ("A" * 51, ["length outside 2-50"]),
    ("O'Br13n", ["not alphabetic"]),
    ("Smith$", ["not alphabetic"]),
    ("123456", ["not alphabetic"]),
])
def test_check_name(value, expected):
    assert check_name(value) == expected


@pytest.mark.parametrize("value", [
    "a@b.co",
    "linda.smith1@example.net",
    "a.b+tag@mail.example.com",
    "user.name+tag@sub.domain.co.uk",
])
def test_email_accepts_valid(value):
    assert check_email(value) == []


@pytest.mark.parametrize("value", [
    "missing.domain@",
    "@nodomain.com",
    "spaced name@example.com",
    "not-an-email",
    "a@b",
    "a..b@x.com",
    ".a@x.com",
    "a.@x.com",
    "a@-b.com",
    "a@b-.com",
    "a@b..com",
])
def test_email_rejects_invalid(value):
    assert check_email(value) != []


@pytest.mark.parametrize("value, expected", [
    ("450-428-3286", []),
    ("4504283286", ["not in XXX-XXX-XXXX format"]),
    ("(796) 800-5240", ["not in XXX-XXX-XXXX format"]),
    ("555-CALL-NOW", ["not in XXX-XXX-XXXX format"]),
])
def test_check_phone(value, expected):
    assert check_phone(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("1992-02-22", []),
    ("2024-02-30", ["not a real calendar date"]),
    ("1990-13-05", ["not a real calendar date"]),
    ("March 25, 1972", ["not in YYYY-MM-DD format"]),
    ("1838-02-28", ["age over 150"]),
    ("2027-12-21", ["date of birth in the future"]),
])
def test_check_dob(value, expected):
    assert check_dob(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("2020-01-01", []),
    ("13/40/2026", ["not in YYYY-MM-DD format"]),
    ("2026-02-30", ["not a real calendar date"]),
    ("2026-12-03", []),
    ("2026-12-04", ["created date in the future"]),
    ("2027-01-01", ["created date in the future"]),
])
def test_check_created_date(value, expected):
    assert check_created_date(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("9035 Oak Avenue, Arlington, VA 22201", []),
    ("1 A St", ["length outside 10-200"]),
    ("x" * 201, ["length outside 10-200"]),
])
def test_check_address(value, expected):
    assert check_address(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("100.5", []),
    ("0", []),
    ("10000000", []),
    ("-1", ["negative income"]),
    ("10000001", ["income above 10,000,000"]),
    ("abc", ["not numeric"]),
    ("nan", ["not numeric"]),
    ("inf", ["not numeric"]),
])
def test_check_income(value, expected):
    assert check_income(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("active", []),
    ("inactive", []),
    ("suspended", []),
    ("ACTIVE", ["not one of active / inactive / suspended"]),
    ("closed", ["not one of active / inactive / suspended"]),
])
def test_check_status(value, expected):
    assert check_status(value) == expected


# --------------------------------------------------------------- normalizers

@pytest.mark.parametrize("value, expected", [
    ("525.663.5455", "525-663-5455"),
    ("(796) 800-5240", "796-800-5240"),
    ("+1-466-378-1509", "466-378-1509"),
    ("12345", "12345"),
    ("555-CALL-NOW", "555-CALL-NOW"),
])
def test_normalize_phone(value, expected):
    assert normalize_phone(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("March 25, 1972", "1972-03-25"),
    ("21-04-1964", "1964-04-21"),
    ("12/18/1995", "1995-12-18"),
    ("04-05-1990", "1990-05-04"),
    ("04/05/1990", "1990-04-05"),
    ("2024-02-30", "2024-02-30"),
    ("not-a-date", "not-a-date"),
])
def test_normalize_date(value, expected):
    assert normalize_date(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("  mark  ", "Mark"),
    ("JOSEPH", "Joseph"),
    ("mary   anne", "Mary Anne"),
    ("McDonald", "McDonald"),
    ("MCGEE", "McGee"),
    ("o'brien", "O'Brien"),
    pytest.param(
        "MacDonald", "MacDonald",
        marks=pytest.mark.xfail(strict=True, reason="Mac prefix is not handled: Mack, Mace and Macy are real names"),
    ),
])
def test_normalize_name(value, expected):
    assert normalize_name(value) == expected


@pytest.mark.parametrize("col, raw, expected", [
    ("phone", "  ", ("", "missing", "missing value")),
    ("address", "N/A", ("", "missing", "missing value")),
    ("first_name", "Mark", ("Mark", None, None)),
    ("first_name", "  mark ", ("Mark", "normalized", "formatting normalized")),
    ("account_status", "ACTIVE", ("active", "normalized", "formatting normalized")),
    ("phone", "12345", ("", "blanked", "not in XXX-XXX-XXXX format")),
])
def test_clean_cell(col, raw, expected):
    assert clean_cell(col, raw) == expected


# ------------------------------------------------------------------- maskers

@pytest.mark.parametrize("func, value, expected", [
    (mask_name, "John", "J***"),
    (mask_name, "", ""),
    (mask_email, "john.doe@gmail.com", "j***@gmail.com"),
    (mask_email, "", ""),
    (mask_email, "no-at-sign", "***"),
    (mask_phone, "555-123-4567", "***-***-4567"),
    (mask_phone, "", ""),
    (mask_address, "1 Main Street, Kigali", "[MASKED ADDRESS]"),
    (mask_address, "", ""),
    (mask_dob, "1985-03-15", "1985-**-**"),
    (mask_dob, "", ""),
])
def test_maskers(func, value, expected):
    assert func(value) == expected


def test_mask_leaves_non_pii_columns_unchanged():
    masked = mask(frame({}))
    assert masked.at[0, "customer_id"] == "1"
    assert masked.at[0, "income"] == "117447.43"
    assert masked.at[0, "email"] == "l***@example.com"


# ---------------------------------------------------------------- validate()

def test_clean_row_passes_every_rule():
    assert validate(frame({})).empty


def test_duplicate_ids_are_flagged_on_both_rows():
    failures = validate(frame({}, {"first_name": "Andrew"}))
    assert list(failures["rule"]) == ["duplicate customer_id"] * 2


def test_blank_ids_are_not_treated_as_duplicates():
    failures = validate(frame({"customer_id": ""}, {"customer_id": ""}))
    assert set(failures["rule"]) == {"missing value"}


# --------------------------------------------------------------- cross-field

@pytest.mark.parametrize("dob, created, expected", [
    ("2004-10-24", "2022-08-10", True),
    ("2000-01-02", "2018-01-01", True),
    ("2000-01-01", "2018-01-01", False),
    ("1992-02-22", "2016-04-08", False),
    ("", "2016-04-08", False),
    ("March 25, 1972", "2016-04-08", False),
    ("1992-02-22", "13/40/2026", False),
    ("2027-12-21", "2017-12-27", False),
    ("1838-02-28", "2016-04-08", False),
])
def test_under_18_at_creation(dob, created, expected):
    assert under_18_at_creation(dob, created) is expected


UNDER_18_ROW = {"date_of_birth": "2004-10-24", "created_date": "2022-08-10"}


def test_validate_reports_created_before_18():
    failures = validate(frame(UNDER_18_ROW))
    assert list(failures["rule"]) == [CROSS_FIELD_RULE]
    assert list(failures["column"]) == ["created_date"]


def test_clean_flags_created_before_18_without_blanking():
    cleaned, changes, _ = clean(frame(UNDER_18_ROW))
    assert cleaned.at[0, "created_date"] == "2022-08-10"
    assert cleaned.at[0, "date_of_birth"] == "2004-10-24"
    assert CROSS_FIELD_RULE in cleaned.at[0, "dq_flags"]
    assert list(changes["action"]) == ["flagged"]


def test_duplicate_id_later_row_is_quarantined_unchanged():
    df = frame({"first_name": "ada"}, {"first_name": "grace  "})
    cleaned, changes, quarantine = clean(df)
    assert list(cleaned["first_name"]) == ["Ada"]
    assert list(quarantine["first_name"]) == ["grace  "]
    assert list(quarantine["source_line"]) == [3]
    assert list(quarantine["customer_id"]) == [GOOD_ROW["customer_id"]]
    assert "duplicate" in quarantine.at[0, "quarantine_reason"]


def test_quarantined_row_is_not_also_in_cleaned_or_change_log():
    cleaned, changes, quarantine = clean(frame({}, {"first_name": "grace  "}))
    assert len(cleaned) + len(quarantine) == 2
    assert list(changes["line"]) == [3]
    assert list(changes["action"]) == ["quarantined"]


def test_unique_and_blank_ids_are_never_quarantined():
    df = frame({"customer_id": "101"}, {"customer_id": "102"}, {"customer_id": ""}, {"customer_id": ""})
    cleaned, _, quarantine = clean(df)
    assert len(cleaned) == 4
    assert quarantine.empty


def test_cleaned_data_has_no_duplicate_ids():
    cleaned, _, _ = clean(frame({}, {}, {"customer_id": "102"}))
    assert "duplicate customer_id" not in set(validate(cleaned)["rule"])


def masked_frame(*overrides):
    return mask(frame(*overrides))


def test_find_leaks_is_clean_on_properly_masked_data():
    assert not any(find_leaks(masked_frame({}, {"phone": ""}, {"email": ""})).values())


@pytest.mark.parametrize("column, value, label", [
    ("email", "someone@example.com", "full email addresses"),
    ("phone", "555-123-4567", "full phone numbers"),
    ("first_name", "Linda", "unmasked first_name cells"),
    ("last_name", "Smith", "unmasked last_name cells"),
    ("address", "12 Oak Road, Salem, OR 97301", "unmasked address cells"),
    ("date_of_birth", "1990-05-17", "unmasked date_of_birth cells"),
])
def test_find_leaks_detects_each_kind_of_unmasked_value(column, value, label):
    masked = masked_frame({})
    masked.at[0, column] = value
    leaks = find_leaks(masked)
    assert leaks[label] == 1
    assert sum(leaks.values()) >= 1


def test_find_leaks_catches_email_hidden_in_another_column():
    masked = masked_frame({})
    masked.at[0, "address"] = "write to bob@example.com"
    assert find_leaks(masked)["full email addresses"] == 1


def test_reidentification_counts_unique_records():
    masked = masked_frame(
        {"customer_id": "1", "income": "100"},
        {"customer_id": "2", "income": "100"},
        {"customer_id": "3", "income": "300"},
    )
    row = [l for l in reidentification_lines(masked) if l.startswith("income")][0].split()
    assert row[1:4] == ["3", "1", "33.3%"]