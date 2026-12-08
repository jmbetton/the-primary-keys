"""Split a report's extracted pages into overlapping, heading-aware chunks.

The pages come from extract_text.py as (page_number, text, method) tuples. They are
joined into one full_text, which is split at section headings so that no chunk spans
two sections. Each section is cut into units (sentences, or groups of lines for tables
without sentence ends), and the units are packed into windows of about TARGET_WORDS
words. Each window starts about OVERLAP_WORDS words before the previous one ended.

Every chunk records its heading, pages and character offsets into full_text, so the
dashboard can highlight it in the full report, and its word count, so searches can
leave out very short chunks.
"""

import bisect
import re

# 2: a known title followed by a dollar amount is a table cell; 3: 200-word windows
CHUNKER_VERSION = "3"

# Window size picked with eval_retrieval.py on the full corpus: 200 words beat 380 and
# 600 on both question sets (right passage in the top 5: 12 of 39 questions vs 7 at
# 380). Overlap and tail merge stay about 16% of the window.
TARGET_WORDS = 200  # about 270 tokens
OVERLAP_WORDS = 32  # about 40 tokens
MAX_UNIT_WORDS = 60  # longer units (tables, run-on text) are cut at line breaks
MERGE_TAIL_WORDS = 32  # a last window this short is merged into the one before
MAX_HEADING_WORDS = 12
MAX_SECTION_NUMBER_STEP = 2  # numbering may skip one ("2 Preface", then "4 General")
BOILERPLATE_SHARE = 0.20  # text found in more than this share of reports is template

PAGE_SEPARATOR = "\n\n"

KNOWN_HEADINGS = {
    "affected system analysis & mitigation",
    "affected systems",
    "attachment facilities",
    "contribution to previously identified overloads",
    "contribution to previously identified system reinforcements",
    "cost summary",
    "delivery of energy portion of interconnection request",
    "direct connection network upgrades",
    "flow gate details",
    "general",
    "generation deliverability",
    "generator deliverability",
    "interconnection customer requirements",
    "introduction",
    "light load analysis",
    "multiple facility contingency",
    "network impacts",
    "new system reinforcements",
    "non-direct connection network upgrades",
    "pjm analysis summary",
    "point of interconnection",
    "potential congestion due to local energy deliverability",
    "power factor requirements",
    "preface",
    "queue dependencies",
    "revenue metering and scada requirements",
    "revision history",
    "schedule",
    "scope",
    "short circuit",
    "single line diagram",
    "stability and reactive power requirement",
    "stability and reactive power requirements",
    "steady-state voltage requirements",
    "summer peak analysis",
    "summer peak load flow analysis reinforcements",
    "system protection",
    "system reinforcements",
    "transmission owner analysis",
    "transmission owner scope of work",
    "transmission owner's analysis summary",
    "winter peak analysis",
}

LINE = re.compile(r"[^\n]+")
SECTION_NUMBER = re.compile(r"^\d{1,2}(\.\d{1,2})*\.?\s+")
NUMBERED_HEADING = re.compile(r"^(\d{1,2})(\.\d{1,2})*\s+([A-Z][A-Za-z&/,'’() -]+)$")
YEAR_SUFFIX = re.compile(r"\s*[-–]\s*\d{4}$")
SENTENCE_END = re.compile(r"[.!?][\"”’)\]]*(?=\s)")


def join_pages(pages):
    """Join the pages into one text.

    Returns full_text and two parallel lists: the offset where each page starts in
    full_text, and that page's number (None for HTML, which has no pages).
    """
    page_texts = []
    page_offsets = []
    page_numbers = []
    offset = 0
    for page_number, text, _method in pages:
        page_texts.append(text)
        page_offsets.append(offset)
        page_numbers.append(page_number)
        offset += len(text) + len(PAGE_SEPARATOR)
    return PAGE_SEPARATOR.join(page_texts), page_offsets, page_numbers


def page_at(position, page_offsets, page_numbers):
    """Return the page number that contains a character position in full_text."""
    index = bisect.bisect_right(page_offsets, position) - 1
    return page_numbers[index]


