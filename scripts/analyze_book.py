#!/usr/bin/env python3
"""
analyze_book.py - Inspect a PDF or EPUB book and propose section boundaries.

Part of the "book-chapter-splitter" skill. Only dependency: PyMuPDF
    pip install pymupdf

Usage:
    python analyze_book.py BOOK.pdf  [--out-dir DIR] [--level N]
    python analyze_book.py BOOK.epub [--out-dir DIR] [--level N]

What it does (deterministically, no AI judgement involved):
  1. Reads embedded bookmarks (outline) and checks that every bookmark's title
     really appears on the page it points to; proposes corrections when the
     title is found a few pages away.
  2. Finds the printed table of contents, parses "Title .... 45" lines and
     computes the offset between printed page numbers and PDF page numbers
     (using PDF page labels when present, otherwise by locating the titles).
  3. Detects heading candidates (large text / "Chapter N" lines near the top
     of a page, ignoring running headers).
  4. Picks the most reliable source, builds a complete partition of the book
     (front matter, TOC, chapters, back matter, no gaps, no overlaps) and
     writes it as sections.draft.json for review.

Outputs, inside --out-dir (default: ./<book_slug>_work):
    analysis.json          everything detected, for inspection
    sections.draft.json    proposed sections; review, then pass to split_book.py
    <slug>.converted.pdf   EPUB input only: the rendered PDF that all page
                           numbers refer to

All page numbers in the outputs are 1-based PDF page numbers (the number your
PDF viewer shows in its page box), never printed page numbers.
"""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    sys.exit("PyMuPDF is required:  pip install pymupdf")

# Page size used when an EPUB is rendered to PDF (6 x 9 in, a common book
# trim size). split_book.py reads these values from sections.json so the
# rendering, and therefore the page numbers, are identical.
EPUB_LAYOUT = {"width": 432, "height": 648, "fontsize": 11}

# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------


def norm(text):
    """Lowercase, strip accents and punctuation, collapse spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^0-9a-zA-Z]+", " ", text).strip().lower()
    return text


def slugify(text, max_len=60):
    s = norm(text).replace(" ", "_")
    return s[:max_len].strip("_") or "book"


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# Classification of section titles (applied to norm(title)). Order matters:
# "indice analitico" must be recognised as an index before "indice" as a TOC.
KIND_RULES = [
    ("index", r"^(index|subject index|author index|name index|general index|"
              r"indice (analitico|alfabetico|tematico|onomastico|de materias|de autores|de nombres|dei nomi)|"
              r"index des|register|stichwortverzeichnis|sachregister)\b"),
    ("table_of_contents", r"^(table of contents|contents|brief contents|detailed contents|"
                          r"indice general|indice de contenidos?|sumario|contenidos?|"
                          r"table des matieres|sommaire|inhalt|inhaltsverzeichnis|indice generale|sommario)$"),
    ("front_matter", r"^(cover|front cover|portada|cubierta|title page|half title|copyright|"
                     r"creditos|dedication|dedicatoria|epigraph|epigrafe|acknowledg\w*|agradecimientos?|"
                     r"about the authors?|sobre (el|la|los) autor\w*|acerca de\w*|list of (figures|tables|abbreviations)|"
                     r"indice de (figuras|tablas)|abbreviations|abreviaturas)\b"),
    ("preface", r"^(preface|prefacio|prologue|prologo|foreword|avant propos|vorwort|presentacion|"
                r"nota (del|de la) (autor|autora|editor|traductor)\w*|note to the reader)\b"),
    ("introduction", r"^(introduction|introduccion|introduzione|einleitung|einfuhrung)\b"),
    ("part", r"^(part|parte|partie|teil|libro|book)\s+([ivxlcdm]+|\d+|[a-z]+)\b"),
    ("chapter", r"^(chapter|capitulo|cap|chapitre|kapitel|capitolo|tema|unit|unidad|lesson|leccion|lecture)\b"),
    ("epilogue", r"^(epilogue|epilogo|afterword|postface|nachwort|conclusions?|conclusiones|conclusion final)\b"),
    ("appendix", r"^(appendix|appendices|apendices?|anexos?|annex\w*|anhang)\b"),
    ("glossary", r"^(glossary|glosario|glossaire|glossar)\b"),
    ("bibliography", r"^(bibliography|bibliografia|references|referencias|works cited|"
                     r"obras citadas|literatur\w*|sources|fuentes)\b"),
    ("notes", r"^(notes|notas|endnotes|anmerkungen)$"),
]
PART_RULE = dict(KIND_RULES)["part"]

# Lines that look like the start of a chapter-level unit.
CHAPTER_RE = re.compile(
    r"^(chapter|capitulo|chapitre|kapitel|capitolo|part|parte|partie|teil|"
    r"appendix|apendice|anexo|annex|unit|unidad|tema|lesson|leccion)\s+"
    r"([0-9]+|[ivxlcdm]+|[a-z])\b"
)


def classify(title, start, page_count):
    n = norm(title)
    for kind, pattern in KIND_RULES:
        if re.search(pattern, n):
            return kind
    if n in ("indice", "indices"):
        # Spanish/Italian "Índice" alone: TOC near the front, index near the end.
        return "table_of_contents" if start <= max(30, page_count * 0.2) else "index"
    return "chapter"  # titled chapters ("3 The Title", "The Long Road") are the default


# --------------------------------------------------------------------------
# Page facts
# --------------------------------------------------------------------------


def page_lines(page):
    """Text lines of a page as (y0, x0, font size, text), top to bottom."""
    out = []
    d = page.get_text("dict")
    for b in d.get("blocks", []):
        if b.get("type") != 0:
            continue
        for line in b.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = " ".join(s["text"].strip() for s in spans).strip()
            size = round(max(s["size"] for s in spans), 1)
            out.append((line["bbox"][1], line["bbox"][0], size, text))
    out.sort(key=lambda t: (round(t[0]), t[1]))
    return out


def visual_lines(page):
    """Words grouped by visual row (handles right-aligned page numbers that
    PyMuPDF puts in separate blocks). Returns (y, x0, text, last_gap) rows,
    last_gap being the horizontal space before the row's last word."""
    words = page.get_text("words")
    rows = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if rows and abs(rows[-1]["yc"] - yc) < 3:
            rows[-1]["words"].append(w)
        else:
            rows.append({"yc": yc, "words": [w]})
    out = []
    for r in rows:
        ws = sorted(r["words"], key=lambda w: w[0])
        gap = ws[-1][0] - ws[-2][2] if len(ws) > 1 else 0.0
        out.append((r["yc"], ws[0][0], " ".join(w[4] for w in ws), gap))
    return out


