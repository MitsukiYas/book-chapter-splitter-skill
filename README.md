# Book Chapter Splitter

An agent skill that splits a PDF or EPUB book into one PDF per chapter and
structural section (front matter, table of contents, introduction, chapters,
appendices, bibliography, index). It hands back a ZIP with the PDFs, a report,
and everything needed to reproduce the split.

The skill follows the open [Agent Skills](https://agentskills.io) format
(a folder with a `SKILL.md`), so the same folder works in Claude, Claude Code,
the Gemini app and Google Antigravity.

## What you get

```
my_book_split.zip
└── my_book_split/
    ├── 00_front_matter.pdf
    ├── 01_table_of_contents.pdf
    ├── 02_chapter_1_origins.pdf
    ├── ...
    ├── 14_index.pdf
    ├── REPORT.md        files, PDF page ranges, page counts, first line of each section
    ├── sections.json    the boundaries used (edit and re-run to adjust)
    └── split_book.py    the script, so anyone can reproduce the split
```

Guarantees, checked by the script before it reports success:

- Every page of the book is in exactly one file, in reading order: no gaps,
  no overlaps, no lost pages. The only exception is two chapters starting on the
  same page, which you can opt into sharing.
- Each output file is re-opened and its page count verified.
- `sections.json` is tied to the exact file it was made for (SHA-256 and page
  count), so ranges are never applied to a different edition by mistake.
- Each PDF keeps its own bookmarks and gets the section title as its metadata
  title.

## How it works

The work is split between scripts and the model on purpose:

| Step | Who | What |
|---|---|---|
| 1. Analyze | `analyze_book.py` | Finds the structure and writes a draft `sections.draft.json` |
| 2. Review | the model | Checks doubtful boundaries, splits oversized sections, cleans titles |
| 3. Confirm | the model + you | Shows the table of sections and asks before splitting |
| 4. Split | `split_book.py` | Validates, splits, verifies, writes the report and ZIP |
| 5. Deliver | the model | Gives you the ZIP, the table and re-run instructions |

The analyzer tries these sources of structure, most reliable first, and says
which one it used and how confident it is:

1. **Embedded bookmarks**, each checked against the text of the page it points
   to and corrected by up to ±3 pages when the title is found nearby.
2. **The printed table of contents**, with printed page numbers converted to PDF
   page numbers (from PDF page labels, or by locating the chapter titles).
3. **Headings detected on the pages** (large text, "Chapter N" lines), with
   running headers filtered out.
4. **Nothing usable:** one section and a warning, so the model asks you for
   page ranges instead of guessing.

Titles are recognised in English, Spanish, French, German and Italian,
including the Spanish/Italian "Índice" ambiguity (table of contents near the
front, index near the back).

## Requirements

- Python 3.8 or later
- [PyMuPDF](https://pymupdf.readthedocs.io): `pip install pymupdf` (the only dependency)
- An agent that can run commands on the actual file (code execution)

## Repository layout

```
SKILL.md                     instructions the agent follows (the skill itself)
references/structure-rules.md  section kinds and edge cases, read when needed
scripts/analyze_book.py      detect structure, write the draft
scripts/split_book.py        split, verify, report, zip
scripts/peek_pages.py        print the first lines of chosen pages
```

## Installation

The skill's `name` is `book-chapter-splitter`. Several tools require the
skill's folder to have that **same name**, so install it as
`book-chapter-splitter/`, not under this repository's name
(`book-chapter-splitter-skill`).

All the steps below start from a copy of the skill folder:

```bash
git clone https://github.com/MitsukiYas/book-chapter-splitter-skill.git book-chapter-splitter
```

You can delete the `.git` folder and this README inside the copy; they are not
needed by the skill.

### Claude app (claude.ai, desktop and mobile)

1. Turn on code execution: **Settings > Capabilities > Code execution and file
   creation**. On Team and Enterprise plans an admin must allow code execution
   and skills in the organization settings.
2. Make a ZIP whose top level is the skill folder (a `SKILL.md` at the root of
   the ZIP is not recognised):

   ```bash
   zip -r book-chapter-splitter.zip book-chapter-splitter -x '*/.git/*'
   ```

3. Go to **Customize > Skills**, click **+**, then **Create skill > Upload a
   skill**, and choose the ZIP. (Older versions of the app have this under
   Settings > Capabilities > Skills.)
4. Turn the skill on in the list.
5. Upload a book and ask, for example, "Split this book into chapters".

The skill installs PyMuPDF in the sandbox when needed (`pip install pymupdf`).
If your sandbox has no network access for packages, the skill cannot run
there; use Claude Code instead.

### Claude Code

Copy the folder into a skills directory:

- **For you, in every project:** `~/.claude/skills/book-chapter-splitter/`
- **For one project (shared with the team via git):**
  `<project>/.claude/skills/book-chapter-splitter/`

```bash
mkdir -p ~/.claude/skills
cp -r book-chapter-splitter ~/.claude/skills/
pip install pymupdf
```

Then start Claude Code and run `/skills` to check it is listed. It loads
automatically when you ask to split a book, or you can invoke it with
`/book-chapter-splitter`. Running the scripts is a shell command, so Claude
Code asks for permission the first time unless you allow it.

Skills you upload to claude.ai are also synced into recent versions of Claude
Code, so if you did the Claude app setup you may not need to copy anything.

### Gemini app (gemini.google.com)

Uploading skills works on gemini.google.com in a browser and in the Gemini
app on Mac; it is not available with work or school accounts.

1. Make a ZIP with `SKILL.md` **at the root of the ZIP**, not inside a
   subfolder (the opposite of the Claude app), and with no hidden files such
   as `.git`, `.DS_Store` or `__pycache__`, which make the upload fail:

   ```bash
   cd book-chapter-splitter
   zip -r ../book-chapter-splitter-gemini.zip SKILL.md references scripts -x '*/__pycache__/*' '*.pyc' '*.DS_Store'
   ```

   You can also upload the folder itself, as long as it has no hidden files.
2. In Gemini, open the **Skills** page (under Settings, or Customize in the
   sidebar, depending on the version), click **Create**, then **Upload**, and
   choose the ZIP or folder. Upload one skill at a time.
3. Upload a book and ask, for example, "Split this book into chapters".

The skill relies on running its Python scripts with PyMuPDF. If Gemini cannot
run them, the skill falls back to its "Without code execution" instructions:
it explains the steps and gives you the scripts to run on your computer.

### Google Antigravity

Copy the folder into a skills directory:

- **Workspace:** `<workspace>/.agents/skills/book-chapter-splitter/`
  (`.agent/skills/` is also read, for older projects)
- **Global (all workspaces):** `~/.gemini/config/skills/book-chapter-splitter/`
  (older versions use `~/.gemini/antigravity/skills/`)

```bash
mkdir -p ~/.gemini/config/skills
cp -r book-chapter-splitter ~/.gemini/config/skills/
pip install pymupdf
```

The global path has changed between Antigravity versions. If the agent does
not pick the skill up, use the workspace folder, which is the most reliable.
The agent loads the skill when your request matches its description, such as
"split this PDF into chapters".

## Running the scripts by hand

You can use the scripts without any agent:

```bash
pip install pymupdf
python scripts/analyze_book.py "My Book.pdf" --out-dir work
# review work/sections.draft.json, fix boundaries and titles, save as work/sections.json
python scripts/split_book.py "My Book.pdf" --sections work/sections.json --out my_book_split --dry-run
python scripts/split_book.py "My Book.pdf" --sections work/sections.json --out my_book_split --zip
```

Useful options:

- `analyze_book.py --level 2` splits one level deeper (sections instead of
  chapters); `--level 1` keeps only the top level, such as parts.
- `peek_pages.py "My Book.pdf" 118-122` prints the first lines of those pages,
  to check a boundary.
- In `sections.json`, set `"filename"` on a section to choose its file name,
  or `"share_first_page": true` on a chapter that starts on the same page
  as the previous one.

All page numbers are **1-based PDF page numbers** (what a PDF viewer shows in
its page box), never the numbers printed on the pages. For an EPUB, page
numbers refer to the `<slug>.converted.pdf` the analyzer writes.

## Limitations

- **Scanned books** have no text layer. Run OCR first
  (`ocrmypdf --skip-text in.pdf out.pdf`) or give the page ranges yourself.
- **Password-protected PDFs and DRM-protected EPUBs** cannot be processed.
- **Two chapters on one page** cannot be separated at page level: they are
  merged into one file, or the page is included in both if you ask.
- **EPUBs** are rendered at a fixed 6 × 9 in page size, so their page numbers
  differ from any printed edition, and chapters that share an internal file
  start mid-page.
- **Another edition** of the same book needs a new analysis; the split refuses
  a file whose hash differs.
