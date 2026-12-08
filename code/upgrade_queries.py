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

from chunk_text import PAGE_SEPARATOR, SECTION_NUMBER, find_sections

# Each category is a few short sentences written the way the reinforcement sections
# word an upgrade, one kind of work per sentence. The retrieval check
# (eval_retrieval.py) found that queries phrased like the report text, about one
# thing, find the right passage far more often than descriptions of the project.
# Project traits (fuel, size, status) are not in the report text, so they belong in
# SQL filters, not in these sentences. A chunk's distance to a category is its
# smallest distance to any of the category's sentences.
UPGRADE_CATEGORIES = {
    "line_rebuild": [
        "Rebuild the 230 kV line to relieve the thermal overload.",
        "Reconductor the 138 kV line with higher capacity conductor.",
        "A sag study is required to determine if the line can be operated above its"
        " emergency rating.",
    ],
    "transformer_substation": [
        "Replace the 500/230 kV transformer with a higher rated transformer.",
        "Install a second 230/115 kV transformer at the substation.",
        "Construct a new 345 kV substation and loop the line into it.",
    ],
    "breaker": [
        "Replace the overdutied 138 kV circuit breakers with higher interrupting"
        " ratings.",
        "Install a new 345 kV bus tie circuit breaker at the station.",
    ],
    "terminal_equipment": [
        "Replace the wave trap at the substation terminal.",
        "Replace the line relays and upgrade the relay settings.",
        "Replace the line leads, switches and risers at both terminals to increase"
        " the line rating.",
    ],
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


HEADER_LINES = 4  # page headers sit in the first lines of each page
MIN_HEADER_REPEATS = 3  # ... and repeat on at least this many pages
LEADING_NOTE = re.compile(r"^\(([^()]*)\)\s*")  # PJM's "(Upgrades required to ...)"
SAYS_NONE = re.compile(
    r"^(none|not applicable|not required|n/a|there (are|is) no\b"
    r"|no (system |network )?(reinforcements|upgrades)\b)",
    re.IGNORECASE,
)
IS_DRIVER = re.compile(r"is the driver for this", re.IGNORECASE)
NO_ALLOCATION = re.compile(
    r"(does|do) not (currently )?(receive|have|get) cost"
    r" (allocation|allocated|responsibility)",
    re.IGNORECASE,
)
NONZERO_DOLLARS = re.compile(r"\$\s?[1-9]")


def page_header_lines(full_text):
    """Return the set of running page-header lines in a report.

    A header line is one that appears among the first HEADER_LINES lines of at
    least MIN_HEADER_REPEATS pages, such as "PJMDOCS-# 709561v1" or
    "AG1-137: HARRISONBURG 230 KV". Answers such as "None" never count, even if
    a section happens to start at the top of several pages.
    """
    counts = {}
    for page in full_text.split(PAGE_SEPARATOR):
        top_lines = []
        for line in page.splitlines():
            text = " ".join(line.split())
            if text:
                top_lines.append(text)
            if len(top_lines) == HEADER_LINES:
                break
        for text in set(top_lines):
            counts[text] = counts.get(text, 0) + 1
    return {
        text
        for text, count in counts.items()
        if count >= MIN_HEADER_REPEATS and not SAYS_NONE.match(text)
    }


def clean_section_text(body, header_lines):
    """Return a section body on one line, without page headers, copyright lines,
    bare page numbers or PJM's leading "(...)" description of the section.
    """
    kept = []
    for line in body.splitlines():
        text = " ".join(line.split())
        if not text or text.isdigit() or text.startswith("©"):
            continue
        if text in header_lines:
            continue
        kept.append(text)
    text = " ".join(kept)
    note = LEADING_NOTE.match(text)
    while note:
        text = text[note.end() :]
        note = LEADING_NOTE.match(text)
    return text


def own_cost_shares(text, queue_id):
    """Return the percentages in the cost tables' rows for this project.

    Rows look like "AE1-072 10.23 7.57% $2,328,614" or "AD2-038 34.5 MW 14.4%
    $7,957,585": queue ID, MW, share.
    """
    row = re.compile(re.escape(queue_id) + r"\s+[\d.]+\s*(?:MW\s+)?([\d.]+)\s*%")
    return [float(match.group(1)) for match in row.finditer(text)]


def section_findings(kind, text, queue_id):
    """Read one reinforcement section and return what it says about this project.

    Returns a dict with "caused" and/or "share" (only what this kind of section can
    tell). Each value is True, False, or None when the section is unclear:
    - a section that starts with "None", "Not applicable", "There are no ..." and
      has no dollar amounts means no upgrades
    - caused: an older "New System Reinforcements" section that lists anything;
      in the newer tables, "is the driver for this ..." or the project's own row
      at 100%
    - share: the project's own row in a cost table with a share between 0% and
      100% ("AE1-072 10.23 7.57% $2,328,614"); "does not receive cost
      allocation" or "do not get cost allocated" means no share
    - when the project has rows in a cost table, those rows decide both answers
    """
    if SAYS_NONE.match(text) and "$" not in text:
        if kind == CAUSED:
            return {"caused": False}
        if kind == SHARE:
            return {"share": False}
        return {"caused": False, "share": False}

    if kind == CAUSED:
        return {"caused": True}

    shares = own_cost_shares(text, queue_id)
    has_share = any(0 < share < 100 for share in shares)
    is_driver = bool(IS_DRIVER.search(text)) or any(share == 100 for share in shares)
    says_no_share = bool(NO_ALLOCATION.search(text)) or not NONZERO_DOLLARS.search(text)

    # The project's own rows in the cost tables settle both answers.
    if shares:
        share = has_share
    elif says_no_share:
        share = False
    else:
        share = None
    if kind == SHARE:
        return {"share": share}

    if is_driver:
        caused = True
    elif share is None:
        caused = None
    else:
        caused = False
    return {"caused": caused, "share": share}


def reinforcement_status(queue_id, full_text):
    """Say whether a report lists network upgrades for its project.

    Returns {"caused": ..., "share": ...}:
    - caused: True if the report lists an upgrade this project caused
    - share: True if the project pays part of an upgrade an earlier project caused
    Each is True if any reinforcement section says so, None if no section answers
    it or any section is unclear (check those reports by hand), and False only
    when every section says there is none or lists upgrades at $0 for this project.

    This reads documents.full_text with the chunker's own section split, not
    vector search, so "None" is read as "no upgrade". It does not use
    is_boilerplate or word_count, which are for search only.
    """
    header_lines = page_header_lines(full_text)
    findings = {"caused": [], "share": []}
    for heading, body_start, body_end in find_sections(full_text):
        kind = section_kind(heading)
        if kind is None:
            continue
        text = clean_section_text(full_text[body_start:body_end], header_lines)
        if not text:
            continue
        for key, value in section_findings(kind, text, queue_id).items():
            findings[key].append(value)

    status = {}
    for key, values in findings.items():
        if True in values:
            status[key] = True
        elif not values or None in values:
            status[key] = None
        else:
            status[key] = False
    return status