def is_known_heading(text):
    """Return True if text is a known SIS section title.

    The title may have a section number in front, a trailing colon, or a year at the
    end ("Summer Peak Analysis - 2021").
    """
    title = SECTION_NUMBER.sub("", text)
    title = title.rstrip(":").strip()
    title = YEAR_SUFFIX.sub("", title)
    title = title.replace("’", "'").lower()
    return title in KNOWN_HEADINGS


def numbered_heading_number(text):
    """Return the top-level number of a numbered heading such as "12.6 System
    Reinforcements" (here 12), or None if text does not look like one.

    The title must contain a lowercase letter, which rules out table rows such as
    "7 DCTL" and values such as "26.4 MW".
    """
    match = NUMBERED_HEADING.match(text)
    if match is None:
        return None
    title = match.group(3)
    if not any(character.islower() for character in title):
        return None
    return int(match.group(1))


def next_line_text(lines, index):
    """Return the text of the first non-blank line after lines[index], or ""."""
    for line in lines[index + 1 :]:
        text = line.group().strip()
        if text:
            return text
    return ""


def find_sections(full_text):
    """Split full_text at heading lines.

    A line is a heading if it is a known section title, or a numbered title that
    continues the report's numbering: the first numbered heading must be 1 or 2, and
    each later one must stay at the previous top-level number or go up by at most
    MAX_SECTION_NUMBER_STEP. That rejects numbered table rows and list items. Once a
    report has used a numbered heading, unnumbered known titles no longer count, since
    in numbered reports they are table cells ("Attachment Facilities  $2,100,000").
    In any report, a known title whose next line starts with "$" is a table cell too
    ("System Reinforcements" then "$7,957,585" in a cost summary).

    Returns a list of (heading, body_start, body_end). The heading line itself is not
    part of the body. Text before the first heading gets the heading None.
    """
    sections = []
    heading = None
    body_start = 0
    last_number = 0
    lines = list(LINE.finditer(full_text))
    for index, line in enumerate(lines):
        text = " ".join(line.group().split())
        if not text or len(text.split()) > MAX_HEADING_WORDS:
            continue

        number = numbered_heading_number(text)
        if number is not None and not (
            last_number <= number <= last_number + MAX_SECTION_NUMBER_STEP
        ):
            number = None
        if number is None and (last_number > 0 or not is_known_heading(text)):
            continue
        if number is None and next_line_text(lines, index).startswith("$"):
            continue
        if number is not None:
            last_number = number

        sections.append((heading, body_start, line.start()))
        heading = text.rstrip(":")
        body_start = line.end()
    sections.append((heading, body_start, len(full_text)))
    return sections


def trim(full_text, start, end):
    """Move start and end inward past whitespace."""
    while start < end and full_text[start].isspace():
        start += 1
    while end > start and full_text[end - 1].isspace():
        end -= 1
    return start, end


def split_at_lines(full_text, start, end):
    """Cut a long span into pieces of whole lines, each at most MAX_UNIT_WORDS words.

    A single line longer than that stays one piece. Returns (start, end) pairs.
    """
    pieces = []
    piece_start = start
    piece_end = start
    words = 0
    for line in LINE.finditer(full_text, start, end):
        line_words = len(line.group().split())
        if words > 0 and words + line_words > MAX_UNIT_WORDS:
            pieces.append((piece_start, piece_end))
            piece_start = line.start()
            words = 0
        words += line_words
        piece_end = line.end()
    pieces.append((piece_start, piece_end))
    return pieces


def split_units(full_text, start, end):
    """Split a section body into units: sentences, or line groups for long spans.

    Returns a list of (start, end, word_count), with no empty units.
    """
    spans = []
    unit_start = start
    for match in SENTENCE_END.finditer(full_text, start, end):
        spans.append((unit_start, match.end()))
        unit_start = match.end()
    spans.append((unit_start, end))

    units = []
    for span_start, span_end in spans:
        span_start, span_end = trim(full_text, span_start, span_end)
        word_count = len(full_text[span_start:span_end].split())
        if word_count == 0:
            continue
        if word_count <= MAX_UNIT_WORDS:
            units.append((span_start, span_end, word_count))
            continue
        for piece_start, piece_end in split_at_lines(full_text, span_start, span_end):
            piece_start, piece_end = trim(full_text, piece_start, piece_end)
            piece_words = len(full_text[piece_start:piece_end].split())
            if piece_words > 0:
                units.append((piece_start, piece_end, piece_words))
    return units


