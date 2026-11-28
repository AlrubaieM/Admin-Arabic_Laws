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
- The vault has no search index. You can list folders, read files (whole, or their head or tail) and glob on names, so use the routes below.

## Files

| Path | What it holds |
| --- | --- |
| `index.md` | The volume registry: one link per volume, with its number of files. |
| `topics.md` | The topic catalog across volumes: each letter and topic as printed, the volumes that print it, and a link to each volume's topic file with its row count. If the catalog would exceed 30,000 bytes, it is split per volume and `topics.md` lists the parts. |
| `topics-<volume_id>.md` | One part of a split topic catalog: the catalog of one volume, in the same form as `topics.md`. |
| `<volume>/index.md` | The volume's complete printed index: letter and topic headings, outline lines, and one table row per listing (columns «الكلمات المفتاحية», P, G, GI) linked to its file, then «ملاحظات على نص المصدر» when the volume has recorded source anomalies. It is large: read a topic file for one topic, and this file for a complete keyword search. |
| `<volume>/topics/` | `<topic_id>.md`, one file per printed topic: the letter and topic headings, the outline lines and exactly the index rows printed under the topic, with the same columns and links as `<volume>/index.md`. A topic above 30,000 bytes is split at its printed sub-topics into parts `<topic_id>-NN.md`, and the topic file then lists its parts with their row counts. A sub-topic too large for one part continues over the next parts: their frontmatter `continues_from` and `continues_in` name the part before and the part after (omitted when none). |
| `<volume>/Principles/pNNN.md` | One printed principle number. For example, `p151.md` is principle 151. |
| `<volume>/Principles/dNNN.md` | One decision of the court's General Assembly, printed in the number column as «قرار (N)». For example, `d001.md` is «قرار (1)». |
| `<volume>/rulings-index.md` | The volume's rulings index as printed, plus a last generated column «الملف (مولَّد)» that links the file or files each row belongs to. |
| `<volume>/instruments-index.md` | The index of the instruments the rulings rely on (laws, regulations, rules) as printed, with the same generated last column. |
| `<volume>/volume-details.md` | The volume's cover lines, cataloging block and source files, then «ملاحظات على نص المصدر» when the volume has recorded source anomalies. |

- `<volume>/rulings-index.md`, `<volume>/instruments-index.md` and each `<volume>/index.md` can exceed 30,000 bytes, because they are the printed tables kept whole: they are not split into parts. Read each with a whole-file read, not its head or tail. Their rows keep the printed order (rulings rows by «م», not by objection number), and a single row can be long.

## Identifiers

- `principle_id` is `<volume>:pNNN` for a principle and `<volume>:dNNN` for a decision. The file name is its last part, so `<volume>:p151` is `<volume>/Principles/p151.md`.
- `P0151` is principle number 151 as printed in the volume, and `D0001` is the decision «قرار (1)».
- `G0697` is the principle's printed page in the volume, from the third column of the printed index. It appears in the frontmatter as `page_id`.
- `GI0016` is the physical page of the index file on which the listing stands. It appears in the frontmatter as `index_page_id`.
- `topic_id` is `<volume>:L-<letter>-<NN>`: the NN-th printed topic of that letter in the volume, in source order. `<letter>` is a fixed slug: `أ` a · `ب` b · `ت` t · `ث` th · `ج` j · `ح` h · `خ` kh · `د` d · `ذ` dh · `ر` r · `ز` z · `س` s · `ش` sh · `ص` s2 · `ض` d2 · `ط` t2 · `ظ` z2 · `ع` ain · `غ` gh · `ف` f · `ق` q · `ك` k · `ل` l · `م` m · `ن` n · `هـ` h2 · `و` w · `ي` y. Codes are per volume, and the same printed topic can have different codes in different volumes. Use `topics.md` to go across volumes.

## Lookup routes

- By number: `<volume>/Principles/p151.md` is principle 151 of that volume, and `<volume>/Principles/dNNN.md` is a decision. Numbers have three digits with leading zeros (`p007.md`). The glob `*/Principles/p151.md` finds the number 151 in every volume. Each volume numbers its principles on its own, so these are different principles.
- By topic: read [topics.md](topics.md), then the volume's topic file, for example `<volume>/topics/L-d-05.md`. The glob `*/topics/L-d-05*.md` finds that code and its parts in every volume; compare `topic_title_ar`, because codes differ by volume. Each row links to its principle file.
- By keyword: a topic file gives the rows of that topic only, and a keyword can also appear in rows under other topics. For a complete keyword search, read the volume's `<volume>/index.md`, which is complete.
- By ruling: read `<volume>/rulings-index.md`. Each row prints the ruling's numbers and its page («رقم الصفحة»), and the last column «الملف (مولَّد)» links the file. An empty generated cell means the row was not joined to a file. A principle's own rows are also in its frontmatter `ruling_index`.
- A printed number can have no file: for example, the 1442 volume has no `p061.md`. The reason is the source, not the vault. Look the ruling up in `<volume>/rulings-index.md`, whose generated column names the file the row joined.
- By instrument: read `<volume>/instruments-index.md`. Each row prints an instrument and the pages that cite it. The generated cell gives page and file pairs in the printed page order, such as `6: P0002، P0039؛ 11: P0003~` (each id is a link to its file): each printed page, a colon, then the file or files of that page. A link without a mark is to a file whose pages include that page. A link followed by `~` is to the file whose printed span contains the page: the last file that starts on or before the page, when another file starts after it. A page that no file settles is left out of the cell.
- By volume: `index.md` lists the volumes. `<volume>/index.md` is the complete printed index, and `<volume>/volume-details.md` holds the volume's bibliographic data.
- An index row marked «محجوز للمراجعة» has no published file yet.

## Reading a principle file

- One file holds one printed number. The `#` heading is the title as printed, or the first sentence of the text when no title is printed. The principle's paragraphs and its reference line follow it.
- Each further `##` section is a further listing of the same number in the index, under another topic or title, with the same shape. A `## صيغة أخرى واردة في <file>` section is a different wording of the same number in another supplied source file.
- The frontmatter keys come in this order, and an empty optional key is omitted: `collection_name_ar`, `collection_name_en`, `volume_number`, `principle_id`, `principle_number`, `principle_title_ar`, `principle_title_en`, `citation_ar`, `citation_en`, `index_letter`, `page_id`, `index_page_id`, `ruling_references`, `ruling_index`, `shared_with`, `source_anomalies`.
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
- `citation_en` holds the same parts in English: years with AH and the publisher in parentheses, then `Vol.`, `Principle No.` or `Decision No.`, `p.` and `ruling ref.`.
- `citation_ar` and `citation_en` cover the whole file: all its pages and all its own references. When you quote one `##` section, cite that section's page and the references from its own reference line, together with the `principle_id`.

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
