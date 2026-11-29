"""Index-page parser: turns the segmented tables of an index file into records.

Page classes, row classes and entry blocks follow the master prompt, section 5
(INDEX FILES).  Every source line receives exactly one class so that the
coverage check (section 14) can account for it; every exclusion (page
furniture, images, drawings) is logged per page.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import cast

import pymupdf

import pdf_source as ps

# Arabic ordinals as sub-topic labels: simple (أولاً … عاشراً), compound (حادي عشر … تاسع عشر) and tens
# (العشرون، الحادي والعشرون …), with or without the article and tanween, followed by «/» or «:» as printed
_ORD_UNIT = r"(?:أول|ثان|ثالث|رابع|خامس|سادس|سابع|ثامن|تاسع|عاشر|حادي)(?:اً|ًا|ا|ياً|يًا|يا|ي)?"
_ORD_TENS = r"(?:عشر|ثلاث|أربع|خمس|ست|سبع|ثمان|تسع)(?:ون|ين)"  # العشرون / وعشرين …
_ORD = rf"(?:(?:ال)?{_ORD_UNIT}(?:\s+عشر(?:اً|ًا|ا)?|\s+و\s*(?:ال)?{_ORD_TENS})?|(?:ال)?{_ORD_TENS})"
RE_ORDINAL_LINE = re.compile(rf"^(?P<ord>{_ORD})\s*(?P<sep>[/:])\s*(?P<rest>.*)$")
RE_LETTER = re.compile(r"^حرف\s*\(\s*(?P<letter>[ء-يـ]{1,2})\s*\)\s*:?\s*$")  # «حرف (أ)» or «حرف (أ):»
RE_HEADER = {"المبدأ", "الرقم", "ص"}
# a ruling reference: (prefix/number/year); the prefix is one letter, or two letters joined by «/» («د/س»), and the
# number may follow the prefix after «/», a space, or directly («(أ/س2272/1437)»)
# The number is a digit group, a range («2771-2893») or several groups joined by «،» («(أ/3147، 2554/1441)»),
# optionally led by letter groups and followed by further «/» groups (a ruling number of another series:
# «(هـ/هـ37/ت/4/1422)», «(أ/ط101/158/1439)», «(ب/ط/ت/2/1440)», «(ب/س223/2/1433)»); the year may carry the Hijri «هـ»
# («(ب/183/1441هـ)»). A ruling cited without a facet letter prints a plain number («(444/1439)»).
_REF_LETTER = r"[ء-ي]ـ?"
_REF_DIGITS = r"[0-9]+(?:\s*[-،]\s*[0-9]+)*"
_REF_NUMBER = rf"(?:{_REF_LETTER}\s*/\s*)*{_REF_DIGITS}(?:\s*/\s*(?:{_REF_LETTER}|[0-9]+))*"
RE_REF = re.compile(rf"\(\s*(?:(?P<prefix>{_REF_LETTER}(?:\s*/\s*{_REF_LETTER})?)\s*(?:/\s*|\s+)?(?P<num>{_REF_NUMBER})|(?P<plain>[0-9]+))"
                    rf"\s*/\s*(?P<year>[0-9]{{3,4}})\s*(?:هـ)?\s*\)")
# a reference wrapped over two lines of its cell: the opening part ends one line, the closing part begins the next
RE_REF_OPEN = re.compile(r"\([^()]*$")
RE_REF_CLOSE = re.compile(r"^[^()]*\)")
RE_SEE_ALSO = re.compile(r"^راجع\s*:")
RE_NUMBER_LIST = re.compile(r"^[0-9]+(?:\s*،\s*[0-9]+)*\s*،?\s*$")
BULLET = "•"
# an index cell is one paragraph: a semicolon or comma at a line end is a layout wrap (revision of 03/11/2026)
SENTENCE_END = set(".:!؟")
PAGE_CLASSES = {"cover", "cataloging", "basmala", "half_title", "divider", "blank", "index_summary", "index_detailed", "principle", "other"}


@dataclass
class SourceLine:
    page: int
    row: int | None
    col: int | None
    k: int
    text: str
    bold: float
    gap_spaces: int
    unresolved: int
    cls: str = "unclassified"
    note: str = ""
    tatweel_removed: int = 0
    # geometry of a table-cell line, for the wrap test (None outside a cell): the room left between the line's end
    # (its left end: the text runs right to left) and the cell's left rule, and the width the line's opening glyph
    # and one space would take at the end of the line before it
    room: float | None = None
    lead: float | None = None
    # the line's box on its page (x0, y0, x1, y1), for the second reader's words of this line (cross-check)
    box: tuple[float, float, float, float] | None = None

    @property
    def loc(self) -> str:
        if self.row is None:
            return f"page[{self.page}]:L{self.k}"
        return f"page[{self.page}]:r{self.row}:c{self.col}:L{self.k}"


@dataclass
class RulingRef:
    ref_ar: str
    prefix_ar: str
    number: str
    year_hijri: str
    loc: str


@dataclass
class Hierarchy:
    letter: str | None = None
    letter_label: str | None = None
    topic: str | None = None
    subtopic_label: str | None = None
    subtopic_title: str | None = None


@dataclass
class EntryBlock:
    """One block of the detailed index (a facet of one or more principles)."""

    page: int
    row: int
    kind: str  # entry | sibling | continuation | see_also
    hierarchy: Hierarchy
    opener_lines: list[SourceLine] = field(default_factory=list)
    title_lines: list[SourceLine] = field(default_factory=list)
    wording_lines: list[SourceLine] = field(default_factory=list)
    reference_lines: list[SourceLine] = field(default_factory=list)
    number_lines: list[SourceLine] = field(default_factory=list)
    label_lines: list[SourceLine] = field(default_factory=list)
    title_ar: str | None = None
    title_basis: str = "none"
    wording_paragraphs: list[str] = field(default_factory=list)
    paragraph_references: list[list[int]] = field(default_factory=list)  # per paragraph: indices into references it closes with
    paragraph_locs: list[list[str]] = field(default_factory=list)  # per paragraph: locations of its wording lines
    wrap_joins: list[str] = field(default_factory=list)
    reference_separations: list[str] = field(default_factory=list)  # wording lines whose trailing reference was separated
    references: list[RulingRef] = field(default_factory=list)
    numbers: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    see_also_text: str | None = None
    continues_block: int | None = None  # index of the block whose title this one shares
    issues: list[str] = field(default_factory=list)

    @property
    def loc(self) -> str:
        return f"page[{self.page}]:r{self.row}"


@dataclass
class TopicRecord:
    letter: str
    letter_label: str
    title_ar: str
    page: int
    row: int
    outline: list[str] = field(default_factory=list)
    outline_locs: list[str] = field(default_factory=list)
    title_loc: str = ""
    subtopics: list[dict] = field(default_factory=list)  # {label, title, loc}


@dataclass
class LetterRecord:
    letter: str
    label: str
    page: int
    row: int
    loc: str
    topics: list[TopicRecord] = field(default_factory=list)


@dataclass
class IndexParse:
    file: str
    page_classes: dict[int, str]
    lines: list[SourceLine]
    letters: list[LetterRecord]
    blocks: list[EntryBlock]
    summary_rows: list[dict]  # {page, row, letter_label, topics_text, locs}
    detailed_tables: dict[int, list[list[list[str]]]]  # page -> rows -> cells -> lines
    summary_tables: dict[int, list[list[list[str]]]]
    page_labels: dict[int, str]
    issues: list[dict]
    glyph_status: dict[str, int] = field(default_factory=dict)
    unresolved_glyphs: list = field(default_factory=list)
    page_apparatus: dict[int, dict] = field(default_factory=dict)  # per page: images, drawings, bands
    font_objects: list[dict] = field(default_factory=list)
    summary_coverage: dict = field(default_factory=dict)  # letters fully/partially covered by the detailed pages
    tatweel_removed: int = 0
    # other ruled index tables of the file (rulings, decisions, instruments indexes), read verbatim:
    # [{page, headings: [text], header: [cell text] | None, rows: [[cell text]], row_locs: [loc]}]
    table_pages: list[dict] = field(default_factory=list)


def _strip_bullet(text: str) -> str:
    t = text.strip()
    if t.startswith(BULLET):
        t = t[1:].strip()
    return t


# a title marker: the bullet, or a dash (hyphen or en dash) followed by a space
RE_TITLE_MARKER = re.compile(r"^\s*(?:•|[-–]\s)")
TITLE_MAX_LINES = 4  # a title wraps over at most this many lines before its closing colon


def _strip_marker(text: str) -> str:
    return re.sub(r"^\s*(?:•|[-–])\s*", "", text).strip()


def _ends_with_colon(text: str) -> bool:
    return text.rstrip().endswith(":")


def opener_end(texts: list[str], i: int) -> int | None:
    """Index of the last line of the sub-topic opener that starts at line i: the first line ending with «:», or a
    line ending with «.» that is followed directly by a title (an opener printed as a closed sentence,
    «سابعاً/ مدة العقد.», above its own bullet title «• أثر ...:»). A title is a marker line whose run closes with
    «:» within a few lines; a marker line whose run closes as a sentence is a dash item of the wording, so the
    ordinal sentence above it is not ended there. None when the opener never closes."""
    for j in range(i, len(texts)):
        t = texts[j].rstrip()
        if t.endswith(":"):
            return j
        if t.endswith(".") and j + 1 < len(texts) and _title_run_follows(texts, j + 1):
            return j
    return None


def _title_run_follows(texts: list[str], k: int) -> bool:
    """Line k opens a title: a marker line whose run (it and its wrapped lines, at most TITLE_MAX_LINES) ends with
    «:» before any line closes as a sentence."""
    if not RE_TITLE_MARKER.match(texts[k]):
        return False
    for q in range(k, min(len(texts), k + TITLE_MAX_LINES)):
        t = texts[q].rstrip()
        if t.endswith(":"):
            return True
        if t.endswith(".") or (q > k and RE_TITLE_MARKER.match(texts[q])):
            return False
    return False


def outline_wraps(prev_text: str, prev_bold: float, text: str, bold: float) -> bool:
    """A line of a full-width topic cell continues the outline item printed just above it in the same cell when
    that item has not closed (no sentence end), the line opens no unit of its own, and it is set in the same weight
    (a topic title is set in the title font)."""
    return _is_wrap(prev_text, text) and abs(prev_bold - bold) < 0.5


def title_source(blocks: list, block) -> int | None:
    """For a row printed without a title or sub-topic opener (and not below a dashed rule), the index of the block
    whose heading it takes: the nearest block above it in the same block chain (same letter, topic and sub-topic)
    that carries a heading. Headings are printed in reading order, so that is the dash sub-heading when one stands
    between the row and its bullet title, else the bullet title, else the sub-topic line; a row that took a heading
    passes it on. One rule for every kind of row (a dash item, a «راجع» row, a plain sentence). None when no block
    of the chain above it has a heading (its heading is then the first sentence of its wording, as before)."""
    if block.title_ar is not None or block.opener_lines or not block.wording_lines or not blocks:
        return None
    section = (block.hierarchy.letter, block.hierarchy.topic, block.hierarchy.subtopic_title)
    for k in range(len(blocks) - 1, -1, -1):
        b = blocks[k]
        if (b.hierarchy.letter, b.hierarchy.topic, b.hierarchy.subtopic_title) != section:
            break
        if b.title_ar is not None:
            return k
    return None


def classify_page(table: ps.Table | None, lines: list[ps.Line], declared: str | None = None, has_images: bool = False,
                  has_drawings: bool = False) -> str:
    """Page class of the fixed vocabulary (master prompt, section 5).  A page without
    a text layer (only a hidden folio at most) takes the class declared for it in the
    configuration, checked against what the page carries: a cover, half-title or
    divider must carry an image or a drawing, a blank page neither."""
    texts = [l.text for l in lines]
    if table is not None and not any(c.lines for r in table.rows for c in r.cells):
        table = None  # a ruled frame with no text in any cell (e.g. an empty box left by an editor) is a drawing
    if table is None:
        if any("رقم الإيداع" in t or "ردمك" in t for t in texts):
            return "cataloging"
        if all(t.isdigit() for t in texts):
            if declared in ("cover", "basmala", "half_title", "divider") and (has_images or has_drawings):
                return declared
            if declared == "blank" and not (has_images or has_drawings):
                return declared
            if declared is None and not texts and not has_images and not has_drawings:
                return "blank"
            return "other"
        return "other"
    first_cells = [c.text_lines for r in table.rows[:1] for c in r.cells]
    header = {t for cell in first_cells for t in cell}
    if header & RE_HEADER and len(header & RE_HEADER) >= 2:
        return "index_detailed"
    if table.rows and all(len(r.cells) == 2 for r in table.rows) and all(
        any(RE_LETTER.match(t) for t in r.cells[0].text_lines) for r in table.rows if any(c.lines for c in r.cells)
    ):
        return "index_summary"
    entry_rows = [r for r in table.rows if len(r.cells) == 3 and r.cells[1].lines]
    if entry_rows and all(RE_NUMBER_LIST.match(" ".join(r.cells[1].text_lines)) for r in entry_rows):
        return "index_detailed"
    if any("رقم الإيداع" in t or "ردمك" in t for t in texts):
        return "cataloging"
    filled = [r for r in table.rows if sum(1 for c in r.cells if c.lines) >= 2]
    if len(filled) >= 2:
        return "index_table"  # another ruled index of the file (rulings, decisions, instruments): read verbatim
    return "other"


def _page_apparatus(page: pymupdf.Page, table: ps.Table | None) -> dict:
    """Images and non-ruling drawings of a page, classed by position (header band, footer band, body)."""
    h = page.rect.height
    images = []
    for info in page.get_images(full=True):
        for r in page.get_image_rects(info[0]):
            images.append({"bbox": [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)], "band": _band(r, h, table)})
    drawings = 0
    bands = {"header": 0, "footer": 0, "body": 0}
    for d in page.get_drawings():
        r = d.get("rect")
        if r is None:
            continue
        if table is not None and table.y0 - 2 <= r.y0 and r.y1 <= table.y1 + 2 and (r.width < 1.5 or r.height < 1.5):
            continue  # a table ruling
        drawings += 1
        bands[_band(r, h, table)] += 1
    out = {"images": images, "drawings": drawings, "drawing_bands": bands}
    off_page = ps.off_page_glyphs(page)
    if off_page:
        out["glyphs_outside_page"] = off_page  # text drawn beyond the visible page box: not read
    return out


def _band(r, page_height: float, table: ps.Table | None) -> str:
    if table is not None:
        if r.y1 <= table.y0 + 1:
            return "header"
        if r.y0 >= table.y1 - 1:
            return "footer"
        return "body"
    if r.y1 <= 0.2 * page_height:
        return "header"
    if r.y0 >= 0.85 * page_height:
        return "footer"
    return "body"


def last_block_of_page(blocks: list, pno: int):
    """The last block of detailed page `pno`, or None when the page produced no block: a continuation
    at the top of the next page continues only a block of the page just before it."""
    return blocks[-1] if blocks and blocks[-1].page == pno else None


def parse_index_file(doc: pymupdf.Document, file_name: str, fm: ps.FontMaps, repairs, settings: ps.ReaderSettings,
                     page_label_offset: int | None, declared_classes: dict[int, str] | None = None) -> IndexParse:
    declared_classes = declared_classes or {}
    glyph_status: dict[str, int] = {}
    unresolved_glyphs: list = []
    page_classes: dict[int, str] = {}
    page_apparatus: dict[int, dict] = {}
    all_lines: list[SourceLine] = []
    letters: list[LetterRecord] = []
    blocks: list[EntryBlock] = []
    summary_rows: list[dict] = []
    detailed_tables: dict[int, list] = {}
    summary_tables: dict[int, list] = {}
    table_pages: list[dict] = []
    page_labels: dict[int, str] = {}
    issues: list[dict] = []
    hier = Hierarchy()
    current_topic: TopicRecord | None = None
    last_block_prev_page: EntryBlock | None = None
    tatweel_total = 0

    def issue(kind: str, loc: str, text: str, note: str = "", options: list[str] | None = None) -> None:
        issues.append({"issue_type": kind, "location": loc, "observed": text, "note": note, "options": options or []})

    def source_line(pno: int, row: int | None, col: int | None, k: int, l: ps.Line, cls: str = "unclassified",
                    cell: ps.Cell | None = None) -> SourceLine:
        nonlocal tatweel_total
        tatweel_total += l.tatweel_removed
        sl = SourceLine(pno, row, col, k, l.text, l.bold_ratio, l.gap_spaces, l.unresolved, cls, "", l.tatweel_removed,
                        box=(l.x0, l.y0, l.x1, l.y1))
        if cell is not None:
            sl.room, sl.lead = _line_room(l, cell.x0), _lead_width(l, settings.space_gap_ratio)
        return sl

    for pno in range(1, len(doc) + 1):
        page = doc[pno - 1]
        glyphs = ps.page_glyphs(doc, pno, fm, repairs, settings)
        for g in glyphs:
            key = g.status if g.status.startswith("drop") else g.status.split(":")[0]
            glyph_status[key] = glyph_status.get(key, 0) + 1
            if g.unresolved:
                unresolved_glyphs.append(g)
        rulings = ps.merge_rulings(ps.page_rulings(page))
        table = ps.segment_table(pno, rulings, glyphs, settings)
        page_lines = table.outside if table is not None else ps.form_lines(glyphs, settings)
        cls = classify_page(table, page_lines if table is None else [l for r in table.rows for c in r.cells for l in c.lines] + table.outside,
                            declared_classes.get(pno), bool(page.get_images()), bool(page.get_drawings()))
        page_classes[pno] = cls
        page_apparatus[pno] = _page_apparatus(page, table)
        if cls == "other":
            issue("other", f"page[{pno}]", "", "page class could not be established; declare it in the configuration (page_classes)")
        for k, l in enumerate(page_lines):
            sl = source_line(pno, None, None, k, l)
            if l.text.isdigit():
                sl.cls = "apparatus:page_number" if cls.startswith("index") else "apparatus:hidden_folio"
                if cls.startswith("index"):
                    page_labels[pno] = l.text
                    if page_label_offset is not None and int(l.text) != pno - int(page_label_offset):
                        issue("number", sl.loc, l.text, f"printed page label does not equal the physical page minus the configured offset {page_label_offset}")
            elif cls == "cataloging":
                sl.cls = "cataloging_text"
            elif cls in ("blank", "cover", "basmala", "half_title", "divider"):
                sl.cls = "apparatus:" + cls
            elif cls == "index_table":
                sl.cls = "table_heading"  # a section heading printed above the table (e.g. «ثانياً/ الأحكام الصادرة في الاعتراضات»)
                if l.unresolved or "�" in l.text:
                    sl.cls = "review"
                    issue("glyph", sl.loc, l.text, "table heading with an unresolved glyph; not published until the glyph is repaired",
                          ["repair the glyph in the configuration"])
            else:
                sl.cls = "review"
                issue("other", sl.loc, l.text, "line outside any table on a page of class " + cls)
            all_lines.append(sl)
        if table is None:
            continue
        if cls == "cataloging":
            for r in table.rows:
                for c in r.cells:
                    for k, l in enumerate(c.lines):
                        all_lines.append(source_line(pno, r.index, c.col, k, l, "cataloging_text"))
            continue
        if cls == "index_table":
            # verbatim: every cell's lines joined as one paragraph (a cell is one paragraph, section 4), in column
            # order right to left; the first row is the column header when none of its cells holds a digit
            headings = [l.text for l in page_lines if l.text and not l.text.isdigit() and not (l.unresolved or "�" in l.text)]
            rows = [r for r in table.rows if any(c.lines for c in r.cells)]
            header = None
            if rows and not any(re.search(r"[0-9]", " ".join(c.text_lines)) for c in rows[0].cells):
                header = rows[0]
                if any(l.unresolved or "�" in l.text for c in header.cells for l in c.lines):
                    header = None  # held with the rows below: a header with an unresolved glyph is never published
            cells_rows, row_locs = [], []
            for r in rows:
                cls_r = "table_header" if r is header else "table_cell"
                if any(l.unresolved or "�" in l.text for c in r.cells for l in c.lines):
                    # held like a principle: a row is never published with an unresolved glyph
                    for c in r.cells:
                        for k, l in enumerate(c.lines):
                            all_lines.append(source_line(pno, r.index, c.col, k, l, "review"))
                    issue("glyph", f"page[{pno}]:r{r.index}", " | ".join(" ".join(c.text_lines) for c in r.cells),
                          "table row with an unresolved glyph; not published until the glyph is repaired", ["repair the glyph in the configuration"])
                    continue
                texts = []
                for c in sorted(r.cells, key=lambda c: c.col):
                    for k, l in enumerate(c.lines):
                        all_lines.append(source_line(pno, r.index, c.col, k, l, cls_r))
                    texts.append(" ".join(l.text for l in c.lines).strip())
                if r is not header:
                    cells_rows.append(texts)
                    row_locs.append(f"page[{pno}]:r{r.index}")
            table_pages.append({"page": pno, "headings": headings,
                                "header": [" ".join(c.text_lines).strip() for c in sorted(header.cells, key=lambda c: c.col)] if header else None,
                                "rows": cells_rows, "row_locs": row_locs})
            continue
        if cls == "index_summary":
            summary_tables[pno] = [[c.text_lines for c in r.cells] for r in table.rows]
            for r in table.rows:
                cells = r.cells
                for c in cells:
                    for k, l in enumerate(c.lines):
                        all_lines.append(source_line(pno, r.index, c.col, k, l, "summary_letter" if c.col == 0 else "summary_topics"))
                if len(cells) >= 2 and (cells[0].lines or cells[1].lines):
                    summary_rows.append({"page": pno, "row": r.index, "letter_label": " ".join(cells[0].text_lines),
                                         "topics_text": " ".join(cells[1].text_lines),
                                         "locs": [f"page[{pno}]:r{r.index}:c0", f"page[{pno}]:r{r.index}:c1"]})
            continue
        if cls != "index_detailed":
            for r in table.rows:
                for c in r.cells:
                    for k, l in enumerate(c.lines):
                        sl = source_line(pno, r.index, c.col, k, l, "review")
                        all_lines.append(sl)
                        issue("other", sl.loc, l.text, "table line on a page of class " + cls)
            continue
        # ---------------- detailed index page ----------------
        detailed_tables[pno] = [[c.text_lines for c in r.cells] for r in table.rows]
        first_entry_on_page = True
        for r in table.rows:
            if not any(c.lines for c in r.cells):
                continue
            texts0 = r.cells[0].text_lines
            if r.index == 0 and set(texts0) <= RE_HEADER and texts0:
                for c in r.cells:
                    for k, l in enumerate(c.lines):
                        all_lines.append(source_line(pno, r.index, c.col, k, l, "header_row"))
                continue
            if r.full_width:
                first_entry_on_page = False  # a titleless block after a letter or topic row is not a continuation
                prev_outline = None  # the outline line printed just above, in this cell
                for k, l in enumerate(r.cells[0].lines):
                    sl = source_line(pno, r.index, 0, k, l)
                    m = RE_LETTER.match(l.text)
                    if m:
                        sl.cls = "letter"
                        hier = Hierarchy(letter=m.group("letter"), letter_label=l.text)
                        current_topic = None
                        letters.append(LetterRecord(m.group("letter"), l.text, pno, r.index, sl.loc))
                        prev_outline = None
                    elif RE_ORDINAL_LINE.match(l.text) and current_topic is not None:
                        sl.cls = "outline"
                        current_topic.outline.append(l.text)
                        current_topic.outline_locs.append(sl.loc)
                        prev_outline = l
                    elif prev_outline is not None and outline_wraps(cast(TopicRecord, current_topic).outline[-1], prev_outline.bold_ratio, l.text, l.bold_ratio):
                        assert current_topic is not None  # prev_outline is set only while a topic is current
                        sl.cls = "outline"  # a wrapped outline item: one item, the wrap joined by one space (section 4)
                        current_topic.outline[-1] = current_topic.outline[-1] + " " + l.text
                        prev_outline = l
                    else:
                        prev_outline = None
                        sl.cls = "topic"
                        if hier.letter is None:
                            issue("boundary", sl.loc, l.text, "topic row before any letter row")
                            hier = Hierarchy(letter="?", letter_label="?")
                            letters.append(LetterRecord("?", "?", pno, r.index, sl.loc))
                        current_topic = TopicRecord(cast(str, hier.letter), cast(str, hier.letter_label), l.text, pno, r.index, title_loc=sl.loc)
                        letters[-1].topics.append(current_topic)
                        hier = Hierarchy(letter=hier.letter, letter_label=hier.letter_label, topic=l.text)
                    all_lines.append(sl)
                continue
            c0, c1, c2 = r.cells[0], (r.cells[1] if len(r.cells) > 1 else None), (r.cells[2] if len(r.cells) > 2 else None)
            lines0 = [source_line(pno, r.index, 0, k, l, cell=c0) for k, l in enumerate(c0.lines)]
            block = EntryBlock(pno, r.index, "entry", Hierarchy(**vars(hier)))
            i = 0
            if i < len(lines0) and RE_ORDINAL_LINE.match(lines0[i].text):
                j = opener_end([l.text for l in lines0], i)
                if j is not None:
                    for q in range(i, j + 1):
                        lines0[q].cls = "subtopic_opener"
                        block.opener_lines.append(lines0[q])
                    opener = " ".join(l.text for l in lines0[i:j + 1]).rstrip().rstrip(":").strip()
                    m = RE_ORDINAL_LINE.match(opener)
                    assert m is not None  # the opener starts with the ordinal line matched above; m.group would fail anyway
                    block.hierarchy.subtopic_label = m.group("ord") + m.group("sep")
                    block.hierarchy.subtopic_title = m.group("rest").strip()
                    hier = Hierarchy(**vars(block.hierarchy))
                    if current_topic is not None:
                        current_topic.subtopics.append({"label": block.hierarchy.subtopic_label, "title": block.hierarchy.subtopic_title, "loc": lines0[i].loc})
                    i = j + 1
                else:
                    issue("boundary", lines0[i].loc, lines0[i].text, "ordinal line without a closing colon")
            bullet_wording = False
            if i < len(lines0) and RE_TITLE_MARKER.match(lines0[i].text):
                # a title: a marker line («•», «-», «–») in the title font whose run ends with «:» within a few lines;
                # otherwise a «•» opens the wording itself (layouts that print each principle as a bullet paragraph)
                j = i
                # a one-line title ends with its own colon (any weight); a wrapped title is in the title font throughout
                one_line = _ends_with_colon(lines0[i].text)
                while not one_line and j < len(lines0) and j - i < TITLE_MAX_LINES and lines0[j].bold >= 0.5 and not _ends_with_colon(lines0[j].text):
                    j += 1
                if one_line or (j < len(lines0) and j - i < TITLE_MAX_LINES and lines0[j].bold >= 0.5 and lines0[i].bold >= 0.5
                                and _ends_with_colon(lines0[j].text)):
                    for q in range(i, j + 1):
                        lines0[q].cls = "title"
                        block.title_lines.append(lines0[q])
                    title = " ".join(_strip_marker(l.text) if q == i else l.text for q, l in enumerate(lines0[i:j + 1], start=i))
                    block.title_ar = title.rstrip().rstrip(":").strip()  # wraps joined by one space; spacing within a line as printed
                    block.title_basis = "bullet_title"
                    i = j + 1
                elif lines0[i].text.lstrip().startswith(BULLET):
                    bullet_wording = True
            if block.title_ar is None and block.hierarchy.subtopic_title and (block.opener_lines or bullet_wording):
                block.title_ar = block.hierarchy.subtopic_title
                block.title_basis = "subtopic_line"
            split = split_references([sl.text for sl in lines0[i:]])
            heads: dict[str, tuple[str, bool]] = {}
            line_refs: list[tuple[SourceLine, int]] = []  # (line, number of references it opens), in printed order
            for sl, (head, refs, parts) in zip(lines0[i:], split):
                if parts and not head.strip():
                    sl.cls = "ruling_reference"
                    block.reference_lines.append(sl)
                else:
                    sl.cls = "index_wording"
                    block.wording_lines.append(sl)
                heads[sl.loc] = (head, bool(refs))
                line_refs.append((sl, len(refs)))
                # in printed order; a reference wrapped over two lines belongs to the line that opens it
                for ref in refs:
                    m = RE_REF.fullmatch(ref)
                    assert m is not None  # split_references yields only RE_REF matches; m.group would fail anyway
                    block.references.append(RulingRef(ref, re.sub(r"\s+", "", m.group("prefix") or ""), m.group("num") or m.group("plain"),
                                                      m.group("year"), sl.loc))
            # wording paragraphs: separate trailing references (logged), join layout wraps
            paragraphs: list[str] = []
            line_paragraph: dict[int, int] = {}  # wording line k -> index of the paragraph it belongs to
            prev_had_reference = False
            prev_sl: SourceLine | None = None
            for sl in block.wording_lines:
                t, had_ref = heads[sl.loc]
                if had_ref:
                    block.reference_separations.append(sl.loc)
                if re.search(r"[ء-ي][-–]$", t):
                    issue("wording", sl.loc, t, "hyphenated line end kept as printed", ["keep", "join the word across the break (decision)"])
                    issues[-1]["notice"] = True
                if not t:
                    prev_had_reference = had_ref
                    line_paragraph[sl.k] = len(paragraphs) - 1
                    continue
                if paragraphs and not prev_had_reference and _is_wrap(paragraphs[-1], t, _break_forced(prev_sl, sl)):
                    block.wrap_joins.append(f"{sl.loc} joined to previous line")
                    paragraphs[-1] = paragraphs[-1] + " " + t
                else:
                    paragraphs.append(t)
                line_paragraph[sl.k] = len(paragraphs) - 1
                prev_had_reference = had_ref
                prev_sl = sl
            block.wording_paragraphs = paragraphs
            # the references each paragraph closes with: a reference printed at a line end closes that line's paragraph,
            # a reference-only line closes the paragraph above it (same order as block.references)
            block.paragraph_references = [[] for _ in paragraphs]
            block.paragraph_locs = [[sl.loc for sl in block.wording_lines if line_paragraph.get(sl.k) == p] for p in range(len(paragraphs))]
            ri = 0
            for sl, n_refs in line_refs:
                para = line_paragraph.get(sl.k, max((v for k2, v in line_paragraph.items() if k2 < sl.k), default=-1))
                for _ in range(n_refs):
                    if 0 <= para < len(paragraphs):
                        block.paragraph_references[para].append(ri)
                    ri += 1
            if paragraphs and RE_SEE_ALSO.match(paragraphs[0]):
                block.kind = "see_also"
                block.see_also_text = " ".join(paragraphs)
            if c1 is not None:
                for k, l in enumerate(c1.lines):
                    sl = source_line(pno, r.index, 1, k, l, "number")
                    block.number_lines.append(sl)
                    all_lines.append(sl)
                block.numbers = _split_numbers(" ".join(l.text for l in c1.lines))
            if c2 is not None:
                for k, l in enumerate(c2.lines):
                    sl = source_line(pno, r.index, 2, k, l, "page_label")
                    block.label_lines.append(sl)
                    all_lines.append(sl)
                block.labels = _split_numbers(" ".join(l.text for l in c2.lines))
            all_lines.extend(lines0)
            if r.dashed_top and block.title_ar is None:
                block.kind = "sibling" if block.kind == "entry" else block.kind
                prev = blocks[-1] if blocks else None
                if prev is not None:
                    block.continues_block = len(blocks) - 1
                    block.title_ar, block.title_basis = prev.title_ar, prev.title_basis
                    block.hierarchy = Hierarchy(**vars(prev.hierarchy))
                else:
                    issue("boundary", block.loc, "", "dashed rule with no previous block")
            elif first_entry_on_page and block.title_ar is None and not block.opener_lines and last_block_prev_page is not None:
                block.kind = "continuation" if block.kind == "entry" else block.kind
                block.continues_block = blocks.index(last_block_prev_page)
                block.title_ar, block.title_basis = last_block_prev_page.title_ar, last_block_prev_page.title_basis
                block.hierarchy = Hierarchy(**vars(last_block_prev_page.hierarchy))
            elif (src := title_source(blocks, block)) is not None:
                # a row without its own title under a heading printed above it in the same block chain: it takes the
                # nearest one, as a row below a dashed rule does
                block.kind = "sibling" if block.kind == "entry" else block.kind
                block.continues_block = src
                block.title_ar, block.title_basis = blocks[src].title_ar, blocks[src].title_basis
            elif block.title_ar is None:
                issue("boundary", block.loc, " / ".join(l.text for l in lines0[:2]), "entry block without a title or sub-topic opener")
                issues[-1]["notice"] = True  # project rule 3: its heading is the first sentence of its wording; a report note
            if not block.numbers:
                issue("number", block.loc, " ".join(l.text for l in block.number_lines), "entry block without a principle number")
            if not block.wording_paragraphs:
                issue("wording", block.loc, "", "entry block without wording")
            if block.labels and block.numbers and len(block.labels) != len(block.numbers):
                issue("number", block.loc, f"numbers {block.numbers} labels {block.labels}", "numbers and page labels differ in count; labels recorded unpaired")
                issues[-1]["notice"] = True
            first_entry_on_page = False
            blocks.append(block)
        last_block_prev_page = last_block_of_page(blocks, pno)
    parse = IndexParse(file_name, page_classes, all_lines, letters, blocks, summary_rows, detailed_tables, summary_tables, page_labels, issues,
                       glyph_status, unresolved_glyphs, page_apparatus,
                       [{"xref": f.xref, "name": f.full_name, "base": f.base, "encoding": f.encoding, "kind": f.kind, "cmap_entries": len(f.cmap), "pages": f.pages}
                        for f in fm.fonts.values()], {}, tatweel_total, table_pages)
    _cross_check_summary(parse)
    return parse


def _without_article(topic: str) -> str:
    return " ".join(w[2:] if w.startswith("ال") and len(w) > 3 else w for w in topic.split())


def summary_differences(summary_topics: list[str], detailed_topics: list[str]) -> list[str]:
    """Readable differences between a summary row's topics and the detailed index's topics of that letter:
    pairs printed with and without the article «ال», then topics found on one side only."""
    only_s = [t for t in summary_topics if t not in detailed_topics]
    only_d = [t for t in detailed_topics if t not in summary_topics]
    pairs = []
    for t in list(only_s):
        twin = next((d for d in only_d if _without_article(d) == _without_article(t)), None)
        if twin is not None:
            pairs.append(f"«{t}» (summary) / «{twin}» (detailed)")
            only_s.remove(t)
            only_d.remove(twin)
    out = []
    if pairs:
        out.append("differ only by the article «ال»: " + "، ".join(pairs))
    if only_s:
        out.append("only in the summary index: " + "، ".join(f"«{t}»" for t in only_s))
    if only_d:
        out.append("only in the detailed index: " + "، ".join(f"«{t}»" for t in only_d))
    return out


def _cross_check_summary(parse: IndexParse) -> None:
    """The summary index's letters and topics must agree with the detailed index (section 5).
    The last letter the detailed pages hold may be covered only partially by an extract."""
    if not parse.summary_rows or not parse.letters:
        return
    detailed = {L.letter: [T.title_ar for T in L.topics] for L in parse.letters}
    last_letter = parse.letters[-1].letter
    # project rule 3 (extract and convert only): the comparison is recorded as notes, never as review items
    coverage: dict = {"complete": [], "partial": [], "absent_from_summary": [], "notes": []}
    summary_letters: set[str] = set()
    for row in parse.summary_rows:
        m = RE_LETTER.match(row["letter_label"])
        if not m:
            coverage["notes"].append(f"{row['locs'][0]}: summary row without a letter label: {row['letter_label']}")
            continue
        letter = m.group("letter")
        summary_letters.add(letter)
        topics = [t.strip() for t in re.split(r"\s[-–]\s", row["topics_text"]) if t.strip()]
        if letter not in detailed:
            continue  # the detailed pages of this letter are not among the supplied pages
        det = detailed[letter]
        if letter == last_letter and det and det == topics[: len(det)] and len(det) < len(topics):
            coverage["partial"].append({"letter": letter, "detailed_topics": det, "summary_topics": topics})
            continue
        if det == topics:
            coverage["complete"].append(letter)
            continue
        differences = summary_differences(topics, det)
        if differences:
            # one item per summary row: every difference of the row is listed (item ids are per location)
            coverage.setdefault("differs", []).append(letter)
            coverage["notes"].append(f"{row['locs'][1]}: «{row['letter_label']}»: " + "; ".join(differences) + " (both kept as printed)")
    for letter in detailed:
        if letter not in summary_letters:
            coverage["absent_from_summary"].append(letter)
            coverage["notes"].append(f"{parse.letters[0].loc}: letter «{letter}» of the detailed index absent from the summary index")
    parse.summary_coverage = coverage


def split_references(texts: list[str]) -> list[tuple[str, list[str], list[str]]]:
    """The ruling references of consecutive lines of one cell, separated from their wording (section 4).

    For each line: (its text without its references, right-trimmed; the references it prints, in printed order;
    the printed parts of references on it). A reference wrapped over two lines («(ز/3147،» / «2554/1441)») is one
    reference joined by one space (section 4 wrap joining), listed with the line that opens it; each line keeps its
    own fragment among its parts. A wrap is joined only when the two fragments make one reference of RE_REF."""
    out: list[tuple[str, list[str], list[str]]] = []
    skip = 0  # length of the closing fragment the previous line took from this one
    for k, text in enumerate(texts):
        parts = [text[:skip].strip()] if skip else []
        t = text[skip:]
        skip = 0
        refs = [m.group(0).strip() for m in RE_REF.finditer(t)]
        head = RE_REF.sub("", t)
        if parts:
            head = head.lstrip()
        o = RE_REF_OPEN.search(head)
        c = RE_REF_CLOSE.match(texts[k + 1]) if o and k + 1 < len(texts) else None
        if o and c and RE_REF.fullmatch(f"{o.group(0).strip()} {c.group(0).strip()}"):
            refs.append(f"{o.group(0).strip()} {c.group(0).strip()}")
            head = head[:o.start()]
            skip = c.end()
            out.append((head.rstrip(), refs, parts + refs[:-1] + [o.group(0).strip()]))
            continue
        out.append((head.rstrip(), refs, parts + refs))
    return out


def _split_numbers(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"[،,]", text) if p.strip()]


def _starts_unit(text: str) -> bool:
    t = text.lstrip()
    if t.startswith(BULLET) or RE_ORDINAL_LINE.match(t) or RE_SEE_ALSO.match(t):
        return True
    if re.match(r"^([0-9]+|[ء-ي])\s*[-–]\s", t) or t.startswith("– ") or t.startswith("- "):
        return True
    if t[:1] in ("«", "“", "”", "\""):
        return True
    return False


def _opens_with_dash(text: str) -> bool:
    t = text.lstrip()
    return t.startswith("– ") or t.startswith("- ")


def _line_room(l: ps.Line, cell_x0: float) -> float:
    """Room left at the end of a cell line: the text runs right to left, so the line ends at its left edge."""
    return l.x0 - cell_x0


def _lead_width(l: ps.Line, space: float) -> float:
    """Width the line's opening glyph (its first visible glyph in reading order) takes, plus one space."""
    first = next((g for g in l.glyphs if g.text.strip() and not g.dropped and not g.is_zero_width and not g.is_mark), None)
    return (first.width if first is not None else 0.0) + space * l.size


def _break_forced(prev: SourceLine | None, nxt: SourceLine) -> bool:
    """The line break before `nxt` was forced by the measure: `prev` is the printed line just above it in the same
    cell and has no room left for `nxt`'s opening glyph and the space before it."""
    if prev is None or prev.room is None or nxt.lead is None:
        return False
    if (prev.page, prev.row, prev.col, prev.k + 1) != (nxt.page, nxt.row, nxt.col, nxt.k):
        return False
    return prev.room < nxt.lead


def _is_wrap(prev: str, nxt: str, forced: bool = False) -> bool:
    """§4 WRAP JOINING.  A line opened by a dash («- », «– ») starts a unit, except after a line that ends without
    closing punctuation and fills the measure (`forced`): the dash is then the in-sentence separator (or a step of a
    «راجع» path) that the line break pushed to the start of the next line."""
    p = prev.rstrip()
    if not p:
        return False
    if p[-1] in SENTENCE_END:
        return False
    if _starts_unit(nxt) and not (forced and _opens_with_dash(nxt)):
        return False
    return True
