"""The JSON exports of the vault (revision 02/12/2026): Saudi-Principles/principles.jsonl, principles.schema.json and
manifest.json.

principles.jsonl holds one JSON object per line, one line per published principle or decision file, in principle_id
order. Each record is derived from the rows of principles.sqlite (vault_sqlite.database_rows), which come from the same
in-memory records as the Markdown and are checked against it; nothing is parsed back from the Markdown. Text values
are the printed text with the Markdown escapes removed, as in the SQL copy. principles.schema.json is the JSON Schema
(draft 2020-12) of one record. manifest.json names the volumes the exports were built from (with the digest of their
published Markdown) and the size and sha256 of each data file. The files carry no date and no machine detail: equal
records give equal bytes. The Markdown files are the authority; these are copies for programs and for AI tools that
take one file of records (an upload, a retrieval index).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import vault_fields as fields
import vault_sqlite as vs

JSONL_NAME = "principles.jsonl"
SCHEMA_NAME = "principles.schema.json"
MANIFEST_NAME = "manifest.json"
# revision 07/12/2026 (18)-(20): the section export, the index exports and the upload text
SECTIONS_NAME = "principles-sections.jsonl"
SECTIONS_SCHEMA_NAME = "principles-sections.schema.json"
TOPICS_NAME = "topics.jsonl"
INSTRUMENTS_NAME = "instruments.jsonl"
RULINGS_NAME = "rulings.jsonl"
FULL_TEXT_NAME = "llms-full.txt"
# the order of publication: the manifest, which names the others, goes last
EXPORT_NAMES = (JSONL_NAME, SCHEMA_NAME, SECTIONS_NAME, SECTIONS_SCHEMA_NAME, TOPICS_NAME, INSTRUMENTS_NAME, RULINGS_NAME,
                FULL_TEXT_NAME, MANIFEST_NAME)
EXPORT_VERSION = 2
SPEC_REVISION = "07/12/2026"  # the dated revision of the specification this build implements
VAULT_NAME = "Saudi-Principles"
SCHEMA_ID = f"urn:saudi-principles:{SCHEMA_NAME}:{EXPORT_VERSION}"
SECTIONS_SCHEMA_ID = f"urn:saudi-principles:{SECTIONS_SCHEMA_NAME}:{EXPORT_VERSION}"
NOTES = ("The Markdown files of the vault (Saudi-Principles/) are the authority; principles.jsonl and principles.sqlite are "
         "copies of the same records for programs and AI tools. principles.jsonl holds one JSON object per line, one per "
         "principle or decision file, in principle_id order, described by principles.schema.json. Text values are the "
         "printed text with the Markdown backslash escapes removed. The Markdown file named by path is the authority: quote from it "
         "when you can open it; otherwise quote only the verbatim fields (title_ar, paragraphs, reference_line, text), never "
         "lookup_text, and copy citation_ar / citation_en (or a section's section_citation_ar / section_citation_en) exactly. "
         "principles-sections.jsonl holds one record per section with its own page and citation; topics.jsonl, "
         "instruments.jsonl and rulings.jsonl copy the volume indexes; llms-full.txt is the whole text for upload platforms, "
         "one block per principle. "
         "volumes[].markdown_sha256 is the digest of the volume's published "
         "Markdown the exports were built from (as volumes.markdown_sha256 of principles.sqlite): sha256 over the "
         "volume's .md files in sorted order of their paths relative to the volume folder, feeding for each its UTF-8 "
         "path and then the 32-byte sha256 of its UTF-8 text; a different digest means a stale copy. files[] gives the "
         "bytes and sha256 of each data file, so a damaged file can be told.")

_NULL_STR = {"type": ["string", "null"]}
_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}
_CELLS = {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["value_ar"],
                                     "properties": {"header_ar": {"description": "the printed column header of the cell", **_STR},
                                                    "value_ar": {"description": "the printed cell text, verbatim", **_STR}}}}


def _obj(props: dict, description: str | None = None) -> dict:
    """An object schema whose every property is required; each property without a description takes the meaning of the
    field dictionary (vault_fields), so the schema documents every key (revision 07/12/2026 (17))."""
    described = {}
    for key, spec in props.items():
        meaning = fields.json_meaning(key)
        described[key] = spec if "description" in spec or meaning is None else {"description": meaning, **spec}
    out = {"type": "object", "additionalProperties": False, "required": list(props), "properties": described}
    return ({"description": description} | out) if description else out


_PID = {"type": "string", "pattern": "^[A-Za-z0-9_.-]+:[pd][0-9]{3,}(-dup[0-9]+)?$"}
_CITE = {"type": "string", "pattern": " — [^ ]+:[pd][0-9]{3,}(-dup[0-9]+)?$"}


SCHEMA: dict = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SCHEMA_ID,
    "title": "One principle or decision file of the Saudi-Principles vault (one line of principles.jsonl)",
    **_obj({
        "principle_id": {"type": "string", "pattern": "^[A-Za-z0-9_.-]+:[pd][0-9]{3,}(-dup[0-9]+)?$",
                         "description": "<volume_id>:pNNN for a principle, <volume_id>:dNNN for a decision (-dupN after a decided split); permanent"},
        "volume_id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]*$"},
        "kind": {"enum": ["principle", "decision"]},
        "number": {"type": "integer", "minimum": 0, "description": "the printed number as an integer"},
        "principle_number": {"type": "string", "description": "the number as printed, such as 151 or قرار (1)"},
        "path": {"type": "string", "pattern": "^[^/]+/Principles/[pd][0-9]{3,}(-dup[0-9]+)?[.]md$",
                 "description": "the Markdown file, relative to the vault root: the authority to quote from"},
        "collection_name_ar": _STR,
        "collection_name_en": _STR,
        "year_hijri": _STR,
        "volume_number": _NULL_STR,
        "title_ar": _STR,
        "title_en": _STR,
        "citation_ar": {"type": "string", "pattern": " — [^ ]+:[pd][0-9]{3,}(-dup[0-9]+)?$",
                        "description": "the citation to copy exactly; it ends with « — » and the principle_id"},
        "citation_en": {"type": "string", "pattern": " — [^ ]+:[pd][0-9]{3,}(-dup[0-9]+)?$"},
        "index_letters": _STR_LIST,
        "page_ids": {"type": "array", "items": {"type": "string", "pattern": "^G.+$",
                                                 "description": "G and the printed page, four digits when it is a number"}},
        "index_page_ids": {"type": "array", "items": {"type": "string", "pattern": "^GI[0-9]{4,}$"}},
        "source_anomalies": {"type": "boolean"},
        "ruling_references": {"type": "array", "items": _obj({"ref_ar": _STR, "ruling_ref_id": _NULL_STR})},
        "ruling_index": {"type": "array", "items": _obj({"section_ar": _NULL_STR, "cells": _CELLS,
                                                         "join_basis": {"enum": ["number_and_page", "page"]}})},
        "shared_with": _STR_LIST,
        "listings": {"type": "array", "minItems": 1, "items": _obj({
            "facet": {"type": "integer", "minimum": 1},
            "letter": _NULL_STR,
            "topic_id": _NULL_STR,
            "topic_title_ar": _NULL_STR,
            "subtopic": _NULL_STR,
            "title_ar": _STR,
            "page_label": _NULL_STR,
            "page_id": _NULL_STR,
            "index_page_id": _STR,
            "reference_line": _NULL_STR,
            "paragraphs": _STR_LIST,
            "listing_key": {"type": "string", "pattern": "#[0-9]+$"},
            "listing_kind": {"enum": ["statement", "see_also"]},
            "title_basis": {"enum": ["bullet_title", "subtopic_line", "none"]},
            "own_references": _STR_LIST,
            "section_citation_ar": {"type": "string", "pattern": " — [^ ]+:[pd][0-9]{3,}(-dup[0-9]+)?$"},
            "section_citation_en": {"type": "string", "pattern": " — [^ ]+:[pd][0-9]{3,}(-dup[0-9]+)?$"},
            "lookup_text": _STR,
        }, "one # or ## section of the file (the «صيغة أخرى» sections aside), in file order")},
        "instruments": {"type": "array", "items": _obj({
            "row_seq": {"type": "integer", "minimum": 1},
            "section_ar": _NULL_STR,
            "cells": _CELLS,
            "pages": {"type": "array", "items": _obj({"page": _STR, "basis": {"enum": ["exact", "within_span"]}})},
        }, "a row of the volume's instruments index that links this file, with the printed pages that do")},
        "anomalies": _STR_LIST,
        "alternate_wordings": {"type": "array", "maxItems": 0},
    }),
}


def _json_line(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def record_rows(rows: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    """The rows of database_rows without the generated listing_id (the form read_volume_rows gives), every table but
    meta."""
    out = {t: list(r) for t, r in rows.items() if t != "meta"}
    if out.get("listings") and len(out["listings"][0]) == len(vs.COLUMNS["listings"]):
        out["listings"] = [r[1:] for r in out["listings"]]
    return out


def _dicts(rows: dict[str, list[tuple]], table: str) -> list[dict]:
    cols = [c for c in vs.COLUMNS[table] if c != "listing_id"]
    return [dict(zip(cols, r)) for r in rows.get(table, [])]


def _page_key(page: str) -> tuple:
    return (int(page), page) if page.isdigit() else (float("inf"), page)


def records(rows: dict[str, list[tuple]]) -> list[dict]:
    """One record per principles row, in principle_id order, from the SQL copy's rows (record_rows form)."""
    vols = {v["volume_id"]: v for v in _dicts(rows, "volumes")}
    topic_title = {t["topic_id"]: t["title_ar"] for t in _dicts(rows, "topics")}
    by: dict[str, dict[str, list]] = {k: {} for k in ("listings", "ruling_refs", "ruling_index", "shared_with", "anomalies")}
    for table in by:
        for d in _dicts(rows, table):
            if d.get("principle_id") is not None:
                by[table].setdefault(d["principle_id"], []).append(d)
    instruments = {(d["volume_id"], d["row_seq"]): d for d in _dicts(rows, "instruments")}
    links: dict[str, dict[int, list[dict]]] = {}
    for d in _dicts(rows, "instrument_links"):
        links.setdefault(d["principle_id"], {}).setdefault(d["row_seq"], []).append(d)
    out = []
    for p in sorted(_dicts(rows, "principles"), key=lambda d: d["principle_id"]):
        pid, vid = p["principle_id"], p["volume_id"]
        vol = vols.get(vid, {})
        rec = {
            "principle_id": pid,
            "volume_id": vid,
            "kind": "decision" if p["kind"] == "d" else "principle",
            "number": p["number"],
            "principle_number": p["principle_number"],
            "path": p["path"],
            "collection_name_ar": p["collection_name_ar"],
            "collection_name_en": p["collection_name_en"],
            "year_hijri": vol.get("year_hijri", ""),
            "volume_number": p["volume_number"],
            "title_ar": p["principle_title_ar"],
            "title_en": p["principle_title_en"],
            "citation_ar": p["citation_ar"],
            "citation_en": p["citation_en"],
            "index_letters": json.loads(p["index_letter"]),
            "page_ids": json.loads(p["page_id"]),
            "index_page_ids": json.loads(p["index_page_id"]),
            "source_anomalies": bool(p["source_anomalies"]),
            "ruling_references": [{"ref_ar": r["ref_ar"], "ruling_ref_id": r["ruling_ref_id"]}
                                  for r in sorted(by["ruling_refs"].get(pid, []), key=lambda r: r["seq"])],
            "ruling_index": [{"section_ar": r["section_ar"], "cells": json.loads(r["cells"]), "join_basis": r["join_basis"]}
                             for r in sorted(by["ruling_index"].get(pid, []), key=lambda r: r["seq"])],
            "shared_with": sorted(r["shared_id"] for r in by["shared_with"].get(pid, [])),
            "listings": [{"facet": l["facet"], "letter": l["letter"], "topic_id": l["topic_id"],
                          "topic_title_ar": topic_title.get(l["topic_id"]) if l["topic_id"] else None, "subtopic": l["subtopic"],
                          "title_ar": l["title_ar"], "page_label": l["page_label"], "page_id": l["page_id"],
                          "index_page_id": l["index_page_id"], "reference_line": l["reference_line"],
                          "paragraphs": l["body"].split("\n") if l["body"] else [],
                          "listing_key": l["listing_key"], "listing_kind": l["listing_kind"], "title_basis": l["title_basis"],
                          "own_references": json.loads(l["own_references"]), "section_citation_ar": l["section_citation_ar"],
                          "section_citation_en": l["section_citation_en"],
                          "lookup_text": "\n".join(x for x in (l["title_lookup"], l["body_lookup"]) if x)}
                         for l in sorted(by["listings"].get(pid, []), key=lambda l: l["facet"])],
            "instruments": [{"row_seq": seq, "section_ar": instruments[(vid, seq)]["section_ar"],
                             "cells": json.loads(instruments[(vid, seq)]["cells"]),
                             "pages": [{"page": l["page"], "basis": l["basis"]} for l in sorted(found, key=lambda l: _page_key(l["page"]))]}
                            for seq, found in sorted(links.get(pid, {}).items()) if (vid, seq) in instruments],
            "anomalies": [a["note_ar"] for a in sorted(by["anomalies"].get(pid, []), key=lambda a: a["seq"])],
            "alternate_wordings": [],
        }
        out.append(rec)
    return out


