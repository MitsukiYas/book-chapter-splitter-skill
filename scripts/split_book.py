#!/usr/bin/env python3
"""
split_book.py - Split a PDF or EPUB book into one PDF per section.

Part of the "book-chapter-splitter" skill, and copied into every output
folder so the split can be reproduced. Only dependency: PyMuPDF
    pip install pymupdf

Usage:
    python split_book.py BOOK.pdf --sections sections.json [--out DIR] [--zip] [--dry-run] [--force]

sections.json (produced by analyze_book.py, reviewed by a person or model):
{
  "book_title": "My Book",
  "book_slug": "my_book",
  "source": {"filename": "My Book.pdf", "sha256": "...", "format": "pdf", "page_count": 312,
             "epub_layout": {"width": 432, "height": 648, "fontsize": 11}},   # EPUB only
  "sections": [
    {"title": "Front matter",      "kind": "front_matter",      "start": 1,  "end": 6},
    {"title": "Table of contents", "kind": "table_of_contents", "start": 7,  "end": 8},
    {"title": "Chapter 1 Origins", "kind": "chapter",           "start": 9,  "end": 30},
    {"title": "Chapter 2 Methods", "kind": "chapter",           "start": 30, "end": 51,
     "share_first_page": true},                                   # optional, see below
    ...
  ]
}

Rules enforced before anything is written:
  * Page numbers are 1-based PDF page numbers, ranges are inclusive.
  * The first section starts on page 1, the last ends on the last page,
    every section starts right after the previous one ends: no gaps, no
    overlaps. The only exception is "share_first_page": true, which lets a
    section start on the previous section's last page (two chapters on one
    page); that page is then included in both files.
  * The input file must match source.sha256 and source.page_count, so the
    ranges are never applied to a different edition by mistake (--force
    skips the hash check only).

Optional per-section keys: "filename" (overrides the generated name).
Other keys (kind, check, evidence, pages...) are informational and ignored.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
import unicodedata
import zipfile
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    sys.exit("PyMuPDF is required:  pip install pymupdf")

WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                    *(f"lpt{i}" for i in range(1, 10))}


def slugify(text, max_len=60):
    """ASCII, lowercase, underscores; safe on Windows, macOS and Linux."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower()
    text = text[:max_len].rstrip("_") or "section"
    return text + "_" if text in WINDOWS_RESERVED else text


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fail(msg):
    sys.exit(f"ERROR: {msg}")


def open_source(book, source):
    if book.suffix.lower() == ".epub":
        layout = source.get("epub_layout")
        if not layout:
            fail("EPUB input needs source.epub_layout in sections.json (written by analyze_book.py).")
        epub = fitz.open(book)
        epub.layout(**layout)
        toc = epub.get_toc(simple=True)
        doc = fitz.open("pdf", epub.convert_to_pdf())
        if toc:
            doc.set_toc(toc)
        return doc
    doc = fitz.open(book)
    if doc.needs_pass:
        fail("The PDF is password-protected.")
    return doc


def validate(sections, page_count):
    if not sections:
        fail("sections.json has no sections.")
    for i, s in enumerate(sections):
        for k in ("title", "start", "end"):
            if k not in s:
                fail(f"Section {i} has no '{k}'.")
        if not (isinstance(s["start"], int) and isinstance(s["end"], int)):
            fail(f"Section {i} ('{s['title']}'): start/end must be integers.")
        if s["start"] > s["end"]:
            fail(f"Section {i} ('{s['title']}'): start {s['start']} > end {s['end']}.")
    if sections[0]["start"] != 1:
        fail(f"First section starts on page {sections[0]['start']}, not 1: pages 1-"
             f"{sections[0]['start'] - 1} would be lost. Add a front-matter section.")
    if sections[-1]["end"] != page_count:
        fail(f"Last section ends on page {sections[-1]['end']} but the book has {page_count} pages.")
    for prev, cur in zip(sections, sections[1:]):
        if cur["start"] == prev["end"] + 1:
            continue
        if cur["start"] == prev["end"] and cur.get("share_first_page"):
            continue
        if cur["start"] > prev["end"] + 1:
            fail(f"Gap: pages {prev['end'] + 1}-{cur['start'] - 1} between '{prev['title']}' "
                 f"and '{cur['title']}' belong to no section.")
        fail(f"Overlap: '{cur['title']}' starts on page {cur['start']} but '{prev['title']}' "
             f"ends on page {prev['end']}. If two sections really share a page, set "
             f"\"share_first_page\": true on the second one.")


def filenames(sections):
    width = max(2, len(str(len(sections) - 1)))
    used, names = set(), []
    for i, s in enumerate(sections):
        base = Path(s["filename"]).stem if s.get("filename") else f"{i:0{width}d}_{slugify(s['title'])}"
        name, k = base, 2
        while name.lower() in used:
            name = f"{base}_{k}"
            k += 1
        used.add(name.lower())
        names.append(name + ".pdf")
    return names


def sub_toc(toc, start, end):
    """Bookmarks that fall inside [start, end], re-based and re-levelled."""
    inner = [(lvl, title, p - start + 1) for lvl, title, p in toc if p and start <= p <= end]
    if not inner:
        return []
    base = min(l for l, _, _ in inner)
    out, prev = [], 0
    for lvl, title, p in inner:
        lvl = min(lvl - base + 1, prev + 1)  # PyMuPDF requires no level jumps
        out.append([lvl, title, p])
        prev = lvl
    return out


