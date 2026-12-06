"""Extract the text of a System Impact Study report, page by page.

PDF reports: PyMuPDF reads each page's text layer. A page with fewer than
MIN_CHARS_PER_PAGE characters (a scan, or a diagram) is also rendered as an image
and read with Tesseract OCR; the longer of the two texts is kept and the page is
listed in ocr_pages.

HTML reports (.htm, .html): BeautifulSoup reads the visible text. HTML has no pages,
so the whole report is one "page" with page number None.

The pages go to chunk_text.chunk_pages() as (page_number, text, method) tuples.

Check a file by hand:  python code/extract_text.py path/to/report.pdf
"""

import os
import re
import sys
from pathlib import Path

import pymupdf
import pytesseract
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from PIL import Image

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

EXTRACTOR_VERSION = "1"  # saved on each documents row; bump when output changes
MIN_CHARS_PER_PAGE = int(os.getenv("MIN_CHARS_PER_PAGE") or 200)
OCR_DPI = 300

# HTML elements that hold no report text (the reports embed images as data URIs).
NON_TEXT_TAGS = ["head", "script", "style", "noscript", "img", "svg"]


def clean_text(text):
    """Tidy whitespace while keeping the line breaks the chunker relies on.

    Non-breaking spaces become spaces, runs of spaces and tabs become one space,
    lines are stripped, and runs of blank lines become a single blank line.
    """
    text = text.replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def ocr_page(page):
    """Render one PDF page at OCR_DPI and read it with Tesseract."""
    pixmap = page.get_pixmap(dpi=OCR_DPI, alpha=False)
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    return pytesseract.image_to_string(image)


def extract_pdf(file_bytes):
    """Return (pages, info) for a PDF. See extract_pages()."""
    pages = []
    ocr_pages = []
    with pymupdf.open(stream=file_bytes, filetype="pdf") as document:
        metadata = {key: value for key, value in document.metadata.items() if value}
        for page in document:
            page_number = page.number + 1
            text = clean_text(page.get_text())
            method = "text"
            if len(text) < MIN_CHARS_PER_PAGE:
                ocr_text = clean_text(ocr_page(page))
                ocr_pages.append(page_number)
                if len(ocr_text) > len(text):
                    text, method = ocr_text, "ocr"
            pages.append((page_number, text, method))
        page_count = document.page_count
    info = {"page_count": page_count, "pdf_metadata": metadata, "ocr_pages": ocr_pages}
    return pages, info


def extract_html(file_bytes):
    """Return (pages, info) for an HTML report. See extract_pages()."""
    # Given bytes, BeautifulSoup reads the charset from the page's <meta> tag.
    soup = BeautifulSoup(file_bytes, "html.parser")
    for element in soup(NON_TEXT_TAGS):
        element.decompose()
    text = clean_text(soup.get_text("\n"))
    info = {"page_count": None, "pdf_metadata": None, "ocr_pages": []}
    return [(None, text, "html")], info


def extract_pages(file_bytes, file_format):
    """Extract a report's text.

    file_format is the file's extension: "pdf", "htm" or "html" (case and a leading
    dot don't matter).

    Returns (pages, info):
    - pages: list of (page_number, text, method), method being "text" (PDF text
      layer), "ocr" (Tesseract) or "html". page_number is None for HTML.
    - info: values for the documents row: "page_count", "pdf_metadata" (title,
      author, creation/modification dates...; None for HTML), "ocr_pages" (pages that
      went through Tesseract, whichever text was kept) and "extractor_version".
    """
    file_format = file_format.lower().lstrip(".")
    if file_format == "pdf":
        pages, info = extract_pdf(file_bytes)
    elif file_format in ("htm", "html"):
        pages, info = extract_html(file_bytes)
    else:
        raise ValueError(f"Unsupported file format: {file_format!r}")
    info["extractor_version"] = EXTRACTOR_VERSION
    return pages, info


def main():
    path = Path(sys.argv[1])
    pages, info = extract_pages(path.read_bytes(), path.suffix)
    characters = sum(len(text) for _, text, _ in pages)
    print(f"{path.name}: {len(pages)} page(s), {characters:,} characters")
    print(f"page_count={info['page_count']} ocr_pages={info['ocr_pages']}")
    print(f"pdf_metadata={info['pdf_metadata']}")
    print("--- start of text ---")
    print(pages[0][1][:1000])


if __name__ == "__main__":
    main()