def jsonl_text(recs: list[dict]) -> str:
    return "".join(_json_line(r) + "\n" for r in recs)


SECTION_KEYS = ("chunk_id", "listing_key", "principle_id", "facet", "volume_id", "year_hijri", "kind", "number", "path",
                "listing_kind", "title_basis", "letter", "topic_id", "topic_title_ar", "subtopic", "title_ar", "page_label",
                "page_id", "index_page_id", "paragraphs", "reference_line", "text", "text_sha256", "lookup_text",
                "own_references", "section_citation_ar", "section_citation_en", "citation_ar", "citation_en", "shared_with",
                "source_anomalies", "anomalies", "alternate_wordings")

SECTIONS_SCHEMA: dict = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SECTIONS_SCHEMA_ID,
    "title": "One section (# or ## listing) of a principle file of the Saudi-Principles vault (one line of principles-sections.jsonl)",
    **_obj({
        "chunk_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]+_[pd][0-9]{3,}(-dup[0-9]+)?_f[0-9]{2,}$"},
        "listing_key": {"type": "string", "pattern": "#[0-9]+$"},
        "principle_id": _PID,
        "facet": {"type": "integer", "minimum": 1},
        "volume_id": _STR,
        "year_hijri": _STR,
        "kind": {"enum": ["principle", "decision"]},
        "number": {"type": "integer", "minimum": 0},
        "path": _STR,
        "listing_kind": {"enum": ["statement", "see_also"]},
        "title_basis": {"enum": ["bullet_title", "subtopic_line", "none"]},
        "letter": _NULL_STR,
        "topic_id": _NULL_STR,
        "topic_title_ar": _NULL_STR,
        "subtopic": _NULL_STR,
        "title_ar": _STR,
        "page_label": _NULL_STR,
        "page_id": _NULL_STR,
        "index_page_id": _STR,
        "paragraphs": _STR_LIST,
        "reference_line": _NULL_STR,
        "text": _STR,
        "text_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "lookup_text": _STR,
        "own_references": _STR_LIST,
        "section_citation_ar": _CITE,
        "section_citation_en": _CITE,
        "citation_ar": _CITE,
        "citation_en": _CITE,
        "shared_with": _STR_LIST,
        "source_anomalies": {"type": "boolean"},
        "anomalies": _STR_LIST,
        "alternate_wordings": {"type": "array", "maxItems": 0},
    }),
}


