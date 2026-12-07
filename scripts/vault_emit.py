"""Emission of the vault files: short YAML frontmatter, RTL Markdown bodies, the
volume index, the volume details, the collection registry and reader guide.

Output shape follows the user's decisions of 04/11/2026 (recorded in the master
prompt's revision note): two indexes only (the collection registry and one
index per volume), no vault notes, no "index wording" framing (the statements
are the principles), and a frontmatter of a few keys.  One YAML emitter and
one Markdown escaper are used for every file.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

import yaml
import yaml.constructor  # already loaded by `import yaml`; named so the submodule access type-checks
import yaml.resolver

from vault_index import IndexParse
from vault_model import (
    KIND_EN,
    LETTER_SLUGS,
    Principle,
    fallback_title,
    key_kind,
    key_number,
    key_sort,
    letter_slug,
    principle_filename,
    principle_id,
    printed_number,
    record_key,
    topic_codes,
)

SOURCE_ORIGIN = "Official Board of Grievances principle collections"
RE_CATALOG_LABEL = re.compile(r"^(?P<label>[^:]{2,30}?)\s*:\s*(?P<value>\S.*)$")
HELD_MARK = "محجوز للمراجعة"
# revision 28/11/2026 (2): every generated navigation file (topics/, the topic catalog) is at most this many bytes
NAV_MAX_BYTES = 30_000
TOPICS_DIR = "topics"
TOPIC_CATALOG = "topics.md"
# revision 28/11/2026-b (1): the word index at the vault root
WORDS_DIR = "words"
WORD_CATALOG = "words.md"
# revision 07/12/2026 (9): the word index of the principle text
TEXT_WORDS_DIR = "text-words"
TEXT_WORD_CATALOG = "text-words.md"
INDEX_TABLE_HEADER = ["| الكلمات المفتاحية | P | G | GI |", "| --- | --- | --- | --- |"]
# the principle frontmatter keys in their order (revision 28/11/2026); empty optional keys are omitted
PRINCIPLE_KEY_ORDER = ["collection_name_ar", "collection_name_en", "volume_number", "principle_id", "principle_number", "principle_title_ar",
                       "principle_title_en", "citation_ar", "citation_en", "index_letter", "page_id", "index_page_id", "ruling_references",
                       "ruling_index", "shared_with", "source_anomalies"]
# revision 28/11/2026 (1): the reader-rule file and its pointer files at the vault root, each rendered from its
# template in config/vault_guide/ (published name -> template name; ".tmpl" keeps a template from being read as
# instructions by a tool working in the repository)
GUIDE_TEMPLATES = {"AGENTS.md": "AGENTS.md.tmpl", "ANALYSIS.md": "ANALYSIS.md.tmpl", "CLAUDE.md": "CLAUDE.md.tmpl",
                   "DATA.md": "DATA.md.tmpl", "GEMINI.md": "GEMINI.md.tmpl", "llms.txt": "llms.txt.tmpl"}
RE_PLACEHOLDER = re.compile(r"\{\{([a-z_]+)\}\}")


# ----------------------------------------------------------------------------
# YAML
# ----------------------------------------------------------------------------


class QuotedStr(str):
    """A string value emitted with double quotes (keys stay plain)."""


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data):  # never emit anchors/aliases for reused objects
        return True


def _quoted_representer(dumper, data):
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style='"')


_Dumper.add_representer(QuotedStr, _quoted_representer)


def _quote_values(obj):
    if isinstance(obj, dict):
        return {k: _quote_values(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_quote_values(v) for v in obj]
    if isinstance(obj, str) and not isinstance(obj, QuotedStr):
        return QuotedStr(obj)
    return obj


def dump_yaml(data: dict) -> str:
    text = yaml.dump(_quote_values(data), Dumper=_Dumper, allow_unicode=True, sort_keys=False, default_flow_style=False, width=100000)
    if "\\u" in text:
        raise ValueError("YAML output contains a \\u escape")
    return text


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys."""


def _construct_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_yaml(text: str):
    return yaml.load(text, Loader=StrictLoader)


# ----------------------------------------------------------------------------
# Markdown
# ----------------------------------------------------------------------------

_LINE_START = re.compile(r"^(#|>|\+ |- |\* |[0-9]+[.)]|\||<)")
_INLINE = re.compile(r"([*_`\[\]\\])")


def md_escape(text: str) -> str:
    """Escape source text so that no Markdown block or inline syntax survives (section 4)."""
    t = _INLINE.sub(r"\\\1", text)
    if _LINE_START.match(t):
        t = "\\" + t
    return t


def md_unescape(text: str) -> str:
    return re.sub(r"\\([#>+\-*0-9|<*_`\[\]\\])", r"\1", text)


def rtl_file(front: dict, body_lines: list[str]) -> str:
    body = "\n".join(body_lines).rstrip("\n")
    return "---\n" + dump_yaml(front) + "---\n\n<div dir=\"rtl\">\n\n" + body + "\n\n</div>\n"


def md_link(label: str, target: str) -> str:
    return f"[{label}](<{target}>)" if " " in target else f"[{label}]({target})"


def _cell(text: str) -> str:
    t = md_escape(text)
    if t.startswith("\\|"):  # md_escape already escaped a line-start pipe
        return "\\|" + t[2:].replace("|", "\\|")
    return t.replace("|", "\\|")


# ----------------------------------------------------------------------------
# Identifiers shown in the vault
# ----------------------------------------------------------------------------


def p_id(key: str) -> str:
    return f"{(key_kind(key) or 'p').upper()}{key_number(key):04d}" + ("-" + key.split("-dup")[1] if "-dup" in key else "")


def page_value(text: str | None) -> int | None:
    """The decimal value of a printed page or page label («030», «٣٠» and «30» are 30), None when it is not a decimal
    number: the one page normaliser of the ids (g_id), the table joins and the verifier."""
    t = (text or "").strip()
    return int(t) if t.isdecimal() else None


def same_page(a: str, b: str) -> bool:
    """Two printed pages are the same page: equal decimal values, else equal text."""
    va, vb = page_value(a), page_value(b)
    return va == vb if va is not None and vb is not None else a.strip() == b.strip()


def g_id(label: str | None) -> str:
    if not label:
        return ""
    value = page_value(label)
    return f"G{value:04d}" if value is not None else f"G{label}"


def gi_id(page: int) -> str:
    return f"GI{page:04d}"


def year_phrase_ar(year_hijri: str) -> str:
    """The year phrase as the covers print it: «لعام 1443هـ» for one year, «للأعوام 1439-1440-1441هـ» for a range."""
    years = re.findall(r"[0-9]{4}", str(year_hijri))
    return f"{'للأعوام' if len(years) > 1 else 'لعام'} {year_hijri}هـ"


# revision 28/11/2026-b (3): the rulings-index cells that print a ruling's identity, in order of preference (the
# printed header starts with the label; Arabic vocabulary of the source)
RULING_IDENTITY_HEADERS_AR = ("رقم الاعتراض", "رقم الحكم")


def _own_references(p: Principle) -> str:
    """The principle's own ruling references (its frontmatter ruling_references), joined by a space."""
    return " ".join(r.ref_ar for r in p.references)


def ruling_identities(ruling_index: list[dict] | None) -> list[str]:
    """Revision 28/11/2026-b (3): «{header_ar} {value_ar}» of each ruling_index row, in ruling_index order, from the
    cell whose printed header starts with «رقم الاعتراض», else with «رقم الحكم»; a row with neither is not named."""
    out: list[str] = []
    for row in ruling_index or []:
        cells = [c for c in row.get("cells") or [] if str(c.get("header_ar") or "").strip() and str(c.get("value_ar") or "").strip()]
        for label in RULING_IDENTITY_HEADERS_AR:
            cell = next((c for c in cells if str(c["header_ar"]).strip().startswith(label)), None)
            if cell is not None:
                out.append(f"{str(cell['header_ar']).strip()} {str(cell['value_ar']).strip()}")
                break
    return out


def _citation_ar(cfg: dict, p: Principle, pages: list[str], refs: list[str], ruling_index: list[dict] | None) -> str:
    parts = [f"{cfg['collection_name_ar']} {year_phrase_ar(cfg['year_hijri'])}"]
    if cfg.get("volume_ordinal_ar"):
        parts.append(cfg["volume_ordinal_ar"])
    parts.append(cfg["publisher_ar"])
    # a principle is «المبدأ رقم (n)»; another kind of entry keeps its printed label (e.g. «قرار (1)»)
    parts.append(printed_number(p.key) if key_kind(p.key) else f"المبدأ رقم ({p.number})")
    if pages:
        parts.append("ص " + "، ".join(pages))
    if refs:
        parts.append(" ".join(refs))
    else:
        parts += ruling_identities(ruling_index)
    return "، ".join(parts) + f" — {principle_id(cfg['volume_id'], p.key)}"


def _citation_en(cfg: dict, p: Principle, pages: list[str], refs: list[str], ruling_index: list[dict] | None) -> str:
    parts = [cfg["collection_name_en"], f"{cfg['year_hijri']} AH ({cfg['publisher_en']})"]
    if cfg.get("volume_number") not in (None, ""):
        parts.append(f"Vol. {cfg['volume_number']}")
    parts.append(f"{KIND_EN[key_kind(p.key)]} No. {p.number}")
    if pages:
        parts.append("p. " + ", ".join(pages))
    if refs:
        parts.append("ruling ref. " + " ".join(refs))
    else:
        parts += ruling_identities(ruling_index)
    return ", ".join(parts) + f" — {principle_id(cfg['volume_id'], p.key)}"


def citation_ar(cfg: dict, p: Principle, ruling_index: list[dict] | None = None) -> str:
    """Revision 28/11/2026 (3): «{collection} {year phrase}، [{ordinal}، ]{publisher}، {label}، ص {pages}[، {refs}] — {id}»;
    without own references, the ruling_index rows' printed identities instead (revision 28/11/2026-b (3))."""
    return _citation_ar(cfg, p, list(p.page_labels), [r.ref_ar for r in p.references], ruling_index)


def citation_en(cfg: dict, p: Principle, ruling_index: list[dict] | None = None) -> str:
    """Revision 28/11/2026 (3): «{collection}, {years} AH ({publisher})[, Vol. {n}], Principle No. {n}, p. {pages}[, ruling ref. {refs}] — {id}»;
    without own references, «, {header} {value}» per ruling_index row, the Arabic cell text kept (revision 28/11/2026-b (3))."""
    return _citation_en(cfg, p, list(p.page_labels), [r.ref_ar for r in p.references], ruling_index)


def section_own_references(p: Principle, f) -> list[str]:
    """The principle's own references (ruling_references) that the section's reference line prints, in own order."""
    line = f.reference_line or ""
    return [r.ref_ar for r in p.references if r.ref_ar in line]


def section_citations(cfg: dict, p: Principle, f, ruling_index: list[dict] | None = None) -> tuple[str, str]:
    """Revision 07/12/2026 (8): the citation of one section in the form of citation_ar / citation_en, with the section's
    own printed page and the own references its reference line prints (else the ruling identities, as the file's)."""
    pages = [f.page_label] if f.page_label else []
    refs = section_own_references(p, f)
    return _citation_ar(cfg, p, pages, refs, ruling_index), _citation_en(cfg, p, pages, refs, ruling_index)


def shared_with(volume_id: str, p: Principle) -> list[str]:
    """Revision 28/11/2026 (6): the principle_ids that share a printed index row with the principle (relation order)."""
    out: list[str] = []
    for r in p.relations:
        if r.relation == "shared_index_entry" and r.principle_key and principle_id(volume_id, r.principle_key) not in out:
            out.append(principle_id(volume_id, r.principle_key))
    return out


