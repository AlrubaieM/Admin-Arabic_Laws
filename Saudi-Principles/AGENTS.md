# Saudi-Principles: rules for AI readers

This file, `AGENTS.md`, is the one rule file for every AI that reads this vault. `llms.txt`, `CLAUDE.md` and `GEMINI.md` only point here, and `README.md` is a short guide in Arabic for people. The rules come first, in English; the Arabic glossary at the end explains the Arabic terms the files use.

## The vault

The vault holds the principles of the Supreme Administrative Court of Saudi Arabia as printed in the index volumes of the collections that the Board of Grievances («ديوان المظالم») publishes. It has 4 volumes and 1239 principle and decision files:

- `Admin-principles-1439-1441/`: Principles Decided by the Supreme Administrative Court, 1439-1440-1441 AH, 160 files
- `Admin-principles-1442/`: Principles Decided by the Supreme Administrative Court, 1442 AH, 240 files
- `Admin-principles-1443-v6/`: Principles Decided by the Supreme Administrative Court, 1443 AH, Vol. 6 («المجلد السادس»), 444 files
- `Admin-principles-1444-v6/`: Principles Decided by the Supreme Administrative Court, 1444 AH, Vol. 6 («المجلد السادس»), 395 files

- The vault is read-only. The build pipeline generates it from the source PDFs, and only that pipeline changes it. Never edit, add, rename or delete a file here, and never correct a text you think is wrong.
- Every `.md` file except this one and the pointer files has a YAML frontmatter between two `---` lines, followed by the Arabic body inside `<div dir="rtl">` … `</div>`. Text is UTF-8 in NFC with Western digits (0-9).
- Folder and file names are ASCII. Below, `<volume>` stands for one volume folder from the list above, and the folder name is the volume's `volume_id`.
- You need no search tool: list folders, read files (whole, or their head or tail) and glob on names, by the routes below.
- The vault holds only the files under Files (Markdown, `llms.txt`, `principles.sqlite`, `principles.jsonl`, `principles.schema.json`, `manifest.json`), each named by a generated list; build and verification fail on anything else, like a leftover `.incoming` or `.replaced` folder or `desktop.ini`. Never quote or cite such a file: it is not part of the vault; the pipeline keeps those lists outside the vault, so a name that matches no path under Files is not part of it.

## Files

| Path | What it holds |
| --- | --- |
| `index.md` | The volume registry: links to `topics.md`, `words.md` and each volume, with its number of files, principles and decisions apart (`principle_count` counts files, `decision_count` decisions). |
| `topics.md` | The topic catalog across volumes: each letter and topic as printed, the volumes that print it, and a link to each volume's topic file with its row count. If the catalog would exceed 30,000 bytes, it is split per volume and `topics.md` lists the parts. |
| `topics-<volume_id>.md` | One part of a split topic catalog: the catalog of one volume, in the same form as `topics.md`. |
| `words.md` | The word index catalog: one link per letter file of `words/`, with its number of words. |
| `words/<letter_slug>.md` | Every word of the printed index entries (the «الكلمات المفتاحية» cells of all volumes) whose lookup form starts with that letter, in code-point order: a `##` heading with the lookup form, the printed forms seen, then one line per `principle_id` whose entries contain the word, each a link to its file, by volume then number. |
| `words/<letter_slug>-NN.md` | The parts of a letter file above 30,000 bytes. The letter file then lists its parts with their first and last words (frontmatter `parts`, `first_word`, `last_word`). A word with many ids continues into the next part under the same heading, so read the next part too when the word is its part's last word. |
| `<volume>/index.md` | The volume's complete printed index: letter and topic headings, outline lines, and one table row per listing (columns «الكلمات المفتاحية», P, G, GI) linked to its file, then «ملاحظات على نص المصدر» when the volume has recorded source anomalies. Read a topic file for one topic, and this file with its parts for a complete keyword search. |
| `<volume>/topics/` | `<topic_id>.md`, one file per printed topic: the letter and topic headings, the outline lines and exactly the index rows printed under the topic, with the same columns and links as `<volume>/index.md`. A topic above 30,000 bytes is split at its printed sub-topics into parts `<topic_id>-NN.md`, and the topic file then lists its parts with their row counts. A sub-topic too large for one part continues over the next parts: their frontmatter `continues_from` and `continues_in` name the part before and the part after (omitted when none). |
| `<volume>/Principles/pNNN.md` | One printed principle number. For example, `p151.md` is principle 151. |
| `<volume>/Principles/dNNN.md` | One decision of the court's General Assembly, printed in the number column as «قرار (N)». For example, `d001.md` is «قرار (1)». |
| `<volume>/rulings-index.md` | The volume's rulings index as printed, plus a last generated column «الملف (مولَّد)» that links the file or files each row belongs to. |
| `<volume>/instruments-index.md` | The index of the instruments the rulings rely on (laws, regulations, rules) as printed, with the same generated last column. |
| `<volume>/index-NN.md`, `<volume>/rulings-index-NN.md`, `<volume>/instruments-index-NN.md` | The parts of a split `<volume>/index.md`, `<volume>/rulings-index.md` or `<volume>/instruments-index.md`, numbered from `01` in printed order. |
| `principles.sqlite` | An optional SQL copy (below): a binary SQLite file. Never read it with a file reader. |
| `principles.jsonl` | A JSON copy (below): one line per principle or decision file. |
| `principles.schema.json` | The JSON Schema (draft 2020-12) of one line of `principles.jsonl`. |
| `manifest.json` | The build of the copies: volumes, Markdown digests, and the size and sha256 of each data file. |
| `<volume>/volume-details.md` | The volume's cover lines, cataloging block and source files, then «ملاحظات على نص المصدر» when the volume has recorded source anomalies. |