def pack_units(units):
    """Group units into overlapping windows of about TARGET_WORDS words.

    Returns (first, last) index pairs into units, last exclusive. Each window adds at
    least one unit the previous window did not have. The next window starts far
    enough back that the overlap is as close to OVERLAP_WORDS as whole units allow,
    but always after the current window's first unit, so the loop moves forward.
    """
    windows = []
    first = 0
    first_new = 0  # index of the first unit not in the previous window
    while first < len(units):
        last = first
        words = 0
        while last < len(units) and (
            last <= first_new or words + units[last][2] <= TARGET_WORDS
        ):
            words += units[last][2]
            last += 1

        remaining_words = sum(unit[2] for unit in units[last:])
        if remaining_words <= MERGE_TAIL_WORDS:
            last = len(units)
        windows.append((first, last))
        if last == len(units):
            break

        next_first = last
        overlap = 0
        while next_first - 1 > first:
            with_unit = overlap + units[next_first - 1][2]
            if abs(with_unit - OVERLAP_WORDS) >= abs(overlap - OVERLAP_WORDS):
                break
            next_first -= 1
            overlap = with_unit
        first = next_first
        first_new = last
    return windows


def chunk_pages(pages):
    """Chunk one report.

    pages is a list of (page_number, text, method) tuples from extract_text.py.
    Returns full_text (store it as documents.full_text, since the chunk offsets point
    into it) and a list of chunk dicts ready for the chunks table.
    """
    full_text, page_offsets, page_numbers = join_pages(pages)
    chunks = []
    for heading, body_start, body_end in find_sections(full_text):
        units = split_units(full_text, body_start, body_end)
        for first, last in pack_units(units):
            char_start = units[first][0]
            char_end = units[last - 1][1]
            chunk_text = full_text[char_start:char_end]
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "section_heading": heading,
                    "page_start": page_at(char_start, page_offsets, page_numbers),
                    "page_end": page_at(char_end - 1, page_offsets, page_numbers),
                    "char_start": char_start,
                    "char_end": char_end,
                    "chunk_text": chunk_text,
                    "word_count": len(chunk_text.split()),
                    "chunker_version": CHUNKER_VERSION,
                }
            )
    return full_text, chunks


def embedding_text(chunk):
    """Return the text to embed for a chunk: its heading, then its text.

    Whitespace is collapsed, so table layouts do not waste tokens.
    """
    text = " ".join(chunk["chunk_text"].split())
    if chunk["section_heading"]:
        return f"{chunk['section_heading']}\n{text}"
    return text


FLAG_BOILERPLATE_SQL = """
WITH normalized AS (
    SELECT
        chunk_id,
        document_id,
        trim(regexp_replace(lower(chunk_text), '[^a-z]+', ' ', 'g')) AS normalized_text
    FROM chunks
),
repeated AS (
    SELECT normalized_text
    FROM normalized
    GROUP BY normalized_text
    HAVING count(DISTINCT document_id)
        > %(share)s * (SELECT count(DISTINCT document_id) FROM chunks)
)
UPDATE chunks
SET is_boilerplate = normalized.normalized_text IN (
    SELECT normalized_text FROM repeated
)
FROM normalized
WHERE chunks.chunk_id = normalized.chunk_id
"""


def flag_boilerplate(connection):
    """Mark chunks whose text appears in more than BOILERPLATE_SHARE of reports.

    Text is compared after lowercasing and keeping only letters, so page numbers,
    queue IDs and spacing do not matter. Every chunk is re-marked, so the flags stay
    right as reports are added. Nothing is deleted; searches filter on the flag.

    The flag is for search only. A flag can change as reports are added, so analysis
    queries (for example "System Reinforcements: None") should not filter on it.
    """
    with connection.cursor() as cursor:
        cursor.execute(FLAG_BOILERPLATE_SQL, {"share": BOILERPLATE_SHARE})
    connection.commit()