def collect_page_facts(doc):
    facts = []
    size_weight = Counter()
    for i, page in enumerate(doc):
        lines = page_lines(page)
        text = page.get_text()
        chars = len(text.strip())
        for _, _, size, t in lines:
            size_weight[size] += len(t)
        h = page.rect.height or 1
        top = [l for l in lines if l[0] < h * 0.45]
        facts.append({
            "page": i + 1,
            "label": page.get_label() if hasattr(page, "get_label") else "",
            "chars": chars,
            "images": len(page.get_images()),
            "lines_top": top[:12],
            "first_line": lines[0][3][:80] if lines else "",
            "top_norm": norm(" ".join(l[3] for l in top)),
        })
    body = size_weight.most_common(1)[0][0] if size_weight else 10.0
    # Prominent text: lines clearly larger than body text. Running headers
    # (which repeat the chapter title in small type) are excluded this way.
    for f in facts:
        f["head_norm"] = norm(" ".join(t for _, _, size, t in f["lines_top"] if size >= body * 1.15))
    return facts, body


def detect_headings(facts, body):
    """Heading candidate per page: big text, or 'Chapter N' lines that are
    not running headers (running headers repeat on many pages)."""
    raw = []
    for f in facts:
        block = []
        for y, x, size, text in f["lines_top"]:
            n = norm(text)
            if not n or len(text) > 120:
                continue
            big = size >= body * 1.25
            chap = bool(CHAPTER_RE.match(n))
            if big or chap:
                block.append((size, text, big))
            elif block:
                break  # heading block ended
            if len(block) >= 3:
                break
        if block:
            raw.append((f["page"], block))

    def key(text):
        toks = norm(text).split()
        if len(toks) >= 3:
            while toks and toks[0].isdigit():
                toks.pop(0)
            while toks and toks[-1].isdigit():
                toks.pop()
        return " ".join(toks)

    repeat = Counter()
    for _, block in raw:
        for _, text, _ in block:
            repeat[key(text)] += 1

    headings = []
    for page, block in raw:
        kept = [(s, t, big) for s, t, big in block if repeat[key(t)] <= 2]
        if not kept:
            continue
        headings.append({
            "page": page,
            "size": max(s for s, _, _ in kept),
            "text": " ".join(t for _, t, _ in kept)[:150],
            "chapter_like": any(CHAPTER_RE.match(norm(t)) for _, t, _ in kept),
        })
    return headings