- No file but `principles.sqlite` and `principles.jsonl` exceeds 30,000 bytes. A `<volume>/index.md`, `<volume>/rulings-index.md` or `<volume>/instruments-index.md` that would exceed it is published as parts `<volume>/index-NN.md`, `<volume>/rulings-index-NN.md` and `<volume>/instruments-index-NN.md`, cut only between whole rows at printed page boundaries. The file itself then keeps its frontmatter and headings and lists its parts with their page ranges (frontmatter `parts`, with `first_page` and `last_page` as GI ids). Read every part, in order, for the whole table: the parts joined are the complete file, with the rows verbatim and in printed order (rulings rows by «م», not by objection number), and a single row can be long.
- A part's frontmatter names the file it belongs to (`part_of`) and its GI pages (`index_page_id`). A printed page too large for one part is cut between whole rows: each of its parts carries `page`, and `continues_from` and `continues_in` name the part before and the part after (omitted when none). No heading is repeated; a part that starts inside a table repeats only the table's header row (`table_header_repeated: true`), which is not a printed row. The «ملاحظات على نص المصدر» section of a split `<volume>/index.md` is its last part.
- A topic file's link to the volume index goes to the part that holds the topic.

## Identifiers

- `principle_id` is `<volume>:pNNN` for a principle and `<volume>:dNNN` for a decision. The file name is its last part, so `<volume>:p151` is `<volume>/Principles/p151.md`.
- `P0151` is principle number 151 as printed in the volume, and `D0001` is the decision «قرار (1)».
- `G0697` is the principle's printed page in the volume, from the third column of the printed index. It appears in the frontmatter as `page_id`.
- `GI0016` is the physical page of the index file on which the listing stands. It appears in the frontmatter as `index_page_id`.
- `topic_id` is `<volume>:L-<letter>-<NN>`: the NN-th printed topic of that letter in the volume, in source order. `<letter>` is a fixed slug: `أ` a · `ب` b · `ت` t · `ث` th · `ج` j · `ح` h · `خ` kh · `د` d · `ذ` dh · `ر` r · `ز` z · `س` s · `ش` sh · `ص` s2 · `ض` d2 · `ط` t2 · `ظ` z2 · `ع` ain · `غ` gh · `ف` f · `ق` q · `ك` k · `ل` l · `م` m · `ن` n · `هـ` h2 · `و` w · `ي` y. Codes are per volume, and the same printed topic can have different codes in different volumes. Use `topics.md` to go across volumes.

## Lookup routes

