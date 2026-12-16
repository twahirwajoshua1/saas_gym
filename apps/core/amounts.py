"""Reading amounts of money typed by people."""

import re

# Arabic-Indic and Persian digits, read as 0-9.
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_WHOLE = re.compile(r"[0-9]{1,12}")


def parse_rwf(typed) -> int | None:
    """
    Turn "30,000", "30 000" or "30000" into 30000.

    Returns None if the text is not a whole, non-negative number of francs:
    letters, decimals ("5.000") and anything else are refused, never guessed.
    """
    cleaned = re.sub(r"[,\s]", "", str(typed or "")).translate(_DIGITS)
    if not _WHOLE.fullmatch(cleaned):
        return None
    return int(cleaned)
