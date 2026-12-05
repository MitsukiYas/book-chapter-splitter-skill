# Structure rules and edge cases

Read this when reviewing `sections.draft.json` and something is unusual.

## Section kinds

Use these values for `kind` (informational; file names come from `title`):

| kind | Typical titles (EN / ES / FR / DE) |
|---|---|
| front_matter | Cover, Title page, Copyright, Dedication, Acknowledgements / Portada, Créditos, Dedicatoria, Agradecimientos |
| table_of_contents | Contents, Table of Contents / Índice, Índice general, Sumario / Table des matières, Sommaire / Inhalt |
| preface | Preface, Foreword, Prologue / Prefacio, Prólogo, Presentación / Avant-propos / Vorwort |
| introduction | Introduction / Introducción / Introduction / Einleitung |
| part | Part I / Parte I / Partie I / Teil I |
| chapter | Chapter 3, 3 Title, any titled chapter / Capítulo / Chapitre / Kapitel |
| epilogue | Epilogue, Afterword, Conclusions / Epílogo, Conclusiones |
| appendix | Appendix A / Apéndice, Anexo / Annexe / Anhang |
| glossary | Glossary / Glosario / Glossaire / Glossar |
| bibliography | Bibliography, References / Bibliografía, Referencias / Literatur |
| notes | Notes, Endnotes / Notas |
| index | Index / Índice analítico, Índice alfabético, Índice onomástico / Register |

**"Índice" in Spanish (and "Indice" in Italian) usually means the table of
contents.** It means the alphabetical index only when qualified ("analítico",
"alfabético", "temático", "onomástico") or when it sits at the end of the
book. The analyzer decides by position; double-check it. French books often
put the "Table des matières" at the **end**.

## Boundary rules

1. **Partition.** Every page belongs to exactly one section; sections are in
   reading order. Ranges are inclusive and 1-based.
2. **Blank pages** between chapters go to the preceding section (a section
   ends on the page before the next one starts).
3. **Part divider pages** ("Part II — Methods" alone on a page, sometimes with
   a blank verso) become their own `part` section. If the part title is on the
   same page as its first chapter, drop the part section and keep the chapter.
4. **Two sections starting on the same page.** Page-level splitting cannot
   separate them. Default: merge them into one section titled "A; B" (the
   analyzer does this and warns). If the user prefers separate files, the
   second section can set `"share_first_page": true`; that page then appears
   in both files, and the report shows it as shared.
5. **Front matter** before the first detected section is kept, never
   dropped: front matter, then the table of contents (if found), then the
   rest of the front matter.
6. **Back matter** (notes, bibliography, appendices, glossary, index) gets its
   own sections. If the last chapter is suspiciously long, check its last
   pages with `peek_pages.py`.
7. **Granularity.** Default = chapter level. A single root bookmark holding
   the whole book is skipped automatically. When level 1 consists of parts,
   the parts become divider sections and their chapters are used.
8. **Per-chapter notes or bibliographies** that follow each chapter stay
   with that chapter.

## Hard cases

- **Scanned book (no text layer).** Run OCR first:
  `ocrmypdf --skip-text input.pdf input_ocr.pdf`, then analyze and split the
  OCR'd file (sections.json is tied to the file it was made from). If OCR is
  not available, ask the user for the chapter start pages.
- **Wrong bookmarks.** The analyzer checks each bookmark title against its
  target page and searches ±3 pages. `not_found` usually means the bookmark
  title differs from the printed heading, or the bookmark is wrong; verify.
- **No bookmarks, no printed TOC, no clear headings** (e.g. novels with
  untitled chapters or decorative headings): ask the user for start pages,
  or look for large text with `peek_pages.py` across a range.
- **EPUB.** Page numbers refer to `<slug>.converted.pdf`, rendered at a fixed
  6 × 9 in page size. Each internal EPUB file starts on a new page, but when
  one file holds several chapters (the TOC points to `file.xhtml#anchor`),
  the next chapter starts mid-page: the renderer ignores CSS page breaks.
  The analyzer then merges those chapters and warns. If the user wants them
  apart, set `"share_first_page": true` on the second one (that page goes in
  both files). Fixed-layout EPUBs may render poorly; DRM-protected ones
  cannot be opened.
- **Very large books.** Never paste the full text into the conversation;
  work from the summary, `analysis.json` and specific pages.

## File names

Generated as `NN_<title_slug>.pdf`: zero-padded index (so files sort in book
order), title converted to lowercase ASCII with underscores, at most 60
characters, Windows reserved names avoided, duplicates suffixed `_2`, `_3`.
Set `"filename"` on a section to override.