- By number: `<volume>/Principles/p151.md` is principle 151 of that volume, and `<volume>/Principles/dNNN.md` is a decision. Numbers have three digits with leading zeros (`p007.md`). The glob `*/Principles/p151.md` finds the number 151 in every volume. Each volume numbers its principles on its own, so these are different principles.
- By topic: read [topics.md](topics.md), then the volume's topic file, for example `<volume>/topics/L-d-05.md`. The glob `*/topics/L-d-05*.md` finds that code and its parts in every volume; compare `topic_title_ar`, because codes differ by volume. Each row links to its principle file.
- By word: take the word as it would be printed and look it up by its lookup form: remove the tashkeel (every diacritic mark) and the tatweel «ـ», and change nothing else (alef, hamza, yeh and teh marbuta forms stay as they are; «ال» is part of the word). Open `words/<letter_slug>.md` for its first letter: the fixed slug of the letter list under Identifiers, where every alef form (ا أ إ آ ٱ) is `a` and «ه» is `h2`; a first letter outside that list is `u` and its four-digit hexadecimal code point, for example `u0621` for «ء». [words.md](words.md) lists the letter files. If the letter file lists parts, open the part whose first and last words enclose the word. Follow the `principle_id` links to the files. A word is a run of Arabic letters, so look up each word of a phrase and intersect their ids. A word printed with a proclitic is listed under that form, in the proclitic's letter file («بالتعويض», not «تعويض»): for a complete search also look up the forms with `ال`, `و`, `ف`, `ب`, `ل`, `ك`, `وال`, `فال`, `بال`, `كال` and `لل` («للتعويض»), and join the ids.
- By keyword: a topic file gives the rows of that topic only, and a keyword can also appear in rows under other topics. For a complete keyword search, read the volume's `<volume>/index.md` and every part it lists, which together are complete.
- By ruling: read `<volume>/rulings-index.md` (and its parts, when it lists any). Each row prints the ruling's numbers and its page («رقم الصفحة»), and the last column «الملف (مولَّد)» links the file. An empty generated cell means the row was not joined to a file. A principle's own rows are also in its frontmatter `ruling_index`.
- A printed number can have no file, such as `p061.md` of the 1442 volume: the reason is the source, not the vault. By ruling finds its row.
- By instrument: read `<volume>/instruments-index.md` (and its parts, when it lists any). Each row prints an instrument and the pages that cite it. The generated cell gives page and file pairs in the printed page order, such as `6: P0002، P0039؛ 11: P0003~` (each id is a link to its file): each printed page, a colon, then the file or files of that page. A link without a mark is to a file whose pages include that page. A link followed by `~` is to the file whose printed span contains the page: the last file that starts on or before the page, when another file starts after it. A page that no file settles is left out of the cell.
- An index row marked «محجوز للمراجعة» has no published file yet.

## SQL copy

- `principles.sqlite` is an optional copy for readers with an SQL tool; the Markdown files are the authority: quote and cite from them.
- Tables: `meta` (`schema_version`; `volumes`, the volume ids it holds), `volumes`, `principles` (one row per file, with its frontmatter scalars and `path`), `listings` (one row per `#` or `##` listing, the «صيغة أخرى» sections aside; `body` one paragraph per line), `ruling_refs`, `ruling_index`, `instruments`, `instrument_links`, `topics`, `shared_with`, `anomalies` and the search table `listings_fts`.
- JSON columns (`json_each` reads them): `principles.index_letter`, `principles.page_id`, `principles.index_page_id`, `ruling_index.cells`, `instruments.cells`, `instruments.principle_ids`, `meta.volumes`. `listings.page_id` and `listings.index_page_id` are plain ids (`G0697`, `GI0008`); `listings.page_id` is NULL where the printed row has no page.
- Text columns hold the printed text with the Markdown backslash escapes removed (see Quoting): the file's `\-` is `-` here.
- `listings_fts` indexes the lookup form (see By word) of `title_ar` and `body`; its `rowid` is `listings.listing_id`. Reduce the `MATCH` string to the lookup form first: a mark or tatweel in it matches nothing, with no error.
- `volumes.markdown_sha256` is the digest of the Markdown the copy was built from; `meta.notes` repeats these notes. `anomalies.principle_id` can name a held principle with no row.

```sql
SELECT l.principle_id, l.facet, l.title_ar
FROM listings_fts AS f
JOIN listings AS l ON l.listing_id = f.rowid
WHERE listings_fts MATCH 'title_ar : "الدعوى"'
ORDER BY l.principle_id, l.facet;
```

