# Saudi-Principles: the data copies

Read `AGENTS.md` first: its rules on quoting and citing hold here too. The Markdown files of the vault are the authority. The data copies below hold the same records for readers with an SQL tool, for programs, and for platforms that take uploaded files or a retrieval index. Every build checks each copy against the Markdown; `manifest.json` gives the size, sha256 and record count of each, and the digest of the Markdown it was built from (a different digest means a stale copy: the files win).

## Readers without file access

- If you cannot open the Markdown files (an upload, a retrieval index), quote only the verbatim fields: `title_ar`, `paragraphs`, `reference_line` and `text` of the JSON lines files; `title_ar`, `body` and `reference_line` of `principles.sqlite`; the lines between headers of `llms-full.txt`. Each equals the Markdown text with the backslash escapes removed.
- Never quote a search form: `lookup_text`, `title_lookup`, `subtopic_lookup`, `body_lookup`, the `listings_fts_forms` table or a `snippet()`. They have the marks removed.
- Copy the citation from the same record: `citation_ar` / `citation_en` for the file, `section_citation_ar` / `section_citation_en` for one section. Give the `principle_id` and `path`, so a person can open the file.
- A platform's retrieval may not return every match: say which words you searched.

## principles.sqlite

- Open it read-only: in Python `sqlite3.connect('file:principles.sqlite?mode=ro', uri=True)`, with the command-line tool `sqlite3 -readonly principles.sqlite`. It needs SQLite 3.38 or later with FTS5. The tables `guide` and `columns` repeat these rules and describe every column.
- Tables: `meta`, `volumes`, `topics`, `principles`, `listings`, `ruling_refs`, `ruling_index`, `instruments`, `instrument_links`, `shared_with`, `anomalies`, `guide`, `columns`, `listings_fts`, `listings_fts_forms`. Views: `principle_pages`, `principle_letters`, `listing_context`, `instrument_principles`.
- JSON columns (`json_each` reads them): `principles.index_letter`, `principles.page_id`, `principles.index_page_id`, `ruling_index.cells`, `instruments.cells`, `instruments.principle_ids`, `listings.own_references`, `meta.volumes`. `listings.page_id` and `listings.index_page_id` are plain ids; `listings.page_id` is NULL where the printed row has no page. A query that compares a JSON column with a plain id returns no row, with no error: use the views.
- Text columns hold the printed text with the Markdown backslash escapes removed (the file's `\-` is `-` here). `volumes.markdown_sha256` is the digest of the Markdown the copy was built from; `meta.notes` repeats these notes; `anomalies.principle_id` can name a held number with no file. Reduce the `MATCH` string to the lookup form first: a mark or tatweel in it matches nothing, with no error.
- `listing_key` (`principle_id#facet`) is the stable key of a listing; `listing_id` and `rowid` are valid within one build only.
- `listings_fts` indexes the lookup forms (tashkeel and tatweel removed) of a listing's title, sub-topic and text, with `listings` as content, so `snippet()` and `highlight()` work. `listings_fts_forms` indexes every word folded (أ إ آ ٱ as ا, ؤ ئ as ء) and without each leading proclitic (ال، و، ف، ب، ك، ل، لل and their combinations), so one bare word finds its printed forms.
- Search rules: put every term in double quotes; write `AND`, `OR`, `NOT` and `NEAR` in capitals; `*` after a quoted term matches suffixes; a column filter such as `{title subtopic} :` limits the search to the keyword columns. Ruling references are numbers, not words: search them with `LIKE` on `listings.reference_line` or `ruling_refs.ref_ar`.

Any word of the text, with its proclitics, suffixes and hamza variants (write the word folded and bare: «تعويض», not «بالتعويض»):

```sql
SELECT c.listing_key, c.section_citation_ar, c.listing_kind
FROM listings_fts_forms AS f
JOIN listings AS l ON l.listing_id = f.rowid
JOIN listing_context AS c ON c.listing_key = l.listing_key
WHERE listings_fts_forms MATCH '"تعويض"*'
ORDER BY c.principle_id, c.facet;
```

The exact printed word, with an excerpt (the excerpt is a search form: quote `body` instead):

```sql
SELECT l.listing_key, snippet(listings_fts, 2, '[', ']', '…', 12) AS excerpt
FROM listings_fts JOIN listings AS l ON l.listing_id = listings_fts.rowid
WHERE listings_fts MATCH '"التعويض"';
```

The laws a principle relies on:

```sql
SELECT ip.page, ip.basis, ip.cells
FROM instrument_principles AS ip
WHERE ip.principle_id = '<volume_id>:p001'
ORDER BY ip.row_seq, ip.page;
```

## JSON lines files

- `principles.jsonl`: one object per principle or decision file, in `principle_id` order, described by `principles.schema.json`; every key present (`null` or `[]` when empty). `listings` holds the file's sections in order, `facet` being n of the n-th section.
- `principles-sections.jsonl`: one object per section, the unit for a retrieval index: `chunk_id`, its own page, `listing_kind`, `title_basis`, topic and sub-topic, `text` (heading, paragraphs and reference line, verbatim), `text_sha256` (equal digests are the same printed text under several numbers: keep every `principle_id`), `own_references`, the section and file citations, and the anomaly notes of the number.
- `topics.jsonl`, `instruments.jsonl`, `rulings.jsonl`: the topic catalog, the instruments index rows with their linked pages, and the rulings-index rows joined to a file, for every volume.
- `llms-full.txt`: the whole text for upload platforms, one block per principle (its citation once), then each section with its page, kind and section citation. Lines starting with `=== ` and `--- ` and the labelled lines (`cite:`, `section cite:`, `note:`) are generated; quote only the text lines.

## Field glossary

| Field | Meaning |
| --- | --- |
| `basis` (`instrument_links`) | exact (the file's pages include the page) or within_span (the page lies inside the file's printed span) |
| `body` (`listings`) | the section's text, verbatim, one printed paragraph per line; quote it |
| `body_lookup` (`listings`) | search form of body; never quote it |
| `cells` (every table) | JSON list of every printed cell of the row in source order, each {header_ar, value_ar}, verbatim |
| `citation_ar` (`principles`) | the citation of the whole file to copy exactly; it ends with « — » and the principle_id |
| `citation_en` (`principles`) | the same citation in English to copy exactly; ruling cells stay in Arabic |
| `collection_name_ar` (every table) | the collection title exactly as printed, without a year |
| `collection_name_en` (every table) | the collection title in English, without a year |
| `column_name` (`columns`) | a column of that table |
| `decision_count` (`volumes`) | how many of those files are decisions («قرار (N)») |
| `facet` (`listings`) | n of the file's n-th # or ## section (the «صيغة أخرى» sections aside); the n-th index row linking the file |
| `file_count` (`volumes`) | the number of published principle and decision files |
| `folder` (`volumes`) | the volume folder under the vault root |
| `held_count` (`volumes`) | printed numbers held for review, with no file |
| `index_letter` (`principles`) | JSON list of the printed index letters of the file's listings |
| `index_page_id` (every table) | GI and the physical page of the index PDF (GI0016); in principles a JSON list, in listings one id |
| `join_basis` (`ruling_index`) | number_and_page (number and page agree) or page (only the page settles it) |
| `kind` (`principles`) | p for a principle, d for a decision of the General Assembly |
| `letter` (every table) | the printed index letter of the listing |
| `listing_id` (`listings`) | the listing's place in (principle_id, facet) order in this copy; valid within one build only (use listing_key) |
| `listing_key` (`listings`) | principle_id#facet: the stable key of the listing across builds |
| `listing_kind` (`listings`) | statement, or see_also when the section holds only the index's «راجع» pointer (no principle text) |
| `markdown_sha256` (`volumes`) | digest of the volume's published Markdown this copy was built from; a different digest means a stale copy |
| `meaning` (`columns`) | what the column holds |
| `note_ar` (every table) | the recorded note in Arabic, published under «ملاحظات على نص المصدر» |
| `notes` (`meta`) | what a reader with only this file must know (also in the guide table) |
| `number` (`principles`) | the printed number as an integer |
| `own_references` (`listings`) | JSON list of the principle's own references that this section's reference line prints |
| `page` (`instrument_links`) | a printed page of the instrument row |
| `page_id` (every table) | G and the printed page (G0697); in principles a JSON list, in listings one id or NULL when no page is printed |
| `page_label` (`listings`) | the printed page of the listing, as printed |
| `path` (every table) | the Markdown file, relative to the vault root: the authority to quote from |
| `path` (`topics`) | the topic file, relative to the vault root |
| `principle_id` (every table) | the file's id: <volume_id>:pNNN for a principle, <volume_id>:dNNN for a decision; permanent, never reused |
| `principle_id` (`anomalies`) | the file the anomaly concerns; can name a held number with no file |
| `principle_ids` (`instruments`) | JSON list of the files the row links |
| `principle_number` (`principles`) | the number as printed, such as 151 or «قرار (1)» |
| `principle_title_ar` (`principles`) | the file's # heading: the first listing's printed title, or its sub-topic line when no title is printed |
| `principle_title_en` (`principles`) | a generated English label (Principle N, Decision N), not a translation |
| `publisher_ar` (`volumes`) | the publisher as printed («ديوان المظالم») |
| `publisher_en` (`volumes`) | the publisher in English |
| `ref_ar` (`ruling_refs`) | one of the principle's own ruling references as printed, such as (ب/3011/1442) |
| `reference_line` (`listings`) | the section's reference line, verbatim (a shared row prints all its references) |
| `row_count` (`topics`) | the number of index rows printed under the topic |
| `row_seq` (every table) | the row's place in the volume's instruments index, from 1, in printed order |
| `ruling_ref_id` (`ruling_refs`) | a generated key of the printed reference (<volume>:r-<letter slug>-<number>-<year>), NULL when the printed form is outside that pattern; never printed, never cited |
| `schema_version` (`meta`) | the version of this SQLite schema |
| `section_ar` (every table) | the printed section heading of the table, when the table has sections |
| `section_citation_ar` (`listings`) | the citation of this section: the section's page and own references, ending with « — » and the principle_id |
| `section_citation_en` (`listings`) | the same section citation in English |
| `seq` (every table) | the order of the row within its parent, from 1, in printed order |
| `seq` (`guide`) | the order of the guide sections |
| `shared_id` (`shared_with`) | another file printed in the same index row |
| `source_anomalies` (`principles`) | 1 when the volume records a source anomaly for this number (see the anomalies table) |
| `source_files` (`volumes`) | JSON list of the source PDFs the volume was extracted from, each {file, sha256, kind} |
| `subtopic` (`listings`) | the printed sub-topic line the listing stands under, without its ordinal label |
| `subtopic_lookup` (`listings`) | search form of subtopic; never quote it |
| `table_name` (`columns`) | a table or view of this file |
| `text` (`guide`) | the rule text, the same as the vault guide |
| `title_ar` (every table) | the heading as printed (Markdown escapes removed); quote it |
| `title_basis` (`listings`) | how the heading was taken: bullet_title (printed title), subtopic_line (the sub-topic line; no title printed) or none |
| `title_lookup` (`listings`) | search form of title_ar (tashkeel and tatweel removed); never quote it |
| `topic` (`guide`) | the guide section's topic |
| `topic_id` (every table) | <volume_id>:L-<letter slug>-NN, the NN-th printed topic of that letter in the volume; per volume |
| `volume_id` (every table) | the volume's id, also its folder name, such as Admin-principles-1443-v6 |
| `volume_number` (every table) | the printed volume number, or NULL when the volume prints none |
| `volume_ordinal_ar` (`volumes`) | the printed volume ordinal, such as «المجلد السادس» |
| `volumes` (`meta`) | JSON list of the volume ids this copy holds |
| `year_hijri` (every table) | the printed Hijri year or year range of the volume, such as 1443 or 1439-1440-1441 |
| `alternate_wordings` (JSON) | other wordings of the number found in another supplied source file (none in this build) |
| `anomalies` (JSON) | the recorded source-anomaly notes for this number, in Arabic |
| `chunk_id` (JSON) | a key-safe id of the section: <volume_id>_<pNNN or dNNN>_fNN |
| `citation_ar` (JSON) | the citation of the whole file to copy exactly; it ends with « — » and the principle_id |
| `citation_en` (JSON) | the same citation in English |
| `index_letters` (JSON) | the printed index letters of the file's listings |
| `index_page_ids` (JSON) | the GI ids of the index pages that list the file |
| `instruments` (JSON) | rows of the volume's instruments index that link this file, with the printed pages that do |
| `kind` (JSON) | principle or decision |
| `listings` (JSON) | the file's # and ## sections in order (the «صيغة أخرى» sections aside) |
| `lookup_text` (JSON) | search form of the section's heading and text (tashkeel and tatweel removed); never quote it |
| `page_ids` (JSON) | the G ids of the file's printed pages, in section order |
| `pages` (JSON) | the printed pages of the row that link the file, each {page, basis} |
| `paragraphs` (JSON) | the section's text, verbatim, one printed paragraph per item; quote it |
| `ruling_index` (JSON) | the rows of the volume's rulings index that belong to the number, each {section_ar, cells, join_basis} |
| `ruling_references` (JSON) | the principle's own ruling references, each {ref_ar, ruling_ref_id} |
| `shared_with` (JSON) | the principle_ids printed in the same index rows |
| `source_anomalies` (JSON) | true when the volume records a source anomaly for this number; read anomalies and give the note with the citation |
| `spec_revision` (JSON) | the dated revision of the specification the build implements |
| `text` (JSON) | the section's heading, text and reference line, verbatim, one per line; quote from it |
| `text_sha256` (JSON) | sha256 of text: equal values are the same printed text under several numbers |
| `title_ar` (JSON) | the file's # heading (principle_title_ar), or a section's heading in listings; quote it |
| `title_en` (JSON) | a generated English label (Principle N, Decision N), not a translation |
| `topic_title_ar` (JSON) | the printed topic heading of the listing |
| `vault_version` (JSON) | a content digest of the published vault: the Markdown digests of the volumes and the sha256 of principles.jsonl |
