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

from vault_index import IndexParse
from vault_model import (KIND_EN, LETTER_SLUGS, Principle, fallback_title, key_kind, key_number, key_sort, letter_slug,
                         principle_filename, principle_id, printed_number, record_key, topic_codes)

SOURCE_ORIGIN = "Official Board of Grievances principle collections"
RE_CATALOG_LABEL = re.compile(r"^(?P<label>[^:]{2,30}?)\s*:\s*(?P<value>\S.*)$")
HELD_MARK = "محجوز للمراجعة"
# revision 28/11/2026 (2): every generated navigation file (topics/, the topic catalog) is at most this many bytes
NAV_MAX_BYTES = 30_000
TOPICS_DIR = "topics"
TOPIC_CATALOG = "topics.md"
INDEX_TABLE_HEADER = ["| الكلمات المفتاحية | P | G | GI |", "| --- | --- | --- | --- |"]
# the principle frontmatter keys in their order (revision 28/11/2026); empty optional keys are omitted
PRINCIPLE_KEY_ORDER = ["collection_name_ar", "collection_name_en", "volume_number", "principle_id", "principle_number", "principle_title_ar",
                       "principle_title_en", "citation_ar", "citation_en", "index_letter", "page_id", "index_page_id", "ruling_references",
                       "ruling_index", "shared_with", "source_anomalies"]
# revision 28/11/2026 (1): the reader-rule file and its pointer files at the vault root, each rendered from its
# template in config/vault_guide/ (published name -> template name; ".tmpl" keeps a template from being read as
# instructions by a tool working in the repository)
GUIDE_TEMPLATES = {"AGENTS.md": "AGENTS.md.tmpl", "CLAUDE.md": "CLAUDE.md.tmpl", "GEMINI.md": "GEMINI.md.tmpl", "llms.txt": "llms.txt.tmpl"}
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


def _years(cfg: dict) -> list[str]:
    return re.findall(r"[0-9]{4}", str(cfg["year_hijri"]))


def collection_name_ar(cfg: dict) -> str:
    years = _years(cfg)
    return f"{cfg['collection_name_ar']} {'أعوام' if len(years) > 1 else 'عام'} {cfg['year_hijri']}"


def collection_name_en(cfg: dict) -> str:
    years = _years(cfg)
    return f"{cfg['collection_name_en']} {'years' if len(years) > 1 else 'year'} {cfg['year_hijri']}"


def year_phrase_ar(year_hijri: str) -> str:
    """The year phrase as the covers print it: «لعام 1443هـ» for one year, «للأعوام 1439-1440-1441هـ» for a range."""
    years = re.findall(r"[0-9]{4}", str(year_hijri))
    return f"{'للأعوام' if len(years) > 1 else 'لعام'} {year_hijri}هـ"


def _own_references(p: Principle) -> str:
    """The principle's own ruling references (its frontmatter ruling_references), joined by a space."""
    return " ".join(r.ref_ar for r in p.references)


def citation_ar(cfg: dict, p: Principle) -> str:
    """Revision 28/11/2026 (3): «{collection} {year phrase}، [{ordinal}، ]{publisher}، {label}، ص {pages}[، {refs}] — {id}»."""
    parts = [f"{cfg['collection_name_ar']} {year_phrase_ar(cfg['year_hijri'])}"]
    if cfg.get("volume_ordinal_ar"):
        parts.append(cfg["volume_ordinal_ar"])
    parts.append(cfg["publisher_ar"])
    # a principle is «المبدأ رقم (n)»; another kind of entry keeps its printed label (e.g. «قرار (1)»)
    parts.append(printed_number(p.key) if key_kind(p.key) else f"المبدأ رقم ({p.number})")
    if p.page_labels:
        parts.append("ص " + "، ".join(p.page_labels))
    if p.references:
        parts.append(_own_references(p))
    return "، ".join(parts) + f" — {principle_id(cfg['volume_id'], p.key)}"


def citation_en(cfg: dict, p: Principle) -> str:
    """Revision 28/11/2026 (3): «{collection}, {years} AH ({publisher})[, Vol. {n}], Principle No. {n}, p. {pages}[, ruling ref. {refs}] — {id}»."""
    parts = [cfg["collection_name_en"], f"{cfg['year_hijri']} AH ({cfg['publisher_en']})"]
    if cfg.get("volume_number") not in (None, ""):
        parts.append(f"Vol. {cfg['volume_number']}")
    parts.append(f"{KIND_EN[key_kind(p.key)]} No. {p.number}")
    if p.page_labels:
        parts.append("p. " + ", ".join(p.page_labels))
    if p.references:
        parts.append("ruling ref. " + _own_references(p))
    return ", ".join(parts) + f" — {principle_id(cfg['volume_id'], p.key)}"


