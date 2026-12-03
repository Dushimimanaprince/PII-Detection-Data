"""Shared configuration for the PII detection and data quality pipeline.

Every other module imports its paths, validation rules and regex patterns
from here, so a rule is defined exactly once and changed in one place.
"""

import re
from datetime import date
from pathlib import Path

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "output"

RAW_FILE = DATA_DIR / "customers_raw.csv"

# --------------------------------------------------------------------------
# Schema
# --------------------------------------------------------------------------
EXPECTED_COLUMNS = [
    "customer_id", "first_name", "last_name", "email", "phone",
    "date_of_birth", "address", "income", "account_status", "created_date",
]

# Columns that identify a person (used in Parts 2 and 5)
PII_COLUMNS = [
    "first_name", "last_name", "email", "phone", "date_of_birth", "address",
]

# --------------------------------------------------------------------------
# Validation rules (from the lab's rules table)
# --------------------------------------------------------------------------
NAME_MIN_LEN, NAME_MAX_LEN = 2, 50
ADDRESS_MIN_LEN, ADDRESS_MAX_LEN = 10, 200
INCOME_MIN, INCOME_MAX = 0, 10_000_000
MAX_AGE = 150
MIN_AGE_AT_CREATION = 18
VALID_STATUSES = {"active", "inactive", "suspended"}

# "Today" is computed once so every check in one run agrees on what a
# "future date" means.
TODAY = date.today()

# --------------------------------------------------------------------------
# Regex patterns
# --------------------------------------------------------------------------
# Letters of any alphabet (José, Zoë), plus the apostrophe, hyphen and space
# found in real names (O'Brien, Mary-Anne, De La Cruz). Digits and symbols are
# rejected. [^\W\d_] means "a word character that is not a digit or underscore",
# which is exactly "a letter".
NAME_REGEX = re.compile(r"^[^\W\d_](?:[^\W\d_]|['\- ])*$")

# local-part @ domain . tld
#   local part : letters, digits and . _ % + -
#   domain     : one or more labels separated by dots
#   tld        : at least 2 letters
EMAIL_REGEX = re.compile(
    r"^[A-Za-z0-9_%+\-]+(?:\.[A-Za-z0-9_%+\-]+)*"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}$"
)

EMAIL_FIND_REGEX = re.compile(
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}"
)

# The one target phone format we normalize everything to: XXX-XXX-XXXX
PHONE_STANDARD_REGEX = re.compile(r"^\d{3}-\d{3}-\d{4}$")

# Loose phone pattern for FINDING phones inside text (Part 2). Accepts
# 555-123-4567, (555) 123-4567, 555.123.4567, +1-555-123-4567, 5551234567.
PHONE_LOOSE_REGEX = re.compile(
    r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}"
)

# Strict ISO date shape. This only checks the SHAPE (4-2-2 digits);
# whether the day really exists is checked separately with datetime.
DATE_ISO_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Formats we are willing to convert to YYYY-MM-DD during cleaning (Part 4).
DATE_PARSE_FORMATS = [
    "%Y-%m-%d",    # 1992-02-22  (already standard)
    "%m/%d/%Y",    # 12/18/1995
    "%d-%m-%Y",    # 21-04-1964
    "%B %d, %Y",   # March 25, 1972
]