def volume_heading(cfg: dict) -> str:
    """Revision 28/11/2026-b (4): «{collection_name_ar} {year phrase}[ — {volume_ordinal_ar}]», the one Arabic form of
    every heading that names a volume."""
    ordinal = cfg.get("volume_ordinal_ar")
    name = f"{cfg['collection_name_ar']} {year_phrase_ar(cfg['year_hijri'])}"
    return f"{name} — {ordinal}" if ordinal else name


def volume_heading_en(cfg: dict) -> str:
    """Revision 28/11/2026-b (4): the English counterpart «{collection_name_en}, {years} AH[, Vol. N]»."""
    vol = f", Vol. {cfg['volume_number']}" if cfg.get("volume_number") not in (None, "") else ""
    return f"{cfg['collection_name_en']}, {cfg['year_hijri']} AH{vol}"


def _identity_front(cfg: dict) -> dict:
    """The configured collection titles exactly, with no year (revision 28/11/2026-b (4)), and the printed volume number."""
    front = {"collection_name_ar": cfg["collection_name_ar"], "collection_name_en": cfg["collection_name_en"]}
    if cfg.get("volume_number") not in (None, ""):
        front["volume_number"] = str(cfg["volume_number"])
    return front


# ----------------------------------------------------------------------------
# Principle files
# ----------------------------------------------------------------------------


def principle_front(cfg: dict, p: Principle, held: set | None = None, ruling_index: list[dict] | None = None) -> dict:
    """The principle frontmatter in the key order of revision 28/11/2026; `ruling_index` is the principle's rows of
    the volume's rulings index (TableJoins.ruling_index), omitted when empty."""
    vid = cfg["volume_id"]
    front: dict = {
        **_identity_front(cfg),
        "principle_id": principle_id(vid, p.key),
        "principle_number": printed_number(p.key),
        "principle_title_ar": p.display_title,
        "principle_title_en": f"{KIND_EN[key_kind(p.key)]} {p.number}",
        "citation_ar": citation_ar(cfg, p, ruling_index),
        "citation_en": citation_en(cfg, p, ruling_index),
    }
    letters = []
    for f in p.facets:
        for h in f.hierarchy:
            if h["level"] == "letter" and h["title_ar"] not in letters:
                letters.append(h["title_ar"])
    if letters:
        front["index_letter"] = letters[0] if len(letters) == 1 else letters
    if p.page_labels:
        front["page_id"] = g_id(p.page_labels[0]) if len(p.page_labels) == 1 else [g_id(l) for l in p.page_labels]
    pages = []
    for f in p.facets:
        if f.page not in pages:
            pages.append(f.page)
    front["index_page_id"] = gi_id(pages[0]) if len(pages) == 1 else [gi_id(x) for x in pages]
    if p.references:
        front["ruling_references"] = [{"ref": r.ref_ar} for r in p.references]
    if ruling_index:
        front["ruling_index"] = ruling_index
    shared = shared_with(vid, p)
    if shared:
        front["shared_with"] = shared
    if p.anomalies:  # a recorded source anomaly of the principle (listed under «ملاحظات على نص المصدر»)
        front["source_anomalies"] = True
    return front


def principle_body(cfg: dict, p: Principle, principles: dict[str, Principle] | None = None, held: set | None = None) -> list[str]:
    lines: list[str] = [f"# {md_escape(p.display_title)}", ""]
    for i, f in enumerate(p.facets):
        if i > 0:
            lines += [f"## {md_escape(f.title_ar or fallback_title(f.wording_paragraphs))}", ""]
        for para in f.wording_paragraphs:
            lines += [md_escape(para), ""]
        if f.reference_line:
            lines += [md_escape(f.reference_line), ""]
    for alt in p.alt_wordings:
        lines += [f"## صيغة أخرى واردة في {md_escape(alt.file)}", ""]
        for para in alt.paragraphs:
            lines += [md_escape(para), ""]
        if alt.reference_line:
            lines += [md_escape(alt.reference_line), ""]
    return lines


# ----------------------------------------------------------------------------
# Volume index (one per volume)
# ----------------------------------------------------------------------------


def _topic_of(f) -> tuple:
    h = {d["level"]: d for d in f.hierarchy}
    return (h.get("letter", {}).get("title_ar"), h.get("topic", {}).get("title_ar"))


def _subtopic_of(f) -> str | None:
    h = {d["level"]: d for d in f.hierarchy}
    return h["subtopic"]["title_ar"] if "subtopic" in h else None


def _facet_rows(principles: dict[str, Principle]) -> list[tuple]:
    """Every facet of the volume in index order (block, then number)."""
    return sorted(((k, f) for k, p in principles.items() for f in p.facets), key=lambda kf: (kf[1].block_index, key_sort(kf[0])))


def _topic_facets(facet_rows: list[tuple], L, T) -> list[tuple]:
    return [(k, f) for k, f in facet_rows if _topic_of(f) == (L.letter, T.title_ar)]


def _index_row(k: str, f, held_items: dict, principles_dir: str) -> str:
    """One row of the index table: keywords linked to the principle file, P, G and GI."""
    keywords = " — ".join(x for x in (_subtopic_of(f), f.title_ar if f.title_basis == "bullet_title" else None) if x)
    label = _cell(keywords or f.title_ar or "")
    cell = f"{label} ({HELD_MARK})" if k in held_items else md_link(label, principles_dir + principle_filename(k))
    return f"| {cell} | {p_id(k)} | {g_id(f.page_label)} | {gi_id(f.page)} |"


SOURCE_ANOMALIES_HEADING = "ملاحظات على نص المصدر"


def _anomaly_key(rec: dict) -> str | None:
    return record_key(rec.get("principle"))  # the normaliser of the pipeline's anomaly records too


def anomaly_note_ar(rec: dict) -> str:
    """The published note of a recorded source anomaly: a multi-line record (a YAML block scalar) has its non-blank
    lines joined by one space, as Markdown reads a soft line break, so the item stays one lint-clean line; the record
    keeps its lines in work/anomalies."""
    return " ".join(x.strip() for x in str(rec.get("note_ar") or rec.get("observed") or "").splitlines() if x.strip())


def source_anomaly_lines(cfg: dict, anomalies: list[dict] | None, published=None) -> list[str]:
    """The «ملاحظات على نص المصدر» section of the volume's index.md and volume-details.md (spec §5, §8, §9): one item
    per recorded source anomaly (work/anomalies/<volume_id>.yaml), naming the principle_id with a relative link (only
    to a published file: `published` holds the keys of the published files, None for all) and the recorded Arabic
    description verbatim. Empty when nothing is recorded."""
    if not anomalies:
        return []
    lines = [f"## {SOURCE_ANOMALIES_HEADING}", ""]
    for rec in anomalies:
        key = _anomaly_key(rec)
        first = md_escape(anomaly_note_ar(rec))
        if key is None:
            lines.append(f"- {first}")
        else:
            pid = f"`{principle_id(cfg['volume_id'], key)}`"
            linked = published is None or key in published
            lines.append(f"- {md_link(p_id(key), 'Principles/' + principle_filename(key))} {pid}: {first}" if linked else f"- {pid}: {first}")
    return lines + [""]


def _volume_index_doc(cfg: dict, parse: IndexParse, principles: dict[str, Principle], anomalies: list[dict] | None = None,
                      held_items: dict | None = None) -> SplitDoc:
    """The volume index as one document: frontmatter, body lines, the printed index page (GI) of every row line, where
    the letters start (the end of the preamble) and where the anomaly section starts."""
    vid = cfg["volume_id"]
    held_items = held_items or {}
    body: list[str] = [f"# {volume_heading(cfg)}", ""]
    titles = cfg.get("table_index_titles") or {}
    for kind in table_index_groups(parse):  # the volume's other index tables, published verbatim beside this index
        body += [f"- {md_link(titles.get(kind) or TABLE_INDEX_FILES[kind], TABLE_INDEX_FILES[kind])}", ""]
    codes = topic_codes(parse.letters)
    if codes:  # one line linking the volume's topic files (revision 28/11/2026 (2))
        body += ["- الموضوعات: " + " · ".join(md_link(md_escape(T.title_ar), f"{TOPICS_DIR}/{code}.md") for _L, T, code in codes), ""]
    published = len(principles) - len(held_items)
    if parse.summary_rows:
        body += ["## موضوعات المجلد", ""]
        for row in parse.summary_rows:
            label = row["letter_label"] if row["letter_label"].rstrip().endswith(":") else row["letter_label"] + ":"  # as printed
            body += [md_escape(f"{label} {row['topics_text']}"), ""]
    preamble_end = len(body)
    pages: list[int | None] = [None] * len(body)
    facet_rows = _facet_rows(principles)
    for L in parse.letters:
        body += [f"## {md_escape(L.label)}", ""]
        for T in L.topics:
            body += [f"### {md_escape(T.title_ar)}", ""]
            for o in T.outline:
                body += [md_escape(o), ""]
            rows = _topic_facets(facet_rows, L, T)
            if not rows:
                continue
            body += INDEX_TABLE_HEADER
            for k, f in rows:
                body.append(_index_row(k, f, held_items, "Principles/"))
                pages += [None] * (len(body) - 1 - len(pages)) + [f.page]
            body.append("")
    tail_start = len(body)
    body += source_anomaly_lines(cfg, anomalies, {k for k in principles if k not in held_items})
    pages += [None] * (len(body) - len(pages))
    front = {**_identity_front(cfg), "volume_id": vid, "principle_count": published}
    if held_items:
        front["principles_held"] = len(held_items)
    return SplitDoc("index.md", front, body, pages, preamble_end, tail_start)


def volume_index(cfg: dict, parse: IndexParse, principles: dict[str, Principle], anomalies: list[dict] | None = None,
                 held_items: dict | None = None) -> str:
    """The volume's complete printed index, unsplit (the rendering that its parts joined equal)."""
    doc = _volume_index_doc(cfg, parse, principles, anomalies, held_items)
    return rtl_file(doc.front, doc.body)


def volume_index_files(cfg: dict, parse: IndexParse, principles: dict[str, Principle], anomalies: list[dict] | None = None,
                       held_items: dict | None = None, cap: int = NAV_MAX_BYTES) -> dict[str, str]:
    """index.md, split into parts index-<NN>.md when it would exceed `cap` bytes (revision 28/11/2026-b (2))."""
    return split_file(_volume_index_doc(cfg, parse, principles, anomalies, held_items), cap)


# ----------------------------------------------------------------------------
# No oversized file (revision 28/11/2026-b (2)): a large index file published as parts <name>-<NN>.md
# ----------------------------------------------------------------------------

SPLIT_FILES = ("index.md", "rulings-index.md", "instruments-index.md")
RE_SPLIT_PART = re.compile(r"(index|rulings-index|instruments-index)-([0-9]{2})\.md")
# the generated heading of the parts list of a split file's base
SPLIT_LISTING_HEADING = "## أجزاء الملف (مول\u064e\u0651د)"


@dataclass
class SplitDoc:
    """A file as body lines before rendering: `pages[i]` is the printed index page (GI) of a table row line, None for
    every other line; body[:preamble_end] stays in the base, body[tail_start:] (the anomaly section) is its own part."""
    name: str
    front: dict
    body: list[str]
    pages: list[int | None]
    preamble_end: int
    tail_start: int


def split_part_name(name: str, n: int) -> str:
    return f"{name[:-3]}-{n:02d}.md"


def _is_delimiter(line: str) -> bool:
    return line.startswith("|") and "---" in line and not line.replace("|", "").replace("-", "").strip()


def _strip_blank(lines: list[str]) -> list[str]:
    a, b = 0, len(lines)
    while a < b and lines[a] == "":
        a += 1
    while b > a and lines[b - 1] == "":
        b -= 1
    return lines[a:b]


