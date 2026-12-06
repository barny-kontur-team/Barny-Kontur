"""Equivalent spellings of a reporting quarter."""
import re

QUARTERS = ("I", "II", "III", "IV")


def period_forms(period: str) -> tuple[str, str] | None:
    """Match the two period spellings already supported by the snapshot API."""
    value = period.strip()
    iso = re.fullmatch(r"(\d{4})-Q([1-4])", value)
    if iso:
        year, quarter = iso.groups()
        return value, f"{QUARTERS[int(quarter) - 1]} кв. {year}"
    human = re.fullmatch(r"(I|II|III|IV) кв\. (\d{4})", value)
    if human:
        quarter, year = human.groups()
        return f"{year}-Q{QUARTERS.index(quarter) + 1}", value
    return None
