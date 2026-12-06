"""Upgrade categories and the sections of a report that list network upgrades.

UPGRADE_CATEGORIES holds one search query per kind of network upgrade. The analysis
(#9) and the dashboard (#10) embed these queries and search only the reinforcement
sections, so connection costs (every project's own switching station or meter) are
not mistaken for network upgrades. The wording is a draft for the group to settle.

Reports name the reinforcement sections in two ways:
- older reports split them: "New System Reinforcements" lists upgrades the project
  caused, and "Contribution to Previously Identified System Reinforcements" lists its
  share of upgrades that earlier projects caused
- newer reports have one numbered "System Reinforcements" section with a table that
  holds both, one row per upgrade
"""

import re

from chunk_text import SECTION_NUMBER

UPGRADE_CATEGORIES = {
    "line_rebuild": (
        "Rebuild or reconductor miles of transmission line to fix a thermal overload"
    ),
    "transformer_substation": (
        "Replace or add a transformer, or expand a substation, to fix an overload"
    ),
    "breaker": "Replace circuit breakers that are over-dutied by short-circuit current",
    "terminal_equipment": (
        "Replace relays, wave traps or other terminal equipment to raise a line rating"
    ),
}

MIN_SEARCH_WORDS = 15  # searches skip shorter chunks; to be set with eval_retrieval.py

CAUSED = "caused"  # upgrades this project caused
SHARE = "share"  # this project's share of upgrades earlier projects caused
COMBINED = "combined"  # newer reports: one table with both

# SQL pattern for chunks.section_heading that matches every reinforcement section.
REINFORCEMENT_HEADING_PATTERN = "%system reinforcements%"


def section_kind(heading):
    """Return CAUSED, SHARE or COMBINED for a reinforcement section heading, or
    None for any other section.

    The section number is ignored, so "12.6 System Reinforcements" and "System
    Reinforcements" are the same kind.
    """
    if not heading:
        return None
    title = SECTION_NUMBER.sub("", heading).strip().lower()
    if title.startswith("new system reinforcements"):
        return CAUSED
    if title.startswith("contribution to previously identified system reinforcements"):
        return SHARE
    if title.startswith("system reinforcements"):
        return COMBINED
    return None