def _page_range(pages: list[int]) -> str:
    return "" if not pages else gi_id(pages[0]) if pages[0] == pages[-1] else f"{gi_id(pages[0])}–{gi_id(pages[-1])}"


def split_file(doc: SplitDoc, cap: int = NAV_MAX_BYTES) -> dict[str, str]:
    """The file alone when it is within `cap` bytes; otherwise its base and parts <name>-<NN>.md. The body after the
    preamble is cut only between whole rows at printed page boundaries: consecutive pages fill a part while it stays
    within the cap, and a page larger than the cap on its own is cut between whole rows, each of its parts carrying
    `page` and naming its neighbours in continues_from / continues_in. Rows stay verbatim and in printed order; no
    heading is repeated; a part that starts inside a table repeats the table's header (frontmatter
    table_header_repeated) so that its rows stay a table. The anomaly section is a part of its own. The base keeps
    the frontmatter, the preamble (headings and links) and lists its parts with their page ranges."""
    whole = rtl_file(doc.front, doc.body)
    if _utf8_size(whole) <= cap:
        return {doc.name: whole}
    body, pages = doc.body, doc.pages
    head_of: dict[int, tuple[str, str]] = {}  # row line -> the header and delimiter lines of its table
    head: tuple[str, str] | None = None
    for i, line in enumerate(body):
        if pages[i] is None and i + 1 < len(body) and line.startswith("|") and _is_delimiter(body[i + 1]):
            head = (line, body[i + 1])
        elif pages[i] is not None and head is not None:
            head_of[i] = head
    # page units: the lines of one printed page; the lines before a page's first row (headings, outline, table header)
    # go with that page, a blank line after a row stays with the row
    units: list[tuple[int | None, list[int]]] = []
    pending: list[int] = []
    for i in range(doc.preamble_end, doc.tail_start):
        if pages[i] is None:
            pending.append(i)
            continue
        if units and units[-1][0] == pages[i]:
            units[-1][1].extend(pending + [i])
        else:
            while units and pending and body[pending[0]] == "":
                units[-1][1].append(pending.pop(0))
            units.append((pages[i], pending + [i]))
        pending = []
    if pending:
        if units:
            units[-1][1].extend(pending)
        else:
            units.append((None, pending))

    def render(n: int, idx: list[int], page: int | None = None, before: str | None = None, after: str | None = None) -> str:
        content = _strip_blank([body[i] for i in idx])
        first_row = next((i for i in idx if body[i] != ""), None)
        repeated = first_row is not None and pages[first_row] is not None and first_row in head_of
        row_pages = sorted({p for i in idx if (p := pages[i]) is not None})
        front: dict = {k: doc.front[k] for k in ("volume_id",) if k in doc.front}
        front |= {"part_of": doc.name, "part": f"{n:02d}"}
        if page is not None:
            front["page"] = gi_id(page)
        if before:
            front["continues_from"] = before
        if after:
            front["continues_in"] = after
        if row_pages:
            front["index_page_id"] = [gi_id(x) for x in row_pages]
        front["row_count"] = sum(1 for i in idx if pages[i] is not None)
        if repeated:
            front["table_header_repeated"] = True
        lines = [f"- {md_link(doc.name, doc.name)}", ""] + (list(head_of[first_row]) if repeated else []) + content
        return rtl_file(front, lines)

    def fits(idx: list[int], n: int, **kw) -> bool:
        return _utf8_size(render(n, idx, **kw)) <= cap

    parts: list[dict] = []
    cur: list[int] = []
    for page, idx in units:
        if fits(cur + idx, len(parts) + 1):
            cur = cur + idx
            continue
        if cur:
            parts.append({"idx": cur})
            cur = []
        if fits(idx, len(parts) + 1):
            cur = list(idx)
            continue
        atoms: list[list[int]] = []  # a row with the lines before it; trailing lines stay with the last row
        run: list[int] = []
        for i in idx:
            run.append(i)
            if pages[i] is not None:
                atoms.append(run)
                run = []
        if run and atoms:
            atoms[-1].extend(run)
        elif run:
            atoms.append(run)
        run, first = [], True
        for atom in atoms:
            n = len(parts) + 1
            # measured with both neighbour keys, so that the finished part stays within the cap
            if run and not fits(run + atom, n, page=page, before=None if first else split_part_name(doc.name, n - 1),
                                after=split_part_name(doc.name, n + 1)):
                parts.append({"idx": run, "page": page})
                run, first = [], False
            run = run + atom
        parts.append({"idx": run, "page": page})
    if cur:
        parts.append({"idx": cur})
    tail = list(range(doc.tail_start, len(body)))
    if _strip_blank([body[i] for i in tail]):
        parts.append({"idx": tail})
    out: dict[str, str] = {}
    listing = ["| الجزء | الصفحات | عدد الصفوف |", "| --- | --- | --- |"]
    listed: list[dict] = []
    for n, part in enumerate(parts, start=1):
        name = split_part_name(doc.name, n)
        page = part.get("page")
        same = [m for m in (n - 1, n + 1) if 1 <= m <= len(parts) and page is not None and parts[m - 1].get("page") == page]
        before = split_part_name(doc.name, n - 1) if n - 1 in same else None
        after = split_part_name(doc.name, n + 1) if n + 1 in same else None
        out[name] = render(n, part["idx"], page, before, after)
        row_pages = [pages[i] for i in part["idx"] if pages[i] is not None]
        entry: dict = {"file": name}
        if row_pages:
            entry |= {"first_page": gi_id(row_pages[0]), "last_page": gi_id(row_pages[-1])}
        entry["row_count"] = len(row_pages)
        listed.append(entry)
        label = _page_range(row_pages) or md_escape(next((body[i] for i in part["idx"] if body[i]), "").lstrip("# "))
        listing.append(f"| {md_link(name, name)} | {label} | {len(row_pages)} |")
    front = dict(doc.front)
    front["parts"] = listed
    out[doc.name] = rtl_file(front, _strip_blank(body[:doc.preamble_end]) + ["", SPLIT_LISTING_HEADING, ""] + listing + [""])
    return out


def _inner(text: str) -> list[str]:
    return text.split('<div dir="rtl">\n\n', 1)[1].rsplit("\n\n</div>\n", 1)[0].split("\n")


def _front_of(text: str) -> dict:
    return load_yaml(text[4:text.index("\n---\n", 4) + 1]) or {}


def split_parts(files: dict[str, str], name: str) -> list[str]:
    """The paths of the parts the base `name` lists (relative to the same folder as `name`), [] when not split."""
    if name not in files:
        return []
    folder = name.rsplit("/", 1)[0] + "/" if "/" in name else ""
    return [folder + str(p["file"]) for p in _front_of(files[name]).get("parts") or []]


def join_split_file(files: dict[str, str], name: str) -> str | None:
    """The unsplit rendering of `name` rebuilt from its base and parts (the base itself when it is not split); None
    when the file or a listed part is missing. The base's preamble, then each part's rows in part order: a part that
    repeats its table header continues the table, any other part follows after one blank line."""
    if name not in files:
        return None
    text = files[name]
    front = _front_of(text)
    if not front.get("parts"):
        return text
    parts = split_parts(files, name)
    del front["parts"]
    base = _inner(text)
    cut = len(base) - 1 - base[::-1].index(SPLIT_LISTING_HEADING) if SPLIT_LISTING_HEADING in base else len(base)
    lines = _strip_blank(base[:cut])
    for rel in parts:
        if rel not in files:
            return None
        content = _inner(files[rel])[2:]
        if _front_of(files[rel]).get("table_header_repeated"):
            lines += content[2:]
        else:
            lines += [""] + content
    return rtl_file(front, lines)


def index_part_targets(index_files: dict[str, str]) -> tuple[list[str], list[list[str]]]:
    """Where the volume index (base and parts) holds each printed topic: for the n-th «###» topic heading, the file
    holding the heading, and for each of its rows the file holding the row."""
    headings: list[str] = []
    rows: list[list[str]] = []
    order = ["index.md"] + split_parts(index_files, "index.md")
    open_topic = False
    for rel in order:
        if rel not in index_files:
            continue
        lines = _inner(index_files[rel])
        if rel != "index.md":
            lines = lines[2:]
        for line in lines:
            if line.startswith("### "):
                headings.append(rel)
                rows.append([])
                open_topic = True
            elif line.startswith("## "):
                open_topic = False
            elif open_topic and line.startswith("| ") and line not in INDEX_TABLE_HEADER:
                rows[-1].append(rel)
    return headings, rows


# ----------------------------------------------------------------------------
# Topic navigation (revision 28/11/2026 (2)): topics/<topic_id>.md, parts, the cross-volume catalog
# ----------------------------------------------------------------------------


def _subtopic_heading(f) -> str | None:
    """The printed sub-topic of a facet, label and title («أولاً/ الإجراءات القضائية»), or None."""
    h = {d["level"]: d for d in f.hierarchy}
    s = h.get("subtopic")
    return " ".join(x for x in (s.get("label_ar"), s.get("title_ar")) if x) if s else None


def _utf8_size(text: str) -> int:
    return len(text.encode("utf-8"))


def _part_name(code: str, n: int) -> str:
    return f"{code}-{n:02d}.md"


def _topic_part(cfg: dict, topic_front: dict, code: str, headings: list[str], n: int, sub: str | None, rows: list[str],
                continues_from: str | None = None, continues_in: str | None = None, index_target: str = "index.md") -> str:
    """Part <n> of a split topic: the letter and topic headings, the printed sub-topic and its rows (or a run of them).
    A sub-topic split between rows names its neighbouring parts in the frontmatter only (continues_from: the part
    before, continues_in: the part after; omitted when none): no line is added to the printed text."""
    front = {"volume_id": topic_front["volume_id"], "topic_id": topic_front["topic_id"], "part": f"{n:02d}"}
    if continues_from:
        front["continues_from"] = continues_from
    if continues_in:
        front["continues_in"] = continues_in
    front |= {"index_letter": topic_front["index_letter"], "topic_title_ar": topic_front["topic_title_ar"], "row_count": len(rows)}
    body = [f"# {volume_heading(cfg)}", "", f"- {md_link('الموضوع', f'{code}.md')} · {md_link('فهرس المجلد', '../' + index_target)}", ""]
    body += headings + ([f"#### {md_escape(sub)}", ""] if sub else []) + INDEX_TABLE_HEADER + rows + [""]
    return rtl_file(front, body)


