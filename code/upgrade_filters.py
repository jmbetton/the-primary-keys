"""Identify potential false positives in upgrade search results."""

import re

TEMPLATE_NOTE = re.compile(
    r"\bupgrades?\s+required\s+"
    r"(?:for\s+mitigating|to\s+mitigate)\s+"
    r"reliability\s+criteria\s+violations?",
    re.IGNORECASE,
)

FLOWGATES_HEADING = re.compile(r"\bflowgates?\s+addressed\b", re.IGNORECASE)

NO_UPGRADES = re.compile(
    r"\b(?:no\s+(?:system\s+|network\s+)?"
    r"(?:upgrades?|reinforcements?)\s+"
    r"(?:are\s+|is\s+)?required"
    r"|there\s+(?:are|is)\s+no\s+"
    r"(?:system\s+|network\s+)?"
    r"(?:upgrades?|reinforcements?))\b",
    re.IGNORECASE,
)


def flag_upgrade_passage(text):
    """Return the list of false-positive flags found in a passage (template note,
    flowgates table, "no upgrades" statement)."""

    normalized = " ".join((text or "").split())

    flags = []

    if TEMPLATE_NOTE.search(normalized):
        flags.append("template_note")

    if FLOWGATES_HEADING.search(normalized):
        flags.append("flowgates_table")

    if NO_UPGRADES.search(normalized):
        flags.append("no_upgrades_statement")

    return flags