def shared_with(volume_id: str, p: Principle) -> list[str]:
    """Revision 28/11/2026 (6): the principle_ids that share a printed index row with the principle (relation order)."""
    out: list[str] = []
    for r in p.relations:
        if r.relation == "shared_index_entry" and r.principle_key and principle_id(volume_id, r.principle_key) not in out:
            out.append(principle_id(volume_id, r.principle_key))
    return out


def volume_heading(cfg: dict) -> str:
    """The collection name with the volume ordinal when the source prints one."""
    ordinal = cfg.get("volume_ordinal_ar")
    return f"{collection_name_ar(cfg)} — {ordinal}" if ordinal else collection_name_ar(cfg)


def _identity_front(cfg: dict) -> dict:
    front = {"collection_name_ar": collection_name_ar(cfg), "collection_name_en": collection_name_en(cfg)}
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
        "citation_ar": citation_ar(cfg, p),
        "citation_en": citation_en(cfg, p),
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
        # a multi-line record (a YAML block scalar): its non-blank lines joined by one space, as Markdown reads a soft
        # line break, so the item stays one lint-clean line; the record keeps its lines in work/anomalies
        note = " ".join(x.strip() for x in str(rec.get("note_ar") or rec.get("observed") or "").splitlines() if x.strip())
        first = md_escape(note)
        if key is None:
            lines.append(f"- {first}")
        else:
            pid = f"`{principle_id(cfg['volume_id'], key)}`"
            linked = published is None or key in published
            lines.append(f"- {md_link(p_id(key), 'Principles/' + principle_filename(key))} {pid}: {first}" if linked else f"- {pid}: {first}")
    return lines + [""]


def volume_index(cfg: dict, parse: IndexParse, principles: dict[str, Principle], anomalies: list[dict] | None = None,
                 held_items: dict | None = None) -> str:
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
            body += INDEX_TABLE_HEADER + [_index_row(k, f, held_items, "Principles/") for k, f in rows]
            body.append("")
    body += source_anomaly_lines(cfg, anomalies, {k for k in principles if k not in held_items})
    front = {**_identity_front(cfg), "volume_id": vid, "principle_count": published}
    if held_items:
        front["principles_held"] = len(held_items)
    return rtl_file(front, body)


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
                continues_from: str | None = None, continues_in: str | None = None) -> str:
    """Part <n> of a split topic: the letter and topic headings, the printed sub-topic and its rows (or a run of them).
    A sub-topic split between rows names its neighbouring parts in the frontmatter only (continues_from: the part
    before, continues_in: the part after; omitted when none): no line is added to the printed text."""
    front = {"volume_id": topic_front["volume_id"], "topic_id": topic_front["topic_id"], "part": f"{n:02d}"}
    if continues_from:
        front["continues_from"] = continues_from
    if continues_in:
        front["continues_in"] = continues_in
    front |= {"index_letter": topic_front["index_letter"], "topic_title_ar": topic_front["topic_title_ar"], "row_count": len(rows)}
    body = [f"# {volume_heading(cfg)}", "", f"- {md_link('الموضوع', f'{code}.md')} · {md_link('فهرس المجلد', '../index.md')}", ""]
    body += headings + ([f"#### {md_escape(sub)}", ""] if sub else []) + INDEX_TABLE_HEADER + rows + [""]
    return rtl_file(front, body)