def section_records(recs: list[dict]) -> list[dict]:
    """One record per section of every principle record (revision 07/12/2026 (18)): each carries its own page, own
    references and section citation, the file's citations, the verbatim text with its sha256 (equal digests mark the
    same printed text under several numbers), the search form, and the anomaly notes of its number."""
    out = []
    for r in recs:
        for l in r["listings"]:
            text = "\n".join([l["title_ar"], *l["paragraphs"], *([l["reference_line"]] if l["reference_line"] else [])])
            stem = r["principle_id"].split(":")[-1]
            rec = {"chunk_id": f"{r['volume_id']}_{stem}_f{l['facet']:02d}", "listing_key": l["listing_key"],
                   "principle_id": r["principle_id"], "facet": l["facet"], "volume_id": r["volume_id"], "year_hijri": r["year_hijri"],
                   "kind": r["kind"], "number": r["number"], "path": r["path"], "listing_kind": l["listing_kind"],
                   "title_basis": l["title_basis"], "letter": l["letter"], "topic_id": l["topic_id"], "topic_title_ar": l["topic_title_ar"],
                   "subtopic": l["subtopic"], "title_ar": l["title_ar"], "page_label": l["page_label"], "page_id": l["page_id"],
                   "index_page_id": l["index_page_id"], "paragraphs": l["paragraphs"], "reference_line": l["reference_line"],
                   "text": text, "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "lookup_text": l["lookup_text"],
                   "own_references": l["own_references"], "section_citation_ar": l["section_citation_ar"],
                   "section_citation_en": l["section_citation_en"], "citation_ar": r["citation_ar"], "citation_en": r["citation_en"],
                   "shared_with": r["shared_with"], "source_anomalies": r["source_anomalies"], "anomalies": r["anomalies"],
                   "alternate_wordings": r["alternate_wordings"]}
            out.append({k: rec[k] for k in SECTION_KEYS})
    return out


