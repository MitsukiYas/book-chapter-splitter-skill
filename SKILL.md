---
name: book-chapter-splitter
description: Split a PDF or EPUB book into one PDF per chapter and structural section (front matter, table of contents, introduction, chapters, appendices, bibliography, index), with a reproducible Python script and a ZIP of the results. Use whenever the user provides a PDF or EPUB book and asks to split, divide, separate or extract its chapters or sections.
---

# Book Chapter Splitter

Split a book into one PDF per section, in reading order, with no page lost or
duplicated, and hand back a ZIP containing the PDFs, the script and the
boundaries used, so anyone can reproduce or adjust the split.

The work is divided on purpose:
- **Scripts do the mechanical work** (`scripts/`): reading bookmarks, parsing
  the printed table of contents, computing page offsets, splitting, checking.
  Do not rewrite them; run them. Do not read their source either: their
  usage is documented here, and `--help` prints it if you need more.
- **You do the judgement**: decide whether the proposed boundaries make sense,
  fix them, and confirm them with the user.

All page numbers in this workflow are **1-based PDF page numbers** (the number
a PDF viewer shows in its page box), never the numbers printed on the pages.

## Requirements

- Python 3.8+ and PyMuPDF: `pip install pymupdf` (the only dependency).
- A way to run commands on the actual file. If you cannot execute code, go to
  "Without code execution" below. Never claim a split you did not run.

Paths below are relative to this skill's folder; use the real absolute path
in your environment.

## Workflow

### 1. Analyze

```
python scripts/analyze_book.py "<book.pdf|book.epub>" --out-dir "<work_dir>"
```

Work from the real file on disk, never from text pasted into the chat.
The script prints a short summary and writes `<work_dir>/sections.draft.json`
(proposed sections) and `<work_dir>/analysis.json` (everything it found).
For an EPUB it also writes `<slug>.converted.pdf`: every page number refers to
that rendering, so use it with `peek_pages.py`.

It tries these sources in order of reliability and reports which one it used:
1. Embedded bookmarks, each checked against the text of its target page.
2. The printed table of contents, with the printed-to-PDF page offset
   computed from page labels or by locating the titles.
3. Chapter-like headings detected on the pages (low confidence).
4. Nothing usable: a single section, and a warning.

### 2. Review the draft

Read the summary table and warnings. Check, and fix in the JSON when wrong:

- **Granularity.** Default is chapter level. If the user wanted parts or
  sub-sections, re-run with `--level 1`, `--level 2`, etc.
- **`check` column.** `ok` = title found on its start page; `shifted` =
  bookmark was off by a few pages and was corrected; `weak` = title appears
  only in small text there (maybe a running header), verify; `not_found` =
  verify that page yourself; `heading` = detected from page text only,
  verify a sample.
- **Boundaries you doubt.** Look at the pages around them:
  `python scripts/peek_pages.py "<pdf>" 118-122`
- **Oversized sections** (the script warns): they often hide appendices,
  notes or the index inside the last chapter. Split them.
- **Back matter.** Bibliography, glossary, notes and index should be separate
  sections when the book has them.
- **Titles and kinds.** Clean up titles (they become file names). See
  `references/structure-rules.md` for kinds and edge-case rules: part
  divider pages, two chapters on one page, blank pages, "Índice" meaning
  TOC or index, scanned books.

Save the corrected file as `<work_dir>/sections.json`. Keep it a complete
partition: first section starts at page 1, last ends at the last page, each
section starts right after the previous one ends. `split_book.py` refuses
anything else and says exactly what is wrong.

### 3. Confirm with the user

Show the user the table (number, title, PDF page range, page count) and the
method/confidence, then ask whether to proceed or what to change.
Skip the question only if the user asked you not to ask, or confidence is
`high` and there are no warnings; in that case still show the table in your
final answer.

### 4. Split, verify, package

```
python scripts/split_book.py "<book>" --sections "<work_dir>/sections.json" --out "<book_slug>_split" --dry-run
python scripts/split_book.py "<book>" --sections "<work_dir>/sections.json" --out "<book_slug>_split" --zip
```

The script checks the file's SHA-256 and page count against `sections.json`,
validates the partition, writes one PDF per section (with its own bookmarks
and title metadata), re-opens every file to verify its page count, checks the
total, writes `REPORT.md`, copies `split_book.py` and `sections.json` into the
folder and creates `<book_slug>_split.zip` with a single top-level folder.

If it stops with an error, fix `sections.json` and run again; do not edit the
script to get around a check.

### 5. Deliver

Give the user the ZIP in whatever way your environment supports (attachment,
download link, or its path on disk). Then, in the user's language:
- a table of files with PDF page ranges and page counts (from `REPORT.md`);
- the method and confidence, and any boundary you were unsure about;
- how to re-run: `pip install pymupdf`, then
  `python split_book.py "<book>" --sections sections.json` inside the folder.

## Without code execution

If you cannot run code or cannot access the file, say so plainly. Then give
the user the `scripts/` folder (or its contents) and these steps to run
locally: install PyMuPDF, run `analyze_book.py`, send you its printed
summary, and you will review the draft with them (step 2) before they run
`split_book.py`. Do not guess page ranges from memory or from the book's
title.

## Gotchas

- **Printed page ≠ PDF page.** A TOC entry "45" is often PDF page 61. Never
  slice by printed numbers; the scripts already convert them.
- **Scanned books** have no text layer: the analysis warns about it. Run OCR
  first (`ocrmypdf --skip-text in.pdf out.pdf`) or ask the user for ranges.
- **Password-protected PDFs and DRM-protected EPUBs** cannot be processed.
  Tell the user; do not try to remove the protection.
- **Another edition = other ranges.** `split_book.py` refuses a file whose
  hash differs; re-analyze instead of forcing.
- **Large books.** Do not read the whole text into your context; rely on the
  summary, `analysis.json` and `peek_pages.py` for specific pages.
