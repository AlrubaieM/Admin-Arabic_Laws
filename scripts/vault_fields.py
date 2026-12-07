"""The one field dictionary of the vault's data copies (revision 07/12/2026 (17)).

Every column of principles.sqlite and every key of the JSON exports has one meaning here. vault_sqlite writes it into
the `columns` table, vault_exports into the schema descriptions, and the guide renders the key glossary from it, so
the three never drift. A test requires a meaning for every column and key.
"""
from __future__ import annotations

# (table, column) -> meaning. A column of the same name in several tables may share a meaning under ("*", column).
COLUMNS: dict[tuple[str, str], str] = {
    ("*", "principle_id"): "the file's id: <volume_id>:pNNN for a principle, <volume_id>:dNNN for a decision; permanent, never reused",
    ("*", "volume_id"): "the volume's id, also its folder name, such as Admin-principles-1443-v6",
    ("*", "seq"): "the order of the row within its parent, from 1, in printed order",
    ("*", "section_ar"): "the printed section heading of the table, when the table has sections",
    ("*", "cells"): "JSON list of every printed cell of the row in source order, each {header_ar, value_ar}, verbatim",
    ("*", "row_seq"): "the row's place in the volume's instruments index, from 1, in printed order",
    ("*", "collection_name_ar"): "the collection title exactly as printed, without a year",
    ("*", "collection_name_en"): "the collection title in English, without a year",
    ("*", "volume_number"): "the printed volume number, or NULL when the volume prints none",
    ("*", "year_hijri"): "the printed Hijri year or year range of the volume, such as 1443 or 1439-1440-1441",
    ("*", "title_ar"): "the heading as printed (Markdown escapes removed); quote it",
    ("*", "letter"): "the printed index letter of the listing",
    ("*", "topic_id"): "<volume_id>:L-<letter slug>-NN, the NN-th printed topic of that letter in the volume; per volume",
    ("*", "page_id"): "G and the printed page (G0697); in principles a JSON list, in listings one id or NULL when no page is printed",
    ("*", "index_page_id"): "GI and the physical page of the index PDF (GI0016); in principles a JSON list, in listings one id",
    ("*", "path"): "the Markdown file, relative to the vault root: the authority to quote from",
    ("*", "note_ar"): "the recorded note in Arabic, published under «ملاحظات على نص المصدر»",
    ("meta", "schema_version"): "the version of this SQLite schema",
    ("meta", "volumes"): "JSON list of the volume ids this copy holds",
    ("meta", "notes"): "what a reader with only this file must know (also in the guide table)",
    ("volumes", "folder"): "the volume folder under the vault root",
    ("volumes", "volume_ordinal_ar"): "the printed volume ordinal, such as «المجلد السادس»",
    ("volumes", "publisher_ar"): "the publisher as printed («ديوان المظالم»)",
    ("volumes", "publisher_en"): "the publisher in English",
    ("volumes", "file_count"): "the number of published principle and decision files",
    ("volumes", "decision_count"): "how many of those files are decisions («قرار (N)»)",
    ("volumes", "held_count"): "printed numbers held for review, with no file",
    ("volumes", "source_files"): "JSON list of the source PDFs the volume was extracted from, each {file, sha256, kind}",
    ("volumes", "markdown_sha256"): "digest of the volume's published Markdown this copy was built from; a different digest means a stale copy",
    ("topics", "row_count"): "the number of index rows printed under the topic",
    ("topics", "path"): "the topic file, relative to the vault root",
    ("principles", "kind"): "p for a principle, d for a decision of the General Assembly",
    ("principles", "number"): "the printed number as an integer",
    ("principles", "principle_number"): "the number as printed, such as 151 or «قرار (1)»",
    ("principles", "principle_title_ar"): "the file's # heading: the first listing's printed title, or its sub-topic line when no title is printed",
    ("principles", "principle_title_en"): "a generated English label (Principle N, Decision N), not a translation",
    ("principles", "citation_ar"): "the citation of the whole file to copy exactly; it ends with « — » and the principle_id",
    ("principles", "citation_en"): "the same citation in English to copy exactly; ruling cells stay in Arabic",
    ("principles", "index_letter"): "JSON list of the printed index letters of the file's listings",
    ("principles", "source_anomalies"): "1 when the volume records a source anomaly for this number (see the anomalies table)",
    ("listings", "listing_id"): "the listing's place in (principle_id, facet) order in this copy; valid within one build only (use listing_key)",
    ("listings", "facet"): "n of the file's n-th # or ## section (the «صيغة أخرى» sections aside); the n-th index row linking the file",
    ("listings", "subtopic"): "the printed sub-topic line the listing stands under, without its ordinal label",
    ("listings", "page_label"): "the printed page of the listing, as printed",
    ("listings", "reference_line"): "the section's reference line, verbatim (a shared row prints all its references)",
    ("listings", "body"): "the section's text, verbatim, one printed paragraph per line; quote it",
    ("listings", "listing_key"): "principle_id#facet: the stable key of the listing across builds",
    ("listings", "listing_kind"): "statement, or see_also when the section holds only the index's «راجع» pointer (no principle text)",
    ("listings", "title_basis"): "how the heading was taken: bullet_title (printed title), subtopic_line (the sub-topic line; no title printed) or none",
    ("listings", "own_references"): "JSON list of the principle's own references that this section's reference line prints",
    ("listings", "section_citation_ar"): "the citation of this section: the section's page and own references, ending with « — » and the principle_id",
    ("listings", "section_citation_en"): "the same section citation in English",
    ("listings", "title_lookup"): "search form of title_ar (tashkeel and tatweel removed); never quote it",
    ("listings", "subtopic_lookup"): "search form of subtopic; never quote it",
    ("listings", "body_lookup"): "search form of body; never quote it",
    ("ruling_refs", "ref_ar"): "one of the principle's own ruling references as printed, such as (ب/3011/1442)",
    ("ruling_refs", "ruling_ref_id"): "a generated key of the printed reference (<volume>:r-<letter slug>-<number>-<year>), NULL when the printed form is outside that pattern; never printed, never cited",
    ("ruling_index", "join_basis"): "number_and_page (number and page agree) or page (only the page settles it)",
    ("instruments", "principle_ids"): "JSON list of the files the row links",
    ("instrument_links", "page"): "a printed page of the instrument row",
    ("instrument_links", "basis"): "exact (the file's pages include the page) or within_span (the page lies inside the file's printed span)",
    ("shared_with", "shared_id"): "another file printed in the same index row",
    ("anomalies", "principle_id"): "the file the anomaly concerns; can name a held number with no file",
    ("guide", "seq"): "the order of the guide sections",
    ("guide", "topic"): "the guide section's topic",
    ("guide", "text"): "the rule text, the same as the vault guide",
    ("columns", "table_name"): "a table or view of this file",
    ("columns", "column_name"): "a column of that table",
    ("columns", "meaning"): "what the column holds",
}