def index_records(rows: dict[str, list[tuple]]) -> dict[str, list[dict]]:
    """topics.jsonl, instruments.jsonl and rulings.jsonl (revision 07/12/2026 (20)): the volume indexes as records, from
    the same rows. A topic lists the principle_ids of its listings; an instrument row its cells and linked pages; a
    rulings-index row its cells, join_basis and the file it belongs to."""
    listings_by_topic: dict[str, list[str]] = {}
    for d in _dicts(rows, "listings"):
        if d["topic_id"] and d["principle_id"] not in listings_by_topic.setdefault(d["topic_id"], []):
            listings_by_topic[d["topic_id"]].append(d["principle_id"])
    topics = [{"topic_id": d["topic_id"], "volume_id": d["volume_id"], "letter": d["letter"], "title_ar": d["title_ar"],
               "row_count": d["row_count"], "path": d["path"], "principle_ids": sorted(listings_by_topic.get(d["topic_id"], []))}
              for d in sorted(_dicts(rows, "topics"), key=lambda d: d["topic_id"])]
    links: dict[tuple[str, int], list[dict]] = {}
    for d in _dicts(rows, "instrument_links"):
        links.setdefault((d["volume_id"], d["row_seq"]), []).append({"page": d["page"], "principle_id": d["principle_id"], "basis": d["basis"]})
    instruments = [{"volume_id": d["volume_id"], "row_seq": d["row_seq"], "section_ar": d["section_ar"], "cells": json.loads(d["cells"]),
                    "principle_ids": json.loads(d["principle_ids"]),
                    "links": sorted(links.get((d["volume_id"], d["row_seq"]), []), key=lambda x: (_page_key(x["page"]), x["principle_id"]))}
                   for d in sorted(_dicts(rows, "instruments"), key=lambda d: (d["volume_id"], d["row_seq"]))]
    rulings = [{"principle_id": d["principle_id"], "seq": d["seq"], "section_ar": d["section_ar"], "cells": json.loads(d["cells"]),
                "join_basis": d["join_basis"]} for d in sorted(_dicts(rows, "ruling_index"), key=lambda d: (d["principle_id"], d["seq"]))]
    return {TOPICS_NAME: topics, INSTRUMENTS_NAME: instruments, RULINGS_NAME: rulings}