def topic_files(cfg: dict, parse: IndexParse, principles: dict[str, Principle], held_items: dict | None = None,
                cap: int = NAV_MAX_BYTES, index_files: dict[str, str] | None = None) -> dict[str, str]:
    """One file per printed topic, topics/<code>.md: the letter and topic headings, the topic's outline lines and
    exactly the index rows printed under the topic (the columns and links of index.md, relative to topics/). A file
    above `cap` bytes is split at its printed sub-topics into parts topics/<code>-<NN>.md, one part per sub-topic in
    source order; a sub-topic above the cap on its own continues over further parts, split between rows. The topic
    file then lists its parts with their row counts. With `index_files` (the volume index, split or not), the link
    «فهرس المجلد» goes to the index file holding the topic's heading (a part: to the one holding its first row), so
    that it points into the part that holds the target (revision 28/11/2026-b (2))."""
    vid = cfg["volume_id"]
    held_items = held_items or {}
    facet_rows = _facet_rows(principles)
    out: dict[str, str] = {}
    ordinal = {id(T): n for n, T in enumerate(T for L in parse.letters for T in L.topics)}
    held_at, rows_at = index_part_targets(index_files) if index_files else ([], [])

    def target(T, row: int | None = None) -> str:
        n = ordinal[id(T)]
        if row is not None and n < len(rows_at) and row < len(rows_at[n]):
            return rows_at[n][row]
        return held_at[n] if n < len(held_at) else "index.md"

    for L, T, code in topic_codes(parse.letters):
        facets = _topic_facets(facet_rows, L, T)
        rows = [_index_row(k, f, held_items, "../Principles/") for k, f in facets]
        front = {"volume_id": vid, "topic_id": f"{vid}:{code}", "index_letter": L.letter, "topic_title_ar": T.title_ar, "row_count": len(rows)}
        headings = [f"## {md_escape(L.label)}", "", f"### {md_escape(T.title_ar)}", ""]
        head = [f"# {volume_heading(cfg)}", "", f"- {md_link('فهرس المجلد', '../' + target(T))}", ""] + headings
        outline = [x for o in T.outline for x in (md_escape(o), "")]
        whole = rtl_file(front, head + outline + (INDEX_TABLE_HEADER + rows + [""] if rows else []))
        if _utf8_size(whole) <= cap:
            out[f"{TOPICS_DIR}/{code}.md"] = whole
            continue
        groups: list[tuple[str | None, list[str]]] = []  # consecutive rows of one printed sub-topic
        for (_k, f), row in zip(facets, rows):
            sub = _subtopic_heading(f)
            if groups and groups[-1][0] == sub:
                groups[-1][1].append(row)
            else:
                groups.append((sub, [row]))

        parts: list[tuple[str | None, list[str], int]] = []  # (sub-topic, rows, group index)
        for gi, (sub, group) in enumerate(groups):
            if _utf8_size(_topic_part(cfg, front, code, headings, len(parts) + 1, sub, group)) <= cap:
                parts.append((sub, group, gi))
                continue
            run: list[str] = []
            continued = False  # whether this run continues a part of the same sub-topic
            for row in group:
                n = len(parts) + 1
                # measured with the neighbour keys the run may carry, so that the finished part stays within the cap
                trial = _topic_part(cfg, front, code, headings, n, sub, run + [row],
                                    _part_name(code, n - 1) if continued else None, _part_name(code, n + 1))
                if run and _utf8_size(trial) > cap:
                    parts.append((sub, run, gi))
                    run, continued = [], True
                run.append(row)
            parts.append((sub, run, gi))
        listing = ["| الجزء | الموضوع الفرعي | عدد الصفوف |", "| --- | --- | --- |"]
        offset = 0
        for n, (sub, part_rows, gi) in enumerate(parts, start=1):
            name = f"{code}-{n:02d}"
            before = _part_name(code, n - 1) if n > 1 and parts[n - 2][2] == gi else None
            after = _part_name(code, n + 1) if n < len(parts) and parts[n][2] == gi else None
            out[f"{TOPICS_DIR}/{name}.md"] = _topic_part(cfg, front, code, headings, n, sub, part_rows, before, after, target(T, offset))
            offset += len(part_rows)
            listing.append(f"| {md_link(name, name + '.md')} | {_cell(sub or '')} | {len(part_rows)} |")
        front["parts"] = [{"file": f"{code}-{n:02d}.md", "row_count": len(r)} for n, (_s, r, _g) in enumerate(parts, start=1)]
        out[f"{TOPICS_DIR}/{code}.md"] = rtl_file(front, head + outline + listing + [""])
    return out


def topic_catalog_entries(files: dict[str, str]) -> list[dict]:
    """The topics of one volume, read back from its topic files (parts are not topics), in file-name order."""
    entries = []
    for rel in sorted(files):
        if not (rel.startswith(TOPICS_DIR + "/") and rel.count("/") == 1):
            continue
        text = files[rel]
        front = load_yaml(text[4:text.index("\n---\n", 4) + 1])
        if "part" not in front:
            entries.append({k: front[k] for k in ("topic_id", "index_letter", "topic_title_ar", "row_count")})
    return entries


def _letter_rank(letter: str) -> int:
    order = list(LETTER_SLUGS)
    slug = letter_slug(letter)
    return next((i for i, x in enumerate(order) if LETTER_SLUGS[x] == slug), len(order))


def _catalog_groups(volumes: list[tuple[str, list[dict]]]) -> set[tuple[str, str]]:
    return {(unicodedata.normalize("NFC", e["index_letter"]), unicodedata.normalize("NFC", e["topic_title_ar"])) for _f, es in volumes for e in es}


def topic_catalog(volumes: list[tuple[str, list[dict]]], part: bool = False) -> str:
    """Saudi-Principles/topics.md: per letter and topic as printed, the volumes that print it, each with a link to its
    topic file and its row count. Topics of different volumes are grouped only when their printed names are identical
    after NFC. Letters follow the fixed table; topics follow their first appearance (volumes by folder, topics in
    source order). A `part` (one volume's catalog, topics-<volume_id>.md) also links topics.md."""
    def nfc(text: str) -> str:
        return unicodedata.normalize("NFC", text)

    groups: dict[tuple[str, str], list[tuple[str, dict]]] = {}
    first: dict[tuple[str, str], tuple[int, int]] = {}
    for rank, (folder, entries) in enumerate(sorted(volumes, key=lambda v: v[0])):
        for e in entries:
            key = (nfc(e["index_letter"]), nfc(e["topic_title_ar"]))
            groups.setdefault(key, []).append((folder, e))
            first.setdefault(key, (rank, int(e["topic_id"].rsplit("-", 1)[1])))
    body = ["# فهرس الموضوعات", "", f"- {md_link('سجل المجلدات', 'index.md')}", ""]
    if part:
        body[-1:-1] = [f"- {md_link('فهرس الموضوعات', TOPIC_CATALOG)}"]
    letters = sorted({k[0] for k in groups}, key=lambda x: (_letter_rank(x), x))
    for letter in letters:
        body += [f"## {md_escape(letter)}", ""]
        for key in sorted((k for k in groups if k[0] == letter), key=lambda k: (first[k], k[1])):
            body += [f"### {md_escape(key[1])}", ""]
            for folder, e in groups[key]:
                code = e["topic_id"].split(":", 1)[1]
                body.append(f"- {md_link(folder, f'{folder}/{TOPICS_DIR}/{code}.md')} — الصفوف: {e['row_count']}")
            body.append("")
    front = {"volumes": sorted(v[0] for v in volumes), "topic_count": len(groups)}
    if part:
        front["part_of"] = TOPIC_CATALOG
    return rtl_file(front, body)


def catalog_part_name(folder: str) -> str:
    return f"topics-{folder}.md"


def topic_catalog_files(volumes: list[tuple[str, list[dict]]], cap: int = NAV_MAX_BYTES) -> dict[str, str]:
    """The collection topic catalog: topics.md alone when it is within `cap` bytes; otherwise one part per volume,
    topics-<volume_id>.md (the catalog of that volume), and topics.md listing the parts with their topic counts."""
    whole = topic_catalog(volumes)
    if _utf8_size(whole) <= cap:
        return {TOPIC_CATALOG: whole}
    out: dict[str, str] = {}
    parts = []
    body = ["# فهرس الموضوعات", "", f"- {md_link('سجل المجلدات', 'index.md')}", ""]
    for folder, entries in sorted(volumes, key=lambda v: v[0]):
        name = catalog_part_name(folder)
        out[name] = topic_catalog([(folder, entries)], part=True)
        count = len(_catalog_groups([(folder, entries)]))
        parts.append({"file": name, "volume_id": folder, "topic_count": count})
        body.append(f"- {md_link(name, name)} — {folder} — الموضوعات: {count}")
    body.append("")
    front = {"volumes": sorted(v[0] for v in volumes), "topic_count": len(_catalog_groups(volumes)), "parts": parts}
    out[TOPIC_CATALOG] = rtl_file(front, body)
    return out


# ----------------------------------------------------------------------------
# Volume details
# ----------------------------------------------------------------------------


def _catalog_rows(lines: list[str]) -> list[tuple[str, str]]:
    rows = []
    for l in lines:
        m = RE_CATALOG_LABEL.match(l)
        if m and not re.search(r"[0-9]", m.group("label")):
            rows.append((m.group("label").strip(), m.group("value").strip()))
    return rows


# ----------------------------------------------------------------------------
# Other index tables of the volume (rulings, decisions, instruments): verbatim tables
# ----------------------------------------------------------------------------

TABLE_INDEX_FILES = {"instruments": "instruments-index.md", "rulings": "rulings-index.md"}
# revision 28/11/2026 (5): the generated last column of the table indexes, linking the resolved principle file(s)
GENERATED_COLUMN_AR = "الملف (مول\u064e\u0651د)"
# the printed column headers the joins read (Arabic vocabulary of the source)
COLLECTION_NUMBER_SUFFIX_AR = "في المجموعة"  # «رقم الحكم في المجموعة», «رقم القرار في المجموعة»
SERIAL_HEADER_AR = "م"
PAGE_HEADER_AR = "رقم الصفحة"
RE_PAGE_SEPARATOR = re.compile(r"\s*[،,]\s*")


def table_index_kind(page: dict) -> str:
    """The index a table page belongs to, from its own column header (Arabic vocabulary of the source)."""
    header = " ".join(page.get("header") or [])
    return "instruments" if "مستند" in header else "rulings"


def table_index_groups(parse: IndexParse) -> dict[str, list[dict]]:
    """Table pages grouped by index kind, in page order; a page without a header continues the previous page's index."""
    groups: dict[str, list[dict]] = {}
    kind = None
    for page in parse.table_pages:
        if page.get("header") or kind is None:
            kind = table_index_kind(page)
        groups.setdefault(kind, []).append(page)
    return groups


def table_index_layout(parse: IndexParse) -> dict[str, list[dict]]:
    """Per index kind, its printed layout in source order: section headings ({"heading"}) and tables ({"section",
    "header", "width", "rows": [(cells, loc)]}). A table continues across pages until a new heading or a different
    printed header; a page without a header continues the open table. `header` is None for a table printed without
    a header row; `section` is the last heading printed above the table (None when there is none)."""
    out: dict[str, list[dict]] = {}
    for kind, pages in table_index_groups(parse).items():
        items: list[dict] = []
        table: dict | None = None
        section: str | None = None
        for page in pages:
            for h in page["headings"]:
                items.append({"heading": h})
                section, table = h, None
            new_header = page.get("header")
            if new_header and (table is None or new_header != table["header"]):
                table = {"section": section, "header": new_header, "width": len(new_header), "rows": []}
                items.append(table)
            elif table is None:
                width = max([len(new_header or [])] + [len(r) for r in page["rows"]])
                table = {"section": section, "header": None, "width": width, "rows": []}
                items.append(table)
            locs = page.get("row_locs") or []
            for i, row in enumerate(page["rows"]):
                table["rows"].append((row, locs[i] if i < len(locs) else f"page[{page['page']}]:row{i}"))
        out[kind] = items
    return out


def _file_link(key: str) -> str:
    return md_link(p_id(key), "Principles/" + principle_filename(key))


SPAN_MARK = "~"  # after a within_span link of the instruments index (revision 28/11/2026 (5), review follow-up)


def instrument_cell(page_links: list[tuple[str, list[str], str]]) -> str:
    """The generated cell of an instruments row: page -> file pairs in printed page order, «6: [P0002](..)، [P0039](..)؛
    11: [P0003](..)~»; a within_span link carries a trailing «~», an exact link none."""
    return "؛ ".join(f"{_cell(page)}: " + "، ".join(_file_link(k) + (SPAN_MARK if basis == "within_span" else "") for k in keys)
                     for page, keys, basis in page_links)