def first_line(doc, page_no):
    text = doc[page_no - 1].get_text().strip().splitlines()
    return text[0].strip()[:70] if text else "(no text)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("book", type=Path, help="The original .pdf or .epub")
    ap.add_argument("--sections", type=Path, default=Path(__file__).with_name("sections.json"))
    ap.add_argument("--out", type=Path, default=None, help="Output folder (default: ./<book_slug>_split)")
    ap.add_argument("--zip", action="store_true", help="Also write <out>.zip with one top-level folder")
    ap.add_argument("--dry-run", action="store_true", help="Validate and print the plan, write nothing")
    ap.add_argument("--force", action="store_true", help="Skip the SHA-256 check (page count is still checked)")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    book = args.book.resolve()
    if not book.exists():
        fail(f"Book not found: {book}")
    if not args.sections.exists():
        fail(f"Sections file not found: {args.sections}")
    plan = json.loads(args.sections.read_text(encoding="utf-8"))
    source = plan.get("source", {})
    sections = plan.get("sections", [])

    expected_hash = source.get("sha256")
    if expected_hash and not args.force and sha256_of(book) != expected_hash:
        fail("This file is not the one sections.json was made for (SHA-256 differs). "
             "Re-run analyze_book.py on it, or use --force if you are sure the pages are identical.")

    doc = open_source(book, source)
    n = doc.page_count
    if source.get("page_count") and source["page_count"] != n:
        fail(f"sections.json expects {source['page_count']} pages, the file has {n}.")
    validate(sections, n)
    names = filenames(sections)

    slug = plan.get("book_slug") or slugify(book.stem)
    out = (args.out or Path.cwd() / f"{slug}_split").resolve()

    print(f"{book.name}: {n} pages -> {len(sections)} files in {out}")
    for name, s in zip(names, sections):
        print(f"  {s['start']:>5}-{s['end']:<5} {name}")
    if args.dry_run:
        print("Dry run: nothing written.")
        return

    out.mkdir(parents=True, exist_ok=True)
    # A previous run into this folder (it has a REPORT.md) may have left
    # section PDFs under names no longer in sections.json: remove them so
    # the folder only holds this split. Other folders are never cleaned.
    if (out / "REPORT.md").exists():
        keep = {nm.lower() for nm in names}
        for f in sorted(out.glob("*.pdf")):
            if re.match(r"^\d+_", f.name) and f.name.lower() not in keep:
                f.unlink()
                print(f"  removed stale file from a previous run: {f.name}")
    toc = doc.get_toc(simple=True)
    rows, total = [], 0
    for name, s in zip(names, sections):
        part = fitz.open()
        part.insert_pdf(doc, from_page=s["start"] - 1, to_page=s["end"] - 1)
        try:
            part.set_toc(sub_toc(toc, s["start"], s["end"]))
        except Exception:
            pass  # bookmarks are a bonus, never a reason to fail
        part.set_metadata({**{k: v for k, v in doc.metadata.items() if isinstance(v, str)},
                           "title": s["title"], "subject": plan.get("book_title", "")})
        part.save(out / name, garbage=4, deflate=True)
        part.close()

        check = fitz.open(out / name)  # verify what was actually written
        expected = s["end"] - s["start"] + 1
        if check.page_count != expected or (out / name).stat().st_size == 0:
            fail(f"{name}: expected {expected} pages, got {check.page_count}.")
        check.close()
        total += expected
        rows.append((name, s, expected, first_line(doc, s["start"])))

    shared = sum(1 for s in sections[1:] if s.get("share_first_page"))
    if total - shared != n:
        fail(f"Page total {total} (minus {shared} shared) does not equal {n}.")

    # Make the folder self-contained and reproducible.
    if Path(__file__).resolve() != (out / "split_book.py").resolve():
        shutil.copy2(__file__, out / "split_book.py")
    if args.sections.resolve() != (out / "sections.json").resolve():
        shutil.copy2(args.sections, out / "sections.json")

    book_hash = expected_hash if expected_hash and not args.force else sha256_of(book)
    lines = [f"# {plan.get('book_title', book.stem)} — split report", "",
             f"Source: `{book.name}` ({n} pages, SHA-256 `{book_hash[:16]}…`)", "",
             "| File | PDF pages | Pages | First line of first page |", "|---|---|---|---|"]
    for name, s, cnt, fl in rows:
        fl = fl.replace("|", "/")
        lines.append(f"| {name} | {s['start']}–{s['end']} | {cnt} | {fl} |")
    lines += ["", f"Total: {total} pages ({shared} shared) = {n} pages in the book.", "",
              "## Re-run", "", "```", "pip install pymupdf",
              f'python split_book.py "{book.name}" --sections sections.json --out {out.name}', "```", "",
              "To change a boundary, edit `start`/`end` in sections.json and run again.", ""]
    (out / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")

    if args.zip:
        zpath = out.with_name(out.name + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            # Only this run's files, never leftovers that happen to be in the folder.
            for fname in [*names, "REPORT.md", "sections.json", "split_book.py"]:
                z.write(out / fname, f"{out.name}/{fname}")
        print(f"ZIP: {zpath}")

    print(f"OK: {len(rows)} files, {total} pages, verified. Report: {out / 'REPORT.md'}")
    for name, s, cnt, fl in rows:
        print(f"  {name:<50} {cnt:>4} p  | {fl[:45]}")


if __name__ == "__main__":
    main()