def topic_files(cfg: dict, parse: IndexParse, principles: dict[str, Principle], held_items: dict | None = None,
                cap: int = NAV_MAX_BYTES) -> dict[str, str]:
    """One file per printed topic, topics/<code>.md: the letter and topic headings, the topic's outline lines and
    exactly the index rows printed under the topic (the columns and links of index.md, relative to topics/). A file
    above `cap` bytes is split at its printed sub-topics into parts topics/<code>-<NN>.md, one part per sub-topic in
    source order; a sub-topic above the cap on its own continues over further parts, split between rows. The topic
    file then lists its parts with their row counts."""
    vid = cfg["volume_id"]
    held_items = held_items or {}
    facet_rows = _facet_rows(principles)
    out: dict[str, str] = {}
    for L, T, code in topic_codes(parse.letters):
        facets = _topic_facets(facet_rows, L, T)
        rows = [_index_row(k, f, held_items, "../Principles/") for k, f in facets]
        front = {"volume_id": vid, "topic_id": f"{vid}:{code}", "index_letter": L.letter, "topic_title_ar": T.title_ar, "row_count": len(rows)}
        headings = [f"## {md_escape(L.label)}", "", f"### {md_escape(T.title_ar)}", ""]
        head = [f"# {volume_heading(cfg)}", "", f"- {md_link('فهرس المجلد', '../index.md')}", ""] + headings
        outline = [x for o in T.outline for x in (md_escape(o), "")]
        whole = rtl_file(front, head + outline + (INDEX_TABLE_HEADER + rows + [""] if rows else []))
        if _utf8_size(whole) <= cap:
            out[f"{TOPICS_DIR}/{code}.md"] = whole
            continue
        groups: list[tuple[str | None, list[str]]] = []  # consecutive rows of one printed sub-topic
        for (k, f), row in zip(facets, rows):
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
        for n, (sub, part_rows, gi) in enumerate(parts, start=1):
            name = f"{code}-{n:02d}"
            before = _part_name(code, n - 1) if n > 1 and parts[n - 2][2] == gi else None
            after = _part_name(code, n + 1) if n < len(parts) and parts[n][2] == gi else None
            out[f"{TOPICS_DIR}/{name}.md"] = _topic_part(cfg, front, code, headings, n, sub, part_rows, before, after)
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


def table_indexes(cfg: dict, parse: IndexParse, links: dict[str, list[str]] | None = None,
                  page_links: dict[str, list[tuple[str, list[str], str]]] | None = None) -> dict[str, str]:
    """One file per index kind. Each section heading printed above a table becomes a «##» heading; each table keeps
    its header row as printed, its columns in the source order right to left (first Markdown column = rightmost);
    rows continue across pages until a new heading or a different header. Cells are verbatim, wraps joined.
    With `links` (row location -> principle keys, revision 28/11/2026 (5)) every table gains the generated last
    column «الملف (مولَّد)»; without it the printed columns alone are rendered (the verifier's comparison). With
    `page_links` an instruments row's generated cell gives its page -> file pairs (instrument_cell)."""
    titles = cfg.get("table_index_titles") or {}
    groups = table_index_groups(parse)
    out: dict[str, str] = {}
    for kind, items in table_index_layout(parse).items():
        body: list[str] = [f"# {md_escape(titles.get(kind) or volume_heading(cfg))}", ""]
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
        if open_table:
            body.append("")
        front = {**_identity_front(cfg), "volume_id": cfg["volume_id"], "index_kind": kind,
                 "index_page_id": [gi_id(p["page"]) for p in groups[kind]]}
        out[TABLE_INDEX_FILES[kind]] = rtl_file(front, body)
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
                        key, reason = None, f"the {basis.replace('_', ' ')} joins {p_id(key)}, which is held"
                    if key is None:
                        joins.counts[kind]["unjoined"] += 1
                        joins.notes.append(f"{rel} {loc} not joined: {reason}")
                        continue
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
                    joins.counts[kind][basis] += 1
                    joins.page_links.setdefault(loc, []).append((page, published, basis))
                    linked += [k for k in published if k not in linked]
                if linked:
                    joins.links[loc] = linked
    return joins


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
    body = ["# مستودع مبادئ المحكمة الإدارية العليا", "", f"- {md_link('فهرس الموضوعات', TOPIC_CATALOG)}", ""]
    for v in volumes:
        # the year tells apart volumes of the same ordinal (e.g. «المجلد السادس» of 1443 and of 1444)
        label = f"{v['collection_name_ar']} {year_phrase_ar(v['year_hijri'])}" + (f" — {v['volume_ordinal_ar']}" if v.get("volume_ordinal_ar") else "")
        # the count is of files: principle files and decision files apart (review follow-up of 28/11/2026)
        decisions = int(v.get("decision_count") or 0)
        body.append(f"- {md_link(label, v['folder'] + '/index.md')} — الملفات: {v['principle_count']} "
                    f"(المبادئ: {int(v['principle_count']) - decisions}، القرارات: {decisions})")
    body.append("")
    front = {"volumes": [{"volume_id": v["volume_id"], "folder": v["folder"], "principle_count": v["principle_count"]} for v in volumes]}
    return rtl_file(front, body)