# --------------------------------------------------------------------------
# Title verification
# --------------------------------------------------------------------------


def title_matches(title, fact, field="head_norm"):
    """Does the title appear on the page? field='head_norm' looks only at
    large-type text (real headings); 'top_norm' at all text in the top part."""
    t = norm(title)
    t = re.sub(r"^(chapter|capitulo|chapitre|kapitel|capitolo)\s+", "", t)
    if not t:
        return False
    hay = fact[field]
    if t in hay:
        return True
    words = [w for w in t.split() if len(w) > 2]
    if not words:
        return t in hay.split()
    tokens = set(hay.split())
    return sum(w in tokens for w in words) / len(words) >= 0.8


def locate(title, page, facts, window=3):
    """Return (status, page).
    ok        title is a heading on that page
    shifted   title is a heading a few pages away (page corrected)
    weak      title only appears in small text on that page (e.g. a running
              header or a book without large headings): plausible, verify
    not_found nowhere nearby"""
    n = len(facts)
    order = [0]
    for d in range(1, window + 1):
        order += [d, -d]
    for d in order:
        p = page + d
        if 1 <= p <= n and title_matches(title, facts[p - 1]):
            return ("ok" if d == 0 else "shifted"), p
    if 1 <= page <= n and title_matches(title, facts[page - 1], "top_norm"):
        return "weak", page
    return "not_found", page


# --------------------------------------------------------------------------
# Sources of structure
# --------------------------------------------------------------------------


def read_outline(doc, facts):
    entries = []
    for level, title, page in doc.get_toc(simple=True):
        title = (title or "").strip()
        if page is None or page < 1:
            entries.append({"level": level, "title": title, "page": None, "status": "no_target"})
            continue
        status, found = locate(title, page, facts)
        entries.append({"level": level, "title": title, "page": found,
                        "bookmark_page": page, "status": status})
    return entries


TOC_KEYWORDS = re.compile(
    r"\b(contents|table of contents|indice|sumario|contenido|table des matieres|"
    r"sommaire|inhalt|inhaltsverzeichnis|sommario)\b")
TOC_LINE = re.compile(r"^(?P<title>.*?[^\s.·…_\-–—])[\s.·…_\-–—]*\s(?P<page>\d{1,4})$")


def parse_toc_page(page):
    entries = []
    width = page.rect.width or 1
    for y, x0, text, gap in visual_lines(page):
        m = TOC_LINE.match(text.strip())
        if not m:
            continue
        title = re.sub(r"[\s.·…_\-–—]+$", "", m.group("title")).strip()
        if len(norm(title)) < 2:
            continue
        # A real TOC line has leaders ("Title ..... 45") or a page number set
        # well apart from the title (right-aligned); body text rarely does.
        leaders = bool(re.search(r"(\.\s?){3,}|[·…_]{2,}", text))
        aligned = leaders or gap > width * 0.08
        entries.append({"title": title, "printed": int(m.group("page")), "x0": round(x0),
                        "aligned": aligned})
    return entries


def find_printed_toc(doc, facts):
    n = len(facts)
    zone = list(range(1, min(n, max(30, int(n * 0.15))) + 1))
    zone += [p for p in range(max(1, int(n * 0.9)), n + 1) if p not in zone]
    parsed = {p: parse_toc_page(doc[p - 1]) for p in zone}
    keyword_pages = [p for p in zone if TOC_KEYWORDS.search(facts[p - 1]["top_norm"])]
    pages = []
    for p in sorted(keyword_pages):
        if len(parsed[p]) < 3 or p in pages:
            continue
        run = [p]
        q = p + 1
        while q in parsed and len(parsed[q]) >= 3:  # TOC continues
            run.append(q)
            q += 1
        pages = run
        break
    if not pages:  # no heading word: accept dense, TOC-shaped pages in the front zone
        def toc_shaped(p):
            es = [e for e in parsed.get(p, []) if e["aligned"] and 1 <= e["printed"] <= n]
            return len(es) >= 8 and len(es) >= 0.6 * len(parsed[p])
        dense = [p for p in zone[:40] if toc_shaped(p)]
        if dense:
            run = [dense[0]]
            while run[-1] + 1 in dense:
                run.append(run[-1] + 1)
            pages = run
    entries = []
    for p in pages:
        entries.extend(parsed[p])
    kept, last = [], -1  # printed numbers must not decrease
    for e in entries:
        if e["printed"] >= last:
            kept.append(e)
            last = e["printed"]
    xs = sorted({round(e["x0"] / 6) for e in kept})
    for e in kept:
        e["level"] = xs.index(round(e["x0"] / 6)) + 1 if xs else 1
        e.pop("x0", None)
        e.pop("aligned", None)
    return pages, kept