```sql
WITH linked AS (
  SELECT il.volume_id, il.row_seq, il.page, il.basis
  FROM instrument_links AS il
  WHERE il.principle_id = '<volume_id>:p001'
)
SELECT i.cells, linked.page, linked.basis
FROM linked
JOIN instruments AS i ON i.volume_id = linked.volume_id AND i.row_seq = linked.row_seq
ORDER BY linked.row_seq, linked.page;
```

## JSON copy

- `principles.jsonl` copies the records of `principles.sqlite` for programs and for AI tools that take one file of records (an upload, a retrieval index). It is several megabytes: with a file reader, use the Markdown routes above. The Markdown files are the authority: quote from the file named by `path`, and cite by `citation_ar` or `citation_en` copied exactly.
- One line is one file, in `principle_id` order, with the keys `principles.schema.json` describes, every key present (`null` or `[]` when empty). `listings` holds the file's `#` and `##` sections in order (the «صيغة أخرى» sections aside): `facet` is the n of Citing, and `paragraphs` the text. Text values drop the Markdown backslash escapes, as in the SQL copy.
- `manifest.json` (`volumes[].markdown_sha256`, `files[].sha256`; its `notes` give the method) tells a stale or damaged copy.

## Reading a principle file

- One file holds one printed number. The `#` heading is the title as printed, or the first sentence of the text when no title is printed. The principle's paragraphs and its reference line follow it.
- Each further `##` section is a further listing of the same number in the index, under another topic or title, with the same shape. A `## صيغة أخرى واردة في <file>` section is a different wording of the same number in another supplied source file.
- The frontmatter keys come in this order, and an empty optional key is omitted: `collection_name_ar`, `collection_name_en`, `volume_number`, `principle_id`, `principle_number`, `principle_title_ar`, `principle_title_en`, `citation_ar`, `citation_en`, `index_letter`, `page_id`, `index_page_id`, `ruling_references`, `ruling_index`, `shared_with`, `source_anomalies`.
- `collection_name_ar` and `collection_name_en` are the collection title exactly, without a year. A heading that names a volume adds the year phrase and the ordinal: «<collection_name_ar> لعام 1443هـ — المجلد السادس» («للأعوام 1439-1440-1441هـ» for a range), in English «<collection_name_en>, 1443 AH, Vol. 6».
- `principle_number` is the number as printed (`151`, or `قرار (1)`). `index_letter` is the printed letter or letters. `page_id` and `index_page_id` are the G and GI ids, and each is a list when the listings differ.
- `ruling_references` are the principle's own ruling references, such as `(ب/3011/1442)`.
- The reference line in the body is printed verbatim. In a row shared with other numbers (their `principle_id`s are in `shared_with`), the reference line prints the row's references as printed. A file's own references are its `ruling_references`. A printed reference may belong to no file in the vault.
- `ruling_index` holds the rows of the volume's rulings index that belong to the number. Each row has `section_ar` (the printed section heading, when the table has sections), `cells` (every printed cell of the row in source order, as `header_ar` and `value_ar`, verbatim) and `join_basis`:
  - `number_and_page`: the row's number equals the principle number, and its page is one of the principle's pages. The number is the cell under the header ending «في المجموعة». In a table without that column, the join used the serial «م» together with the page.
  - `page`: the number did not settle the row, exactly one file carries that page, and the row prints no collection number that differs from that file's number.
- Table index cells print Markdown escapes (`\_` and the like), while `ruling_index` stores the unescaped text. Compare the two after removing the backslash escapes.
- `ruling_index` gives the ruling's numbers even where the volume prints no ruling references.
- `source_anomalies: true` marks a file with a recorded source anomaly, listed under «ملاحظات على نص المصدر» in the volume's `index.md` and `volume-details.md`. The key is omitted otherwise.

## Quoting

- Quote a principle verbatim from the body of its file. Leave out what the printed page does not carry: the YAML frontmatter, the heading markers `#` and `##` with the space after them, the `<div dir="rtl">` wrapper, and any backslash `\` that escapes a Markdown character. Escapes look like `\*`, `\_`, `\[`, `\]` and `` \` ``, and at the start of a line `\#`, `\-`, `\>`, `\+`, `\|`, `\<` and `\1.`. The pair `\\` is one printed backslash.
- Keep every letter, mark, punctuation sign and Western digit exactly. Do not normalize, correct spelling, convert digits or reorder references.
- In index rows, the keyword cell joins the printed sub-topic and title with « — ». P, G and GI are vault ids, not printed text.

