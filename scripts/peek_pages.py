#!/usr/bin/env python3
"""
peek_pages.py - Print the first lines of chosen pages, to check a boundary.

Usage:
    python peek_pages.py BOOK.pdf 45 46 47        # individual pages
    python peek_pages.py BOOK.pdf 120-125 --lines 4

Page numbers are 1-based PDF page numbers. For an EPUB, pass the
<slug>.converted.pdf written by analyze_book.py so the numbers match.
"""
import argparse
import sys

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    sys.exit("PyMuPDF is required:  pip install pymupdf")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("book")
    ap.add_argument("pages", nargs="+", help="e.g. 12 13 or 40-44")
    ap.add_argument("--lines", type=int, default=6)
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    doc = fitz.open(args.book)
    wanted = []
    for token in args.pages:
        if "-" in token:
            a, b = token.split("-", 1)
            wanted += range(int(a), int(b) + 1)
        else:
            wanted.append(int(token))
    for p in wanted:
        if not 1 <= p <= doc.page_count:
            print(f"--- page {p}: out of range (1-{doc.page_count})")
            continue
        page = doc[p - 1]
        label = page.get_label() if hasattr(page, "get_label") else ""
        lines = [l.strip() for l in page.get_text().splitlines() if l.strip()]
        print(f"--- page {p}" + (f" (printed '{label}')" if label else "") +
              (" [blank]" if not lines else ""))
        for line in lines[: args.lines]:
            print(f"    {line[:100]}")


if __name__ == "__main__":
    main()