def collection_readme(volumes: list[dict]) -> str:
    """Saudi-Principles/README.md (Arabic): names every published file kind, links AGENTS.md, and points to nothing
    outside the vault (revision 28/11/2026 (1))."""
    body = [
        "# دليل القارئ", "",
        ("- يضم هذا المستودع المبادئ التي قررتها المحكمة الإدارية العليا كما طُبعت في مجلدات فهارس المجموعة الصادرة عن ديوان المظالم، "
        "وهو للقراءة فقط: لا يُعدَّل ملف فيه يدويًّا، وإنما يُولَّد كله من المصادر."), "",
        ("- قواعد القراءة والاقتباس والإحالة لأنظمة الذكاء الاصطناعي في [AGENTS.md](AGENTS.md) (`AGENTS.md`)، وتحيل إليه الملفات `llms.txt` "
        "و`CLAUDE.md` و`GEMINI.md`؛ وهذا الملف `README.md` دليل موجز للقارئ."), "",
        ("- `index.md` سجل المجلدات وعدد ملفات كل مجلد؛ و`topics.md` فهرس الموضوعات الجامع: كل حرف وموضوع كما طُبع، والمجلدات التي طبعته، "
        "مع رابط ملف الموضوع في كل مجلد وعدد صفوفه؛ وإذا جاوز حدّ الحجم قُسِم على أجزاء لكل مجلد (`topics-<volume_id>.md`) يسردها `topics.md`."), "",
        ("- في كل مجلد (`<volume>` اسمه كما في `index.md`): `<volume>/index.md` فهرس المجلد كاملًا كما طُبع؛ و`<volume>/topics/` ملف لكل موضوع "
        "مطبوع باسم معرّفه (مثل `L-d-05.md`) يحمل صفوف الفهرس المطبوعة تحت ذلك الموضوع، ويُقسَم الموضوع الكبير على أجزاء (`L-d-05-01.md` …) "
        "يسردها ملف الموضوع."), "",
        ("- `<volume>/Principles/pNNN.md` ملف المبدأ ذي الرقم NNN، و`<volume>/Principles/dNNN.md` ملف القرار المطبوع في عمود الرقم «قرار (N)»؛ "
        "ويحمل الملف الرقم الواحد بكل مواضعه في الفهرس: كل قسم «##» بعد العنوان الأول موضع آخر للرقم نفسه."), "",
        (f"- `<volume>/rulings-index.md` فهرس الأحكام و`<volume>/instruments-index.md` فهرس مستند الحكم كما طُبعا، وعمودهما الأخير «{GENERATED_COLUMN_AR}» "
        "رابط مولَّد إلى الملف؛ و`<volume>/volume-details.md` بيانات المجلد كما طُبعت."), "",
        ("- المعرّفات: `P0364` رقم المبدأ كما طُبع في المجلد، و`D0001` القرار «قرار (1)»؛ `G1685` الصفحة المطبوعة (العمود الثالث في الفهرس)؛ "
        "`GI0016` الصفحة في ملف الفهرس نفسه؛ `principle_id` هو `<volume_id>:p<NNN>` واسم الملف `p<NNN>.md`."), "",
        ("- نص المبدأ هو النص الوارد في المجلد بحروفه وأرقامه؛ الأرقام بالأرقام الغربية، والمراجع بين قوسين تُقرأ من اليمين إلى اليسار عددًا عددًا كما طُبعت. "
        "مبدأ ورد تحت أكثر من موضوع يحمل مواضعه كلها في ملف واحد."), "",
        "- كل ملف يبدأ ببيانات YAML قصيرة ثم نص عربي من اليمين إلى اليسار.", "",
    ]
    front = {"collection": "Saudi-Principles", "volumes": [v["volume_id"] for v in volumes]}
    return rtl_file(front, body)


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
    vol = f", Vol. {v['volume_number']} («{v['volume_ordinal_ar']}»)" if v.get("volume_number") else ""
    held = f" ({v['principles_held']} held for review)" if v.get("principles_held") else ""
    return f"- `{v['folder']}/`: {v['collection_name_en']}, {v['year_hijri']} AH{vol}, {v['principle_count']} files{held}"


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
    }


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
    rest = parts[1:]
    if rest[0] == TOPICS_DIR:
        return f"<volume>/{TOPICS_DIR}/"
    m = re.fullmatch(r"([a-z])[0-9]{3,}.*\.md", rest[-1]) if rest[0] == "Principles" and len(rest) == 2 else None
    if m:
        return f"<volume>/Principles/{m.group(1)}NNN.md"
    return "<volume>/" + "/".join(rest)