FULL_TEXT_HEAD = (
    "# Saudi-Principles — full text for upload platforms (llms-full.txt)\n"
    "# Principles of the Supreme Administrative Court of Saudi Arabia as printed in the Board of Grievances collections.\n"
    "# Unofficial verbatim extraction; the publisher's printed text is the authority. Generated; do not edit.\n"
    "# Rules: lines starting with '=== ' and '--- ' are generated headers, not printed text. Quote only the lines between\n"
    "# headers, verbatim. Cite a principle by its 'cite:' line copied exactly (it ends with the principle_id); for one\n"
    "# section, by its 'section cite:' line. A section marked see_also holds only the index's «راجع» pointer, not a principle.\n"
    "# Notes under 'note:' are recorded source anomalies: give them with the citation. Search all volumes: each numbers\n"
    "# its principles on its own. The volumes here are the whole vault: never claim that no principle exists beyond them.\n")


def full_text(recs: list[dict]) -> str:
    """llms-full.txt (revision 07/12/2026 (19)): every principle once, in principle_id order, the citation once per
    principle and each section with its page, kind and section citation, then its verbatim lines."""
    out = [FULL_TEXT_HEAD]
    for r in recs:
        out.append(f"\n=== {r['principle_id']} | {r['path']}\ncite: {r['citation_ar']}\ncite (en): {r['citation_en']}\n")
        out += [f"note: {n}\n" for n in r["anomalies"]]
        for l in r["listings"]:
            topic = " — ".join(x for x in (l["topic_title_ar"], l["subtopic"]) if x)
            out.append(f"--- section {l['facet']} | {l['page_id'] or 'no page'} | {l['listing_kind']}" + (f" | {topic}" if topic else "") + "\n")
            out.append(f"section cite: {l['section_citation_ar']}\n")
            out.append("\n".join([l["title_ar"], *l["paragraphs"], *([l["reference_line"]] if l["reference_line"] else [])]) + "\n")
    return "".join(out)


def schema_text(schema: dict | None = None) -> str:
    return json.dumps(SCHEMA if schema is None else schema, ensure_ascii=False, indent=2) + "\n"