def _table_index_docs(cfg: dict, parse: IndexParse, links: dict[str, list[str]] | None = None,
                      page_links: dict[str, list[tuple[str, list[str], str]]] | None = None) -> list[SplitDoc]:
    """The table index files as documents (see table_indexes); each row line carries its printed index page (GI)."""
    titles = cfg.get("table_index_titles") or {}
    groups = table_index_groups(parse)
    page_of = {(page.get("row_locs") or [])[i] if i < len(page.get("row_locs") or []) else f"page[{page['page']}]:row{i}": page["page"]
               for page in parse.table_pages for i in range(len(page["rows"]))}
    out: list[SplitDoc] = []
    for kind, items in table_index_layout(parse).items():
        body: list[str] = [f"# {md_escape(titles.get(kind) or volume_heading(cfg))}", ""]
        pages: list[int | None] = [None, None]
        open_table = False
        for item in items:
            if open_table:
                body.append("")
                open_table = False
            if "heading" in item:
                body += [f"## {md_escape(item['heading'])}", ""]
                continue
            header = item["header"] or [""] * item["width"]  # a table without a printed header: an empty header keeps the GFM table valid
            extra = [GENERATED_COLUMN_AR] if links is not None else []
            if item["header"] or extra:
                body.append("| " + " | ".join(_cell(c) for c in header + extra) + " |")
            else:
                body.append("|" + "  |" * len(header))
            body.append("|" + " --- |" * (len(header) + len(extra)))
            open_table = True
            for row, loc in item["rows"]:
                cells = [_cell(c) for c in row + [""] * (len(header) - len(row))]
                if links is not None and kind == "instruments" and page_links is not None:
                    cells.append(instrument_cell(page_links.get(loc, [])))
                elif links is not None:
                    cells.append("، ".join(_file_link(k) for k in links.get(loc, [])))
                body.append("| " + " | ".join(cells) + " |")
                pages += [None] * (len(body) - 1 - len(pages)) + [page_of.get(loc)]
        if open_table:
            body.append("")
        pages += [None] * (len(body) - len(pages))
        front = {**_identity_front(cfg), "volume_id": cfg["volume_id"], "index_kind": kind,
                 "index_page_id": [gi_id(p["page"]) for p in groups[kind]]}
        out.append(SplitDoc(TABLE_INDEX_FILES[kind], front, body, pages, 2, len(body)))
    return out


def table_indexes(cfg: dict, parse: IndexParse, links: dict[str, list[str]] | None = None,
                  page_links: dict[str, list[tuple[str, list[str], str]]] | None = None) -> dict[str, str]:
    """One file per index kind, unsplit. Each section heading printed above a table becomes a «##» heading; each table
    keeps its header row as printed, its columns in the source order right to left (first Markdown column = rightmost);
    rows continue across pages until a new heading or a different header. Cells are verbatim, wraps joined.
    With `links` (row location -> principle keys, revision 28/11/2026 (5)) every table gains the generated last
    column «الملف (مولَّد)»; without it the printed columns alone are rendered (the verifier's comparison). With
    `page_links` an instruments row's generated cell gives its page -> file pairs (instrument_cell)."""
    return {doc.name: rtl_file(doc.front, doc.body) for doc in _table_index_docs(cfg, parse, links, page_links)}


def table_index_files(cfg: dict, parse: IndexParse, links: dict[str, list[str]] | None = None,
                      page_links: dict[str, list[tuple[str, list[str], str]]] | None = None, cap: int = NAV_MAX_BYTES) -> dict[str, str]:
    """The published table index files: each split into parts <name>-<NN>.md when it would exceed `cap` bytes."""
    out: dict[str, str] = {}
    for doc in _table_index_docs(cfg, parse, links, page_links):
        out.update(split_file(doc, cap))
    return out


# ----------------------------------------------------------------------------
# Table index joins (revision 28/11/2026 (4) and (5)): evidenced, basis recorded, never fuzzy
# ----------------------------------------------------------------------------


@dataclass
class TableJoins:
    links: dict[str, list[str]] = field(default_factory=dict)  # table row location -> linked principle keys, in link order
    # instruments row location -> (printed page, linked keys, basis) per linked page, in printed page order
    page_links: dict[str, list[tuple[str, list[str], str]]] = field(default_factory=dict)
    ruling_index: dict[str, list[dict]] = field(default_factory=dict)  # principle key -> its rulings-index rows (frontmatter)
    counts: dict[str, dict[str, int]] = field(default_factory=dict)  # per index kind: rows (rulings) or pages (instruments) per basis
    notes: list[str] = field(default_factory=list)  # rows or pages not joined (build-report notes, project rule 3)


def _column(header: list[str] | None, test) -> int | None:
    return next((i for i, h in enumerate(header or []) if test(h.strip())), None)


def _span_starts(principles: dict[str, Principle]) -> list[tuple[int, str]]:
    """(printed page, key) for every numeric page label of every principle, in page then key order: each label is a
    page where a printed listing of the principle starts."""
    return sorted(((int(label), k) for k, p in principles.items() for label in p.page_labels if label.isdecimal()),
                  key=lambda s: (s[0], key_sort(s[1])))


def _join_ruling_row(row: list[str], header: list[str] | None, principles: dict[str, Principle]) -> tuple[str | None, str | None, str]:
    """(key, join_basis, reason) of one rulings-index row; key None when the row is not joined (reason says why).

    The collection number is the cell under the header ending «في المجموعة» when the table has one, else the «م»
    cell, together with the page); the row belongs to the principle of that number whose page labels include the row's
    «رقم الصفحة» (a principle and a decision of one number are told apart by the page). A number that does not settle
    it leaves the page alone, which joins only when exactly one principle carries it and the row prints no decimal
    collection number that differs from that principle's number (a contradicting number is evidence against it)."""
    if header is None:
        return None, None, "the table prints no header row"
    pcol = _column(header, lambda h: h == PAGE_HEADER_AR)
    page = row[pcol].strip() if pcol is not None and pcol < len(row) else ""
    if not page.isdecimal():
        return None, None, f"no page number under «{PAGE_HEADER_AR}»"
    ncol = _column(header, lambda h: h.endswith(COLLECTION_NUMBER_SUFFIX_AR))
    collection_column = ncol is not None
    if ncol is None:
        ncol = _column(header, lambda h: h == SERIAL_HEADER_AR)
    number = row[ncol].strip() if ncol is not None and ncol < len(row) else ""
    if number.isdecimal():
        by_number = [k for k, p in principles.items() if key_number(k) == int(number) and any(same_page(page, x) for x in p.page_labels)]
        if len(by_number) == 1:
            return by_number[0], "number_and_page", ""
    carriers = [k for k, p in principles.items() if any(same_page(page, x) for x in p.page_labels)]
    if len(carriers) == 1:
        if collection_column and number.isdecimal() and int(number) != key_number(carriers[0]):
            return None, None, f"the printed number {number} differs from {p_id(carriers[0])}, the only file carrying page {page}"
        return carriers[0], "page", ""
    settles = f"number {number}" if number else "no collection number"
    carried = "no file carries" if not carriers else f"{len(carriers)} files carry"
    return None, None, f"{settles} does not settle it and {carried} page {page}"


def _link_instrument_page(page: str, principles: dict[str, Principle], starts: list[tuple[int, str]]) -> tuple[list[str], str | None, str]:
    """(keys, basis, reason) of one printed instrument page: the principle(s) whose page labels include it (exact),
    else the principle whose printed span contains it, the one whose listing starts last on or before the page
    (within_span). The span is bounded: it ends where a later file starts, and for the file that starts last at its
    greatest printed page label. A page before every start, one beyond that bound, or one whose last start is the page
    of several principles, is not linked (keys empty, reason says why)."""
    exact = sorted((k for k, p in principles.items() if any(same_page(page, x) for x in p.page_labels)), key=key_sort)
    if exact:
        return exact, "exact", ""
    if not page.isdecimal():
        return [], None, "not a page number"
    before = [(s, k) for s, k in starts if s <= int(page)]
    if not before:
        return [], None, "no principle starts on or before it"
    last = [k for s, k in before if s == before[-1][0]]
    if len(last) > 1:
        return [], None, f"{len(last)} principles start on page {before[-1][0]}, the last start before it"
    if not any(s > int(page) for s, _k in starts):
        greatest = max(int(label) for label in principles[last[0]].page_labels if label.isdecimal())
        if int(page) > greatest:
            return [], None, f"no file starts after it and it is beyond page {greatest}, the last printed page of {p_id(last[0])}"
    return last, "within_span", ""


def table_index_joins(parse: IndexParse, principles: dict[str, Principle], held: set | None = None) -> TableJoins:
    """The joins of the table indexes to the principle files (revision 28/11/2026 (4) and (5)). A held principle has
    no file: a row or page that resolves to it is not linked and becomes a note."""
    held = held or set()
    joins = TableJoins(counts={"rulings": {"number_and_page": 0, "page": 0, "unjoined": 0},
                               "instruments": {"exact": 0, "within_span": 0, "unlinked": 0}})
    starts = _span_starts(principles)
    for kind, items in table_index_layout(parse).items():
        rel = TABLE_INDEX_FILES[kind]
        for table in (i for i in items if "rows" in i):
            header = table["header"]
            for row, loc in table["rows"]:
                if kind == "rulings":
                    key, basis, reason = _join_ruling_row(row, header, principles)
                    if key is not None and key in held:
                        assert basis is not None  # _join_ruling_row gives a basis with every key
                        key, reason = None, f"the {basis.replace('_', ' ')} joins {p_id(key)}, which is held"
                    if key is None:
                        joins.counts[kind]["unjoined"] += 1
                        joins.notes.append(f"{rel} {loc} not joined: {reason}")
                        continue
                    assert basis is not None  # _join_ruling_row gives a basis with every key
                    joins.counts[kind][basis] += 1
                    joins.links[loc] = [key]
                    entry: dict = {"section_ar": table["section"]} if table["section"] else {}
                    entry["cells"] = [({"header_ar": header[i]} if i < len(header) and header[i] else {}) | {"value_ar": v}
                                      for i, v in enumerate(row)]
                    entry["join_basis"] = basis
                    joins.ruling_index.setdefault(key, []).append(entry)
                    continue
                pcol = _column(header, lambda h: h == PAGE_HEADER_AR)
                cell = row[pcol].strip() if pcol is not None and pcol < len(row) else ""
                printed_pages = [x for x in RE_PAGE_SEPARATOR.split(cell) if x]
                if not printed_pages:  # a row that yields no page is not linked and is a note, like a rulings row
                    why = ("the table prints no header row" if header is None else
                           f"the table prints no «{PAGE_HEADER_AR}» column" if pcol is None else f"no page number under «{PAGE_HEADER_AR}»")
                    joins.counts[kind]["unlinked"] += 1
                    joins.notes.append(f"{rel} {loc} not linked: {why}")
                    continue
                linked: list[str] = []
                for page in printed_pages:
                    keys, basis, reason = _link_instrument_page(page, principles, starts)
                    published = [k for k in keys if k not in held]
                    if not published:
                        joins.counts[kind]["unlinked"] += 1
                        why = f"it resolves to {', '.join(p_id(k) for k in keys)}, held" if keys else reason
                        joins.notes.append(f"{rel} {loc} page {page} not linked: {why}")
                        continue
                    assert basis is not None  # _link_instrument_page gives a basis with every non-empty keys
                    joins.counts[kind][basis] += 1
                    joins.page_links.setdefault(loc, []).append((page, published, basis))
                    linked += [k for k in published if k not in linked]
                if linked:
                    joins.links[loc] = linked
    return joins


RE_PRINTED_REF = re.compile(r"\([^()]*\d{4}\)")  # one printed reference «(أ/211/1439)» of a reference line
RULING_HEADERS_AR = ("رقم القرار", "رقم الاعتراض")  # the column of the row's own ruling (decision or objection)
NumberYear = tuple[frozenset[int], int]