## Citing

- Cite a principle by its frontmatter `citation_ar` (Arabic) or `citation_en` (English), copied exactly. Both end with « — » and the `principle_id`.
- `citation_ar` holds the collection title with its year phrase, the volume ordinal when the volume prints one, the publisher, «المبدأ رقم (n)» or the printed decision label, «ص» with the page or pages, and the principle's own ruling references.
- When the file has no own ruling references, both citations instead name each `ruling_index` row once, in `ruling_index` order, by its printed cell «رقم الاعتراض …» (or else «رقم الحكم …»), header and value as printed; `citation_en` keeps that Arabic cell text.
- `citation_en` holds the same parts in English: years with AH and the publisher in parentheses, then `Vol.`, `Principle No.` or `Decision No.`, `p.` and `ruling ref.`.
- `citation_ar` and `citation_en` cover the whole file: all its pages and all its own references. Cite the file by them, also when you quote one `##` section.
- A principle file does not show the page of one `##` section. With one `page_id`, every section is on it. With a list, the rows of `<volume>/index.md` (its parts read in order) that link this file follow the file's sections in order: the n-th such row is the n-th `#`/`##` section (the «صيغة أخرى» sections aside), also where two sections share a title; `listings.facet` in `principles.sqlite` is that n. Take that row's G, and cite that page and the section's own reference line with the `principle_id`.

## Scope

- These are the principles as printed in the index volumes of the collection. They are not the facts or reasoning of the rulings, which the vault does not hold.
- The vault records no status, such as in force or overruled, and does not track later changes to a principle or to the instruments it relies on. It cannot tell you whether a principle still applies.
- «راجع» ("see") text is the index's own cross-reference, printed verbatim. The vault does not resolve it.
- The source prints no decision dates. A year in a reference or in a rulings-index row is printed as part of a number, so do not give it as a date.
- A text recorded as a source anomaly (an error in the printed source) is published as printed. A text listed under «ملاحظات على نص المصدر» is quoted as printed, never corrected.

## Arabic glossary

| Arabic | Meaning in this vault |
| --- | --- |
| المبدأ | the principle: one printed statement with its number |
| المبدأ رقم (n) | principle number n (`pNNN.md`, `PNNNN`) |
| قرار (N) | a decision of the General Assembly of the court (`dNNN.md`, `DNNNN`) |
| الهيئة العامة للمحكمة الإدارية العليا | the General Assembly of the Supreme Administrative Court |
| المحكمة الإدارية العليا | the Supreme Administrative Court |
| ديوان المظالم | the Board of Grievances, the publisher |
| مجموعة المبادئ | the collection of principles: one volume of this vault |
| المجلد | the volume (its ordinal, such as «المجلد السادس», as printed) |
| لعام 1443هـ / للأعوام 1439-1440-1441هـ | of the year 1443 AH / of the years 1439-1441 AH |
| حرف (د) | the letter heading of the index |
| الموضوع / موضوعات المجلد | the topic / the volume's printed topic summary |
| أولاً/ ، ثانياً/ | the printed sub-topic labels («first», «second») |
| الكلمات المفتاحية | the keywords column of the index tables |
| ص / رقم الصفحة | the page / the page number (G) |
| راجع | «see»: the index's own cross-reference, not resolved |
| فهرس الأحكام / فهرس القضايا والأحكام | the rulings index (`rulings-index.md`) |
| فهرس مستند الحكم / مستند الحكم | the instruments index (`instruments-index.md`) / the instrument a ruling relies on |
| م | the serial number of a table row |
| رقم الاعتراض | the number of the objection the court decided |
| رقم القضية في محكمة الاستئناف الإدارية / رقم الاستئناف | the case number in the Administrative Court of Appeal / the appeal number |
| رقم الحكم في المجموعة / رقم القرار في المجموعة | the ruling's or decision's number in the collection |
| الملف (مولَّد) | the generated column: a link to the vault file |
| محجوز للمراجعة | held for review: no file is published yet |
| صيغة أخرى واردة في | another wording found in (another source file) |