def resolve_printed_toc(toc_pages, entries, facts):
    """Map printed page numbers to PDF pages. Returns (method, offset, support)."""
    n = len(facts)
    if not entries:
        return None, None, 0.0
    labels = {}
    for f in facts:
        if f["label"] and f["label"] not in labels:
            labels[f["label"]] = f["page"]
    by_label = [labels.get(str(e["printed"])) for e in entries]
    if labels and sum(x is not None for x in by_label) >= 0.6 * len(entries):
        for e, p in zip(entries, by_label):
            e["page"] = p
        method, offset = "page_labels", None
    else:
        start = (toc_pages[-1] + 1) if toc_pages else 1
        votes = Counter()
        for field in ("head_norm", "top_norm"):  # real headings first, any text as fallback
            for e in entries:
                seen = set()
                for f in facts[start - 1:]:
                    if title_matches(e["title"], f, field):
                        off = f["page"] - e["printed"]
                        if off not in seen and -10 <= off <= 200:
                            votes[off] += 1
                            seen.add(off)
            if votes:
                break
        if not votes:
            return None, None, 0.0
        offset = votes.most_common(1)[0][0]
        method = "offset"
        for e in entries:
            e["page"] = e["printed"] + offset
    ok = 0
    for e in entries:
        if e.get("page") is None or not 1 <= e["page"] <= n:
            e["status"] = "out_of_range"
            continue
        status, found = locate(e["title"], e["page"], facts, window=2)
        e["status"], e["page"] = status, found
        ok += 1 if status in ("ok", "shifted") else 0.5 if status == "weak" else 0
    return method, offset, ok / len(entries)


# --------------------------------------------------------------------------
# Draft construction
# --------------------------------------------------------------------------


def choose_entries(entries, level_override):
    usable = [e for e in entries if e.get("page")]
    if not usable:
        return []
    if level_override:
        return [e for e in usable if e["level"] <= level_override]
    lv1 = [e for e in usable if e["level"] == 1]
    deeper = [e for e in usable if e["level"] >= 2]
    parts = [e for e in lv1 if re.search(PART_RULE, norm(e["title"]))]
    # A root bookmark (the book title, maybe plus a cover) wrapping everything:
    # go one level down. Two "Part" entries are real structure, not a wrapper.
    if len(lv1) <= 2 and deeper and len(parts) < 2:
        shifted = [dict(e, level=e["level"] - 1) for e in usable if e["level"] >= 2]
        return choose_entries(shifted, None)
    if len(parts) >= 2:
        chosen, in_part = [], False
        for e in usable:
            if e["level"] == 1:
                in_part = e in parts
                chosen.append(e)
            elif e["level"] == 2 and in_part:
                chosen.append(e)
        return chosen
    return lv1