def manifest_text(rows: dict[str, list[tuple]], blobs: dict[str, bytes], record_count: int, counts: dict[str, int] | None = None) -> str:
    """manifest.json: the volumes the exports hold and the bytes and sha256 of each data file in `blobs` (name ->
    bytes; the JSON exports, the upload text and principles.sqlite), with the record or line count of each JSONL file and,
    for llms-full.txt, its characters and words (revision 07/12/2026 (19) and (21))."""
    counts = counts or {}
    volumes = [{"volume_id": v["volume_id"], "folder": v["folder"], "collection_name_ar": v["collection_name_ar"],
                "collection_name_en": v["collection_name_en"], "year_hijri": v["year_hijri"], "volume_number": v["volume_number"],
                "file_count": v["file_count"], "decision_count": v["decision_count"], "markdown_sha256": v["markdown_sha256"],
                "source_files": json.loads(v["source_files"])}
               for v in sorted(_dicts(rows, "volumes"), key=lambda v: v["volume_id"])]
    files = []
    for name in sorted(blobs):
        entry = {"path": name, "bytes": len(blobs[name]), "sha256": hashlib.sha256(blobs[name]).hexdigest()}
        if name == JSONL_NAME:
            entry["records"] = record_count
            entry["schema"] = SCHEMA_NAME
        elif name == SECTIONS_NAME:
            entry["records"] = counts.get(name, 0)
            entry["schema"] = SECTIONS_SCHEMA_NAME
        elif name.endswith(".jsonl"):
            entry["records"] = counts.get(name, 0)
        elif name == FULL_TEXT_NAME:
            text = blobs[name].decode("utf-8")
            entry |= {"characters": len(text), "words": len(text.split())}
        files.append(entry)
    version = hashlib.sha256("|".join([*(str(v["markdown_sha256"]) for v in volumes),
                                       hashlib.sha256(blobs.get(JSONL_NAME, b"")).hexdigest()]).encode("utf-8")).hexdigest()[:16]
    doc = {"vault": VAULT_NAME, "export_version": EXPORT_VERSION, "sqlite_schema_version": vs.SCHEMA_VERSION,
           "spec_revision": SPEC_REVISION, "vault_version": version, "notes": NOTES, "volumes": volumes, "files": files}
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def read_rows(sqlite_path: Path) -> dict[str, list[tuple]] | None:
    """Every volume's rows of an existing principles.sqlite (record_rows form); None when it cannot be read or is of
    another schema version (a copy that holds no principle gives empty tables, not None)."""
    import sqlite3

    try:
        con = sqlite3.connect(Path(sqlite_path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            meta = con.execute("SELECT schema_version, volumes FROM meta").fetchone()
        finally:
            con.close()
        if not meta or meta[0] != vs.SCHEMA_VERSION:
            return None
        volumes = json.loads(meta[1])
    except (sqlite3.Error, ValueError, TypeError):
        return None
    return vs.read_volume_rows(Path(sqlite_path), volumes)


def export_files(rows: dict[str, list[tuple]], sqlite_bytes: bytes) -> dict[str, bytes]:
    """The three export files (name -> bytes) for the SQL copy's `rows` (record_rows form) and the bytes of that copy."""
    recs = records(rows)
    sections = section_records(recs)
    blobs: dict[str, bytes] = {JSONL_NAME: jsonl_text(recs).encode("utf-8"), SCHEMA_NAME: schema_text().encode("utf-8"),
                               SECTIONS_NAME: jsonl_text(sections).encode("utf-8"),
                               SECTIONS_SCHEMA_NAME: schema_text(SECTIONS_SCHEMA).encode("utf-8")}
    counts = {SECTIONS_NAME: len(sections)}
    for name, items in index_records(rows).items():
        blobs[name] = jsonl_text(items).encode("utf-8")
        counts[name] = len(items)
    blobs[FULL_TEXT_NAME] = full_text(recs).encode("utf-8")
    manifest = manifest_text(rows, {**blobs, vs.SQLITE_NAME: sqlite_bytes}, len(recs), counts).encode("utf-8")
    return {**{n: blobs[n] for n in EXPORT_NAMES if n != MANIFEST_NAME}, MANIFEST_NAME: manifest}


def write_exports(folder: Path, rows: dict[str, list[tuple]], sqlite_path: Path) -> dict[str, Path]:
    """Write the exports into `folder` (the staging area) beside the SQL copy at `sqlite_path`."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, data in export_files(record_rows(rows), Path(sqlite_path).read_bytes()).items():
        (folder / name).write_bytes(data)
        out[name] = folder / name
    return out