def _numbers_and_year(text: str) -> NumberYear | None:
    """(numbers, year) of a printed ruling identity: the last four-digit group is the year, the other digit groups are
    the numbers («2771، 2893 لعام 1442هـ», «(3147) ورقم (2554) لعام 1441هـ», «(أ/2771-2893/1442)», «(ب/ط101/158/1439)»)."""
    groups = re.findall(r"\d+", text or "")
    if len(groups) < 2 or len(groups[-1]) != 4:
        return None
    return frozenset(int(g) for g in groups[:-1]), int(groups[-1])


def _row_number(entry: dict) -> int | None:
    """The collection number of a joined rulings-index row: under the header ending «في المجموعة», else «م»."""
    cells = entry.get("cells") or []
    for test in (lambda h: h.endswith(COLLECTION_NUMBER_SUFFIX_AR), lambda h: h == SERIAL_HEADER_AR):
        for c in cells:
            if test((c.get("header_ar") or "").strip()) and (c.get("value_ar") or "").strip().isdecimal():
                return int(c["value_ar"].strip())
    return None


def _row_page(entry: dict) -> int | None:
    return next((page_value(c.get("value_ar")) for c in entry.get("cells") or [] if (c.get("header_ar") or "").strip() == PAGE_HEADER_AR), None)


def _row_ruling(entry: dict) -> NumberYear | None:
    """(numbers, year) of the row's own ruling, from the cell under «رقم القرار» or «رقم الاعتراض»."""
    cell = next((c.get("value_ar") or "" for c in entry.get("cells") or [] if (c.get("header_ar") or "").strip() in RULING_HEADERS_AR), "")
    return _numbers_and_year(cell)


def _same_ruling(a: NumberYear | None, b: NumberYear | None) -> bool:
    return a is not None and b is not None and a[1] == b[1] and bool(a[0] & b[0])


def index_cross_checks(principles: dict[str, Principle], joins: TableJoins, held: set | None = None) -> list[dict]:
    """Generic agreement checks between the detailed index and the rulings index (revision 07/12/2026 (5)). Each hit
    is a printed disagreement the vault keeps as printed (project rules 1 and 3); verify requires a configured source
    anomaly for the principle it names, so the reader learns it from the frontmatter flag and the volume notes:
      page_only_join: a rulings row joins the file by its page alone (its number has no file of that number);
      page_of_other_number: a section prints a page that the rulings index gives to other numbers only;
      own_ruling_differs: none of the principle's own references names the ruling of its joined row;
      ruling_printed_elsewhere: a sub-principle reference of the principle's ruling is printed only under other numbers."""
    held = held or set()
    live = {k: p for k, p in principles.items() if k not in held}
    hits: list[dict] = []
    page_numbers: dict[int, set[int]] = {}
    owners: list[tuple[NumberYear, str]] = []
    for key, entries in joins.ruling_index.items():
        for e in entries:
            number, page = _row_number(e), _row_page(e)
            if number is not None and page is not None:
                page_numbers.setdefault(page, set()).add(number)
            if e.get("join_basis") == "page":
                hits.append({"principle": key, "rule": "page_only_join",
                             "detail": f"rulings-index row {number} (page {page}) is joined to this file by its page; no file has number {number}"})
            ruling = _row_ruling(e)
            if ruling is not None and e.get("join_basis") == "number_and_page":
                owners.append((ruling, key))
                own = [_numbers_and_year(r.ref_ar) for r in live[key].references] if key in live else []
                if own and not any(_same_ruling(ruling, o) for o in own):
                    printed = next(c.get("value_ar") for c in e["cells"] if (c.get("header_ar") or "").strip() in RULING_HEADERS_AR)
                    hits.append({"principle": key, "rule": "own_ruling_differs",
                                 "detail": f"the joined rulings-index row prints «{printed}»; the own references print "
                                           + " ".join(r.ref_ar for r in live[key].references)})
    for key, p in sorted(live.items(), key=lambda kv: key_sort(kv[0])):
        for f in p.facets:
            page = page_value(f.page_label)
            others = page_numbers.get(page or -1)
            if others and key_number(key) not in others:
                hits.append({"principle": key, "rule": "page_of_other_number",
                             "detail": f"section {f.facet} prints page {page}, which the rulings index gives to number {', '.join(map(str, sorted(others)))}"})
    carriers: dict[str, set[str]] = {}  # every reference as printed in a section's reference line -> the files printing it
    for key, p in live.items():
        for f in p.facets:
            for ref in RE_PRINTED_REF.findall(f.reference_line or ""):
                carriers.setdefault(ref, set()).add(key)
    for ref, keys in sorted(carriers.items()):
        ny = _numbers_and_year(ref)
        own_keys = sorted({k for ruling, k in owners if _same_ruling(ruling, ny)}, key=key_sort)
        if own_keys and not set(own_keys) & keys:
            for own_key in own_keys:
                hits.append({"principle": own_key, "rule": "ruling_printed_elsewhere",
                             "detail": f"{ref} of this principle's ruling is printed only under {', '.join(p_id(k) for k in sorted(keys, key=key_sort))}"})
    unique = {(h["principle"], h["rule"], h["detail"]): h for h in hits}
    return sorted(unique.values(), key=lambda h: (key_sort(h["principle"]), h["rule"], h["detail"]))


def volume_details(cfg: dict, parse: IndexParse, cataloging_lines: list[str], extraction_summary: dict | None, anomalies: list[dict],
                   year_span: dict | None, file_entries: list[dict], held_count: int = 0,
                   published: set | None = None) -> str:
    body: list[str] = [f"# {volume_heading(cfg)}: بيانات المجلد", ""]
    cover_lines = cfg.get("cover_lines_ar") or []
    if cover_lines:
        body += ["## الغلاف", ""]
        for v in cover_lines:
            body += [md_escape(v), ""]
    if cataloging_lines:
        body += ["## بيانات الفهرسة", ""]
        rows = _catalog_rows(cataloging_lines)
        labelled = {l for l in cataloging_lines if any(l.startswith(r[0]) for r in rows)}
        for l in cataloging_lines:
            if l not in labelled:
                body += [md_escape(l), ""]
        if rows:
            body += ["| البيان | القيمة |", "| --- | --- |"] + [f"| {_cell(a)} | {_cell(b)} |" for a, b in rows] + [""]
    body += source_anomaly_lines(cfg, anomalies, published)
    front: dict = {
        **_identity_front(cfg), "volume_id": cfg["volume_id"], **({"volume_ordinal_ar": cfg["volume_ordinal_ar"]} if cfg.get("volume_ordinal_ar") else {}),
        "year_hijri": str(cfg["year_hijri"]),
        "publisher_ar": cfg["publisher_ar"],
    }
    cat = {k: v for k, v in (cfg.get("cataloging") or {}).items() if k in ("deposit_number", "isbn", "extent_ar")}
    if cat:
        front["cataloging"] = cat
    front["source_origin"] = SOURCE_ORIGIN
    front["source_files"] = [fe["file"] for fe in file_entries]
    return rtl_file(front, body)


# ----------------------------------------------------------------------------
# Collection registry and reader guide
# ----------------------------------------------------------------------------


def collection_registry(volumes: list[dict]) -> str:
    body = ["# مستودع مبادئ المحكمة الإدارية العليا", "", f"- {md_link('فهرس الموضوعات', TOPIC_CATALOG)}",
            f"- {md_link('فهرس الكلمات', WORD_CATALOG)}", f"- {md_link('فهرس كلمات النصوص', TEXT_WORD_CATALOG)}", ""]
    for v in volumes:
        # the year tells apart volumes of the same ordinal (e.g. «المجلد السادس» of 1443 and of 1444)
        label = volume_heading(v)
        # the count is of files: principle files and decision files apart (review follow-up of 28/11/2026)
        decisions = int(v.get("decision_count") or 0)
        body.append(f"- {md_link(label, v['folder'] + '/index.md')} — الملفات: {v['principle_count']} "
                    f"(المبادئ: {int(v['principle_count']) - decisions}، القرارات: {decisions})")
    body.append("")
    # principle_count counts the files (principles and decisions), decision_count the decision files among them
    front = {"volumes": [{"volume_id": v["volume_id"], "folder": v["folder"], "principle_count": v["principle_count"],
                          "decision_count": int(v.get("decision_count") or 0)} for v in volumes]}
    return rtl_file(front, body)