# JSON keys of the exports that are not columns (their meaning, by key)
JSON_KEYS: dict[str, str] = {
    "kind": "principle or decision",
    "title_ar": "the file's # heading (principle_title_ar), or a section's heading in listings; quote it",
    "title_en": "a generated English label (Principle N, Decision N), not a translation",
    "index_letters": "the printed index letters of the file's listings",
    "page_ids": "the G ids of the file's printed pages, in section order",
    "index_page_ids": "the GI ids of the index pages that list the file",
    "source_anomalies": "true when the volume records a source anomaly for this number; read anomalies and give the note with the citation",
    "ruling_references": "the principle's own ruling references, each {ref_ar, ruling_ref_id}",
    "ruling_index": "the rows of the volume's rulings index that belong to the number, each {section_ar, cells, join_basis}",
    "shared_with": "the principle_ids printed in the same index rows",
    "listings": "the file's # and ## sections in order (the «صيغة أخرى» sections aside)",
    "topic_title_ar": "the printed topic heading of the listing",
    "paragraphs": "the section's text, verbatim, one printed paragraph per item; quote it",
    "lookup_text": "search form of the section's heading and text (tashkeel and tatweel removed); never quote it",
    "instruments": "rows of the volume's instruments index that link this file, with the printed pages that do",
    "pages": "the printed pages of the row that link the file, each {page, basis}",
    "anomalies": "the recorded source-anomaly notes for this number, in Arabic",
    "chunk_id": "a key-safe id of the section: <volume_id>_<pNNN or dNNN>_fNN",
    "text": "the section's heading, text and reference line, verbatim, one per line; quote from it",
    "text_sha256": "sha256 of text: equal values are the same printed text under several numbers",
    "citation_ar": "the citation of the whole file to copy exactly; it ends with « — » and the principle_id",
    "citation_en": "the same citation in English",
    "spec_revision": "the dated revision of the specification the build implements",
    "vault_version": "a content digest of the published vault: the Markdown digests of the volumes and the sha256 of principles.jsonl",
    "alternate_wordings": "other wordings of the number found in another supplied source file (none in this build)",
}

GUIDE_COLUMNS = {"guide": ["seq", "topic", "text"], "columns": ["table_name", "column_name", "meaning"]}


def meaning(table: str, column: str) -> str:
    """The meaning of a column; KeyError when the dictionary has none (a test requires one for every column)."""
    if (table, column) in COLUMNS:
        return COLUMNS[(table, column)]
    return COLUMNS[("*", column)]


def json_meaning(key: str) -> str | None:
    """The meaning of a JSON key: its own entry, else that of a column of the same name."""
    if key in JSON_KEYS:
        return JSON_KEYS[key]
    for (_table, column), text in COLUMNS.items():
        if column == key:
            return text
    return None
