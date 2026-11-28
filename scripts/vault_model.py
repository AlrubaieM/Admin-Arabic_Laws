"""Vault model: facets, principles, relations, identifiers and citations.

Implements the master prompt's sections 6 (identifiers), 9 (facets, citation
templates) and 10 (relations) on top of the parsed index records.

A principle is keyed by its printed number; a decided `split` (section 6)
publishes further principles of the same number under the keys
"<number>-dup2", "<number>-dup3" ...  Every function that needs the number
of a key uses key_number().
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import cast

from vault_index import EntryBlock, IndexParse, RulingRef

# the fixed transliteration table of section 6 (TOPIC IDS)
LETTER_SLUGS = {
    "أ": "a", "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "h", "خ": "kh", "د": "d", "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "sh",
    "ص": "s2", "ض": "d2", "ط": "t2", "ظ": "z2", "ع": "ain", "غ": "gh", "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "هـ": "h2", "و": "w", "ي": "y",
}
# volume_id: <Collection>-principles-<year or first year-last year>[-v<volume ordinal>]; the ordinal is omitted when the
# supplied source prints none (e.g. a collection of several years issued without a volume number)
_VOL = r"[A-Z][a-z]*(-[a-z]+)*-principles-[0-9]{4}(-[0-9]{4})?(-v[0-9]+)?"
RE_VOLUME_ID = re.compile(rf"^{_VOL}$")
RE_PRINCIPLE_ID = re.compile(rf"^{_VOL}:[pd][0-9]{{3,}}(-dup[0-9]+)?$")
RE_RULING_REF_ID = re.compile(rf"^{_VOL}:r-[a-z0-9]+-[0-9]+(-[0-9]+)?-[0-9]{{3,4}}$")
RE_LETTER_ID = re.compile(rf"^{_VOL}:L-[a-z0-9]+$")
RE_TOPIC_ID = re.compile(rf"^{_VOL}:L-[a-z0-9]+-[0-9]{{2}}$")
RE_SUBTOPIC_ID = re.compile(rf"^{_VOL}:L-[a-z0-9]+-[0-9]{{2}}-[0-9]{{2}}$")
# a key: the printed number ("364"), or a labelled number of another kind of entry listed in the index
# ("d1" for «قرار (1)», a decision of the General Assembly), with "-dupN" after a decided split
RE_KEY = re.compile(r"^(?P<kind>[a-z]?)(?P<n>[0-9]+)(?P<dup>-dup(?P<k>[0-9]+))?$")
# number cells may print a labelled number «<word> (N)»: the word's code makes the key (Arabic vocabulary of the source)
NUMBER_KINDS = {"قرار": "d"}
KIND_WORDS = {code: word for word, code in NUMBER_KINDS.items()}
KIND_EN = {"": "Principle", "d": "Decision"}
RE_LABELLED_NUMBER = re.compile(r"^(?P<word>[ء-ي]+)\s*\(\s*(?P<n>[0-9]+)\s*\)$")


def number_key(token: str) -> str | None:
    """The key of a printed number cell token, or None when it is neither a number nor a known labelled number."""
    t = token.strip()
    if re.fullmatch(r"[0-9]+", t):
        return t
    m = RE_LABELLED_NUMBER.match(t)
    if m and m.group("word") in NUMBER_KINDS:
        return f"{NUMBER_KINDS[m.group('word')]}{int(m.group('n'))}"
    return None


def record_key(value) -> str | None:
    """The principle key a record names (a source anomaly's `principle`): the printed number read by number_key, its
    leading zeros dropped as in the principle keys («083» -> "83», «قرار (1)» -> "d1"); None when it names none."""
    if value in (None, ""):
        return None
    text = "".join(str(int(c)) if c.isdecimal() else c for c in str(value))  # Arabic-Indic digits read as their values
    key = number_key(text)
    m = RE_KEY.match(key) if key else None
    return f"{m.group('kind')}{int(m.group('n'))}" if m else None


def key_kind(key: str) -> str:
    m = RE_KEY.match(key)
    return m.group("kind") if m else ""


def base_key(key: str) -> str:
    """The key without a -dupN suffix."""
    return key.split("-dup")[0]


def letter_slug(letter: str) -> str | None:
    """Slug of the fixed table, or None for a letter outside it (the caller flags it). «ه» printed without the
    tatweel is the same letter as «هـ»."""
    return LETTER_SLUGS.get(letter) or (LETTER_SLUGS["هـ"] if letter == "ه" else None)


def key_number(key: str) -> int:
    m = RE_KEY.match(key)
    if not m:
        raise ValueError(f"not a principle key: {key!r}")
    return int(m.group("n"))


def key_suffix(key: str) -> str:
    m = RE_KEY.match(key)
    return (m.group("dup") or "") if m else ""


def key_sort(key: str) -> tuple[int, int, int]:
    """Principles first, then other kinds, each by number, then split copies."""
    m = RE_KEY.match(key)
    if not m:
        raise ValueError(f"not a principle key: {key!r}")
    return (0 if not m.group("kind") else 1 + sorted(KIND_EN).index(m.group("kind")), int(m.group("n")), int(m.group("k") or 0))


def _code(key: str) -> str:
    return key_kind(key) or "p"


def principle_id(volume_id: str, key: str) -> str:
    return f"{volume_id}:{_code(key)}{key_number(key):03d}{key_suffix(key)}"


def principle_filename(key: str) -> str:
    return f"{_code(key)}{key_number(key):03d}{key_suffix(key)}.md"


def printed_number(key: str) -> str:
    """The number as the index prints it (Western digits): "364", or «قرار (1)» for a decision."""
    kind = key_kind(key)
    return f"{KIND_WORDS[kind]} ({key_number(key)})" if kind else str(key_number(key))


def skeleton(text: str) -> str:
    """Letter skeleton for matching only (master prompt, section 14): marks and
    tatweel removed, alef and yeh forms unified, teh marbuta unified, spaces
    and punctuation removed."""
    t = unicodedata.normalize("NFC", text)
    t = re.sub(r"[ً-ٰٟـ]", "", t)
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ة", "ه")
    t = re.sub(r"[^\w]", "", t)
    return t


def fallback_title(paragraphs: list[str]) -> str:
    """Title of an entry without bullet title or sub-topic line: the first sentence of its wording,
    truncated at its first «؛» or «.» (section 9 FIELD RULES, title_basis none)."""
    if not paragraphs:
        return ""
    return re.split(r"[؛.]", re.sub(r"^\s*•\s*", "", paragraphs[0]), maxsplit=1)[0].strip()


@dataclass
class Facet:
    facet: int
    block_index: int
    entry_kind: str
    title_ar: str | None
    title_basis: str
    hierarchy: list[dict]
    page_label: str | None
    references: list[RulingRef]
    shared_with: list[str]  # other principle keys of the same block
    pairing_basis: str | None
    heading_locations: list[str]
    text_locations: list[str]
    reference_locations: list[str]
    number_locations: list[str]
    wording_paragraphs: list[str]
    reference_line: str  # the reference text as printed, joined
    see_also_text: str | None
    see_also_target: dict | None  # {principle_key, facet} or None
    see_also_path_ar: str | None
    wrap_joins: list[str]
    page: int
    file: str = ""  # source file the facet was read from


@dataclass
class Relation:
    principle_key: str | None
    relation: str
    target_supplied: bool = True
    target_citation_ar: str | None = None
    facet: int | None = None


@dataclass
class AltWording:
    file: str
    paragraphs: list[str]
    reference_line: str
    locations: list[str]


@dataclass
class Principle:
    key: str  # printed number, or "<number>-dupN" after a decided split
    facets: list[Facet] = field(default_factory=list)
    relations: list[Relation] = field(default_factory=list)
    anomalies: list[dict] = field(default_factory=list)
    open_issues: list[dict] = field(default_factory=list)
    alt_wordings: list[AltWording] = field(default_factory=list)
    extra_source_files: list[str] = field(default_factory=list)  # files whose wording is identical

    @property
    def number(self) -> int:
        return key_number(self.key)

    @property
    def title_ar(self) -> str | None:
        return self.facets[0].title_ar if self.facets else None

    @property
    def display_title(self) -> str:
        """The title published as principle_title_ar and as the body H1 (they must be equal)."""
        if not self.facets:
            return ""
        return self.facets[0].title_ar or fallback_title(self.facets[0].wording_paragraphs)

    @property
    def title_basis(self) -> str:
        return self.facets[0].title_basis if self.facets else "none"

    @property
    def page_labels(self) -> list[str]:
        out: list[str] = []
        for f in self.facets:
            if f.page_label and f.page_label not in out:
                out.append(f.page_label)
        return out

    @property
    def references(self) -> list[RulingRef]:
        out: list[RulingRef] = []
        seen: set[str] = set()
        for f in self.facets:
            for r in f.references:
                if r.ref_ar not in seen:
                    seen.add(r.ref_ar)
                    out.append(r)
        return out

    @property
    def wording_signature(self) -> str:
        return "\n".join(para for f in self.facets for para in f.wording_paragraphs)


def letter_slug_of_prefix(prefix: str) -> str | None:
    """Slug of a ruling-reference prefix: one letter («ب» → b) or several joined by «/» («د/س» → ds)."""
    parts = [p for p in re.split(r"\s*/\s*", prefix.strip()) if p]
    slugs = [letter_slug(p) for p in parts]
    return "".join(cast("list[str]", slugs)) if parts and all(slugs) else None  # all(slugs): no None left


def ruling_ref_id(volume_id: str, ref: RulingRef) -> str | None:
    """Section 6 ruling_ref_id; None for a reference outside its grammar (no facet letter, or a number that is not
    one digit group or range, e.g. «(أ/3147، 2554/1441)», «(هـ/هـ37/ت/4/1422)»): such a reference is kept verbatim."""
    slug = letter_slug_of_prefix(ref.prefix_ar)
    if slug is None or not re.fullmatch(r"[0-9]+(?:-[0-9]+)?", ref.number):
        return None
    return f"{volume_id}:r-{slug}-{ref.number}-{ref.year_hijri}"


# a ruling's own number in a rulings index: «444 لعام 1439هـ»
RE_RULING_CELL = re.compile(r"^([0-9]+)\s*لعام\s*([0-9]{3,4})\s*هـ?$")


def rulings_index_starts(parse: IndexParse) -> list[tuple[int, tuple[str, str] | None]]:
    """The rulings index printed in the index file (its table pages), as (first page, ruling) per row, sorted by page.

    A table's ruling column is the column its rows most often fill first with «N لعام YYYYهـ»; a row is read when its
    last cell is a page number, and a row whose ruling column prints no ruling number («_ _ _») still bounds the
    rulings around it (ruling None). Tables without such a column (an instruments index) are not read."""
    tables: list[list[list[str]]] = []
    for page in getattr(parse, "table_pages", None) or []:  # a parse without table pages prints no rulings index
        if page.get("header") or not tables:
            tables.append([])
        tables[-1].extend(page["rows"])
    out: list[tuple[int, tuple[str, str] | None]] = []
    for rows in tables:
        firsts: dict[int, int] = {}
        for r in rows:
            col = next((i for i, c in enumerate(r) if RE_RULING_CELL.match(c)), None)
            if col is not None:
                firsts[col] = firsts.get(col, 0) + 1
        if not firsts:
            continue
        col = max(firsts, key=lambda c: (firsts[c], -c))
        for r in rows:
            if len(r) > col + 1 and r[-1].strip().isdigit():
                m = RE_RULING_CELL.match(r[col])
                out.append((int(r[-1]), (m.group(1), m.group(2)) if m else None))
    return sorted(out, key=lambda x: x[0])


def rulings_on_page(starts: list[tuple[int, tuple[str, str] | None]], label: str | None) -> set[tuple[str, str]]:
    """The rulings a rulings index places on a printed page: the ruling(s) beginning last at or before it, and, on a
    page where a ruling begins, the one(s) that began before it (a ruling may end on the page where the next begins)."""
    if not starts or not label or not label.isdigit():
        return set()
    page = int(label)
    before = [s for s, _ in starts if s <= page]
    if not before:
        return set()
    last = before[-1]
    pages = {last}
    if last == page:
        earlier = [s for s in before if s < page]
        if earlier:
            pages.add(earlier[-1])
    return {k for s, k in starts if s in pages and k is not None}


def ref_keys(ref: RulingRef) -> set[tuple[str, str]]:
    """The (number, year) rulings a reference cites: one, or each group of a «،»-joined number."""
    return {(n.strip(), ref.year_hijri) for n in ref.number.split("،")}


def hierarchy_list(block: EntryBlock) -> list[dict]:
    h = block.hierarchy
    out: list[dict] = []
    if h.letter:
        out.append({"level": "letter", "label_ar": h.letter_label, "title_ar": h.letter})
    if h.topic:
        out.append({"level": "topic", "title_ar": h.topic})
    if h.subtopic_title:
        out.append({"level": "subtopic", "label_ar": h.subtopic_label, "title_ar": h.subtopic_title})
    return out


def components_not_printed(parse: IndexParse) -> list[str]:
    """Entry components this index file prints for none of its entries (its layout has no such column or line)."""
    blocks = [b for b in parse.blocks if b.numbers]
    if not blocks:
        return []
    present = {"title": any(b.title_ar for b in blocks), "page label": any(b.labels for b in blocks),
               "ruling reference": any(b.references for b in blocks)}
    return [name for name, has in present.items() if not has]


def _pair_by_evidence(numbers: list[str], items: list, evidence: dict[str, set], wrap: bool = False) -> list[int]:
    """For an entry listing several numbers and as many items (ruling references or page labels), the index of the
    item each number takes. Positional by default; when the numbers' other listings name exactly one matching item
    each, and those items are distinct, that evidence decides (a printed order of references may differ from the
    order of the numbers)."""
    keys = [{(it,)} if wrap else {it} for it in items]
    return _evidence_order(numbers, keys, evidence) or list(range(len(numbers)))


def _evidence_order(numbers: list[str], keys: list[set], evidence: dict[str, set], eliminate: bool = False) -> list[int] | None:
    """The item each number takes when the evidence decides it (an item matches a number when one of its keys is in
    the number's evidence), one distinct item per number; None when the evidence does not decide every number.

    Without `eliminate`, every number must match exactly one item. With it, the evidence is propagated: a number
    left with one untaken matching item takes it, and a last open number takes the last open item unless its own
    evidence names another item. With `eliminate`, an entry may also print more items than numbers (an item cited for
    a principle the entry does not list): every number must then be settled by its own evidence, and no item left over
    may match any number's evidence."""
    extra = len(keys) > len(numbers) and eliminate
    if len(numbers) < 2 or (len(keys) != len(numbers) and not extra):
        return None
    cand = [{i for i, k in enumerate(keys) if k & evidence.get(n, set())} for n in numbers]
    if not eliminate:
        if any(len(c) != 1 for c in cand):
            return None
        choice = [next(iter(c)) for c in cand]
        return choice if len(set(choice)) == len(choice) else None
    choice: list[int | None] = [None] * len(numbers)
    progress = True
    while progress and None in choice:
        progress = False
        taken = {c for c in choice if c is not None}
        open_pos = [p for p in range(len(numbers)) if choice[p] is None]
        for p in open_pos:
            left = cand[p] - taken
            if len(left) == 1:
                choice[p] = next(iter(left))
                progress = True
                break
        if not progress and len(open_pos) == 1 and not extra:
            choice[open_pos[0]] = next(iter(set(range(len(keys))) - taken))
            progress = True
    if None in choice or len(set(choice)) != len(choice):
        return None
    if any(cand[p] and choice[p] not in cand[p] for p in range(len(numbers))):
        return None  # a number whose own evidence names other items cannot take the remainder
    if extra and any(i not in choice and i in c for c in cand for i in range(len(keys))):
        return None  # an item left over that a number's evidence also names: which of the two is its own is not settled
    return cast("list[int]", choice)  # None in choice returned above


def own_paragraphs(numbers: list[str], block, ref_order: list[int], confirmed: bool) -> list[int] | None:
    """A shared row that prints one sentence per number, each closed by its own reference: when the pairing of
    numbers and references is confirmed by the numbers' other listings, each number takes the paragraph its
    reference closes (the index of that paragraph, per number). None when the row is not built that way or the
    pairing is only positional: every number then keeps the whole row, as printed."""
    n = len(numbers)
    pr = getattr(block, "paragraph_references", None) or []
    if not confirmed or n < 2 or len(block.wording_paragraphs) != n or len(block.references) != n or len(pr) != n:
        return None
    if any(len(refs) != 1 for refs in pr) or sorted(refs[0] for refs in pr) != list(range(n)):
        return None
    paragraph_of = {refs[0]: p for p, refs in enumerate(pr)}
    return [paragraph_of[ref_order[pos]] for pos in range(n)]


def _evidence_agrees(numbers: list[str], block, evidence: dict[str, set]) -> bool:
    return len(block.references) == len(numbers) and all(
        (block.references[i].number, block.references[i].year_hijri) in evidence.get(n, set()) for i, n in enumerate(numbers))


def build_principles(parse: IndexParse, volume_id: str) -> tuple[dict[str, Principle], list[dict]]:
    """Group the index blocks into principles (one per number) with facets.

    Returns (principles by key, review items)."""
    principles: dict[str, Principle] = {}
    review: list[dict] = []
    label_of: dict[str, set[str]] = {}
    # evidence for multi-number entries (project rule 1, best accurate result automatically): the ruling and the page
    # label each number carries where the index lists it alone
    ruling_evidence: dict[str, set[tuple[str, str]]] = {}
    label_evidence: dict[str, set[str]] = {}
    rulings_starts = rulings_index_starts(parse)
    for block in parse.blocks:
        nums = [k for k in (number_key(n) for n in block.numbers) if k]
        if len(nums) == 1:
            ruling_evidence.setdefault(nums[0], set()).update((r.number, r.year_hijri) for r in block.references)
            label_evidence.setdefault(nums[0], set()).update(block.labels[:1])
    for bi, block in enumerate(parse.blocks):
        numbers = [k for k in (number_key(n) for n in block.numbers) if k]
        for n in block.numbers:
            if number_key(n) is None:
                review.append({"issue_type": "number", "location": block.loc, "observed": n, "note": "non-numeric principle number"})
        label_order = _pair_by_evidence(numbers, list(block.labels), {n: {(l,) for l in v} for n, v in label_evidence.items()}, wrap=True)
        # the volume's rulings index is independent evidence: the ruling it places on each number's printed page
        index_keys = [ref_keys(r) for r in block.references]
        index_evidence = ({n: rulings_on_page(rulings_starts, block.labels[label_order[pos]]) for pos, n in enumerate(numbers)}
                          if len(block.labels) == len(numbers) else {})
        by_index = _evidence_order(numbers, index_keys, index_evidence, eliminate=True) if index_evidence else None
        ref_order = by_index or _pair_by_evidence(numbers, [(r.number, r.year_hijri) for r in block.references], ruling_evidence)
        # a pairing the rulings index contradicts (a number whose page carries another of the entry's rulings) is not
        # published: the references are recorded unpaired, as when their count differs from the number count
        # a row printing more references than numbers is paired only when the rulings index settles every number
        extra_refs = [block.references[i] for i in range(len(block.references)) if by_index is not None and i not in by_index]
        paired = (len(block.references) == len(numbers) > 1 or (by_index is not None and len(block.references) > len(numbers))) and not (by_index is None and any(
            any(k & index_evidence.get(n, set()) for k in index_keys) and not index_keys[ref_order[pos]] & index_evidence.get(n, set())
            for pos, n in enumerate(numbers)))
        confirmed = paired and (by_index is not None or ref_order != list(range(len(numbers))) or _evidence_agrees(numbers, block, ruling_evidence))
        own = own_paragraphs(numbers, block, ref_order, confirmed)
        for pos, number in enumerate(numbers):
            label = block.labels[label_order[pos]] if len(block.labels) == len(numbers) else None
            refs = [block.references[ref_order[pos]]] if paired else list(block.references)
            pairing = None
            if len(numbers) > 1 and block.references and not paired:
                pairing = "references_unpaired"  # no pairing is published, whatever the other listings suggest
            elif len(numbers) > 1:
                by_evidence = ref_order != list(range(len(numbers))) or label_order != list(range(len(numbers)))
                pairing = ("confirmed_by_rulings_index" if by_index is not None else
                           "confirmed_by_other_facets" if by_evidence or _evidence_agrees(numbers, block, ruling_evidence) else "positional")
            label_of.setdefault(number, set())
            if label:
                label_of[number].add(label)
            # a shared row of one sentence per number (each closed by its own reference): the number's own sentence
            # and reference only; otherwise the whole row with every reference printed in it
            line_refs = refs if own is not None else list(block.references)
            facet = Facet(
                facet=0, block_index=bi, entry_kind=block.kind, title_ar=block.title_ar, title_basis=block.title_basis,
                hierarchy=hierarchy_list(block), page_label=label, references=refs,
                shared_with=[n for n in numbers if n != number], pairing_basis=pairing,
                heading_locations=[l.loc for l in block.opener_lines + block.title_lines],
                text_locations=list(block.paragraph_locs[own[pos]]) if own is not None else [l.loc for l in block.wording_lines],
                reference_locations=sorted({r.loc for r in line_refs}, key=_loc_key),  # every reference printed in the facet's reference line
                number_locations=[l.loc for l in block.number_lines + block.label_lines],
                wording_paragraphs=[block.wording_paragraphs[own[pos]]] if own is not None else list(block.wording_paragraphs),
                reference_line=" ".join(r.ref_ar for r in line_refs), see_also_text=block.see_also_text,
                see_also_target=None, see_also_path_ar=_see_also_path(block.see_also_text), wrap_joins=list(block.wrap_joins), page=block.page,
                file=parse.file,
            )
            p = principles.setdefault(number, Principle(number))
            facet.facet = len(p.facets) + 1
            p.facets.append(facet)
        if paired and extra_refs:
            review.append({"issue_type": "reference", "location": block.loc, "observed": " ".join(r.ref_ar for r in extra_refs),
                           "note": "reference(s) printed in a shared row whose rulings index pages are those of none of its numbers; "
                                   "kept in the row's reference line, cited by none of its principles", "notice": True,
                           "affected_ids": [principle_id(volume_id, n) for n in numbers]})
        if len(numbers) > 1 and block.references and not paired:
            review.append({"issue_type": "reference", "location": block.loc, "observed": " ".join(r.ref_ar for r in block.references),
                           "note": "reference count differs from the number count; references recorded unpaired" if len(block.references) != len(numbers)
                           else "the rulings index contradicts the printed order of the references; references recorded unpaired", "notice": True,
                           "affected_ids": [principle_id(volume_id, n) for n in numbers]})
    for number, labels in label_of.items():
        p = principles[number]
        if len(labels) > 1:
            item = {"issue_type": "number", "location": ", ".join(f.number_locations[0] for f in p.facets if f.number_locations),
                    "observed": f"number {number} printed with page labels {sorted(labels)}", "note": "page label differs between facets", "notice": True,
                    "affected_ids": [principle_id(volume_id, number)]}
            review.append(item)
            p.open_issues.append(item)
    for number, p in principles.items():
        keys = {(r.number, r.year_hijri) for f in p.facets for r in f.references}
        if len(keys) > 1:
            item = {"issue_type": "identity", "location": ", ".join(f.reference_locations[0] for f in p.facets if f.reference_locations),
                    "observed": f"number {number} cited with rulings {sorted(keys)}",
                    "note": "facets of one number disagree on the ruling number or year (decision split publishes them as pNNN and pNNN-dupN)", "notice": True,
                    "affected_ids": [principle_id(volume_id, number)], "options": ["keep (one principle)", "split (one principle per ruling)"]}
            review.append(item)
            p.open_issues.append(item)
        # an entry missing a component that the index prints for its other entries (a layout that never prints a
        # component, e.g. an index without ruling references, is reported once per file by components_not_printed)
        gaps = [name for name, present in (("title", bool(p.title_ar)), ("page label", bool(p.page_labels)), ("ruling reference", bool(p.references)))
                if not present and name not in components_not_printed(parse)]
        if gaps:
            loc = p.facets[0].heading_locations[0] if p.facets and p.facets[0].heading_locations else parse.blocks[p.facets[0].block_index].loc
            item = {"issue_type": "other", "location": loc, "observed": ", ".join(gaps),
                    "note": f"entry without a {' or '.join(gaps)}, although other entries of this index print one", "notice": True,
                    "affected_ids": [principle_id(volume_id, number)]}
            review.append(item)
            p.open_issues.append(item)
        for f in p.facets:
            for r in f.references:
                if r.prefix_ar and letter_slug_of_prefix(r.prefix_ar) is None:
                    item = {"issue_type": "reference", "location": r.loc, "observed": r.ref_ar,
                            "note": "ruling-reference prefix outside the fixed transliteration table; no ref_id minted",
                            "affected_ids": [principle_id(volume_id, number)]}
                    review.append(item)
                    p.open_issues.append(item)
    return principles, review


def apply_split_decisions(principles: dict[str, Principle], decisions: dict, volume_id: str, item_id_of) -> list[str]:
    """Apply decided `split` resolutions: facets of a number that cite different
    rulings become pNNN (first ruling in source order) and pNNN-dupK.  Returns
    the keys created."""
    created: list[str] = []
    for key in sorted(list(principles), key=key_sort):
        p = principles[key]
        if key_suffix(key):
            continue
        for issue in list(p.open_issues):
            if issue.get("issue_type") != "identity":
                continue
            iid = issue.get("item_id") or item_id_of(issue["location"], issue["issue_type"])
            d = decisions.get(iid)
            if not d or str(d.get("resolution", "")).lower() != "split":
                continue
            groups: dict[tuple, list[Facet]] = {}
            for f in p.facets:
                g = (f.references[0].number, f.references[0].year_hijri) if f.references else ("", "")
                groups.setdefault(g, []).append(f)
            ordered = list(groups.values())
            p.facets = ordered[0]
            for i, f in enumerate(p.facets, start=1):
                f.facet = i
            for k, facets in enumerate(ordered[1:], start=2):
                new_key = f"{key}-dup{k}"
                q = Principle(new_key)
                q.facets = facets
                for i, f in enumerate(q.facets, start=1):
                    f.facet = i
                principles[new_key] = q
                created.append(new_key)
            p.open_issues = [i for i in p.open_issues if i is not issue]
    return created


def resolve_relations(principles: dict[str, Principle], parses, volume_id: str) -> list[dict]:
    """Relations of section 10; returns review items for unresolved see-also references.

    `parses` maps each index file name to its IndexParse (a single IndexParse is accepted for one file):
    a facet's block_index is an index into the blocks of the file the facet was read from."""
    if not isinstance(parses, dict):
        parses = {parses.file: parses}
    review: list[dict] = []
    by_key = principles
    facets_index: list[tuple[str, Facet]] = [(k, f) for k, p in by_key.items() for f in p.facets]
    block_keys: dict[tuple[str, int], list[str]] = {}
    for k, f in facets_index:
        block_keys.setdefault((f.file, f.block_index), []).append(k)

    def block_of(f: Facet):
        return parses[f.file].blocks[f.block_index]

    for key, p in by_key.items():
        for f in p.facets:
            for other in block_keys.get((f.file, f.block_index), []):
                if other != key:
                    _add(p, Relation(other, "shared_index_entry"))
            block = block_of(f)
            if block.continues_block is not None:
                for other in block_keys.get((f.file, block.continues_block), []):
                    if other != key:
                        _add(p, Relation(other, "sibling_under_title"))
                        _add(by_key[other], Relation(key, "sibling_under_title"))
    for key, p in by_key.items():
        for f in p.facets:
            if f.entry_kind != "see_also" or not f.see_also_path_ar:
                continue
            target = _match_see_also(f.see_also_path_ar, facets_index)
            if target is None:
                # project rule 3 (extract and convert only): an unresolved see-also is recorded as a relation in
                # work/records, never a review item; its «راجع» text is published verbatim as extracted
                _add(p, Relation(None, "see_also", target_supplied=False, target_citation_ar=f.see_also_path_ar))
            else:
                tk, tf = target
                f.see_also_target = {"principle_key": tk, "facet": tf.facet}
                if tk == key:
                    continue
                _add(p, Relation(tk, "see_also", facet=tf.facet))
                _add(by_key[tk], Relation(key, "referenced_by_see_also", facet=f.facet))
    refs: dict[str, set[str]] = {}
    for key, p in by_key.items():
        for r in p.references:
            refs.setdefault(r.ref_ar, set()).add(key)
    for _ref, keys in refs.items():
        if len(keys) > 1:
            for a in keys:
                for b in keys:
                    if a != b:
                        _add(by_key[a], Relation(b, "same_ruling_reference"))
    order = {"shared_index_entry": 0, "sibling_under_title": 1, "see_also": 2, "referenced_by_see_also": 3, "same_ruling_reference": 4}
    for p in by_key.values():
        p.relations.sort(key=lambda r: (order[r.relation], key_sort(r.principle_key) if r.principle_key else (10**9, 0), r.facet or 0))
    return review


def _loc_key(loc: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"[0-9]+", loc))


def _see_also_path(text: str | None) -> str | None:
    if not text:
        return None
    m = re.search(r"راجع\s*:\s*\((.*)\)\s*$", text.strip())
    return m.group(1).strip() if m else text.strip()


def _add(p: Principle, rel: Relation) -> None:
    for r in p.relations:
        if (r.principle_key, r.relation, r.facet, r.target_citation_ar) == (rel.principle_key, rel.relation, rel.facet, rel.target_citation_ar):
            return
    p.relations.append(rel)


def _match_see_also(path: str, facets_index: list[tuple[str, Facet]]) -> tuple[str, Facet] | None:
    parts = [p.strip() for p in re.split(r"\s[-–]\s", path) if p.strip()]
    if not parts:
        return None
    m = re.match(r"^حرف\s*([ء-يـ]{1,2})\s*/\s*(.*)$", parts[0])
    if not m:
        return None
    letter, topic = m.group(1), m.group(2).strip()
    rest = [skeleton(x) for x in parts[1:]]
    cands = []
    for key, f in facets_index:
        h = {d["level"]: d for d in f.hierarchy}
        if "letter" not in h or skeleton(h["letter"]["title_ar"]) != skeleton(letter):
            continue
        if "topic" not in h or skeleton(h["topic"]["title_ar"]) != skeleton(topic):
            continue
        names = [skeleton(h["subtopic"]["title_ar"])] if "subtopic" in h else []
        if f.title_ar:
            names.append(skeleton(f.title_ar))
        if all(r in names for r in rest):
            cands.append((key, f))
    return cands[0] if len(cands) == 1 else None


# ----------------------------------------------------------------------------
# Identifier validation (section 6: validate every generated ID; fail on mismatch)
# ----------------------------------------------------------------------------


def topic_codes(letters) -> list[tuple]:
    """(letter, topic, code) for every printed topic with a letter of the fixed table, in source order; code is the
    topic_id without the volume ("L-d-05", section 6 TOPIC IDS), which is also the topic file's name. A letter printed
    again continues its own numbering, so a code never repeats; a letter outside the table gets no code (validate_ids
    reports it)."""
    seen: dict[str, int] = {}
    out = []
    for L in letters:
        slug = letter_slug(L.letter)
        if slug is None:
            continue
        for T in L.topics:
            seen[slug] = seen.get(slug, 0) + 1
            out.append((L, T, f"L-{slug}-{seen[slug]:02d}"))
    return out


def validate_ids(volume_id: str, principles: dict[str, Principle], letters) -> list[str]:
    problems: list[str] = []
    if not RE_VOLUME_ID.match(volume_id):
        problems.append(f"volume_id {volume_id}")
    for key, p in principles.items():
        pid = principle_id(volume_id, key)
        if not RE_PRINCIPLE_ID.match(pid):
            problems.append(pid)
        for r in p.references:
            rid = ruling_ref_id(volume_id, r)
            if rid is not None and not RE_RULING_REF_ID.match(rid):
                problems.append(rid)
    for L in letters:
        slug = letter_slug(L.letter)
        lid = f"{volume_id}:L-{slug}" if slug else None
        if lid is None or not RE_LETTER_ID.match(lid):
            problems.append(f"letter {L.letter!r} has no slug in the fixed table")
    codes = [code for _L, _T, code in topic_codes(letters)]
    if len(codes) != len(set(codes)):
        problems.append("a topic_id repeats")
    for _L, T, code in topic_codes(letters):
        tid = f"{volume_id}:{code}"
        if not RE_TOPIC_ID.match(tid):
            problems.append(tid)
        for si in range(1, len(T.subtopics) + 1):
            sid = f"{tid}-{si:02d}"
            if not RE_SUBTOPIC_ID.match(sid):
                problems.append(sid)
    return problems


# ----------------------------------------------------------------------------
# Citations (master prompt, section 9)
# ----------------------------------------------------------------------------