def build_sections(entries, page_count, toc_pages, facts):
    warnings = []
    entries = sorted(entries, key=lambda e: e["page"])  # stable sort keeps book order
    groups = []
    for e in entries:
        if groups and groups[-1][0]["page"] == e["page"]:
            groups[-1].append(e)
        else:
            groups.append([e])

    starts = []
    for g in groups:
        non_parts = [e for e in g if classify(e["title"], e["page"], page_count) != "part"]
        if len(g) > 1 and non_parts and len(non_parts) < len(g):
            g = non_parts  # a part heading on the same page as its first chapter
        if len(g) > 1:
            warnings.append(
                f"Page {g[0]['page']}: {len(g)} entries start on the same page "
                f"({'; '.join(e['title'] for e in g)}); merged into one section. "
                "Pages cannot be split between files.")
        title = "; ".join(e["title"] for e in g)
        starts.append({"title": title, "start": g[0]["page"],
                       "status": ",".join(sorted({e.get("status", "?") for e in g}))})

    sections = []
    first = starts[0]["start"] if starts else page_count + 1
    if first > 1:
        front_end = first - 1
        toc_in_front = [p for p in toc_pages if p <= front_end]
        if toc_in_front:
            a, b = toc_in_front[0], toc_in_front[-1]
            if a > 1:
                sections.append({"title": "Front matter", "kind": "front_matter", "start": 1, "end": a - 1})
            sections.append({"title": "Table of contents", "kind": "table_of_contents", "start": a, "end": b})
            if b < front_end:
                sections.append({"title": "Front matter (continued)", "kind": "front_matter",
                                 "start": b + 1, "end": front_end})
        else:
            sections.append({"title": "Front matter", "kind": "front_matter", "start": 1, "end": front_end})

    for i, s in enumerate(starts):
        end = starts[i + 1]["start"] - 1 if i + 1 < len(starts) else page_count
        sections.append({"title": s["title"], "kind": classify(s["title"], s["start"], page_count),
                         "start": s["start"], "end": end, "check": s["status"]})

    for s in sections:
        f = facts[s["start"] - 1]
        s["evidence"] = f["first_line"]
        s["pages"] = s["end"] - s["start"] + 1
    return sections, warnings


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def open_book(path, out_dir, slug):
    """Return (pdf_document, format, epub_layout_or_None, converted_path_or_None)."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        doc = fitz.open(path)
        if doc.needs_pass:
            sys.exit("The PDF is password-protected. Ask the user for an unlocked copy.")
        return doc, "pdf", None, None
    if suffix == ".epub":
        src = fitz.open(path)
        src.layout(**EPUB_LAYOUT)
        toc = src.get_toc(simple=True)
        pdf = fitz.open("pdf", src.convert_to_pdf())
        if toc:
            pdf.set_toc(toc)
        converted = out_dir / f"{slug}.converted.pdf"
        pdf.save(converted, garbage=3, deflate=True)
        return fitz.open(converted), "epub", dict(EPUB_LAYOUT), converted
    sys.exit(f"Unsupported file type: {suffix} (use .pdf or .epub)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("book", type=Path)
    ap.add_argument("--out-dir", type=Path, default=None)
    ap.add_argument("--level", type=int, default=None,
                    help="Use outline/TOC entries down to this level (default: auto, chapter level)")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    book = args.book.resolve()
    if not book.exists():
        sys.exit(f"File not found: {book}")
    slug = slugify(book.stem)
    out_dir = (args.out_dir or Path.cwd() / f"{slug}_work").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        doc, fmt, layout, converted = open_book(book, out_dir, slug)
    except Exception as exc:  # corrupted or DRM-protected files
        sys.exit(f"Could not open the book ({exc}). It may be damaged or DRM-protected.")
    n = doc.page_count
    facts, body = collect_page_facts(doc)
    text_ratio = sum(f["chars"] > 30 for f in facts) / max(n, 1)
    has_labels = any(f["label"] for f in facts)
    headings = detect_headings(facts, body)
    outline = read_outline(doc, facts)
    toc_pages, printed = find_printed_toc(doc, facts)
    toc_method, toc_offset, toc_support = resolve_printed_toc(toc_pages, printed, facts)

    warnings = []
    if text_ratio < 0.5:
        warnings.append(f"Only {text_ratio:.0%} of pages have a text layer: this looks like a scan. "
                        "Run OCR first (e.g. `ocrmypdf --skip-text in.pdf out.pdf`) and analyze the OCR'd file, "
                        "or ask the user for page ranges.")

    # ---- choose the best source --------------------------------------------
    o_with_page = [e for e in outline if e.get("page")]
    o_ok = sum(1 if e["status"] in ("ok", "shifted") else 0.5 if e["status"] == "weak" else 0
               for e in o_with_page)
    o_ratio = o_ok / len(o_with_page) if o_with_page else 0.0
    candidates = []
    if len(o_with_page) >= 3:
        conf = "high" if o_ratio >= 0.8 else "medium" if o_ratio >= 0.5 else "low"
        candidates.append(("outline", o_ratio, conf, outline))
    if len(printed) >= 3 and toc_support > 0:
        conf = "high" if toc_support >= 0.8 else "medium" if toc_support >= 0.5 else "low"
        candidates.append(("printed_toc", toc_support, conf,
                           [e for e in printed if e["status"] != "out_of_range"]))
    # Chapter-like lines ("Capítulo 3") plus big headings ("Prólogo",
    # "Bibliografía"); page 1 is skipped because it is usually the cover.
    chapterish = [h for h in headings
                  if h["page"] > 1 and (h["chapter_like"] or h["size"] >= body * 1.5)]
    if len(chapterish) >= 2:
        candidates.append(("headings", 0.4, "low",
                           [{"level": 1, "title": h["text"], "page": h["page"], "status": "heading"}
                            for h in chapterish]))
    # Prefer the outline unless the printed TOC verifies clearly better.
    candidates.sort(key=lambda c: (c[1] + (0.1 if c[0] == "outline" else 0)), reverse=True)

    if candidates:
        method, _, confidence, entries = candidates[0]
        chosen = choose_entries(entries, args.level)
    else:
        method, confidence, chosen = "none", "low", []
    if not chosen:
        warnings.append("No reliable structure found. The draft is a single section: "
                        "ask the user for chapter page ranges, or inspect pages manually.")
    if chosen:
        sections, w2 = build_sections(chosen, n, toc_pages, facts)
        warnings += w2
    else:
        sections = [{"title": book.stem, "kind": "book", "start": 1, "end": n, "pages": n,
                     "evidence": facts[0]["first_line"] if facts else ""}]

    bad = [s for s in sections if s.get("check") and "not_found" in s["check"]]
    if bad:
        warnings.append(f"{len(bad)} section title(s) were not found on their start page "
                        "(check='not_found'): open those pages and confirm.")
    big = [s for s in sections if s["pages"] > max(60, n * 0.35) and len(sections) > 1]
    for s in big:
        warnings.append(f"'{s['title']}' spans {s['pages']} pages ({s['start']}-{s['end']}): "
                        "it may hide several chapters or back matter (appendices, index).")

    source = {"filename": book.name, "sha256": sha256_of(book), "format": fmt, "page_count": n}
    if layout:
        source["epub_layout"] = layout
    draft = {
        "book_title": doc.metadata.get("title") or book.stem,
        "book_slug": slug,
        "source": source,
        "method": method,
        "confidence": confidence,
        "warnings": warnings,
        "sections": sections,
    }
    analysis = {
        "source": source, "body_font_size": body, "text_layer_ratio": round(text_ratio, 3),
        "has_page_labels": has_labels,
        "page_labels": [f["label"] for f in facts] if has_labels else [],
        "outline": outline,
        "printed_toc": {"pages": toc_pages, "method": toc_method, "offset": toc_offset,
                        "support": round(toc_support, 3), "entries": printed},
        "headings": headings,
    }
    (out_dir / "analysis.json").write_text(json.dumps(analysis, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "sections.draft.json").write_text(json.dumps(draft, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- compact summary ------------------------------------------------------
    print(f"BOOK      {book.name} | format {fmt} | {n} pages | text layer {text_ratio:.0%} | "
          f"page labels {'yes' if has_labels else 'no'}")
    if converted:
        print(f"EPUB      rendered to {converted.name} (all page numbers refer to it)")
    if outline:
        st = Counter(e["status"] for e in outline)
        lv = sorted({e["level"] for e in outline})
        print(f"OUTLINE   {len(outline)} bookmarks, levels {lv[0]}-{lv[-1]}; " +
              ", ".join(f"{k} {v}" for k, v in st.items()))
    else:
        print("OUTLINE   none")
    if printed:
        off = f"offset {toc_offset:+d}" if toc_offset is not None else (toc_method or "unresolved")
        print(f"PRINTED   TOC on pages {toc_pages[0]}-{toc_pages[-1]}, {len(printed)} entries, "
              f"{off}, verified {toc_support:.0%}")
    else:
        print("PRINTED   no printed table of contents detected")
    print(f"HEADINGS  {len(headings)} candidates ({sum(h['chapter_like'] for h in headings)} chapter-like)")
    print(f"DRAFT     method={method} confidence={confidence} sections={len(sections)} -> "
          f"{out_dir / 'sections.draft.json'}")
    print()
    print(f"{'#':>3}  {'pages':>11} {'n':>4}  {'kind':<17} {'check':<10} title  |  first line on start page")
    for i, s in enumerate(sections):
        print(f"{i:>3}  {s['start']:>5}-{s['end']:<5} {s['pages']:>4}  {s['kind']:<17} "
              f"{s.get('check', ''):<10} {s['title'][:45]}  |  {s['evidence'][:45]}")
    if warnings:
        print("\nWARNINGS")
        for w in warnings:
            print(f"- {w}")


if __name__ == "__main__":
    main()