def collection_readme(volumes: list[dict]) -> str:
    """Saudi-Principles/README.md (Arabic): names every published file kind, links AGENTS.md, and points to nothing
    outside the vault (revision 28/11/2026 (1))."""
    body = [
        "# دليل القارئ", "",
        ("- يضم هذا المستودع المبادئ التي قررتها المحكمة الإدارية العليا كما طُبعت في مجلدات فهارس المجموعة الصادرة عن ديوان المظالم، "
        "وهو للقراءة فقط: لا يُعدَّل ملف فيه يدويًّا، وإنما يُولَّد كله من المصادر."), "",
        ("- قواعد القراءة والاقتباس والإحالة لأنظمة الذكاء الاصطناعي في [AGENTS.md](AGENTS.md) (`AGENTS.md`)، وتحيل إليه الملفات `llms.txt` "
        "و`CLAUDE.md` و`GEMINI.md`؛ وقواعد الإجابة عن سؤال قانوني في `ANALYSIS.md`، ووصف نسخ البيانات في `DATA.md`؛ "
        "وهذا الملف `README.md` دليل موجز للقارئ."), "",
        ("- هذا المستودع استخراج حرفي غير رسمي لما نشره ديوان المظالم؛ والنص المطبوع ملك ناشره ولا يُدّعى عليه ترخيص، "
         "وترخيص المستودع (LICENSE) للبرمجيات وحدها. وتطبيق مبدأ على قضية تحليل قانوني لا استشارة قانونية."), "",
        ("- `index.md` سجل المجلدات وعدد ملفات كل مجلد؛ و`topics.md` فهرس الموضوعات الجامع: كل حرف وموضوع كما طُبع، والمجلدات التي طبعته، "
        "مع رابط ملف الموضوع في كل مجلد وعدد صفوفه؛ وإذا جاوز حدّ الحجم قُسِم على أجزاء لكل مجلد (`topics-<volume_id>.md`) يسردها `topics.md`."), "",
        ("- `text-words.md` فهرس كلمات النصوص: يسرد ملفات `text-words/<letter_slug>.md` (وأجزاءها `text-words/<letter_slug>-NN.md`) بالترتيب نفسه، "
         "لكل كلمة وردت في نصوص ملفات المبادئ، فيُوصل إلى المبدأ بأي كلمة طُبعت فيه."), "",
        ("- `words.md` فهرس الكلمات: يسرد ملفات `words/<letter_slug>.md`، وفي كل ملف منها كلمات مداخل الفهارس المطبوعة (خلايا «الكلمات المفتاحية» في المجلدات كلها) "
        "التي يبدأ شكلها المجرد من التشكيل والتطويل بذلك الحرف، مع صيغها المطبوعة ومعرّفات المبادئ التي وردت في مداخلها روابطَ إلى ملفاتها؛ "
        "ويُقسَم ملف الحرف الكبير على أجزاء `words/<letter_slug>-NN.md` يسردها ملف الحرف بأول كلمة فيها وآخرها."), "",
        ("- في كل مجلد (`<volume>` اسمه كما في `index.md`): `<volume>/index.md` فهرس المجلد كاملًا كما طُبع؛ و`<volume>/topics/` ملف لكل موضوع "
        "مطبوع باسم معرّفه (مثل `L-a-01.md`) يحمل صفوف الفهرس المطبوعة تحت ذلك الموضوع، ويُقسَم الموضوع الكبير على أجزاء (مثل `L-d-01-02.md`) "
        "يسردها ملف الموضوع."), "",
        ("- `<volume>/Principles/pNNN.md` ملف المبدأ ذي الرقم NNN، و`<volume>/Principles/dNNN.md` ملف القرار المطبوع في عمود الرقم «قرار (N)»؛ "
        "ويحمل الملف الرقم الواحد بكل مواضعه في الفهرس: كل قسم «##» بعد العنوان الأول موضع آخر للرقم نفسه."), "",
        (f"- `<volume>/rulings-index.md` فهرس الأحكام و`<volume>/instruments-index.md` فهرس مستند الحكم كما طُبعا، وعمودهما الأخير «{GENERATED_COLUMN_AR}» "
        "رابط مولَّد إلى الملف؛ و`<volume>/volume-details.md` بيانات المجلد كما طُبعت."), "",
        (f"- لا يتجاوز ملف Markdown في المستودع {NAV_MAX_BYTES:,} بايت: فإذا جاوزه فهرس المجلد أو فهرس الأحكام أو فهرس مستند الحكم قُسِم على أجزاء "
        "`<volume>/index-NN.md` و`<volume>/rulings-index-NN.md` و`<volume>/instruments-index-NN.md` تُقطع بين صفوف كاملة عند حدود الصفحات المطبوعة "
        "وبترتيبها، ويبقى الملف الأصل بعناوينه ويسرد أجزاءه ونطاق صفحاتها."), "",
        ("- المعرّفات: `P0364` رقم المبدأ كما طُبع في المجلد، و`D0001` القرار «قرار (1)»؛ `G1685` الصفحة المطبوعة (العمود الثالث في الفهرس)؛ "
        "`GI0016` الصفحة في ملف الفهرس نفسه؛ `principle_id` هو `<volume_id>:p<NNN>` واسم الملف `p<NNN>.md`."), "",
        ("- نص المبدأ هو النص الوارد في المجلد بحروفه وأرقامه؛ الأرقام بالأرقام الغربية، والمراجع بين قوسين تُقرأ من اليمين إلى اليسار عددًا عددًا كما طُبعت. "
        "مبدأ ورد تحت أكثر من موضوع يحمل مواضعه كلها في ملف واحد."), "",
        "- كل ملف يبدأ ببيانات YAML قصيرة ثم نص عربي من اليمين إلى اليسار.", "",
        ("- `principles.sqlite` نسخة اختيارية من سجلات المستودع لمن يستعمل أداة SQL (SQLite)، والمرجع هو ملفات Markdown؛ "
         "وهو ملف ثنائي لا نص، فلا يُقرأ بأداة قراءة الملفات، وجداولها موصوفة في `DATA.md`."), "",
        ("- `principles.jsonl` نسخة JSON من السجلات نفسها للبرامج وأدوات الذكاء الاصطناعي: سطر لكل ملف مبدأ أو قرار، "
         "يصفه `principles.schema.json`؛ و`principles-sections.jsonl` سطر لكل قسم من أقسام الملف بصفحته وإحالته، يصفه "
         "`principles-sections.schema.json`؛ و`topics.jsonl` و`instruments.jsonl` و`rulings.jsonl` الفهارس سجلاتٍ؛ "
         "و`llms-full.txt` النص كله في ملف واحد لمنصات رفع الملفات؛ و`manifest.json` يذكر المجلدات التي بُنيت منها النسخ وحجم كل ملف بيانات وبصمته؛ "
         "والمرجع هو ملفات Markdown."), "",
        ("- لا يضم المستودع إلا أنواع الملفات المذكورة هنا: ملفات Markdown و`llms.txt` و`llms-full.txt` و`principles.sqlite` وملفات JSON المذكورة و`manifest.json`، وكل ملف فيه تسرده قائمة مولَّدة. "
         "ويرفض البناء والتحقق أي ملف أو مجلد آخر، كمجلد ينتهي بـ`.incoming` أو `.replaced` بقي من بناء انقطع، أو ملف نظام مثل `desktop.ini`؛ "
         "وما وُجد من ذلك فليس من المستودع."), "",
    ]
    front = {"collection": "Saudi-Principles", "volumes": [v["volume_id"] for v in volumes]}
    return rtl_file(front, body)



# ----------------------------------------------------------------------------
# Word index (revision 28/11/2026-b (1)): words/<letter_slug>.md, its parts, words.md
# ----------------------------------------------------------------------------

# a word: a maximal run of Arabic letters, with the marks and the tatweel printed inside it (they belong to the
# printed form, and word_lookup_form removes every combining mark, so every Arabic mark is part of the run: the
# marks U+0610-U+061A and U+08CA-U+08FF too); Arabic-Indic digits and Arabic punctuation are not letters
RE_WORD = re.compile("[\u0610-\u061a\u0620-\u065f\u066e-\u06d3\u06d5-\u06dc\u06df-\u06e8\u06ea-\u06ef\u06fa-\u06fc\u06ff\u0750-\u077f\u0870-\u0887\u0889-\u088e\u0898-\u08e1\u08e3-\u08ff]+")
TATWEEL = "\u0640"
# the alef forms are the letter «أ» of the fixed table (the printed index files every alef word under «حرف (أ)»)
ALEF_FORMS = "\u0627\u0623\u0625\u0622\u0671"
RE_INDEX_LINKED_ROW = re.compile(r"^\| \[(?P<label>.*)\]\(<?Principles/(?P<stem>[a-z][0-9]{3,}(?:-dup[0-9]+)?)\.md>?\) \| ")
RE_WORD_PART = re.compile(r"(?P<slug>[a-z0-9]+)-(?P<n>[0-9]{2})\.md")


# revision 07/12/2026 (10) and (11): the leading proclitics a printed word may carry, longest first, and the folding
# of the alef forms and hamza seats used by the search forms and the word families
PROCLITICS = ("وبال", "فبال", "وكال", "فكال", "ولل", "فلل", "وال", "فال", "بال", "كال", "لل", "ال",
              "وب", "فب", "ول", "فل", "وك", "فك", "و", "ف", "ب", "ل", "ك")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ؤ": "ء", "ئ": "ء"})


def fold(text: str) -> str:
    """The folded search form: the alef forms as ا and the hamza seats ؤ ئ as ء; nothing else (ى/ي and ة/ه stay)."""
    return (text or "").translate(_FOLD)


def word_lookup_form(word: str) -> str:
    """The form a word is looked up by: NFC, with the tashkeel (every combining mark) and the tatweel removed."""
    return "".join(c for c in unicodedata.normalize("NFC", word) if c != TATWEEL and unicodedata.category(c) != "Mn")


def index_words(text: str) -> list[str]:
    """The words of a printed index cell, as printed (NFC), in order; a run without a letter is no word."""
    return [w for w in RE_WORD.findall(unicodedata.normalize("NFC", text)) if word_lookup_form(w)]


def word_letter_slug(lookup: str) -> str:
    """The word file of a lookup form, by its first letter: the slug of the fixed table (every alef form is «أ», «ه»
    is «هـ»), or for a letter outside the table «u» and its four-digit code point («ء» -> u0621)."""
    c = lookup[0]
    if c in ALEF_FORMS:
        return LETTER_SLUGS["أ"]
    return letter_slug(c) or f"u{ord(c):04x}"


def word_index_entries(files: dict[str, str]) -> list[tuple[str, str]]:
    """The entries of one volume, read back from its index.md (its parts joined): (keyword cell, principle file stem)
    for each row linked to a file, in printed order. A held row links no file and has no id."""
    text = join_split_file(files, "index.md") or files.get("index.md", "")
    out = []
    for line in text.split("\n"):
        m = RE_INDEX_LINKED_ROW.match(line)
        if m:
            out.append((md_unescape(m.group("label")), m.group("stem")))
    return out


def _stem_sort(stem: str) -> tuple:
    m = re.fullmatch(r"(?P<code>[a-z])(?P<n>[0-9]+)(?P<dup>-dup[0-9]+)?", stem)
    if not m:
        return (9, 0, 0, stem)
    key = ("" if m.group("code") == "p" else m.group("code")) + str(int(m.group("n"))) + (m.group("dup") or "")
    return (*key_sort(key), stem)


def word_index(volumes: list[tuple[str, list[tuple[str, str]]]]) -> dict[str, dict]:
    """{lookup form: {"forms": printed forms in code-point order, "ids": [(folder, stem)] by volume then number,
    deduplicated}} over every entry of every volume."""
    forms: dict[str, set[str]] = {}
    ids: dict[str, set[tuple[str, str]]] = {}
    for folder, entries in volumes:
        for label, stem in entries:
            for w in index_words(label):
                k = word_lookup_form(w)
                forms.setdefault(k, set()).add(w)
                ids.setdefault(k, set()).add((folder, stem))
    return {k: {"forms": sorted(forms[k]), "ids": sorted(ids[k], key=lambda x: (x[0], _stem_sort(x[1])))} for k in sorted(forms)}


def _word_slug_rank(slug: str) -> tuple[int, str]:
    order = list(LETTER_SLUGS.values())
    return (order.index(slug), "") if slug in order else (len(order), slug)


@dataclass(frozen=True)
class WordIndexKind:
    """One word index of the vault (revision 07/12/2026 (9) and (11)): the keyword index of the printed index entries
    (words/) or the text index of the principle files (text-words/)."""

    folder: str
    catalog: str
    title_ar: str  # the heading of its files
    families: bool  # list each word's family (its forms with and without a leading proclitic)


KEYWORD_INDEX = WordIndexKind(WORDS_DIR, WORD_CATALOG, "فهرس الكلمات", True)
TEXT_INDEX = WordIndexKind(TEXT_WORDS_DIR, TEXT_WORD_CATALOG, "فهرس كلمات النصوص", True)
WORD_INDEXES = (KEYWORD_INDEX, TEXT_INDEX)


def _word_heading(kind: WordIndexKind, letters: list[str]) -> str:
    return f"# {kind.title_ar}: " + "، ".join(letters)


def _id_lines(ids: list[tuple[str, str]]) -> list[str]:
    """Compact id lines (revision 07/12/2026 (11)): one line per volume, «- <volume_id>: p140 p150 d001», by volume then
    number; the principle_id is <volume_id>:<stem> and its file <volume_id>/Principles/<stem>.md."""
    by: dict[str, list[str]] = {}
    for folder, stem in ids:
        by.setdefault(folder, []).append(stem)
    return [f"- {folder}: {' '.join(stems)}" for folder, stems in by.items()]


def word_families(words: list[str]) -> dict[str, list[str]]:
    """{word: the other words of its family}: two lookup forms are one family when one is the other with one leading
    proclitic of PROCLITICS (and «لل» + rest ~ «ال» + rest), the shorter being itself a word of the index; the alef forms
    are folded for the comparison. Families never join through a form that is not a word of the index."""
    folded: dict[str, list[str]] = {}
    for w in words:
        folded.setdefault(fold(w), []).append(w)
    parent = {w: w for w in words}

    def find(w: str) -> str:
        while parent[w] != w:
            parent[w] = parent[parent[w]]
            w = parent[w]
        return w

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for group in folded.values():
        for other in group[1:]:
            union(group[0], other)
    for w in words:
        f = fold(w)
        for p in PROCLITICS:
            rest = f[len(p):]
            if f.startswith(fold(p)) and len(rest) >= 2:
                for cand in (rest, *(["ال" + rest] if p.endswith("لل") else [])):
                    for other in folded.get(cand, []):
                        union(w, other)
    groups: dict[str, list[str]] = {}
    for w in words:
        groups.setdefault(find(w), []).append(w)
    return {w: sorted(x for x in groups[find(w)] if x != w) for w in words}


def _word_block(word: str, forms: list[str], family: list[str] | None) -> list[str]:
    lines = [f"## {word}", "", "الصيغ المطبوعة: " + "، ".join(forms), ""]
    if family:
        lines += ["صيغ أخرى للكلمة: " + "، ".join(f"«{w}» ({word_letter_slug(w)}.md)" for w in family), ""]
    return lines


def _word_body(blocks: list[tuple[str, list[str], list[str] | None, list[str]]]) -> list[str]:
    body: list[str] = []
    for word, forms, family, lines in blocks:
        body += _word_block(word, forms, family) + lines + [""]
    return body


def _word_parts(kind: WordIndexKind, slug: str, letters: list[str], blocks: list[tuple], cap: int) -> tuple[dict[str, str], list[dict]]:
    """The parts of an oversized letter file, cut between whole words (a word's block is never cut unless it alone
    exceeds the budget: then between its id lines, the next part repeating the heading, with continues_word in both
    parts' frontmatter). Greedy by a byte budget, narrowed until every part fits the cap."""
    budget = cap - 600
    while True:
        parts: list[list[tuple]] = [[]]
        size = 0
        for word, forms, family, lines in blocks:
            head = _utf8_size("\n".join(_word_block(word, forms, family))) + 2
            whole = head + sum(_utf8_size(l) + 1 for l in lines)
            if parts[-1] and size + whole > budget:
                parts.append([])
                size = 0
            if whole <= budget:
                parts[-1].append((word, forms, family, lines))
                size += whole
                continue
            chunk: list[str] = []
            for line in lines:  # a word too large for one part: cut between its id lines
                n = _utf8_size(line) + 1
                if chunk and size + head + n > budget:
                    parts[-1].append((word, forms, family, chunk))
                    parts.append([])
                    chunk, size = [], 0
                chunk.append(line)
                size += n
            parts[-1].append((word, forms, family, chunk))
            size += head
        out: dict[str, str] = {}
        listing = []
        for n, part in enumerate(parts, start=1):
            name = f"{slug}-{n:02d}.md"
            front: dict = {"letter_slug": slug, "part_of": f"{slug}.md", "part": n, "first_word": part[0][0], "last_word": part[-1][0],
                           "word_count": len(part)}
            if n > 1 and parts[n - 2][-1][0] == part[0][0]:
                front["continued_word"] = part[0][0]  # the first word continues the previous part's last word
            if n < len(parts) and parts[n][0][0] == part[-1][0]:
                front["continues_word"] = part[-1][0]  # the last word continues in the next part
            head_lines = [_word_heading(kind, letters) + f" (الجزء {n})", "", f"- {md_link(f'{slug}.md', f'{slug}.md')}",
                          f"- {md_link(kind.title_ar, '../' + kind.catalog)}", ""]
            out[f"{kind.folder}/{name}"] = rtl_file(front, head_lines + _word_body(part))
            listing.append({"file": name, "first_word": part[0][0], "last_word": part[-1][0], "word_count": len(part),
                            "words": list(dict.fromkeys(b[0] for b in part))})
        if all(_utf8_size(x) <= cap for x in out.values()):
            return out, listing
        budget -= max(_utf8_size(x) for x in out.values()) - cap + 200


def _part_listing(head: list[str], listing: list[dict], with_words: bool) -> list[str]:
    """The body of a split letter file: its parts with their first and last words, and every word of each part."""
    body = head + [SPLIT_LISTING_HEADING, ""]
    for p in listing:
        body += [f"- {md_link(p['file'], p['file'])} — من «{p['first_word']}» إلى «{p['last_word']}» — الكلمات: {p['word_count']}", ""]
        if with_words:
            body += ["  " + "، ".join(p["words"]), ""]
    return body


def word_index_files(volumes: list[tuple[str, list[tuple[str, str]]]], cap: int = NAV_MAX_BYTES,
                     kind: WordIndexKind = KEYWORD_INDEX) -> dict[str, str]:
    """The catalog (words.md or text-words.md) and the letter files of one word index: every word of the entries
    (keyword cells, or the text of the principle files) of all volumes, by its lookup form (word_lookup_form), with the
    printed forms seen, the word's family (keyword index), and compact id lines. A letter file above `cap` bytes is
    split into parts <letter_slug>-NN.md; the letter file then lists its parts with their first and last words and
    every word each part holds (revision 07/12/2026 (11): the exact string finds the part)."""
    volumes = sorted(volumes, key=lambda v: v[0])
    index = word_index(volumes)
    families = word_families(list(index)) if kind.families else {}
    by_slug: dict[str, list[str]] = {}
    for w in index:
        by_slug.setdefault(word_letter_slug(w), []).append(w)
    out: dict[str, str] = {}
    catalog_files = []
    lines = [f"# {kind.title_ar}", "", f"- {md_link('سجل المجلدات', 'index.md')}", ""]
    for slug in sorted(by_slug, key=_word_slug_rank):
        words = by_slug[slug]
        letters = sorted({w[0] for w in words})
        rel = f"{kind.folder}/{slug}.md"
        front: dict = {"letter_slug": slug, "letters": letters, "word_count": len(words)}
        head = [_word_heading(kind, letters), "", f"- {md_link(kind.title_ar, '../' + kind.catalog)}", ""]
        blocks = [(w, index[w]["forms"], families.get(w) or None, _id_lines(index[w]["ids"])) for w in words]
        whole = rtl_file(front, head + _word_body(blocks))
        if _utf8_size(whole) <= cap:
            out[rel] = whole
        else:
            parts, listing = _word_parts(kind, slug, letters, blocks, cap)
            out.update(parts)
            front["parts"] = [{k: v for k, v in p.items() if k != "words"} for p in listing]
            # every word of each part when the letter file still fits the cap, else the first and last words only
            out[rel] = rtl_file(front, _part_listing(head, listing, True))
            if _utf8_size(out[rel]) > cap:
                out[rel] = rtl_file(front, _part_listing(head, listing, False))
        catalog_files.append({"file": rel, "word_count": len(words)})
        lines.append(f"- {md_link('، '.join(letters) + ' — ' + slug + '.md', rel)} — الكلمات: {len(words)}")
    lines.append("")
    front = {"volumes": [v[0] for v in volumes], "word_count": len(index), "files": catalog_files}
    out[kind.catalog] = rtl_file(front, lines)
    return out


def principle_text_entries(files: dict[str, str]) -> list[tuple[str, str]]:
    """The entries of the text index for one volume (revision 07/12/2026 (9)): (the body text of a principle file,
    Markdown escapes removed, without the frontmatter and the RTL wrapper; its stem) for every principle file."""
    out = []
    for rel, text in sorted(files.items()):
        m = re.fullmatch(r"Principles/(?P<stem>[a-z][0-9]{3,}(?:-dup[0-9]+)?)\.md", rel)
        if not m or not text.startswith("---\n"):
            continue
        body = text[text.index("\n---\n", 4) + 5:]
        lines = [md_unescape(re.sub(r"^#{1,6} ", "", l)) for l in body.split("\n") if l.strip() and not l.startswith(("<div", "</div"))]
        out.append(("\n".join(lines), m.group("stem")))
    return out


# ----------------------------------------------------------------------------
# Reader rules: AGENTS.md and its pointer files (revision 28/11/2026 (1))
# ----------------------------------------------------------------------------


def render_template(template: str, values: dict[str, str]) -> str:
    """Fill every {{name}} of a fixed template from `values`; an unknown placeholder is an error. The result ends with
    exactly one newline."""
    unknown = sorted({m.group(1) for m in RE_PLACEHOLDER.finditer(template)} - set(values))
    if unknown:
        raise ValueError(f"template placeholders without a value: {unknown}")
    return RE_PLACEHOLDER.sub(lambda m: values[m.group(1)], template).rstrip("\n") + "\n"


def _volume_line(v: dict) -> str:
    ordinal = f" («{v['volume_ordinal_ar']}»)" if v.get("volume_number") and v.get("volume_ordinal_ar") else ""
    held = f" ({v['principles_held']} held for review)" if v.get("principles_held") else ""
    return f"- `{v['folder']}/`: {volume_heading_en(v)}{ordinal}, {v['principle_count']} files{held}"


def guide_values(volumes: list[dict]) -> dict[str, str]:
    """The data the guide templates name: the volume list and counts, the frontmatter key names, the letter slugs and
    the fixed vault labels. Everything else in the templates is fixed text."""
    return {
        "volume_count": str(len(volumes)),
        "file_count": str(sum(int(v["principle_count"]) for v in volumes)),
        "volume_list": "\n".join(_volume_line(v) for v in sorted(volumes, key=lambda v: v["folder"])),
        "principle_keys": ", ".join(f"`{k}`" for k in PRINCIPLE_KEY_ORDER),
        "letter_slugs": " · ".join(f"`{letter}` {slug}" for letter, slug in LETTER_SLUGS.items()),
        "generated_column": GENERATED_COLUMN_AR,
        "held_mark": HELD_MARK,
        "nav_max_bytes": f"{NAV_MAX_BYTES:,}",
        **_data_guide_values(),
    }


def _data_guide_values() -> dict[str, str]:
    """The table and view names and the field glossary of DATA.md (revision 07/12/2026 (17)), from the one field
    dictionary and the SQL copy's own lists, so the guide cannot drift from the copies."""
    import vault_fields as fields
    import vault_sqlite as vs  # late import: vault_sqlite imports this module

    rows = []
    for (table, column), meaning in sorted(fields.COLUMNS.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        where = "every table" if table == "*" else f"`{table}`"
        rows.append(f"| `{column}` ({where}) | {meaning} |")
    for key, meaning in sorted(fields.JSON_KEYS.items()):
        rows.append(f"| `{key}` (JSON) | {meaning} |")
    return {"sql_tables": ", ".join(f"`{t}`" for t in [*vs.COLUMNS, "guide", "columns", *vs.SEARCH_TABLES]),
            "sql_views": ", ".join(f"`{v}`" for v in vs.VIEWS),
            "field_glossary": "\n".join(rows)}


def guide_files(templates: dict[str, str], volumes: list[dict]) -> dict[str, str]:
    """{published name: rendering} for AGENTS.md and the pointer files; `templates` maps published name -> template text."""
    values = guide_values(volumes)
    return {name: render_template(templates[name], values) for name in sorted(GUIDE_TEMPLATES)}


def vault_file_kind(rel: str) -> str:
    """The kind of a published path relative to the vault root, as the guide names it: a root file by its name, a
    volume file as `<volume>/...` (principle files as pNNN.md / dNNN.md, topic files as their folder)."""
    parts = rel.split("/")
    if len(parts) == 1:
        return "topics-<volume_id>.md" if re.fullmatch(r"topics-.+\.md", rel) else rel
    if parts[0] in (WORDS_DIR, TEXT_WORDS_DIR) and len(parts) == 2:
        return f"{parts[0]}/<letter_slug>-NN.md" if RE_WORD_PART.fullmatch(parts[1]) else f"{parts[0]}/<letter_slug>.md"
    rest = parts[1:]
    split = RE_SPLIT_PART.fullmatch(rest[0]) if len(rest) == 1 else None
    if split:
        return f"<volume>/{split.group(1)}-NN.md"
    if rest[0] == TOPICS_DIR:
        return f"<volume>/{TOPICS_DIR}/"
    m = re.fullmatch(r"([a-z])[0-9]{3,}.*\.md", rest[-1]) if rest[0] == "Principles" and len(rest) == 2 else None
    if m:
        return f"<volume>/Principles/{m.group(1)}NNN.md"
    return "<volume>/" + "/".join(rest)
